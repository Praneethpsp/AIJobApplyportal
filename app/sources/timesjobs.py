from __future__ import annotations

import hashlib
import html as html_lib
import logging
import re
from typing import Any

import httpx

from ..identity import IdentityTrust, is_ascii_digits
from ..ingestion_core.http_client import Tier1HttpClient
from ..parsing import extract_skills
from ..portal_config import get_portal_config
from ..telemetry import RunStatus
from .base import JobSource, NormalizedJob, SourceBlockedException, SourceMode

logger = logging.getLogger(__name__)

_SEARCH_ENDPOINT = "https://tjapi.timesjobs.com/search/api/v1/search/jobs/list"
_BASE_ORIGIN = "https://www.timesjobs.com"
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_REMOTE_TOKENS = ("remote", "work from home", "wfh", "anywhere", "worldwide", "global")


def _strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    return " ".join(_HTML_TAG_RE.sub(" ", html_lib.unescape(str(raw))).split())


def _format_timesjobs_salary(item: dict[str, Any]) -> str:
    try:
        lo = float(item.get("lowSalary") if item.get("lowSalary") is not None else -1)
        hi = float(item.get("highSalary") if item.get("highSalary") is not None else -1)
    except (TypeError, ValueError):
        return ""
    if lo <= 0 and hi <= 0:
        return ""
    curr = str(item.get("currency") or "INR").strip().upper()
    if curr == "INR":
        lo_lpa = lo / 100000.0 if lo >= 100000 else lo
        hi_lpa = hi / 100000.0 if hi >= 100000 else hi
        if lo_lpa > 0 and hi_lpa > 0 and hi_lpa != lo_lpa:
            return f"{lo_lpa:g} - {hi_lpa:g} LPA"
        return f"{(hi_lpa if hi_lpa > 0 else lo_lpa):g} LPA"
    if lo > 0 and hi > 0 and hi != lo:
        return f"{curr} {int(round(lo)):,} - {int(round(hi)):,}/yr"
    return f"{curr} {int(round(hi if hi > 0 else lo)):,}/yr"


def build_timesjobs_requests(
    search_config: dict[str, Any],
    *,
    max_pages: int = 3,
    page_size: int = 20,
) -> list[dict[str, Any]]:
    """
    Build `tjapi.timesjobs.com/search/api/v1/search/jobs/list` POST payloads strictly from
    the active user's `search_configs` (zero hardcoded `India`, `Remote`, or CTC cutoffs).
    """
    roles = [str(r).strip() for r in (search_config.get("target_roles") or []) if str(r).strip()]
    locations = [str(l).strip() for l in (search_config.get("target_locations") or []) if str(l).strip()]
    work_modes = {str(m).strip().lower().replace("_", "-") for m in (search_config.get("work_modes") or []) if str(m).strip()}
    exp_min = search_config.get("experience_min")
    exp_str = ""
    if exp_min is not None and str(exp_min).strip() != "":
        try:
            exp_int = int(float(exp_min))
            if exp_int >= 0:
                exp_str = str(exp_int)
        except (TypeError, ValueError):
            exp_str = ""

    keyword = roles[0] if roles else "software engineer"
    strict_remote_only = bool(work_modes) and work_modes == {"remote"}
    loc_slots: list[str] = []
    if strict_remote_only:
        loc_slots.append("Remote")
    else:
        for loc in locations:
            if any(t in loc.lower() for t in _REMOTE_TOKENS):
                if "Remote" not in loc_slots:
                    loc_slots.append("Remote")
            elif loc not in loc_slots:
                loc_slots.append(loc)
    if not loc_slots:
        loc_slots.append(str(search_config.get("target_country") or "").strip())

    cap = max(1, int(max_pages))
    size = max(1, min(int(page_size), 50))
    payloads: list[dict[str, Any]] = []
    slot_pages: dict[str, int] = {}

    for idx in range(cap):
        slot = loc_slots[idx % len(loc_slots)]
        pg = slot_pages.get(slot, 0) + 1
        slot_pages[slot] = pg
        payloads.append({
            "keyword": keyword,
            "location": slot,
            "experience": exp_str,
            "page": str(pg),
            "size": str(size),
            "jobFunctions": [],
            "company": "",
            "industry": "",
            "functionAreaId": "",
            "jobFunction": "",
        })
    return payloads


def parse_timesjobs_payload(payload: Any, *, source_name: str = "timesjobs") -> list[NormalizedJob]:
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        raise ValueError("TimesJobs schema drift: expected JSON object containing 'jobs' list")

    jobs: list[NormalizedJob] = []
    seen_ids: set[str] = set()
    for item in payload["jobs"]:
        if not isinstance(item, dict):
            continue
        title = _strip_html(item.get("title"))
        if not title:
            continue
        company = _strip_html(item.get("company") or item.get("hfCompany"))
        loc_raw = _strip_html(item.get("location"))
        raw_id = str(item.get("jobId") or "").strip()
        job_url = str(item.get("jobDetailUrl") or "").strip()
        if raw_id:
            ext_id = f"timesjobs-{raw_id}"
            id_trust = IdentityTrust.VERIFIED_NATIVE.value if is_ascii_digits(raw_id) else IdentityTrust.UNTRUSTED.value
        else:
            ext_id = f"timesjobs-{hashlib.sha256(f'{title}|{company}|{job_url}'.lower().encode()).hexdigest()[:12]}"
            id_trust = IdentityTrust.UNTRUSTED.value
        if ext_id in seen_ids:
            continue
        seen_ids.add(ext_id)

        exp_from = item.get("experienceFrom")
        exp_to = item.get("experienceTo")
        exp_text = ""
        if exp_from is not None and exp_to is not None and float(exp_to or 0) > 0:
            exp_text = f"{exp_from}-{exp_to} years"
        elif exp_from is not None and float(exp_from or 0) > 0:
            exp_text = f"{exp_from}+ years"

        skills_raw = _strip_html(item.get("skills"))
        skill_tokens = [s.strip().lower() for s in skills_raw.split(",") if s.strip()]
        snippet = _strip_html(item.get("description"))
        desc = snippet or f"{title} at {company or 'Employer'} ({loc_raw})."
        extracted_skills = sorted(set(extract_skills(f"{title} {desc} {skills_raw}") + skill_tokens))
        salary_clean = _format_timesjobs_salary(item)

        job_type_l = str(item.get("jobType") or "").lower()
        loc_l = f"{loc_raw} {job_type_l}".lower()
        if any(t in loc_l for t in _REMOTE_TOKENS):
            work_mode = "remote"
        elif "hybrid" in loc_l:
            work_mode = "hybrid"
        else:
            work_mode = "any"

        jobs.append(
            NormalizedJob(
                title=title,
                company=company,
                location=loc_raw,
                work_mode=work_mode,
                employment_type="full-time",
                url=job_url,
                application_url=job_url,
                source=source_name,
                external_id=ext_id,
                posted_at=str(item.get("postDate") or "").strip() or None,
                experience_text=exp_text,
                description=desc,
                salary=salary_clean,
                skills=extracted_skills,
                raw_data={
                    "jobId": raw_id,
                    "jobType": item.get("jobType"),
                    "jobFunction": item.get("jobFunction"),
                    "timesjobs_tjapi": True,
                    "needs_full_jd": True,
                },
                identity_trust=id_trust,
            )
        )
    return jobs


class TimesJobsSource(JobSource):
    """
    Tier 1 TimesJobs Direct JSON Connector (`tjapi.timesjobs.com/search/api/v1/search/jobs/list`).
    Promoted from Tier 2 after live XHR inspection confirmed direct HTTP 200 POST JSON
    works cleanly without WAF challenges, login, or browser overhead.
    """

    def __init__(self, *, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport
        self.last_fetch_metadata: dict[str, Any] = {}

    def source_name(self) -> str:
        return "timesjobs"

    def display_name(self) -> str:
        return "TimesJobs"

    def mode(self) -> str:
        return SourceMode.API

    def is_enabled(self) -> bool:
        return True

    def search(self, search_config: dict[str, Any]) -> list[NormalizedJob]:
        pcfg = get_portal_config(self.source_name())
        max_pages = max(1, int(pcfg.max_pages if pcfg else 3))
        extra = getattr(pcfg, "model_extra", None) or {} if pcfg else {}
        page_size = int(extra.get("page_size") or 20)
        delay_min = int(pcfg.delay_min_ms if pcfg else 500)
        delay_max = int(pcfg.delay_max_ms if pcfg else 1200)
        cooldown_mins = int(pcfg.cooldown_minutes_on_429 if pcfg else 30)
        respect_cooldown = not bool(search_config.get("ignore_cooldown"))

        payloads = build_timesjobs_requests(search_config, max_pages=max_pages, page_size=page_size)
        client = Tier1HttpClient(
            site_id=self.source_name(),
            delay_min_ms=delay_min,
            delay_max_ms=delay_max,
            max_retries=2,
            timeout=15.0,
            cooldown_minutes_on_429=cooldown_mins,
            transport=self._transport,
        )
        headers = {
            "Content-Type": "application/json",
            "Origin": _BASE_ORIGIN,
            "Referer": f"{_BASE_ORIGIN}/",
        }

        jobs: list[NormalizedJob] = []
        seen_ids: set[str] = set()
        pages_fetched = 0
        last_status: int | None = None
        total_reported: dict[str, int] = {}
        partial_error = ""

        for body in payloads:
            res = client.post(
                _SEARCH_ENDPOINT,
                json_body=body,
                headers=headers,
                accept_json=True,
                respect_cooldown=respect_cooldown,
            )
            pages_fetched += 1
            last_status = res.http_status

            if not res.ok:
                if not jobs:
                    if res.status == RunStatus.RATE_LIMITED_COOLDOWN:
                        raise SourceBlockedException(
                            message=f"TimesJobs rate limited (HTTP {res.http_status or 429}): {res.error_message}",
                            mode=SourceMode.BLOCKED,
                            url=_SEARCH_ENDPOINT,
                        )
                    if res.status in {RunStatus.WAF_CHALLENGE, RunStatus.AUTH_REQUIRED, RunStatus.CSR_EMPTY_SHELL}:
                        raise SourceBlockedException(
                            message=f"TimesJobs {res.status.value} (HTTP {res.http_status}): {res.error_message}",
                            mode=SourceMode.BLOCKED,
                            url=_SEARCH_ENDPOINT,
                        )
                    raise RuntimeError(f"TimesJobs API error (HTTP {res.http_status or '-'}, {res.error_code}): {res.error_message}")
                partial_error = f"Halted on page {pages_fetched} ({res.status.value}, HTTP {res.http_status}): {res.error_message}"
                logger.warning("TimesJobs %s", partial_error)
                break

            try:
                batch = parse_timesjobs_payload(res.json_data, source_name=self.source_name())
            except ValueError as exc:
                if not jobs:
                    raise RuntimeError(f"TimesJobs schema drift: {exc}") from exc
                partial_error = f"Schema drift on page {pages_fetched}: {exc}"
                logger.warning("TimesJobs %s", partial_error)
                break

            if isinstance(res.json_data, dict) and res.json_data.get("total") is not None:
                try:
                    total_reported[body["location"] or "all"] = int(res.json_data["total"])
                except (TypeError, ValueError):
                    pass

            for job in batch:
                if job.external_id and job.external_id in seen_ids:
                    continue
                if job.external_id:
                    seen_ids.add(job.external_id)
                jobs.append(job)

        self.last_fetch_metadata = {
            "pages_fetched": pages_fetched,
            "http_status": last_status,
            "total_reported": total_reported,
            "queries_sent": payloads,
            "partial_error": partial_error,
            "target_endpoint_or_url": _SEARCH_ENDPOINT,
        }
        return jobs

    def fetch_job(self, external_id_or_url: str) -> NormalizedJob | None:
        return None

    def health_check(self) -> tuple[bool, str]:
        return True, "TimesJobs Tier 1 JSON API operational"
