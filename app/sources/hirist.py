from __future__ import annotations

import hashlib
import html as html_lib
import logging
import re
from datetime import datetime, timezone
from typing import Any

import httpx

from ..identity import IdentityTrust, is_ascii_digits
from ..ingestion_core.http_client import Tier1HttpClient
from ..parsing import extract_skills
from ..portal_config import get_portal_config
from ..telemetry import RunStatus
from .base import JobSource, NormalizedJob, SourceBlockedException, SourceMode

logger = logging.getLogger(__name__)

_SEARCH_ENDPOINT = "https://gladiator.hirist.com/job/search"
_BASE_ORIGIN = "https://www.hirist.com"
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_REMOTE_TOKENS = ("remote", "work from home", "wfh", "anywhere", "worldwide", "global")

_FRESHNESS_POSTING_DAYS = {
    "24h": "1",
    "1d": "1",
    "3d": "3",
    "7d": "7",
    "1w": "7",
    "15d": "15",
    "30d": "30",
    "1m": "30",
}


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
        return None


def _normalize_hirist_salary(item: dict[str, Any]) -> str:
    """Format disclosed INR LPA bounds when `hideSal == 0`; return '' when hidden or 0."""
    if item.get("hideSal"):
        return ""
    try:
        lo = float(item.get("minSal") or 0)
        hi = float(item.get("maxSal") or 0)
    except (TypeError, ValueError):
        return ""
    if lo <= 0 and hi <= 0:
        return ""
    if lo > 0 and hi > 0 and hi != lo:
        return f"{lo:g} - {hi:g} LPA"
    val = hi if hi > 0 else lo
    return f"{val:g} LPA"


def _format_experience(min_exp: Any, max_exp: Any) -> str:
    try:
        lo = float(min_exp) if min_exp is not None and str(min_exp).strip() != "" else None
        hi = float(max_exp) if max_exp is not None and str(max_exp).strip() != "" else None
    except (TypeError, ValueError):
        return ""
    if lo is None and hi is None:
        return ""
    if lo is not None and hi is not None and hi > 0:
        return f"{lo:g}-{hi:g} years"
    if lo is not None and lo > 0:
        return f"{lo:g}+ years"
    if hi is not None and hi > 0:
        return f"0-{hi:g} years"
    return ""


def _split_company_prefix(raw_title: str, company: str) -> tuple[str, str]:
    clean_title = _strip_html(raw_title)
    clean_comp = _strip_html(company)
    if clean_comp and clean_title.lower().startswith(f"{clean_comp.lower()} - "):
        return clean_title[len(clean_comp) + 3 :].strip(), clean_comp
    if not clean_comp and " - " in clean_title:
        head, tail = clean_title.split(" - ", 1)
        if head.strip() and tail.strip():
            return tail.strip(), head.strip()
    return clean_title, clean_comp


def build_hirist_requests(
    search_config: dict[str, Any],
    *,
    max_pages: int = 3,
    page_size: int = 30,
) -> list[dict[str, Any]]:
    """
    Build `gladiator.hirist.com/job/search` query dicts strictly from user `search_configs`.
    - Never passes `ctc`/salary params (`use_remote_ctc_filter: false`).
    - Never passes `loc`/`location` (causes HTTP 500 on Hirist's backend); location & work-mode
      filtering happen cleanly in `pipeline.py` with full `dropped_reasons` telemetry.
    """
    roles = [str(r).strip() for r in (search_config.get("target_roles") or []) if str(r).strip()]
    freshness = str(search_config.get("freshness") or "").strip().lower()
    exp_min = search_config.get("experience_min")
    exp_max = search_config.get("experience_max")

    common: dict[str, Any] = {"size": max(1, min(int(page_size), 50))}
    if freshness in _FRESHNESS_POSTING_DAYS:
        common["posting"] = _FRESHNESS_POSTING_DAYS[freshness]
    if exp_min is not None and str(exp_min).strip() != "":
        try:
            v = int(float(exp_min))
            if v >= 0:
                common["minexp"] = str(v)
        except (TypeError, ValueError):
            pass
    if exp_max is not None and str(exp_max).strip() != "":
        try:
            v = int(float(exp_max))
            if v > 0:
                common["maxexp"] = str(v)
        except (TypeError, ValueError):
            pass

    cap = max(1, int(max_pages))
    distinct_roles: list[str] = []
    seen: set[str] = set()
    for role in (roles or ["Software Engineer"]):
        norm = " ".join(role.lower().split())
        if norm not in seen:
            seen.add(norm)
            distinct_roles.append(role)

    requests: list[dict[str, Any]] = []
    for role in distinct_roles[:cap]:
        requests.append({"query": role, "page": "0", **common})

    # If user configured fewer roles than max_pages, paginate page=1..N on the primary role
    if len(requests) < cap and distinct_roles:
        primary = distinct_roles[0]
        next_page = 1
        while len(requests) < cap:
            requests.append({"query": primary, "page": str(next_page), **common})
            next_page += 1
    return requests


def parse_hirist_jobs(payload: Any, *, source_name: str = "hirist") -> list[NormalizedJob]:
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("Hirist schema drift: expected JSON object containing 'data' list")

    jobs: list[NormalizedJob] = []
    seen_ids: set[str] = set()
    for item in payload["data"]:
        if not isinstance(item, dict):
            continue
        raw_id = item.get("id")
        company_data = item.get("companyData") if isinstance(item.get("companyData"), dict) else {}
        title, company = _split_company_prefix(
            str(item.get("title") or item.get("jobdesignation") or ""),
            str(company_data.get("companyName") or ""),
        )
        if not title:
            continue

        raw_id_str = str(raw_id).strip() if raw_id is not None else ""
        if raw_id_str:
            ext_id = f"hirist-{raw_id_str}"
            id_trust = IdentityTrust.VERIFIED_NATIVE.value if is_ascii_digits(raw_id_str) else IdentityTrust.UNTRUSTED.value
        else:
            digest = hashlib.sha256(f"{title}|{company}".lower().encode("utf-8")).hexdigest()[:12]
            ext_id = f"hirist-{digest}"
            id_trust = IdentityTrust.UNTRUSTED.value
        if ext_id in seen_ids:
            continue
        seen_ids.add(ext_id)

        locs: list[str] = []
        for lobj in (item.get("locations") or []):
            if isinstance(lobj, dict) and lobj.get("name"):
                locs.append(str(lobj["name"]).strip())
            elif isinstance(lobj, str) and lobj.strip():
                locs.append(lobj.strip())
        is_wfh = bool(item.get("workFromHome")) or any(
            any(tok in l.lower() for tok in _REMOTE_TOKENS) for l in locs
        )
        if bool(item.get("workFromHome")) and not any(
            any(tok in l.lower() for tok in _REMOTE_TOKENS) for l in locs
        ):
            locs.append("Work From Home")
        loc_text = ", ".join(dict.fromkeys(locs))

        tags = [
            str(t.get("name")).strip()
            for t in (item.get("tags") or [])
            if isinstance(t, dict) and t.get("name")
        ]
        exp_text = _format_experience(item.get("min"), item.get("max"))
        salary_text = _normalize_hirist_salary(item)

        detail_url = str(item.get("jobDetailUrl") or "").strip()
        if not detail_url and raw_id:
            detail_url = f"{_BASE_ORIGIN}/j/{raw_id}"
        apply_raw = str(item.get("applyUrl") or "").strip()
        apply_url = apply_raw if apply_raw.startswith(("http://", "https://")) else detail_url

        ab_info = company_data.get("ambitionBoxInfo") if isinstance(company_data.get("ambitionBoxInfo"), dict) else {}
        about = _strip_html(ab_info.get("aboutCompany"))[:500]
        desc_parts = [f"{title} at {company or 'Employer'}"]
        if loc_text:
            desc_parts[0] += f" ({loc_text})."
        else:
            desc_parts[0] += "."
        if exp_text:
            desc_parts.append(f"Experience: {exp_text}.")
        if tags:
            desc_parts.append(f"Skills: {', '.join(tags)}.")
        if about:
            desc_parts.append(about)
        desc = " ".join(desc_parts).strip()

        extracted_skills = sorted(set(extract_skills(f"{title} {desc}") + [t.lower() for t in tags]))
        raw_meta: dict[str, Any] = {
            "id": raw_id,
            "workFromHome": int(bool(item.get("workFromHome"))),
            "hideSal": item.get("hideSal"),
            "minSal": item.get("minSal"),
            "maxSal": item.get("maxSal"),
            "hirist_gladiator_api": True,
            "needs_full_jd": True,
        }
        if item.get("status") == 0 or item.get("applyStatus") == 0:
            raw_meta["availability_status"] = "closed"
            raw_meta["closed_reason"] = "Hirist: Job listing is no longer active."

        jobs.append(
            NormalizedJob(
                title=title,
                company=company,
                location=loc_text,
                work_mode="remote" if is_wfh else "any",
                employment_type="full-time",
                url=detail_url,
                application_url=apply_url,
                source=source_name,
                external_id=ext_id,
                posted_at=_ms_to_iso(item.get("createdTimeMs") or item.get("createdTime")),
                experience_text=exp_text,
                description=desc,
                salary=salary_text,
                skills=extracted_skills,
                raw_data=raw_meta,
                identity_trust=id_trust,
            )
        )
    return jobs


class HiristSource(JobSource):
    """
    Tier 1 Hirist Direct JSON Connector (`https://gladiator.hirist.com/job/search`).
    Promoted from Tier 2 after live XHR inspection confirmed HTTP 200 JSON works directly
    over HTTP without WAF challenges, login, or browser overhead.
    """

    def __init__(self, *, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport
        self.last_fetch_metadata: dict[str, Any] = {}

    def source_name(self) -> str:
        return "hirist"

    def display_name(self) -> str:
        return "Hirist"

    def mode(self) -> str:
        return SourceMode.API

    def is_enabled(self) -> bool:
        return True

    def search(self, search_config: dict[str, Any]) -> list[NormalizedJob]:
        pcfg = get_portal_config(self.source_name())
        max_pages = max(1, int(pcfg.max_pages if pcfg else 3))
        extra = getattr(pcfg, "model_extra", None) or {} if pcfg else {}
        page_size = int(extra.get("page_size") or 30)
        delay_min = int(pcfg.delay_min_ms if pcfg else 500)
        delay_max = int(pcfg.delay_max_ms if pcfg else 1200)
        cooldown_mins = int(pcfg.cooldown_minutes_on_429 if pcfg else 30)
        respect_cooldown = not bool(search_config.get("ignore_cooldown"))

        requests = build_hirist_requests(search_config, max_pages=max_pages, page_size=page_size)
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
            "Origin": _BASE_ORIGIN,
            "Referer": f"{_BASE_ORIGIN}/",
        }

        jobs: list[NormalizedJob] = []
        seen_ids: set[str] = set()
        pages_fetched = 0
        last_status: int | None = None
        last_url = _SEARCH_ENDPOINT
        total_reported: dict[str, int] = {}
        partial_error = ""

        for params in requests:
            res = client.get(
                _SEARCH_ENDPOINT,
                params=params,
                headers=headers,
                accept_json=True,
                respect_cooldown=respect_cooldown,
            )
            pages_fetched += 1
            last_status = res.http_status
            last_url = res.final_url or _SEARCH_ENDPOINT

            if not res.ok:
                if not jobs:
                    if res.status == RunStatus.RATE_LIMITED_COOLDOWN:
                        raise SourceBlockedException(
                            message=f"Hirist rate limited (HTTP {res.http_status or 429}): {res.error_message}",
                            mode=SourceMode.BLOCKED,
                            url=last_url,
                        )
                    if res.status in {RunStatus.WAF_CHALLENGE, RunStatus.AUTH_REQUIRED, RunStatus.CSR_EMPTY_SHELL}:
                        raise SourceBlockedException(
                            message=f"Hirist {res.status.value} (HTTP {res.http_status}): {res.error_message}",
                            mode=SourceMode.BLOCKED,
                            url=last_url,
                        )
                    raise RuntimeError(
                        f"Hirist API error (HTTP {res.http_status or '-'}, {res.error_code}): {res.error_message}"
                    )
                partial_error = f"Halted on page {pages_fetched} ({res.status.value}, HTTP {res.http_status}): {res.error_message}"
                logger.warning("Hirist %s", partial_error)
                break

            try:
                batch = parse_hirist_jobs(res.json_data, source_name=self.source_name())
            except ValueError as exc:
                if not jobs:
                    raise RuntimeError(f"Hirist schema drift: {exc}") from exc
                partial_error = f"Schema drift on page {pages_fetched}: {exc}"
                logger.warning("Hirist %s", partial_error)
                break

            if isinstance(res.json_data, dict) and res.json_data.get("totalJobs") is not None:
                try:
                    total_reported[params["query"]] = int(res.json_data["totalJobs"])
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
            "queries_sent": requests,
            "partial_error": partial_error,
            "target_endpoint_or_url": last_url,
        }
        return jobs

    def fetch_job(self, external_id_or_url: str) -> NormalizedJob | None:
        return None

    def health_check(self) -> tuple[bool, str]:
        return True, "Hirist Tier 1 gladiator JSON API operational"
