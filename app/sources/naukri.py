from __future__ import annotations

import hashlib
import html as html_lib
import logging
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode

from ..ingestion_core.browser_worker import BrowserWorkerPool, browser_worker_pool, resolve_browser_headless
from ..parsing import extract_experience_requirement, extract_skills, format_experience_requirement
from ..portal_config import get_portal_config
from ..telemetry import RunStatus
from .base import JobSource, NormalizedJob, SourceBlockedException, SourceMode
from ..identity import IdentityTrust

logger = logging.getLogger(__name__)

_BASE_ORIGIN = "https://www.naukri.com"
_CAPTURE_PATTERN = r"jobapi/v3/search"
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_REMOTE_TOKENS = ("remote", "work from home", "wfh", "anywhere", "worldwide", "global")

_FRESHNESS_JOB_AGE_MAP = {
    "24h": "1",
    "1d": "1",
    "3d": "3",
    "7d": "7",
    "1w": "7",
    "15d": "15",
    "30d": "30",
    "1m": "30",
}


def _slugify_naukri_part(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower()).strip("-")
    return slug


def _strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    unescaped = html_lib.unescape(str(raw))
    return " ".join(_HTML_TAG_RE.sub(" ", unescaped).split())


def _ms_to_iso(val: Any) -> str | None:
    if val is None or val == "":
        return None
    try:
        ms = float(val)
        if ms <= 0:
            return None
        if ms < 1e11:
            ms *= 1000.0
        return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).isoformat()
    except (TypeError, ValueError):
        return str(val).strip() or None


def _normalize_naukri_salary(raw_sal: str | None) -> str:
    cleaned = _strip_html(raw_sal)
    if not cleaned:
        return ""
    low = cleaned.lower()
    if any(tok in low for tok in ("not disclosed", "undisclosed", "confidential", "n/a")):
        return ""
    if re.fullmatch(r"0(?:\.0+)?\s*[-–—to]+\s*0(?:\.0+)?(?:\s*(?:lpa|pa|inr|lacs?))?", low):
        return ""
    # Normalize "35-50 Lacs PA" / "35-50 Lacs P.A." -> "35 - 50 LPA" so pipeline parses cleanly
    m = re.search(r"([\d,.]+)\s*[-–—to]+\s*([\d,.]+)\s*(?:lacs?|lakhs?)(?:\s*p\.?a\.?)?", cleaned, re.IGNORECASE)
    if m:
        return f"{m.group(1).replace(',', '')} - {m.group(2).replace(',', '')} LPA"
    m_single = re.search(r"([\d,.]+)\s*(?:lacs?|lakhs?)(?:\s*p\.?a\.?)?", cleaned, re.IGNORECASE)
    if m_single:
        return f"{m_single.group(1).replace(',', '')} LPA"
    return cleaned


def _extract_placeholders(item: dict[str, Any]) -> tuple[str, str, str]:
    """Return `(experience_text, salary_raw, location_text)` from Naukri `placeholders` array."""
    exp_text = ""
    sal_raw = ""
    loc_text = ""
    for ph in (item.get("placeholders") or []):
        if not isinstance(ph, dict):
            continue
        ptype = str(ph.get("type") or "").strip().lower()
        label = _strip_html(ph.get("label"))
        if not label:
            continue
        if ptype == "experience" and not exp_text:
            exp_text = label
        elif ptype == "salary" and not sal_raw:
            sal_raw = label
        elif ptype == "location" and not loc_text:
            loc_text = label
    if not sal_raw and item.get("salaryDetail") and isinstance(item["salaryDetail"], dict):
        sd = item["salaryDetail"]
        label = _strip_html(sd.get("label"))
        if label:
            sal_raw = label
    return exp_text, sal_raw, loc_text


def build_naukri_search_urls(
    search_config: dict[str, Any],
    *,
    max_pages: int = 4,
    use_remote_ctc_filter: bool = False,
) -> list[str]:
    """
    Build paginated Naukri search URLs strictly from the active user's `search_configs`.
    - Zero hardcoded roles, cities, or CTC cutoffs.
    - Rotates 1 location per page across `target_locations` (instead of comma-joining `l=`,
      which Naukri's frontend collapses to a single city).
    - Applies `wfhType=2` ONLY on the Remote rotation (when `work_modes` is `any` or includes
      `remote`), and keeps city rotations cleanly scoped to each city.
    - NEVER appends `ctcFilter` unless BOTH `use_remote_ctc_filter` and `strict_ctc_filter` are True.
    """
    roles = [str(r).strip() for r in (search_config.get("target_roles") or []) if str(r).strip()]
    locations = [str(l).strip() for l in (search_config.get("target_locations") or []) if str(l).strip()]
    work_modes = {str(m).strip().lower().replace("_", "-") for m in (search_config.get("work_modes") or []) if str(m).strip()}
    freshness = str(search_config.get("freshness") or "").strip().lower()
    exp_min = search_config.get("experience_min")

    primary_role = roles[0] if roles else "software engineer"
    role_slug = _slugify_naukri_part(primary_role) or "software-engineer"
    strict_remote_only = bool(work_modes) and work_modes == {"remote"}
    is_hybrid_only = bool(work_modes) and work_modes <= {"hybrid", "hybrid-optional"}
    allows_remote = (not work_modes) or ("any" in work_modes) or ("remote" in work_modes)
    allows_hybrid = ("hybrid" in work_modes) or ("hybrid-optional" in work_modes)

    # Shared non-location params
    base_params: list[tuple[str, str]] = []
    k_terms = list(dict.fromkeys(r for r in roles[:2] if r))
    if k_terms:
        base_params.append(("k", ", ".join(k_terms)))
    if exp_min is not None and str(exp_min).strip() != "":
        try:
            exp_int = int(float(exp_min))
            if exp_int >= 0:
                base_params.append(("experience", str(exp_int)))
        except (TypeError, ValueError):
            pass
    if freshness in _FRESHNESS_JOB_AGE_MAP:
        base_params.append(("jobAge", _FRESHNESS_JOB_AGE_MAP[freshness]))
    if use_remote_ctc_filter and search_config.get("strict_ctc_filter") and search_config.get("min_salary"):
        try:
            min_lpa = int(float(search_config["min_salary"]))
            if min_lpa > 0:
                base_params.append(("ctcFilter", f"{min_lpa}to100"))
        except (TypeError, ValueError):
            pass

    # Build deduplicated location slots (1 location per slot)
    slots: list[tuple[str, bool]] = []  # (city_name_or_empty, is_remote_slot)
    seen_slots: set[tuple[str, bool]] = set()
    if strict_remote_only:
        slots.append(("", True))
    else:
        for loc in locations:
            is_rem = any(t in loc.lower() for t in _REMOTE_TOKENS)
            if is_rem:
                if allows_remote and ("", True) not in seen_slots:
                    seen_slots.add(("", True))
                    slots.append(("", True))
            else:
                key = (loc.lower(), False)
                if key not in seen_slots:
                    seen_slots.add(key)
                    slots.append((loc, False))
        if not slots:
            if "remote" in work_modes:
                slots.append(("", True))
            else:
                slots.append(("", False))
        elif "remote" in work_modes and ("", True) not in seen_slots:
            slots.insert(0, ("", True))

    cap = max(1, int(max_pages))
    urls: list[str] = []
    # Track per-slot page counter so repeated slots advance to page 2, 3, ...
    slot_counts: dict[tuple[str, bool], int] = {}
    for idx in range(cap):
        city, is_remote_slot = slots[idx % len(slots)]
        skey = (city.lower(), is_remote_slot)
        page_num = slot_counts.get(skey, 0) + 1
        slot_counts[skey] = page_num

        if city and not is_remote_slot:
            loc_slug = _slugify_naukri_part(city)
            base_path = f"/{role_slug}-jobs-in-{loc_slug}" if loc_slug else f"/{role_slug}-jobs"
        else:
            base_path = f"/{role_slug}-jobs"

        path = base_path if page_num == 1 else f"{base_path}-{page_num}"
        q_items = list(base_params)
        if is_remote_slot:
            wfh_val = "2,3" if allows_hybrid else "2"
            q_items.append(("wfhType", wfh_val))
        else:
            if city:
                q_items.append(("l", city))
            if is_hybrid_only:
                q_items.append(("wfhType", "3"))
        if page_num > 1:
            q_items.append(("pageNo", str(page_num)))

        query = urlencode(q_items)
        urls.append(f"{_BASE_ORIGIN}{path}" + (f"?{query}" if query else ""))
    return urls


def parse_naukri_job_details(payload: Any, *, source_name: str = "naukri") -> list[NormalizedJob]:
    """Parse Naukri `jobapi/v3/search` JSON payload (`jobDetails[]`) into NormalizedJob objects."""
    if not isinstance(payload, dict) or not isinstance(payload.get("jobDetails"), list):
        raise ValueError("Naukri schema drift: expected JSON object containing 'jobDetails' list")

    parsed: list[NormalizedJob] = []
    seen: set[str] = set()
    for item in payload["jobDetails"]:
        if not isinstance(item, dict):
            continue
        job_id = str(item.get("jobId") or "").strip()
        title = _strip_html(item.get("title"))
        if not title:
            continue
        company = _strip_html(item.get("companyName"))
        exp_text, sal_raw, loc_text = _extract_placeholders(item)
        salary_clean = _normalize_naukri_salary(sal_raw)
        jd_url_raw = str(item.get("jdURL") or "").strip()
        resolved_jd_url = f"{_BASE_ORIGIN}{jd_url_raw}" if jd_url_raw.startswith("/") else jd_url_raw
        job_url = resolved_jd_url or (f"{_BASE_ORIGIN}/job-listings-{job_id}" if job_id else "")
        if job_id:
            ext_id = f"naukri-{job_id}"
            id_trust = IdentityTrust.VERIFIED_NATIVE.value
        else:
            from ..deduplication import canonicalize_url
            from ..location import normalize_location

            canon_url = canonicalize_url(job_url) if job_url else ""
            norm_loc = normalize_location(loc_text) if loc_text else ""
            fallback_basis = f"{title}|{company}|{norm_loc}|{canon_url}".lower()
            fallback_hash = hashlib.sha256(fallback_basis.encode("utf-8")).hexdigest()[:16]
            ext_id = f"naukri-sha256-{fallback_hash}"
            id_trust = IdentityTrust.UNTRUSTED.value
        if ext_id in seen:
            continue
        seen.add(ext_id)
        snippet = _strip_html(item.get("jobDescription"))
        skills_raw = str(item.get("tagsAndSkills") or "")
        skill_tokens = [s.strip().lower() for s in skills_raw.split(",") if s.strip()]
        footer_date = _strip_html(item.get("footerPlaceholderLabel"))
        posted_at = _ms_to_iso(item.get("createdDate")) or (footer_date or None)

        desc = snippet or (
            f"{title} at {company or 'Employer'}"
            + (f" ({loc_text})." if loc_text else ".")
            + (f" Experience: {exp_text}." if exp_text else "")
            + (f" Skills: {skills_raw}." if skills_raw else "")
        )
        extracted_skills = sorted(set(extract_skills(f"{title} {desc}") + skill_tokens))
        if not exp_text:
            exp_req = extract_experience_requirement(desc)
            exp_text = format_experience_requirement(exp_req) if exp_req else ""

        loc_l = f"{loc_text} {title}".lower()
        work_mode = "remote" if any(t in loc_l for t in _REMOTE_TOKENS) else ("hybrid" if "hybrid" in loc_l else "any")

        parsed.append(
            NormalizedJob(
                title=title,
                company=company,
                location=loc_text,
                work_mode=work_mode,
                employment_type="full-time",
                url=job_url,
                application_url=job_url,
                source=source_name,
                external_id=ext_id,
                identity_trust=id_trust,
                posted_at=posted_at,
                experience_text=exp_text,
                description=desc,
                salary=salary_clean,
                skills=extracted_skills,
                raw_data={
                    "jobId": job_id,
                    "footerPlaceholderLabel": footer_date,
                    "raw_salary_label": sal_raw,
                    "naukri_jobapi_v3": True,
                    "needs_full_jd": True,
                },
            )
        )
    return parsed


class NaukriSource(JobSource):
    """
    Tier 2 Naukri Connector (Patchright Passive Network Interception).
    - Navigates normally in a fresh ephemeral Chrome/Chromium profile and passively captures
      `jobapi/v3/search` JSON responses via `page.on("response")`.
    - Zero Akamai replay, zero custom UA/header spoofing, zero brittle DOM HTML scraping.
    - Reports WAF_CHALLENGE / CSR_EMPTY_SHELL honestly if blocked.
    """

    def __init__(self, *, worker_pool: BrowserWorkerPool | None = None) -> None:
        self._worker = worker_pool or browser_worker_pool
        self.last_fetch_metadata: dict[str, Any] = {}

    def source_name(self) -> str:
        return "naukri"

    def display_name(self) -> str:
        return "Naukri"

    def mode(self) -> str:
        return SourceMode.BROWSER

    def is_enabled(self) -> bool:
        return True

    def search(self, search_config: dict[str, Any]) -> list[NormalizedJob]:
        pcfg = get_portal_config(self.source_name())
        max_pages = max(1, int(pcfg.max_pages if pcfg else 4))
        delay_min = int(pcfg.delay_min_ms if pcfg else 2500)
        delay_max = int(pcfg.delay_max_ms if pcfg else 5000)
        use_remote_ctc = bool(pcfg.use_remote_ctc_filter) if pcfg else False
        headless_override = search_config.get("browser_headless")
        headless = resolve_browser_headless(headless_override if isinstance(headless_override, bool) else None)

        urls = build_naukri_search_urls(
            search_config,
            max_pages=max_pages,
            use_remote_ctc_filter=use_remote_ctc,
        )

        res = self._worker.capture_json_sequence(
            urls,
            capture_url_pattern=_CAPTURE_PATTERN,
            wait_for_ms=6500,
            timeout_ms=30000,
            delay_min_ms=delay_min,
            delay_max_ms=delay_max,
            headless=headless,
        )

        if not res.ok:
            self.last_fetch_metadata = {
                "pages_fetched": res.pages_visited,
                "http_status": res.http_status,
                "engine": res.engine,
                "channel_used": res.channel_used,
                "headless": res.headless,
                "urls_planned": urls,
                "target_endpoint_or_url": res.final_url or urls[0],
            }
            if res.status == RunStatus.WAF_CHALLENGE:
                raise SourceBlockedException(
                    message=(
                        f"Naukri Akamai WAF_CHALLENGE (HTTP {res.http_status or '-'}) via {res.engine}/{res.channel_used} "
                        f"(headless={res.headless}). Try headful mode (--headed / BROWSER_HEADLESS=false) or residential IP. "
                        f"URL: {res.final_url or urls[0]}"
                    ),
                    mode=SourceMode.BLOCKED,
                    url=res.final_url or urls[0],
                )
            if res.status == RunStatus.RATE_LIMITED_COOLDOWN:
                raise SourceBlockedException(
                    message=f"Naukri rate limited (HTTP {res.http_status or 429}) via {res.engine}/{res.channel_used}: {res.error_message}",
                    mode=SourceMode.BLOCKED,
                    url=res.final_url or urls[0],
                )
            if res.status == RunStatus.CSR_EMPTY_SHELL:
                raise SourceBlockedException(
                    message=(
                        f"Naukri client-side javascript shell returned 0 jobapi/v3/search JSON payloads "
                        f"via {res.engine}/{res.channel_used} (headless={res.headless}). "
                        f"Try --headed / BROWSER_HEADLESS=false or inspect Akamai block. URL: {res.final_url or urls[0]}"
                    ),
                    mode=SourceMode.BLOCKED,
                    url=res.final_url or urls[0],
                )
            raise RuntimeError(f"Naukri browser capture error ({res.error_code}): {res.error_message}")

        jobs: list[NormalizedJob] = []
        seen_ids: set[str] = set()
        total_reported: int | None = None
        schema_errors = 0

        for cap in res.captured:
            payload = cap.json_payload
            if isinstance(payload, dict) and payload.get("noOfJobs") is not None:
                try:
                    total_reported = int(payload["noOfJobs"])
                except (TypeError, ValueError):
                    pass
            try:
                batch = parse_naukri_job_details(payload, source_name=self.source_name())
            except ValueError as exc:
                schema_errors += 1
                logger.warning("Naukri intercepted payload schema mismatch (%s): %s", cap.url, exc)
                continue
            for job in batch:
                if job.external_id and job.external_id in seen_ids:
                    continue
                if job.external_id:
                    seen_ids.add(job.external_id)
                jobs.append(job)

        if schema_errors and not jobs:
            raise RuntimeError("Naukri schema drift: intercepted jobapi/v3/search JSON missing 'jobDetails' list")

        self.last_fetch_metadata = {
            "pages_fetched": res.pages_visited,
            "captured_responses": len(res.captured),
            "http_status": res.http_status,
            "total_reported": total_reported,
            "engine": res.engine,
            "channel_used": res.channel_used,
            "headless": res.headless,
            "urls_planned": urls,
            "target_endpoint_or_url": res.captured[0].url if res.captured else res.final_url,
        }
        return jobs

    def fetch_job(self, external_id_or_url: str) -> NormalizedJob | None:
        return None

    def health_check(self) -> tuple[bool, str]:
        return True, "Naukri Tier 2 Patchright passive interception connector ready"
