from __future__ import annotations

import hashlib
import logging
import re
from typing import Any
from urllib.parse import urlencode

import httpx

from ..identity import IdentityTrust, is_ascii_digits
from ..ingestion_core.http_client import Tier1HttpClient
from ..parsing import extract_skills
from ..portal_config import get_portal_config
from ..telemetry import RunStatus
from .base import JobSource, NormalizedJob, SourceBlockedException, SourceMode

logger = logging.getLogger(__name__)

_SEARCH_ENDPOINT = "https://prod-warmachine.talent500.co/api/v3/jobs/search/"
_BASE_ORIGIN = "https://talent500.com"
_REMOTE_TOKENS = ("remote", "work from home", "wfh", "anywhere", "worldwide", "global")
_TALENT500_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)

# Verified Talent500 `job_sub_category` taxonomy mapping
_ROLE_TO_SUBCATEGORY_RULES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("backend", "back-end", "back end", "api engineer", "microservice", "java", "golang", "spring", "django", "rust"), ("Backend Development",)),
    (("full stack", "fullstack", "full-stack", "mern", "mean"), ("Full-stack Development",)),
    (("frontend", "front-end", "front end", "react", "angular", "vue", "ui engineer", "ui developer"), ("Frontend Development",)),
    (("software engineer", "software developer", "sde", "swe", "programmer", "platform engineer"), ("Backend Development", "Full-stack Development", "Other Software Development")),
    (("ai engineer", "ai/ml", "ml engineer", "machine learning", "data scientist", "data science", "llm", "gen ai", "genai", "nlp"), ("Data Science / Machine Learning", "Artificial Intelligence")),
    (("data engineer", "etl", "dwh", "spark", "airflow", "databricks"), ("Big Data / Data Warehousing / ETL",)),
    (("devops", "sre", "site reliability", "cloud engineer", "kubernetes", "infrastructure"), ("DevOps / Cloud Platform Engineer", "DevOps / Cloud")),
    (("qa", "sdet", "test engineer", "automation test", "quality assurance"), ("QA / SDET",)),
    (("security", "appsec", "infosec", "devsecops", "cybersecurity"), ("IT Security", "Cloud Security")),
    (("android", "mobile"), ("Android",)),
    (("ios",), ("iOS",)),
    (("engineering manager", "head of engineering", "vp engineering"), ("Engineering Management",)),
    (("solution architect", "solutions architect", "software architect"), ("Solution Architecture / Presales",)),
    (("database", "dba"), ("Database Admin / Development",)),
    (("data analyst", "business intelligence", "bi analyst"), ("Data Analysis / Business Intelligence",)),
    (("embedded", "kernel", "firmware"), ("Embedded / Kernel Development",)),
)

# Talent500 stores both spelling variants separately (e.g., "Bengaluru": 1437, "Bangalore": 1286)
_LOCATION_API_ALIASES: dict[str, tuple[str, ...]] = {
    "bangalore": ("Bangalore", "Bengaluru"),
    "bengaluru": ("Bangalore", "Bengaluru"),
    "blr": ("Bangalore", "Bengaluru"),
    "gurgaon": ("Gurgaon", "Gurugram"),
    "gurugram": ("Gurgaon", "Gurugram"),
    "hyderabad": ("Hyderabad",),
    "secunderabad": ("Hyderabad",),
    "chennai": ("Chennai",),
    "pune": ("Pune",),
    "mumbai": ("Mumbai",),
    "noida": ("Noida",),
    "delhi": ("Delhi", "New Delhi"),
    "new delhi": ("Delhi", "New Delhi"),
    "kolkata": ("Kolkata",),
    "ahmedabad": ("Ahmedabad",),
}

_EXPERIENCE_BANDS: tuple[tuple[float, float, str], ...] = (
    (0, 1, "0-1"),
    (1, 3, "1-3"),
    (3, 6, "3-6"),
    (6, 10, "6-10"),
    (10, 15, "10-15"),
    (15, 100, "15-100"),
)


def map_roles_to_subcategories(roles: list[str]) -> list[str]:
    matched: list[str] = []
    for role in roles:
        role_l = str(role or "").strip().lower()
        if not role_l:
            continue
        for keywords, cats in _ROLE_TO_SUBCATEGORY_RULES:
            if any(kw in role_l for kw in keywords):
                for cat in cats:
                    if cat not in matched:
                        matched.append(cat)
    return matched


def map_locations_for_talent500(locations: list[str]) -> list[str]:
    expanded: list[str] = []
    for loc in locations:
        raw = str(loc or "").strip()
        if not raw:
            continue
        if any(tok in raw.lower() for tok in _REMOTE_TOKENS):
            continue
        for alias in _LOCATION_API_ALIASES.get(raw.lower(), (raw,)):
            if alias not in expanded:
                expanded.append(alias)
    return expanded


def map_experience_range(exp_min: Any, exp_max: Any) -> str:
    """Map numeric user experience bounds to the best matching Talent500 `experience_range` band."""
    lo: float | None = None
    hi: float | None = None
    try:
        if exp_min is not None and str(exp_min).strip() != "":
            lo = float(exp_min)
        if exp_max is not None and str(exp_max).strip() != "":
            hi = float(exp_max)
    except (TypeError, ValueError):
        return ""
    if lo is None and hi is None:
        return ""
    target_lo = lo if lo is not None else 0.0
    target_hi = hi if hi is not None else 100.0
    for b_lo, b_hi, label in _EXPERIENCE_BANDS:
        if target_lo >= b_lo and target_lo < b_hi:
            return label
        if lo is None and target_hi <= b_hi:
            return label
    return "15-100" if target_lo >= 15 else ""


def build_talent500_requests(
    search_config: dict[str, Any],
    *,
    max_pages: int = 3,
    page_size: int = 40,
) -> list[dict[str, Any]]:
    """
    Build `prod-warmachine.talent500.co/api/v3/jobs/search/` query dicts strictly from user `search_configs`.
    - Zero hardcoded `India`, `Remote`, or salary cutoffs (`use_remote_ctc_filter: false`).
    - When both Remote and cities are allowed, reserves 1 request for `is_remote=true` so remote
      GCC jobs aren't drowned out by larger city pools.
    """
    roles = [str(r).strip() for r in (search_config.get("target_roles") or []) if str(r).strip()]
    locations = [str(l).strip() for l in (search_config.get("target_locations") or []) if str(l).strip()]
    work_modes = {str(m).strip().lower().replace("_", "-") for m in (search_config.get("work_modes") or []) if str(m).strip()}
    exp_band = map_experience_range(search_config.get("experience_min"), search_config.get("experience_max"))

    sub_cats = map_roles_to_subcategories(roles)
    city_locs = map_locations_for_talent500(locations)
    strict_remote_only = bool(work_modes) and work_modes == {"remote"}
    wants_remote = strict_remote_only or ("remote" in work_modes) or any(
        any(tok in l.lower() for tok in _REMOTE_TOKENS) for l in locations
    )
    limit = max(1, min(int(page_size), 50))
    cap = max(1, int(max_pages))

    def _base(offset: int, *, remote: bool = False, loc_csv: str = "", sub_cat: str = "") -> dict[str, Any]:
        params: dict[str, Any] = {"offset": str(offset), "limit": str(limit)}
        if remote:
            params["is_remote"] = "true"
        elif loc_csv:
            params["location"] = loc_csv
        if sub_cat:
            params["job_sub_category"] = sub_cat
        if exp_band:
            params["experience_range"] = exp_band
        return params

    plan: list[dict[str, Any]] = []
    if strict_remote_only:
        for i in range(cap):
            plan.append(_base(i * limit, remote=True))
        return plan

    loc_csv = ",".join(city_locs)
    if wants_remote and city_locs and cap >= 2:
        plan.append(_base(0, remote=True))
        remaining = cap - 1
    else:
        remaining = cap

    if sub_cats:
        for idx in range(remaining):
            cat = sub_cats[idx % len(sub_cats)]
            offset = (idx // len(sub_cats)) * limit
            plan.append(_base(offset, remote=(wants_remote and not city_locs), loc_csv=loc_csv, sub_cat=cat))
    else:
        for idx in range(remaining):
            plan.append(_base(idx * limit, remote=(wants_remote and not city_locs), loc_csv=loc_csv))
    return plan


def _normalize_employment_type(raw: str | None) -> str:
    low = str(raw or "").strip().lower()
    if "intern" in low:
        return "internship"
    if "contract" in low or "freelance" in low or "temp" in low:
        return "contract"
    if "part" in low:
        return "part-time"
    return "full-time"


def parse_talent500_jobs(payload: Any, *, source_name: str = "talent500") -> list[NormalizedJob]:
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("Talent500 schema drift: expected JSON object containing 'data' list")

    jobs: list[NormalizedJob] = []
    seen_ids: set[str] = set()
    for item in payload["data"]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("title_alias_1") or "").strip()
        if not title:
            continue

        raw_id = str(item.get("id") or item.get("job_code") or "").strip()
        comp_obj = item.get("company") if isinstance(item.get("company"), dict) else {}
        company = str(comp_obj.get("name") or "").strip()
        comp_slug = str(comp_obj.get("slug") or "").strip()
        slug = str(item.get("slug") or "").strip()

        if raw_id:
            ext_id = f"talent500-{raw_id}"
            id_trust = (
                IdentityTrust.VERIFIED_NATIVE.value
                if (is_ascii_digits(raw_id) or _TALENT500_UUID_RE.fullmatch(raw_id) is not None)
                else IdentityTrust.UNTRUSTED.value
            )
        else:
            digest = hashlib.sha256(f"{title}|{company}|{slug}".lower().encode("utf-8")).hexdigest()[:12]
            ext_id = f"talent500-{digest}"
            id_trust = IdentityTrust.UNTRUSTED.value
        if ext_id in seen_ids:
            continue
        seen_ids.add(ext_id)

        loc_raw = str(item.get("location") or "").strip()
        country_obj = item.get("country") if isinstance(item.get("country"), dict) else {}
        country_name = str(country_obj.get("name") or "").strip()
        is_remote = bool(item.get("is_remote")) or any(tok in loc_raw.lower() for tok in _REMOTE_TOKENS)
        if is_remote:
            if loc_raw and "remote" not in loc_raw.lower():
                loc_text = f"Remote - {loc_raw}"
            else:
                loc_text = loc_raw or (f"Remote - {country_name}" if country_name else "Remote")
        else:
            loc_text = loc_raw or country_name

        min_exp = item.get("min_experience_years")
        max_exp = item.get("max_experience_years")
        exp_text = ""
        if min_exp is not None and max_exp is not None and float(max_exp or 0) > 0:
            exp_text = f"{min_exp}-{max_exp} years"
        elif min_exp is not None and float(min_exp or 0) > 0:
            exp_text = f"{min_exp}+ years"

        raw_skills = [
            str(s).strip()
            for s in ((item.get("primary_skills") or []) + (item.get("secondary_skills") or []))
            if str(s).strip()
        ]
        detail_url = (
            f"{_BASE_ORIGIN}/jobs/{comp_slug}/{slug}/"
            if (comp_slug and slug)
            else (f"{_BASE_ORIGIN}/jobs/{slug}/" if slug else f"{_BASE_ORIGIN}/joblist/")
        )
        ext_apply = str(item.get("external_apply_url") or item.get("job_redirection_url") or "").strip()
        apply_url = ext_apply if ext_apply.startswith(("http://", "https://")) else detail_url

        sub_cat = str(item.get("job_sub_category") or "").strip()
        cat = str(item.get("job_category") or "").strip()
        desc_parts = [f"{title} at {company or 'Employer'}"]
        if loc_text:
            desc_parts[0] += f" ({loc_text})."
        else:
            desc_parts[0] += "."
        if exp_text:
            desc_parts.append(f"Experience: {exp_text}.")
        if sub_cat or cat:
            desc_parts.append(f"Category: {', '.join(x for x in (cat, sub_cat) if x)}.")
        if raw_skills:
            desc_parts.append(f"Skills: {', '.join(raw_skills)}.")
        desc = " ".join(desc_parts).strip()

        extracted_skills = sorted(set(extract_skills(f"{title} {desc}") + [s.lower() for s in raw_skills]))
        raw_meta: dict[str, Any] = {
            "id": raw_id,
            "job_code": item.get("job_code"),
            "job_category": cat,
            "job_sub_category": sub_cat,
            "ats_provider": item.get("ats_provider"),
            "is_remote": bool(item.get("is_remote")),
            "talent500_v3_api": True,
            "needs_full_jd": True,
        }
        if item.get("is_active") is False or str(item.get("status") or "").lower() in {"closed", "inactive", "expired"}:
            raw_meta["availability_status"] = "closed"
            raw_meta["closed_reason"] = "Talent500: Job listing is no longer active."

        jobs.append(
            NormalizedJob(
                title=title,
                company=company,
                location=loc_text,
                work_mode="remote" if is_remote else "any",
                employment_type=_normalize_employment_type(item.get("employment_type")),
                url=detail_url,
                application_url=apply_url,
                source=source_name,
                external_id=ext_id,
                posted_at=str(item.get("created_at") or "").strip() or None,
                experience_text=exp_text,
                description=desc,
                salary="",  # Talent500 search cards do not expose compensation -> undisclosed
                skills=extracted_skills,
                raw_data=raw_meta,
                identity_trust=id_trust,
            )
        )
    return jobs


class Talent500Source(JobSource):
    """
    Tier 1 Talent500 Direct JSON Connector (`prod-warmachine.talent500.co/api/v3/jobs/search/`).
    Promoted from Tier 2 after live XHR inspection confirmed HTTP 200 JSON works directly
    over HTTP without WAF challenges, login, or browser overhead.
    """

    def __init__(self, *, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport
        self.last_fetch_metadata: dict[str, Any] = {}

    def source_name(self) -> str:
        return "talent500"

    def display_name(self) -> str:
        return "Talent500"

    def mode(self) -> str:
        return SourceMode.API

    def is_enabled(self) -> bool:
        return True

    def search(self, search_config: dict[str, Any]) -> list[NormalizedJob]:
        pcfg = get_portal_config(self.source_name())
        max_pages = max(1, int(pcfg.max_pages if pcfg else 3))
        extra = getattr(pcfg, "model_extra", None) or {} if pcfg else {}
        page_size = int(extra.get("page_size") or 40)
        delay_min = int(pcfg.delay_min_ms if pcfg else 500)
        delay_max = int(pcfg.delay_max_ms if pcfg else 1200)
        cooldown_mins = int(pcfg.cooldown_minutes_on_429 if pcfg else 30)
        respect_cooldown = not bool(search_config.get("ignore_cooldown"))

        requests = build_talent500_requests(search_config, max_pages=max_pages, page_size=page_size)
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
        total_reported: list[dict[str, Any]] = []
        partial_error = ""

        for params in requests:
            url = f"{_SEARCH_ENDPOINT}?{urlencode(params)}"
            last_url = url
            res = client.get(
                url,
                headers=headers,
                accept_json=True,
                respect_cooldown=respect_cooldown,
            )
            pages_fetched += 1
            last_status = res.http_status
            last_url = res.final_url or url

            if not res.ok:
                if not jobs:
                    if res.status == RunStatus.RATE_LIMITED_COOLDOWN:
                        raise SourceBlockedException(
                            message=f"Talent500 rate limited (HTTP {res.http_status or 429}): {res.error_message}",
                            mode=SourceMode.BLOCKED,
                            url=last_url,
                        )
                    if res.status in {RunStatus.WAF_CHALLENGE, RunStatus.AUTH_REQUIRED, RunStatus.CSR_EMPTY_SHELL}:
                        raise SourceBlockedException(
                            message=f"Talent500 {res.status.value} (HTTP {res.http_status}): {res.error_message}",
                            mode=SourceMode.BLOCKED,
                            url=last_url,
                        )
                    raise RuntimeError(
                        f"Talent500 API error (HTTP {res.http_status or '-'}, {res.error_code}): {res.error_message}"
                    )
                partial_error = f"Halted on page {pages_fetched} ({res.status.value}, HTTP {res.http_status}): {res.error_message}"
                logger.warning("Talent500 %s", partial_error)
                break

            try:
                batch = parse_talent500_jobs(res.json_data, source_name=self.source_name())
            except ValueError as exc:
                if not jobs:
                    raise RuntimeError(f"Talent500 schema drift: {exc}") from exc
                partial_error = f"Schema drift on page {pages_fetched}: {exc}"
                logger.warning("Talent500 %s", partial_error)
                break

            if isinstance(res.json_data, dict) and res.json_data.get("total") is not None:
                try:
                    total_reported.append({
                        "filter": params.get("job_sub_category") or ("remote" if params.get("is_remote") else "all"),
                        "total": int(res.json_data["total"]),
                    })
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
            "salary_exposed": False,
            "partial_error": partial_error,
            "target_endpoint_or_url": last_url,
        }
        return jobs

    def fetch_job(self, external_id_or_url: str) -> NormalizedJob | None:
        return None

    def health_check(self) -> tuple[bool, str]:
        return True, "Talent500 Tier 1 v3 JSON API operational"
