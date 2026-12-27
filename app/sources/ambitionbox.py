from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

from ..identity import IdentityTrust, is_ascii_digits
from ..ingestion_core.browser_worker import BrowserWorkerPool, browser_worker_pool, resolve_browser_headless
from ..parsing import extract_experience_requirement, extract_skills, format_experience_requirement
from ..portal_config import get_portal_config
from ..telemetry import RunStatus
from .base import JobSource, NormalizedJob, SourceBlockedException, SourceMode

logger = logging.getLogger(__name__)

_BASE_ORIGIN = "https://www.ambitionbox.com"
_CAPTURE_PATTERN = r"servicegateway-ambitionbox.*job|jobapi.*search|/jobs/.*search"
_REMOTE_TOKENS = ("remote", "work from home", "wfh", "anywhere", "worldwide", "global")


def _slugify_ab(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower()).strip("-")


def build_ambitionbox_urls(search_config: dict[str, Any], *, max_pages: int = 2) -> list[str]:
    """Build dynamic AmbitionBox job URLs strictly from user `search_configs` (zero CTC filters)."""
    roles = [str(r).strip() for r in (search_config.get("target_roles") or []) if str(r).strip()]
    locations = [str(l).strip() for l in (search_config.get("target_locations") or []) if str(l).strip()]
    work_modes = {str(m).strip().lower().replace("_", "-") for m in (search_config.get("work_modes") or []) if str(m).strip()}

    role_slug = _slugify_ab(roles[0]) if roles else "software-engineer"
    strict_remote_only = bool(work_modes) and work_modes == {"remote"}
    loc_slots: list[str] = []
    if strict_remote_only:
        loc_slots.append("remote")
    else:
        for loc in locations:
            norm = loc.lower()
            if any(t in norm for t in _REMOTE_TOKENS):
                if "remote" not in loc_slots:
                    loc_slots.append("remote")
            else:
                ls = _slugify_ab(loc)
                if ls and ls not in loc_slots:
                    loc_slots.append(ls)
    if not loc_slots:
        loc_slots.append("")

    cap = max(1, int(max_pages))
    urls: list[str] = []
    slot_counts: dict[str, int] = {}
    for idx in range(cap):
        slot = loc_slots[idx % len(loc_slots)]
        pg = slot_counts.get(slot, 0) + 1
        slot_counts[slot] = pg
        base = f"{_BASE_ORIGIN}/jobs/{role_slug}-jobs-in-{slot}" if slot else f"{_BASE_ORIGIN}/jobs/{role_slug}-jobs"
        urls.append(f"{base}?page={pg}" if pg > 1 else base)
    return urls


def parse_ambitionbox_jobs(payload: Any, *, source_name: str = "ambitionbox") -> list[NormalizedJob]:
    """Parse intercepted AmbitionBox JSON job search payload cleanly when accessible."""
    items: list[Any] | None = None
    if isinstance(payload, dict):
        for key in ("jobs", "jobDetails", "data", "results"):
            if isinstance(payload.get(key), list):
                items = payload[key]
                break
        if items is None and isinstance(payload.get("data"), dict):
            for key in ("jobs", "jobDetails", "results"):
                if isinstance(payload["data"].get(key), list):
                    items = payload["data"][key]
                    break
    elif isinstance(payload, list):
        items = payload
    if items is None:
        raise ValueError("AmbitionBox schema drift: expected JSON list of jobs")

    jobs: list[NormalizedJob] = []
    seen: set[str] = set()
    for row in items:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or row.get("jobTitle") or "").strip()
        if not title:
            continue
        company = str(row.get("companyName") or row.get("company") or "").strip()
        loc = str(row.get("location") or row.get("locations") or "").strip()
        raw_url = str(row.get("jdURL") or row.get("url") or row.get("jobUrl") or "").strip()
        job_url = f"{_BASE_ORIGIN}{raw_url}" if raw_url.startswith("/") else raw_url
        raw_id = str(row.get("jobId") or row.get("id") or "").strip()
        if raw_id:
            ext_id = f"ambitionbox-{raw_id}"
            id_trust = IdentityTrust.VERIFIED_NATIVE.value if is_ascii_digits(raw_id) else IdentityTrust.UNTRUSTED.value
        else:
            ext_id = f"ambitionbox-{hashlib.sha256(f'{title}|{company}|{job_url}'.lower().encode()).hexdigest()[:12]}"
            id_trust = IdentityTrust.UNTRUSTED.value
        if ext_id in seen:
            continue
        seen.add(ext_id)

        raw_sal = str(row.get("salary") or "").strip()
        sal_clean = "" if (not raw_sal or "not disclosed" in raw_sal.lower()) else raw_sal
        desc = str(row.get("description") or row.get("jobDescription") or f"{title} at {company} ({loc}).").strip()
        exp_text = str(row.get("experience") or "").strip()
        if not exp_text:
            exp_req = extract_experience_requirement(desc)
            exp_text = format_experience_requirement(exp_req) if exp_req else ""
        is_remote = any(tok in f"{loc} {title}".lower() for tok in _REMOTE_TOKENS)

        jobs.append(
            NormalizedJob(
                title=title,
                company=company,
                location=loc,
                work_mode="remote" if is_remote else "any",
                employment_type="full-time",
                url=job_url,
                application_url=job_url,
                source=source_name,
                external_id=ext_id,
                posted_at=str(row.get("postedAt") or row.get("createdAt") or "").strip() or None,
                experience_text=exp_text,
                description=desc,
                salary=sal_clean,
                skills=sorted(set(extract_skills(f"{title} {desc}"))),
                raw_data={"ambitionbox": True, "needs_full_jd": True},
                identity_trust=id_trust,
            )
        )
    return jobs


class AmbitionBoxSource(JobSource):
    """
    Tier 2 AmbitionBox Connector (Patchright Passive JSON Interception).
    Never bypasses InfoEdge `/verify` challenges — classifies them honestly as `WAF_CHALLENGE`.
    """

    def __init__(self, *, worker_pool: BrowserWorkerPool | None = None) -> None:
        self._worker = worker_pool or browser_worker_pool
        self.last_fetch_metadata: dict[str, Any] = {}

    def source_name(self) -> str:
        return "ambitionbox"

    def display_name(self) -> str:
        return "AmbitionBox"

    def mode(self) -> str:
        return SourceMode.BROWSER

    def is_enabled(self) -> bool:
        return True

    def search(self, search_config: dict[str, Any]) -> list[NormalizedJob]:
        pcfg = get_portal_config(self.source_name())
        max_pages = max(1, int(pcfg.max_pages if pcfg else 2))
        delay_min = int(pcfg.delay_min_ms if pcfg else 2500)
        delay_max = int(pcfg.delay_max_ms if pcfg else 5000)
        headless_override = search_config.get("browser_headless")
        headless = resolve_browser_headless(headless_override if isinstance(headless_override, bool) else None)

        urls = build_ambitionbox_urls(search_config, max_pages=max_pages)
        res = self._worker.capture_json_sequence(
            urls,
            capture_url_pattern=_CAPTURE_PATTERN,
            wait_for_ms=5500,
            timeout_ms=25000,
            delay_min_ms=delay_min,
            delay_max_ms=delay_max,
            headless=headless,
        )

        self.last_fetch_metadata = {
            "pages_fetched": res.pages_visited,
            "http_status": res.http_status,
            "engine": res.engine,
            "channel_used": res.channel_used,
            "headless": res.headless,
            "urls_planned": urls,
            "target_endpoint_or_url": res.final_url or urls[0],
        }

        if not res.ok:
            if res.status == RunStatus.WAF_CHALLENGE or "/verify" in (res.final_url or "").lower():
                raise SourceBlockedException(
                    message=(
                        f"AmbitionBox InfoEdge verification/anti-bot check active (HTTP {res.http_status or '-'}) "
                        f"via {res.engine}/{res.channel_used} (headless={res.headless}). "
                        f"URL: {res.final_url or urls[0]}"
                    ),
                    mode=SourceMode.BLOCKED,
                    url=res.final_url or urls[0],
                )
            if res.status == RunStatus.CSR_EMPTY_SHELL:
                raise SourceBlockedException(
                    message=(
                        f"AmbitionBox client-side javascript shell returned 0 matching job JSON payloads "
                        f"via {res.engine}/{res.channel_used} (headless={res.headless}). URL: {res.final_url or urls[0]}"
                    ),
                    mode=SourceMode.BLOCKED,
                    url=res.final_url or urls[0],
                )
            if res.status == RunStatus.RATE_LIMITED_COOLDOWN:
                raise SourceBlockedException(
                    message=f"AmbitionBox rate limited (HTTP {res.http_status or 429}): {res.error_message}",
                    mode=SourceMode.BLOCKED,
                    url=res.final_url or urls[0],
                )
            raise RuntimeError(f"AmbitionBox browser error ({res.error_code}): {res.error_message}")

        jobs: list[NormalizedJob] = []
        seen_ids: set[str] = set()
        for cap in res.captured:
            try:
                batch = parse_ambitionbox_jobs(cap.json_payload, source_name=self.source_name())
            except ValueError:
                continue
            for job in batch:
                if job.external_id and job.external_id in seen_ids:
                    continue
                if job.external_id:
                    seen_ids.add(job.external_id)
                jobs.append(job)
        return jobs

    def fetch_job(self, external_id_or_url: str) -> NormalizedJob | None:
        return None

    def health_check(self) -> tuple[bool, str]:
        return True, "AmbitionBox Tier 2 passive interception connector ready"
