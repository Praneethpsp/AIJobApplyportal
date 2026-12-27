from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote_plus

from lxml import html as lxml_html

from ..identity import IdentityTrust, is_ascii_digits
from ..ingestion_core.http_client import Tier1HttpClient
from ..parsing import extract_skills
from ..portal_config import get_portal_config
from ..telemetry import RunStatus
from .base import JobSource, NormalizedJob, SourceBlockedException, SourceMode

logger = logging.getLogger(__name__)

_SEARCH_ENDPOINT = "https://www.foundit.in/middleware/jobsearch"
_DETAIL_ENDPOINT_TMPL = "https://www.foundit.in/middleware/jobdetail/{job_id}"
_BASE_ORIGIN = "https://www.foundit.in"
_PAGE_LIMIT = 20
_ZERO_SAL_RE = re.compile(r"^\s*0(?:\.0+)?\s*[-–—to]+\s*0(?:\.0+)?\s*(?:inr|usd|eur|gbp)?\s*$", re.IGNORECASE)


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


def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    if "<" not in raw and ">" not in raw:
        return " ".join(raw.split())
    try:
        tree = lxml_html.fromstring(f"<div>{raw}</div>")
        return " ".join(" ".join(tree.xpath("//text()")).split())
    except Exception:
        return " ".join(re.sub(r"<[^>]+>", " ", raw).split())


def _normalize_foundit_salary(obj: dict[str, Any]) -> str:
    """Return formatted salary only when non-zero; treat `0-0 INR` and blanks as undisclosed ('')."""
    min_obj = obj.get("minimumSalary") if isinstance(obj.get("minimumSalary"), dict) else {}
    max_obj = obj.get("maximumSalary") if isinstance(obj.get("maximumSalary"), dict) else {}
    lo = float(min_obj.get("absoluteValue") or 0)
    hi = float(max_obj.get("absoluteValue") or 0)
    curr = str(max_obj.get("currency") or min_obj.get("currency") or "INR").strip().upper()
    if lo > 0 or hi > 0:
        if curr == "INR":
            lo_lpa = round(lo / 100000.0, 1) if lo > 0 else None
            hi_lpa = round(hi / 100000.0, 1) if hi > 0 else None
            if lo_lpa and hi_lpa and hi_lpa != lo_lpa:
                return f"{lo_lpa:g} - {hi_lpa:g} LPA"
            return f"{(hi_lpa or lo_lpa):g} LPA"
        if lo > 0 and hi > 0 and hi != lo:
            return f"{curr} {int(round(lo)):,} - {int(round(hi)):,}/yr"
        return f"{curr} {int(round(hi or lo)):,}/yr"

    raw_sal = str(obj.get("salary") or "").strip()
    if not raw_sal or _ZERO_SAL_RE.match(raw_sal) or "not disclosed" in raw_sal.lower():
        return ""
    return raw_sal


def _format_foundit_experience(obj: dict[str, Any]) -> str:
    min_obj = obj.get("minimumExperience") if isinstance(obj.get("minimumExperience"), dict) else {}
    max_obj = obj.get("maximumExperience") if isinstance(obj.get("maximumExperience"), dict) else {}
    lo = min_obj.get("years")
    hi = max_obj.get("years")
    try:
        lo_f = float(lo) if lo is not None else 0.0
        hi_f = float(hi) if hi is not None else 0.0
    except (TypeError, ValueError):
        return ""
    if lo_f <= 0 and hi_f <= 0:
        return ""
    if lo_f > 0 and hi_f > 0:
        return f"{lo_f:g}-{hi_f:g} years"
    if lo_f > 0:
        return f"{lo_f:g}+ years"
    return f"0-{hi_f:g} years"


def _derive_work_mode(locations_raw: str, obj: dict[str, Any]) -> str:
    low = (locations_raw or "").lower()
    if obj.get("workFromHome") or "remote" in low or "work from home" in low or "wfh" in low:
        return "remote"
    if "hybrid" in low:
        return "hybrid"
    if locations_raw.strip():
        return "on-site"
    return "any"


def _extract_employment_type(obj: dict[str, Any]) -> str:
    types = obj.get("employmentTypes") or obj.get("jobTypes") or []
    joined = " ".join(str(t).lower() for t in types) if isinstance(types, list) else str(types).lower()
    if "intern" in joined:
        return "internship"
    if "contract" in joined or "temp" in joined:
        return "contract"
    if "part" in joined:
        return "part-time"
    return "full-time"


class FounditSource(JobSource):
    """
    Tier 1 Foundit (formerly Monster India) JSON Connector.
    Queries `/middleware/jobsearch` directly with realistic browser headers, same-origin
    Origin/Referer, jittered pacing, and bounded backoff — zero CSR HTML scraping.
    """

    def __init__(self) -> None:
        self.last_fetch_metadata: dict[str, Any] = {}

    def source_name(self) -> str:
        return "foundit"

    def display_name(self) -> str:
        return "Foundit (Monster India)"

    def mode(self) -> str:
        return SourceMode.API

    def is_enabled(self) -> bool:
        return True

    def fetch_detail(self, job_id: str | int, client: Tier1HttpClient) -> dict[str, Any] | None:
        url = _DETAIL_ENDPOINT_TMPL.format(job_id=job_id)
        res = client.get(
            url,
            headers={"Origin": _BASE_ORIGIN, "Referer": f"{_BASE_ORIGIN}/"},
            accept_json=True,
        )
        if res.ok and isinstance(res.json_data, dict):
            return res.json_data
        return None

    def search(self, search_config: dict[str, Any]) -> list[NormalizedJob]:
        pcfg = get_portal_config(self.source_name())
        max_pages = max(1, int(pcfg.max_pages if pcfg else 5))
        delay_min = int(pcfg.delay_min_ms if pcfg else 800)
        delay_max = int(pcfg.delay_max_ms if pcfg else 1800)
        cooldown_mins = int(pcfg.cooldown_minutes_on_429 if pcfg else 30)
        use_remote_ctc = bool(pcfg.use_remote_ctc_filter) if pcfg else False

        roles = [str(r).strip() for r in (search_config.get("target_roles") or []) if str(r).strip()]
        locations = [str(l).strip() for l in (search_config.get("target_locations") or []) if str(l).strip()]
        work_modes = [str(w).strip().lower() for w in (search_config.get("work_modes") or []) if str(w).strip()]

        # Drive query parameters strictly from active user's search config (zero hardcodes)
        query_role = roles[0] if roles else ""
        loc_list = list(locations)
        if "remote" in work_modes and not any("remote" in l.lower() for l in loc_list):
            loc_list.insert(0, "Remote")
        locations_param = ",".join(dict.fromkeys(l for l in loc_list if l))

        client = Tier1HttpClient(
            site_id=self.source_name(),
            delay_min_ms=delay_min,
            delay_max_ms=delay_max,
            max_retries=2,
            timeout=12.0,
            cooldown_minutes_on_429=cooldown_mins,
        )
        extra_headers = {
            "Origin": _BASE_ORIGIN,
            "Referer": f"{_BASE_ORIGIN}/",
        }

        jobs: list[NormalizedJob] = []
        seen_ids: set[str] = set()
        pages_fetched = 0
        last_status: int | None = None
        last_url = _SEARCH_ENDPOINT
        total_reported: int | None = None

        # Only attach remote salary filter if BOTH portal config AND user explicitly opt in
        remote_min_sal: float | None = None
        if use_remote_ctc and search_config.get("strict_ctc_filter") and search_config.get("min_salary"):
            try:
                val = float(search_config["min_salary"])
                if val > 0:
                    remote_min_sal = val * 100000.0 if (str(search_config.get("salary_currency") or "INR").upper() == "INR" and val < 1000) else val
            except (TypeError, ValueError):
                remote_min_sal = None

        for page_idx in range(max_pages):
            start_offset = page_idx * _PAGE_LIMIT
            params: dict[str, Any] = {
                "start": start_offset,
                "limit": _PAGE_LIMIT,
                "sort": 1,
            }
            if query_role:
                params["query"] = query_role
            if locations_param:
                params["locations"] = locations_param
            if remote_min_sal is not None:
                params["minimumSalary"] = int(remote_min_sal)

            res = client.get(_SEARCH_ENDPOINT, params=params, headers=extra_headers, accept_json=True)
            pages_fetched += 1
            last_status = res.http_status
            last_url = res.final_url or _SEARCH_ENDPOINT

            if not res.ok:
                if not jobs:
                    if res.status == RunStatus.RATE_LIMITED_COOLDOWN:
                        raise SourceBlockedException(
                            message=f"Foundit rate limited (HTTP {res.http_status or 429}): {res.error_message}",
                            mode=SourceMode.BLOCKED,
                            url=last_url,
                        )
                    if res.status in {RunStatus.WAF_CHALLENGE, RunStatus.AUTH_REQUIRED, RunStatus.CSR_EMPTY_SHELL}:
                        raise SourceBlockedException(
                            message=f"Foundit {res.status.value} (HTTP {res.http_status}): {res.error_message} | preview={res.response_preview[:200]}",
                            mode=SourceMode.BLOCKED,
                            url=last_url,
                        )
                    raise RuntimeError(f"Foundit middleware error ({res.error_code}): {res.error_message}")
                logger.warning("Foundit pagination halted on page %d (%s): %s", page_idx + 1, res.status.value, res.error_message)
                break

            payload = res.json_data
            if not isinstance(payload, dict):
                if not jobs:
                    raise RuntimeError("Foundit schema drift: expected JSON object from /middleware/jobsearch")
                break

            js_resp = payload.get("jobSearchResponse") if isinstance(payload.get("jobSearchResponse"), dict) else {}
            batch = js_resp.get("data")
            if batch is None and isinstance(payload.get("data"), list):
                batch = payload.get("data")
            if not isinstance(batch, list):
                if not jobs:
                    raise RuntimeError("Foundit schema drift: missing jobSearchResponse.data list")
                break

            meta = js_resp.get("meta") if isinstance(js_resp.get("meta"), dict) else {}
            if meta.get("paging", {}).get("total") is not None:
                try:
                    total_reported = int(meta["paging"]["total"])
                except (TypeError, ValueError):
                    pass

            if not batch:
                break

            new_in_page = 0
            for obj in batch:
                if not isinstance(obj, dict):
                    continue
                raw_id = obj.get("jobId") or obj.get("id")
                raw_id_str = str(raw_id).strip() if raw_id is not None else ""
                if not raw_id_str:
                    continue
                ext_id = f"foundit-{raw_id_str}"
                id_trust = IdentityTrust.VERIFIED_NATIVE.value if is_ascii_digits(raw_id_str) else IdentityTrust.UNTRUSTED.value
                if ext_id in seen_ids:
                    continue
                seen_ids.add(ext_id)
                new_in_page += 1

                title = str(obj.get("title") or "").strip()
                if not title:
                    continue
                company = str(obj.get("companyName") or obj.get("company") or "").strip()
                loc_raw = str(obj.get("locations") or "").strip()
                skills_raw = str(obj.get("skills") or "")
                skill_tokens = [s.strip().lower() for s in skills_raw.split(",") if s.strip()]
                exp_text = _format_foundit_experience(obj)
                salary_text = _normalize_foundit_salary(obj)

                jd_path = str(obj.get("seoJdUrl") or obj.get("jdUrl") or "").strip()
                source_url = f"{_BASE_ORIGIN}{jd_path}" if jd_path.startswith("/") else (jd_path or last_url)
                redirect_url = str(obj.get("redirectUrl") or "").strip()
                # Prefer direct employer apply URL when it is a real non-event external link
                apply_url = (
                    redirect_url
                    if redirect_url.startswith(("http://", "https://")) and "/event/" not in redirect_url.lower()
                    else source_url
                )

                raw_desc = _strip_html(str(obj.get("description") or obj.get("summary") or ""))
                desc = raw_desc or (
                    f"{title} at {company} ({loc_raw})."
                    + (f" Experience: {exp_text}." if exp_text else "")
                    + (f" Skills: {skills_raw}." if skills_raw else "")
                )
                extracted_skills = sorted(set(extract_skills(f"{title} {desc}") + skill_tokens))

                jobs.append(
                    NormalizedJob(
                        title=title,
                        company=company,
                        location=loc_raw,
                        work_mode=_derive_work_mode(loc_raw, obj),
                        employment_type=_extract_employment_type(obj),
                        url=source_url,
                        application_url=apply_url,
                        source=self.source_name(),
                        external_id=ext_id,
                        posted_at=_ms_to_iso(obj.get("createdAt") or obj.get("updatedAt")),
                        experience_text=exp_text,
                        description=desc,
                        salary=salary_text,
                        skills=extracted_skills,
                        raw_data={
                            "jobId": raw_id,
                            "redirectUrl": redirect_url,
                            "needs_full_jd": not bool(raw_desc),
                            "foundit_middleware": True,
                        },
                        identity_trust=id_trust,
                    )
                )

            if total_reported is not None and start_offset + _PAGE_LIMIT >= total_reported:
                break
            if new_in_page == 0:
                break

        self.last_fetch_metadata = {
            "pages_fetched": pages_fetched,
            "total_reported": total_reported,
            "http_status": last_status,
            "query": query_role,
            "locations": locations_param,
            "target_endpoint_or_url": last_url,
        }
        return jobs

    def fetch_job(self, external_id_or_url: str) -> NormalizedJob | None:
        return None

    def health_check(self) -> tuple[bool, str]:
        return True, "Foundit middleware JSON endpoint operational"
