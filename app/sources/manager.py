from __future__ import annotations

import contextlib
import contextvars
import logging
import re
import time
from typing import Any, Callable, Iterator

from ..database import record_source_run, update_source_status
from ..ingestion_core.pipeline import (
    UserSearchProfile,
    deduplicate_across_portals,
    score_and_filter_jobs,
)
from ..ingestion_core.tiers import BasePortalConnector, LegacyJobSourceAdapter, PortalTier
from ..portal_config import (
    get_portal_config,
    resolve_portal_credentials,
    tier_display_label,
)
from ..telemetry import (
    PortalRunTelemetry,
    RunStatus,
    classify_http_failure,
    log_console_telemetry,
    sanitize_preview,
    write_jsonl_telemetry,
)
from .ambitionbox import AmbitionBoxSource
from .base import JobSource, NormalizedJob, SourceBlockedException, SourceMode, SourceRunMetrics
from .career_pages import CompanyCareerSource
from .cutshort import CutshortSource
from .foundit import FounditSource
from .freshersworld import FreshersworldSource
from .hirist import HiristSource
from .indeed import IndeedSource
from .instahyre import InstahyreSource
from .jooble import JoobleSource
from .linkedin import LinkedInSource
from .naukri import NaukriSource
from .rss_json import RSSJSONFeedSource
from .search_discovery import SearchDiscoverySource
from .shine import ShineSource
from .talent500 import Talent500Source
from .timesjobs import TimesJobsSource
from .wellfound import WellfoundSource

logger = logging.getLogger(__name__)

_ACTIVE_SCAN_RUN_ID: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "active_scan_run_id",
    default=None,
)


@contextlib.contextmanager
def active_scan_run(scan_run_id: int | None) -> Iterator[None]:
    """Bind a scan_run_id for downstream run_discovery calls without breaking 1-arg test doubles."""
    token = _ACTIVE_SCAN_RUN_ID.set(scan_run_id)
    try:
        yield
    finally:
        _ACTIVE_SCAN_RUN_ID.reset(token)


class SourceManager:
    """
    Manages and coordinates discovery execution across all job source adapters.
    Supports both legacy JobSource adapters (wrapped via LegacyJobSourceAdapter) and
    native Phase 1/2 BasePortalConnector implementations with granular telemetry.
    Ensures independent failure handling (one failed source does not fail others).
    """

    def __init__(self) -> None:
        self._sources: dict[str, JobSource] = {
            # Core reputable India sources
            "company_careers": CompanyCareerSource(),
            "instahyre": InstahyreSource(),
            "shine": ShineSource(),
            "linkedin": LinkedInSource(),
            "naukri": NaukriSource(),
            "indeed": IndeedSource(),
            "cutshort": CutshortSource(),
            "hirist": HiristSource(),
            "foundit": FounditSource(),
            "talent500": Talent500Source(),
            "wellfound": WellfoundSource(),
            # Additional reputable sources
            "timesjobs": TimesJobsSource(),
            "freshersworld": FreshersworldSource(),
            "ambitionbox": AmbitionBoxSource(),
            # Supplemental APIs & feeds
            "jooble": JoobleSource(),
            "feeds": RSSJSONFeedSource(),
            "search_discovery": SearchDiscoverySource(),
        }
        self._connectors: dict[str, BasePortalConnector] = {}

    def register_source(self, source: JobSource) -> None:
        self._sources[source.source_name()] = source
        self._connectors.pop(source.source_name(), None)

    def register_connector(self, connector: BasePortalConnector) -> None:
        self._connectors[connector.portal_id()] = connector

    def get_source(self, name: str) -> JobSource | None:
        return self._sources.get(name)

    def get_connector(self, name: str) -> BasePortalConnector | None:
        if name in self._connectors:
            return self._connectors[name]
        src = self._sources.get(name)
        if src is None:
            return None
        adapter = LegacyJobSourceAdapter(src)
        self._connectors[name] = adapter
        return adapter

    def list_sources(self) -> list[JobSource]:
        return list(self._sources.values())

    def list_portal_ids(self) -> list[str]:
        ids = list(self._sources.keys())
        for cid in self._connectors.keys():
            if cid not in ids:
                ids.append(cid)
        return ids

    @staticmethod
    def _build_local_telemetry(
        *,
        name: str,
        tier_val: str,
        found_jobs: list[NormalizedJob],
        duration_ms: int,
        http_status: int | None,
        target_url: str,
        pages_fetched: int,
        search_config: dict[str, Any] | None = None,
        status_override: RunStatus | None = None,
        error_code: str = "",
        error_message: str = "",
        response_preview: str = "",
        next_eligible_run_at: str | None = None,
        missing_env_vars: list[str] | None = None,
    ) -> tuple[PortalRunTelemetry, list[dict[str, Any]], list[dict[str, Any]]]:
        profile = UserSearchProfile.from_search_config(search_config)
        kept_list, dropped_list, breakdown = score_and_filter_jobs(found_jobs, profile)
        merged_kept, dupes_merged = deduplicate_across_portals(kept_list)

        if status_override is not None:
            final_status = status_override
        elif not found_jobs:
            final_status = RunStatus.OK_EMPTY_SOURCE
        elif len(merged_kept) == 0:
            final_status = RunStatus.OK_ALL_FILTERED
        else:
            final_status = RunStatus.HEALTHY

        tel = PortalRunTelemetry(
            site_id=name,
            tier=tier_val,
            status=final_status.value,
            duration_ms=duration_ms,
            http_status=http_status,
            target_endpoint_or_url=target_url,
            pages_fetched=pages_fetched,
            raw_found=len(found_jobs),
            new_inserted=len(merged_kept),
            duplicates_merged=dupes_merged,
            kept_confirmed_ctc=breakdown["kept_confirmed_ctc"],
            kept_undisclosed_high_prob=breakdown["kept_undisclosed_high_prob"],
            dropped_count=breakdown["dropped_count"],
            dropped_reasons=breakdown["dropped_reasons"],
            error_code=error_code,
            error_message=error_message,
            response_preview=sanitize_preview(response_preview, 500),
            next_eligible_run_at=next_eligible_run_at,
            missing_env_vars=list(missing_env_vars or []),
        )
        tel.ensure_hint()
        sample_jobs = [j.to_dict() for j in merged_kept[:2]]
        dropped_sample = [j.to_dict() for j in dropped_list[:2]]
        return tel, sample_jobs, dropped_sample

    def run_single_portal_diagnostic(
        self,
        site_id: str,
        search_config: dict[str, Any] | None = None,
        *,
        persist: bool = False,
        progress_callback: Callable[[str, str, dict[str, Any] | None], None] | None = None,
    ) -> dict[str, Any]:
        """
        Execute ONE portal connector in complete isolation for CLI verification or UI "Test Now" SSE streaming.
        Returns full structured telemetry + up to 2 sample normalized jobs without faking success.
        """
        def _emit(stage: str, msg: str, data: dict[str, Any] | None = None) -> None:
            if progress_callback:
                progress_callback(stage, msg, data)

        pcfg = get_portal_config(site_id)
        connector = self.get_connector(site_id)
        if connector is None:
            err_tel = PortalRunTelemetry(
                site_id=site_id,
                tier=pcfg.tier if pcfg else PortalTier.TIER1_API.value,
                status=RunStatus.ERROR.value,
                error_code="UNKNOWN_PORTAL",
                error_message=f"Portal '{site_id}' is not registered in SourceManager.",
            )
            err_tel.ensure_hint()
            _emit("error", err_tel.error_message, {"telemetry": err_tel.to_dict()})
            return {"telemetry": err_tel.to_dict(), "sample_jobs": [], "dropped_sample": [], "found_jobs": []}

        tier_val = pcfg.tier if pcfg else connector.tier().value
        display = pcfg.name if pcfg else connector.display_name()
        effective_cfg = dict(search_config or {})
        raw_cid = effective_cfg.get("candidate_id")
        cand_id = int(raw_cid) if raw_cid is not None else None
        resolved = resolve_portal_credentials(cand_id, site_id)
        _emit("init", f"Starting isolated test for {display} ({tier_display_label(tier_val)} tier)...", {"site_id": site_id, "tier": tier_val})

        if not resolved.configured:
            tel = PortalRunTelemetry(
                site_id=site_id,
                tier=tier_val,
                status=RunStatus.CONFIG_MISSING.value,
                target_endpoint_or_url=pcfg.base_url if pcfg else "",
                error_code="CONFIG_MISSING",
                error_message=resolved.error or f"Setup required in Settings -> Integrations: {', '.join(resolved.missing_fields)}",
                missing_env_vars=resolved.missing_fields,
            )
            tel.ensure_hint()
            if persist:
                tel.db_run_id = record_source_run(
                    source_name=site_id,
                    status=tel.status,
                    found=0,
                    saved=0,
                    failed=0,
                    duration_ms=0,
                    error=tel.error_message,
                    display_name=display,
                    mode=tier_val,
                    raw_found=0,
                    url=tel.target_endpoint_or_url,
                    run_uuid=tel.run_id,
                    tier=tier_val,
                    error_code=tel.error_code,
                    remediation_hint=tel.remediation_hint,
                )
                write_jsonl_telemetry(tel)
            log_console_telemetry(tel)
            _emit("complete", f"CONFIG_MISSING: {tel.remediation_hint}", {"telemetry": tel.to_dict()})
            return {"telemetry": tel.to_dict(), "sample_jobs": [], "dropped_sample": [], "found_jobs": []}

        if pcfg is not None and not pcfg.use_remote_ctc_filter:
            effective_cfg["remote_min_salary"] = None
        effective_cfg["dry_run"] = not persist
        if resolved.source in {"user_db", "env"}:
            effective_cfg["resolved_credentials"] = resolved.all_values()

        _emit("fetch", f"Executing {connector.__class__.__name__}.fetch() against live endpoint...", {"use_remote_ctc_filter": bool(pcfg.use_remote_ctc_filter) if pcfg else False})
        started = time.monotonic()
        res = connector.fetch(effective_cfg, pcfg)
        duration_ms = int((time.monotonic() - started) * 1000)

        _emit(
            "classify",
            f"Fetch returned {len(res.jobs)} raw job(s) in {duration_ms}ms (HTTP {res.http_status or '-'}, status={res.status.value}). Running local 3-bucket classifier & dedup...",
            {"raw_found": len(res.jobs), "http_status": res.http_status, "duration_ms": duration_ms},
        )

        status_override = res.status if res.status not in {RunStatus.HEALTHY, RunStatus.OK_EMPTY_SOURCE} else None
        tel, sample_jobs, dropped_sample = self._build_local_telemetry(
            name=site_id,
            tier_val=tier_val,
            found_jobs=res.jobs,
            duration_ms=duration_ms,
            http_status=res.http_status,
            target_url=res.target_endpoint_or_url or (pcfg.base_url if pcfg else ""),
            pages_fetched=res.pages_fetched,
            search_config=effective_cfg,
            status_override=status_override,
            error_code=res.error_code,
            error_message=res.error_message,
            response_preview=res.response_preview,
            next_eligible_run_at=res.next_eligible_run_at,
            missing_env_vars=res.missing_env_vars,
        )

        if persist:
            is_ok = tel.status in {
                RunStatus.HEALTHY.value,
                RunStatus.OK_EMPTY_SOURCE.value,
                RunStatus.OK_ALL_FILTERED.value,
            }
            update_source_status(site_id, success=is_ok, error=(None if is_ok else tel.error_message), items_found=tel.raw_found)
            tel.db_run_id = record_source_run(
                source_name=site_id,
                status=tel.status,
                found=tel.raw_found,
                saved=tel.post_filter_kept,
                failed=(0 if is_ok else 1),
                duration_ms=tel.duration_ms,
                error=(tel.error_message or None),
                display_name=display,
                mode=tier_val,
                raw_found=tel.raw_found,
                url=tel.target_endpoint_or_url,
                run_uuid=tel.run_id,
                tier=tier_val,
                http_status=tel.http_status,
                pages_fetched=tel.pages_fetched,
                new_inserted=tel.new_inserted,
                duplicates_merged=tel.duplicates_merged,
                kept_confirmed_ctc=tel.kept_confirmed_ctc,
                kept_undisclosed_high_prob=tel.kept_undisclosed_high_prob,
                dropped_count=tel.dropped_count,
                dropped_reasons=tel.dropped_reasons,
                error_code=tel.error_code,
                response_preview=tel.response_preview,
                next_eligible_run_at=tel.next_eligible_run_at,
                remediation_hint=tel.remediation_hint,
            )
            write_jsonl_telemetry(tel)

        log_console_telemetry(tel)
        _emit(
            "complete",
            f"Finished with status {tel.status} (raw={tel.raw_found} -> kept={tel.post_filter_kept}, drop={tel.dropped_count}).",
            {"telemetry": tel.to_dict(), "sample_jobs": sample_jobs},
        )
        return {
            "telemetry": tel.to_dict(),
            "sample_jobs": sample_jobs,
            "dropped_sample": dropped_sample,
            "found_jobs": res.jobs,
        }

    def run_discovery(
        self,
        search_config: dict[str, Any],
        source_filter: str | None = None,
        scan_run_id: int | None = None,
    ) -> tuple[list[NormalizedJob], dict[str, Any]]:
        results: list[NormalizedJob] = []
        source_metrics: dict[str, Any] = {}
        enabled_sources = search_config.get("enabled_sources", list(self._sources.keys()))
        effective_scan_run_id = scan_run_id if scan_run_id is not None else _ACTIVE_SCAN_RUN_ID.get()

        for name, source in self._sources.items():
            if source_filter and source_filter != "all" and source_filter != name:
                continue
            pcfg = get_portal_config(name)
            tier_val = pcfg.tier if pcfg else PortalTier.TIER1_API.value
            if name not in enabled_sources or not source.is_enabled():
                source_metrics[name] = {
                    "source": name,
                    "display_name": source.display_name(),
                    "tier": tier_val,
                    "mode": SourceMode.DISABLED,
                    "status": "DISABLED",
                    "run_status": "DISABLED",
                    "granular_status": RunStatus.DISABLED.value,
                    "raw_found": 0,
                    "message": "Source disabled in settings",
                }
                continue

            # Resolve per-user credentials (encrypted DB first, .env fallback)
            raw_cid = search_config.get("candidate_id")
            cand_id = int(raw_cid) if raw_cid is not None else None
            resolved = resolve_portal_credentials(cand_id, name)
            if not resolved.configured:
                tel = PortalRunTelemetry(
                    site_id=name,
                    tier=tier_val,
                    status=RunStatus.CONFIG_MISSING.value,
                    target_endpoint_or_url=pcfg.base_url if pcfg else "",
                    error_code="CONFIG_MISSING",
                    error_message=resolved.error or f"Setup required in Settings -> Integrations: {', '.join(resolved.missing_fields)}",
                    missing_env_vars=resolved.missing_fields,
                )
                tel.ensure_hint()
                update_source_status(name, success=False, error=tel.error_message)
                run_id = record_source_run(
                    source_name=name,
                    status=RunStatus.CONFIG_MISSING.value,
                    found=0,
                    saved=0,
                    failed=0,
                    duration_ms=0,
                    error=tel.error_message,
                    scan_run_id=effective_scan_run_id,
                    display_name=source.display_name(),
                    mode=SourceMode.DISABLED,
                    raw_found=0,
                    url=tel.target_endpoint_or_url,
                    run_uuid=tel.run_id,
                    tier=tier_val,
                    error_code=tel.error_code,
                    remediation_hint=tel.remediation_hint,
                )
                tel.db_run_id = run_id
                write_jsonl_telemetry(tel)
                log_console_telemetry(tel)
                source_metrics[name] = {
                    "run_id": run_id,
                    "source": name,
                    "display_name": source.display_name(),
                    "tier": tier_val,
                    "mode": SourceMode.API if tier_val == "tier1_api" else SourceMode.BROWSER,
                    "status": "error",
                    "run_status": RunStatus.CONFIG_MISSING.value,
                    "granular_status": RunStatus.CONFIG_MISSING.value,
                    "found": 0,
                    "raw_found": 0,
                    "error": tel.error_message,
                    "error_code": tel.error_code,
                    "duration_ms": 0,
                    "message": tel.error_message,
                    "url": tel.target_endpoint_or_url,
                    "remediation_hint": tel.remediation_hint,
                    "missing_env_vars": resolved.missing_fields,
                }
                continue

            start_time = time.time()
            try:
                src_cfg = dict(search_config)
                if resolved.source in {"user_db", "env"}:
                    src_cfg["resolved_credentials"] = resolved.all_values()
                found_jobs = source.search(src_cfg)
                duration_ms = int((time.time() - start_time) * 1000)
                results.extend(found_jobs)

                status_label = "SUCCESS" if found_jobs else "NO_RESULTS"
                mode_label = source.mode()
                tel, _, _ = self._build_local_telemetry(
                    name=name,
                    tier_val=tier_val,
                    found_jobs=found_jobs,
                    duration_ms=duration_ms,
                    http_status=200,
                    target_url=pcfg.base_url if pcfg else "",
                    pages_fetched=1,
                    search_config=src_cfg,
                )

                update_source_status(name, success=True, items_found=len(found_jobs))
                run_id = record_source_run(
                    source_name=name,
                    status=status_label,
                    found=len(found_jobs),
                    saved=len(found_jobs),
                    failed=0,
                    duration_ms=duration_ms,
                    scan_run_id=effective_scan_run_id,
                    display_name=source.display_name(),
                    mode=mode_label,
                    raw_found=len(found_jobs),
                    run_uuid=tel.run_id,
                    tier=tier_val,
                    http_status=200,
                    pages_fetched=1,
                    new_inserted=tel.new_inserted,
                    duplicates_merged=tel.duplicates_merged,
                    kept_confirmed_ctc=tel.kept_confirmed_ctc,
                    kept_undisclosed_high_prob=tel.kept_undisclosed_high_prob,
                    dropped_count=tel.dropped_count,
                    dropped_reasons=tel.dropped_reasons,
                    remediation_hint=tel.remediation_hint,
                )
                tel.db_run_id = run_id
                write_jsonl_telemetry(tel)
                log_console_telemetry(tel)
                source_metrics[name] = {
                    "run_id": run_id,
                    "source": name,
                    "display_name": source.display_name(),
                    "tier": tier_val,
                    "mode": mode_label,
                    "status": "ok",
                    "run_status": status_label,
                    "granular_status": tel.status,
                    "found": len(found_jobs),
                    "raw_found": len(found_jobs),
                    "kept_confirmed_ctc": tel.kept_confirmed_ctc,
                    "kept_undisclosed_high_prob": tel.kept_undisclosed_high_prob,
                    "duplicates_merged": tel.duplicates_merged,
                    "dropped_count": tel.dropped_count,
                    "dropped_reasons": tel.dropped_reasons,
                    "duration_ms": duration_ms,
                    "message": f"Discovered {len(found_jobs)} jobs ({tel.post_filter_kept} kept locally)",
                    "remediation_hint": tel.remediation_hint,
                }
            except SourceBlockedException as exc:
                duration_ms = int((time.time() - start_time) * 1000)
                msg = str(exc)
                exc_url = exc.url or (pcfg.base_url if pcfg else "")
                http_match = re.search(r"HTTP\s+(\d{3})", msg, re.IGNORECASE)
                http_status = int(http_match.group(1)) if http_match else None
                granular, err_code = classify_http_failure(http_status, "", exc_url, msg)
                if name == "search_discovery" and "search query prepared" in msg.lower():
                    granular, err_code = RunStatus.CONFIG_MISSING, "SEARCH_API_NOT_CONFIGURED"

                tel = PortalRunTelemetry(
                    site_id=name,
                    tier=tier_val,
                    status=granular.value,
                    duration_ms=duration_ms,
                    http_status=http_status,
                    target_endpoint_or_url=exc_url,
                    pages_fetched=1 if http_status else 0,
                    error_code=err_code,
                    error_message=msg,
                    response_preview=sanitize_preview(msg, 500),
                )
                tel.ensure_hint()
                logger.info("Source adapter '%s' reported %s (%s): %s", name, exc.mode, granular.value, msg)
                update_source_status(name, success=False, error=msg)
                run_id = record_source_run(
                    source_name=name,
                    status=exc.mode,
                    found=0,
                    saved=0,
                    failed=0,
                    duration_ms=duration_ms,
                    error=msg,
                    scan_run_id=effective_scan_run_id,
                    display_name=source.display_name(),
                    mode=exc.mode,
                    raw_found=0,
                    url=exc_url,
                    run_uuid=tel.run_id,
                    tier=tier_val,
                    http_status=http_status,
                    pages_fetched=tel.pages_fetched,
                    error_code=tel.error_code,
                    response_preview=tel.response_preview,
                    remediation_hint=tel.remediation_hint,
                )
                tel.db_run_id = run_id
                write_jsonl_telemetry(tel)
                log_console_telemetry(tel)
                source_metrics[name] = {
                    "run_id": run_id,
                    "source": name,
                    "display_name": source.display_name(),
                    "tier": tier_val,
                    "mode": exc.mode,
                    "status": "error",
                    "run_status": exc.mode,
                    "granular_status": granular.value,
                    "http_status": http_status,
                    "found": 0,
                    "raw_found": 0,
                    "error": msg,
                    "error_code": err_code,
                    "duration_ms": duration_ms,
                    "message": msg,
                    "url": exc_url,
                    "response_preview": tel.response_preview,
                    "remediation_hint": tel.remediation_hint,
                }
            except Exception as exc:
                duration_ms = int((time.time() - start_time) * 1000)
                err_msg = str(exc)
                tel = PortalRunTelemetry(
                    site_id=name,
                    tier=tier_val,
                    status=RunStatus.ERROR.value,
                    duration_ms=duration_ms,
                    target_endpoint_or_url=pcfg.base_url if pcfg else "",
                    error_code=type(exc).__name__,
                    error_message=err_msg,
                    response_preview=sanitize_preview(err_msg, 500),
                )
                tel.ensure_hint()
                logger.warning("Source adapter '%s' error: %s", name, err_msg)
                update_source_status(name, success=False, error=err_msg)
                run_id = record_source_run(
                    source_name=name,
                    status="ERROR",
                    found=0,
                    saved=0,
                    failed=1,
                    duration_ms=duration_ms,
                    error=err_msg,
                    scan_run_id=effective_scan_run_id,
                    display_name=source.display_name(),
                    mode=SourceMode.ERROR,
                    raw_found=0,
                    run_uuid=tel.run_id,
                    tier=tier_val,
                    error_code=tel.error_code,
                    response_preview=tel.response_preview,
                    remediation_hint=tel.remediation_hint,
                )
                tel.db_run_id = run_id
                write_jsonl_telemetry(tel)
                log_console_telemetry(tel)
                source_metrics[name] = {
                    "run_id": run_id,
                    "source": name,
                    "display_name": source.display_name(),
                    "tier": tier_val,
                    "mode": SourceMode.ERROR,
                    "status": "error",
                    "run_status": "ERROR",
                    "granular_status": RunStatus.ERROR.value,
                    "found": 0,
                    "raw_found": 0,
                    "error": err_msg,
                    "error_code": tel.error_code,
                    "duration_ms": duration_ms,
                    "message": err_msg,
                    "response_preview": tel.response_preview,
                    "remediation_hint": tel.remediation_hint,
                }

        return results, source_metrics


source_manager = SourceManager()
