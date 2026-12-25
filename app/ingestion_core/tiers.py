from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any

from ..portal_config import (
    PortalConfig,
    get_portal_config,
    resolve_portal_credentials,
)
from ..sources.base import JobSource, NormalizedJob, SourceBlockedException
from ..telemetry import (
    RunStatus,
    classify_http_failure,
    sanitize_preview,
)

logger = logging.getLogger(__name__)


class PortalTier(str, Enum):
    TIER1_API = "tier1_api"
    TIER2_BROWSER = "tier2_browser"
    TIER3_EMAIL = "tier3_email"


@dataclass
class ConnectorResult:
    jobs: list[NormalizedJob] = field(default_factory=list)
    status: RunStatus = RunStatus.OK_EMPTY_SOURCE
    http_status: int | None = None
    target_endpoint_or_url: str = ""
    pages_fetched: int = 0
    error_code: str = ""
    error_message: str = ""
    response_preview: str = ""
    retry_after_seconds: int | None = None
    next_eligible_run_at: str | None = None
    missing_env_vars: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class BasePortalConnector(ABC):
    """
    Strict 3-Tier connector contract for all job portals.
    All query parameters and scoring inputs come from the active user's `search_config`.
    """

    @abstractmethod
    def portal_id(self) -> str:
        pass

    @abstractmethod
    def display_name(self) -> str:
        pass

    @abstractmethod
    def tier(self) -> PortalTier:
        pass

    def get_config(self) -> PortalConfig | None:
        return get_portal_config(self.portal_id())

    def check_requirements(self, candidate_id: int | None = None) -> tuple[bool, list[str]]:
        resolved = resolve_portal_credentials(candidate_id, self.portal_id())
        return resolved.configured, resolved.missing_fields

    @abstractmethod
    def fetch(self, search_config: dict[str, Any], portal_cfg: PortalConfig | None = None) -> ConnectorResult:
        """Execute portal ingestion and return raw NormalizedJobs + explicit diagnostics."""
        pass

    def health_check(self, candidate_id: int | None = None) -> tuple[bool, str]:
        ok, missing = self.check_requirements(candidate_id)
        if not ok:
            return False, f"CONFIG_MISSING: missing {', '.join(missing)}"
        return True, f"{self.display_name()} ({self.tier().value}) ready"


def _extract_http_status_from_text(message: str) -> int | None:
    if not message:
        return None
    m = re.search(r"HTTP\s+(\d{3})", message, re.IGNORECASE)
    return int(m.group(1)) if m else None


def _extract_cooldown_minutes(message: str) -> int | None:
    if not message:
        return None
    m = re.search(r"\((\d+)\s*m\s+remaining", message, re.IGNORECASE)
    return int(m.group(1)) if m else None


class LegacyJobSourceAdapter(BasePortalConnector):
    """
    Adapter wrapping existing JobSource implementations into the BasePortalConnector contract.
    Resolves per-user credentials (encrypted DB first, `.env` fallback) before fetching.
    """

    def __init__(self, source: JobSource) -> None:
        self._source = source

    @property
    def wrapped_source(self) -> JobSource:
        return self._source

    def portal_id(self) -> str:
        return self._source.source_name()

    def display_name(self) -> str:
        return self._source.display_name()

    def tier(self) -> PortalTier:
        cfg = get_portal_config(self.portal_id())
        if cfg is not None:
            return PortalTier(cfg.tier)
        mode = str(self._source.mode() or "").upper()
        if "BROWSER" in mode:
            return PortalTier.TIER2_BROWSER
        return PortalTier.TIER1_API

    def fetch(self, search_config: dict[str, Any], portal_cfg: PortalConfig | None = None) -> ConnectorResult:
        cfg = portal_cfg or self.get_config()
        target_url = cfg.base_url if cfg else ""
        candidate_id = search_config.get("candidate_id")

        resolved = resolve_portal_credentials(
            int(candidate_id) if candidate_id is not None else None,
            self.portal_id(),
        )
        if not resolved.configured:
            return ConnectorResult(
                jobs=[],
                status=RunStatus.CONFIG_MISSING,
                http_status=None,
                target_endpoint_or_url=target_url,
                pages_fetched=0,
                error_code="CONFIG_MISSING",
                error_message=resolved.error or f"Setup required: missing {', '.join(resolved.missing_fields)}",
                missing_env_vars=resolved.missing_fields,
            )

        effective_search_cfg = dict(search_config)
        if cfg is not None and not cfg.use_remote_ctc_filter:
            effective_search_cfg["remote_min_salary"] = None
        if resolved.source in {"user_db", "env"}:
            effective_search_cfg["resolved_credentials"] = resolved.all_values()

        try:
            jobs = self._source.search(effective_search_cfg)
            src_meta = getattr(self._source, "last_fetch_metadata", None)
            meta_dict = dict(src_meta) if isinstance(src_meta, dict) else {}
            pages_fetched = int(meta_dict.get("pages_fetched") or 1)
            http_status = meta_dict.get("http_status", 200)
            target_ep = str(meta_dict.get("target_endpoint_or_url") or target_url or (jobs[0].url if (jobs and jobs[0].url) else ""))
            if jobs:
                return ConnectorResult(
                    jobs=jobs,
                    status=RunStatus.HEALTHY,
                    http_status=http_status,
                    target_endpoint_or_url=target_ep,
                    pages_fetched=pages_fetched,
                    metadata=meta_dict,
                )
            return ConnectorResult(
                jobs=[],
                status=RunStatus.OK_EMPTY_SOURCE,
                http_status=http_status,
                target_endpoint_or_url=target_ep,
                pages_fetched=pages_fetched,
                metadata=meta_dict,
            )
        except SourceBlockedException as exc:
            msg = str(exc)
            url = exc.url or target_url
            http_status = _extract_http_status_from_text(msg)
            status, err_code = classify_http_failure(http_status, "", url, msg)
            retry_secs: int | None = None
            next_run: str | None = None
            if status == RunStatus.RATE_LIMITED_COOLDOWN:
                mins = _extract_cooldown_minutes(msg)
                if mins:
                    retry_secs = mins * 60
                    next_run = (datetime.now(timezone.utc) + timedelta(seconds=retry_secs)).isoformat()
            return ConnectorResult(
                jobs=[],
                status=status,
                http_status=http_status,
                target_endpoint_or_url=url,
                pages_fetched=1 if http_status else 0,
                error_code=err_code,
                error_message=msg,
                response_preview=sanitize_preview(msg, 500),
                retry_after_seconds=retry_secs,
                next_eligible_run_at=next_run,
            )
        except Exception as exc:
            msg = f"{type(exc).__name__}: {exc}"
            http_status = _extract_http_status_from_text(msg)
            status, err_code = classify_http_failure(http_status, "", target_url, msg)
            return ConnectorResult(
                jobs=[],
                status=status if status != RunStatus.ERROR else RunStatus.ERROR,
                http_status=http_status,
                target_endpoint_or_url=target_url,
                pages_fetched=0,
                error_code=err_code if status != RunStatus.ERROR else type(exc).__name__,
                error_message=msg,
                response_preview=sanitize_preview(msg, 500),
            )

    def health_check(self, candidate_id: int | None = None) -> tuple[bool, str]:
        ok, missing = self.check_requirements(candidate_id)
        if not ok:
            return False, f"CONFIG_MISSING: missing {', '.join(missing)}"
        return self._source.health_check()
