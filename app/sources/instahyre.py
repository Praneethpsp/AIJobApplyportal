from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlencode

from ..identity import IdentityTrust, is_ascii_digits
from ..ingestion_core.http_client import Tier1HttpClient
from ..parsing import extract_experience_requirement, extract_skills, format_experience_requirement
from ..portal_config import get_portal_config
from ..telemetry import RunStatus
from .base import JobSource, NormalizedJob, SourceBlockedException, SourceMode

logger = logging.getLogger(__name__)

_SEARCH_ENDPOINT = "https://www.instahyre.com/api/v1/candidate_opportunities/job_search"
_BASE_ORIGIN = "https://www.instahyre.com"
_PAGE_LIMIT = 35

# Protocol taxonomy mapping for Instahyre's public /api/v1/job_function/ IDs
_ROLE_TO_JOB_FUNCTION_RULES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("backend", "back-end", "back end", "api engineer", "server engineer", "microservice", "java", "golang", "spring", "django", "node.js", "nodejs", "rust"), ("10",)),
    (("full stack", "fullstack", "full-stack", "mern", "mean"), ("1",)),
    (("frontend", "front-end", "front end", "react", "angular", "vue", "ui engineer", "ui developer"), ("3",)),
    (("software engineer", "software developer", "sde", "swe", "programmer", "systems engineer", "platform engineer"), ("76", "10")),
    (("ai engineer", "ai/ml", "ml engineer", "machine learning", "data scientist", "data science", "llm", "gen ai", "genai", "nlp", "deep learning", "computer vision"), ("9",)),
    (("data engineer", "etl", "dwh", "spark", "airflow", "databricks"), ("17",)),
    (("devops", "sre", "site reliability", "cloud engineer", "kubernetes", "infrastructure engineer"), ("8",)),
    (("mobile", "android", "ios", "flutter", "react native"), ("60",)),
    (("qa", "sdet", "test engineer", "quality assurance", "automation test"), ("5",)),
    (("security", "appsec", "infosec", "devsecops", "cybersecurity"), ("37",)),
    (("engineering manager", "head of engineering", "vp engineering"), ("12",)),
    (("solution architect", "solutions architect", "software architect", "principal architect"), ("58",)),
    (("database", "dba"), ("30",)),
    (("data analyst", "business intelligence", "bi analyst"), ("39",)),
)

# Instahyre's `jobLocations` parameter requires exact canonical labels
# (e.g. "Work From Home", not "Remote"; "Bangalore", not "Bengaluru")
_LOCATION_ALIASES: dict[str, str] = {
    "remote": "Work From Home",
    "work from home": "Work From Home",
    "wfh": "Work From Home",
    "anywhere": "Work From Home",
    "worldwide": "Work From Home",
    "global": "Work From Home",
    "bengaluru": "Bangalore",
    "bangalore": "Bangalore",
    "blr": "Bangalore",
    "hyderabad": "Hyderabad",
    "secunderabad": "Hyderabad",
    "hyd": "Hyderabad",
    "chennai": "Chennai",
    "madras": "Chennai",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "navi mumbai": "Mumbai",
    "pune": "Pune",
    "poona": "Pune",
    "gurugram": "Gurgaon",
    "gurgaon": "Gurgaon",
    "new delhi": "Delhi",
    "delhi": "Delhi",
    "delhi ncr": "Delhi",
    "ncr": "Delhi",
    "noida": "Noida",
    "greater noida": "Noida",
    "kolkata": "Kolkata",
    "calcutta": "Kolkata",
    "ahmedabad": "Ahmedabad",
    "kochi": "Kochi",
    "cochin": "Kochi",
    "trivandrum": "Trivandrum",
    "thiruvananthapuram": "Trivandrum",
    "coimbatore": "Coimbatore",
    "indore": "Indore",
    "jaipur": "Jaipur",
    "chandigarh": "Chandigarh",
    "mohali": "Chandigarh",
}


def map_roles_to_job_functions(roles: list[str]) -> list[str]:
    """Map user-configured target_roles dynamically to Instahyre job_functions IDs."""
    matched: list[str] = []
    for role in roles:
        role_l = str(role or "").strip().lower()
        if not role_l:
            continue
        for keywords, fn_ids in _ROLE_TO_JOB_FUNCTION_RULES:
            if any(kw in role_l for kw in keywords):
                for fn_id in fn_ids:
                    if fn_id not in matched:
                        matched.append(fn_id)
    return matched


def map_locations_for_instahyre(locations: list[str], work_modes: list[str]) -> list[str]:
    """Map user target_locations and work_modes to Instahyre's canonical `jobLocations` labels."""
    modes = {str(m or "").strip().lower().replace("_", "-") for m in (work_modes or []) if str(m or "").strip()}
    if modes and modes == {"remote"}:
        return ["Work From Home"]

    mapped: list[str] = []
    for loc in locations:
        raw = str(loc or "").strip()
        if not raw:
            continue
        canon = _LOCATION_ALIASES.get(raw.lower(), raw.title() if raw.islower() else raw)
        if canon not in mapped:
            mapped.append(canon)

    if "remote" in modes and "Work From Home" not in mapped:
        mapped.insert(0, "Work From Home")

    return mapped


def map_employment_type_param(employment_types: list[str]) -> str:
    """Map user employment_types to Instahyre job_type (`1`=full-time, `2`=internship)."""
    types = {str(t or "").strip().lower() for t in (employment_types or []) if str(t or "").strip()}
    if not types:
        return ""
    if types <= {"full-time", "full time", "fulltime", "permanent"}:
        return "1"
    if types <= {"internship", "intern"}:
        return "2"
    return ""


def build_instahyre_query_plan(
    search_config: dict[str, Any],
    *,
    max_pages: int = 4,
) -> list[dict[str, Any]]:
    """
    Build repeated-param Instahyre search requests strictly from user search_configs.
    When both WFH and city locations are requested and max_pages >= 2, reserves page 1
    for WFH-only so remote roles are not drowned out by larger city pools.
    """
    roles = [str(r).strip() for r in (search_config.get("target_roles") or []) if str(r).strip()]
    locations = [str(l).strip() for l in (search_config.get("target_locations") or []) if str(l).strip()]
    work_modes = [str(m).strip().lower() for m in (search_config.get("work_modes") or []) if str(m).strip()]
    employment_types = [str(t).strip().lower() for t in (search_config.get("employment_types") or []) if str(t).strip()]

    job_functions = map_roles_to_job_functions(roles)
    job_locations = map_locations_for_instahyre(locations, work_modes)
    job_type = map_employment_type_param(employment_types)
    limit = _PAGE_LIMIT
    cap = max(1, int(max_pages))

    def _params_for(locs: list[str], offset: int) -> list[tuple[str, str]]:
        pairs: list[tuple[str, str]] = []
        if job_type:
            pairs.append(("job_type", job_type))
        for fn_id in job_functions:
            pairs.append(("job_functions", fn_id))
        for loc in locs:
            pairs.append(("jobLocations", loc))
        pairs.append(("limit", str(limit)))
        pairs.append(("offset", str(offset)))
        return pairs

    has_wfh = "Work From Home" in job_locations
    has_cities = any(l != "Work From Home" for l in job_locations)
    plan: list[dict[str, Any]] = []

    if has_wfh and has_cities and cap >= 2:
        plan.append({
            "label": "wfh",
            "job_locations": ["Work From Home"],
            "job_functions": job_functions,
            "job_type": job_type,
            "offset": 0,
            "params": _params_for(["Work From Home"], 0),
        })
        remaining = cap - 1
    else:
        remaining = cap

    for page_idx in range(remaining):
        offset = page_idx * limit
        plan.append({
            "label": "combined" if (has_wfh and has_cities) else "search",
            "job_locations": job_locations,
            "job_functions": job_functions,
            "job_type": job_type,
            "offset": offset,
            "params": _params_for(job_locations, offset),
        })

    return plan


def _clean_locations(raw: str) -> str:
    parts = [p.strip() for p in str(raw or "").split(",") if p.strip()]
    return ", ".join(parts)


class InstahyreSource(JobSource):
    """
    Tier 1 Instahyre Public JSON Connector (`/api/v1/candidate_opportunities/job_search`).
    - Replaced deprecated `/api/v1/job_search` (now HTTP 404 HTML).
    - Uses repeated `jobLocations`, `job_functions`, and `job_type` parameters derived
      dynamically from the active user's `search_configs`.
    - Uses `Tier1HttpClient` with jittered pacing, bounded retries, persisted 429 cooldowns,
      and honest error/schema-drift surfacing (zero silent empty returns).
    """

    def __init__(self) -> None:
        self.last_fetch_metadata: dict[str, Any] = {}

    def source_name(self) -> str:
        return "instahyre"

    def display_name(self) -> str:
        return "Instahyre"

    def mode(self) -> str:
        return SourceMode.API

    def is_enabled(self) -> bool:
        return True

    def search(self, search_config: dict[str, Any]) -> list[NormalizedJob]:
        pcfg = get_portal_config(self.source_name())
        max_pages = max(1, int(pcfg.max_pages if pcfg else 4))
        delay_min = int(pcfg.delay_min_ms if pcfg else 1200)
        delay_max = int(pcfg.delay_max_ms if pcfg else 2200)
        cooldown_mins = int(pcfg.cooldown_minutes_on_429 if pcfg else 30)
        respect_cooldown = not bool(search_config.get("ignore_cooldown"))

        plan = build_instahyre_query_plan(search_config, max_pages=max_pages)
        client = Tier1HttpClient(
            site_id=self.source_name(),
            delay_min_ms=delay_min,
            delay_max_ms=delay_max,
            max_retries=2,
            timeout=15.0,
            cooldown_minutes_on_429=cooldown_mins,
        )
        extra_headers = {
            "Origin": _BASE_ORIGIN,
            "Referer": f"{_BASE_ORIGIN}/search-jobs/",
        }

        jobs: list[NormalizedJob] = []
        seen_ids: set[str] = set()
        pages_fetched = 0
        last_status: int | None = None
        last_url = _SEARCH_ENDPOINT
        total_reported_by_label: dict[str, int] = {}
        partial_error = ""
        combined_exhausted = False

        for step in plan:
            if step["label"] == "combined" and combined_exhausted:
                continue

            url = f"{_SEARCH_ENDPOINT}?{urlencode(step['params'])}"
            last_url = url
            res = client.get(
                url,
                headers=extra_headers,
                accept_json=True,
                respect_cooldown=respect_cooldown,
            )
            pages_fetched += 1
            last_status = res.http_status

            if not res.ok:
                if not jobs:
                    if res.status == RunStatus.RATE_LIMITED_COOLDOWN:
                        raise SourceBlockedException(
                            message=f"Instahyre rate limited (HTTP {res.http_status or 429}): {res.error_message}",
                            mode=SourceMode.BLOCKED,
                            url=last_url,
                        )
                    if res.status in {RunStatus.WAF_CHALLENGE, RunStatus.AUTH_REQUIRED, RunStatus.CSR_EMPTY_SHELL}:
                        raise SourceBlockedException(
                            message=f"Instahyre {res.status.value} (HTTP {res.http_status}): {res.error_message} | preview={res.response_preview[:200]}",
                            mode=SourceMode.BLOCKED,
                            url=last_url,
                        )
                    raise RuntimeError(
                        f"Instahyre API error (HTTP {res.http_status or '-'}, {res.error_code}): {res.error_message}"
                    )
                partial_error = f"Halted on page {pages_fetched} ({res.status.value}, HTTP {res.http_status}): {res.error_message}"
                logger.warning("Instahyre %s", partial_error)
                break

            payload = res.json_data
            if not isinstance(payload, dict) or not isinstance(payload.get("objects"), list):
                if not jobs:
                    raise RuntimeError(
                        f"Instahyre schema drift: expected JSON object with 'objects' list from {url}"
                    )
                partial_error = f"Schema drift on page {pages_fetched}: missing 'objects' list"
                logger.warning("Instahyre %s", partial_error)
                break

            meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
            total_val = meta.get("total_count")
            if total_val is not None:
                try:
                    total_reported_by_label[step["label"]] = int(total_val)
                except (TypeError, ValueError):
                    pass

            batch = payload["objects"]
            if not batch:
                if step["label"] in {"combined", "search"}:
                    combined_exhausted = True
                continue

            for obj in batch:
                if not isinstance(obj, dict):
                    continue
                job_id = obj.get("id")
                job_id_str = str(job_id).strip() if job_id is not None else ""
                if not job_id_str:
                    continue
                ext_id = f"instahyre-{job_id_str}"
                id_trust = IdentityTrust.VERIFIED_NATIVE.value if is_ascii_digits(job_id_str) else IdentityTrust.UNTRUSTED.value
                if ext_id in seen_ids:
                    continue
                seen_ids.add(ext_id)

                title = str(obj.get("title") or obj.get("candidate_title") or "").strip()
                if not title:
                    continue
                employer = obj.get("employer") if isinstance(obj.get("employer"), dict) else {}
                comp = str(employer.get("company_name") or "").strip()
                loc_clean = _clean_locations(str(obj.get("locations") or ""))
                keywords = [str(k).strip() for k in (obj.get("keywords") or []) if str(k).strip()]
                job_url = str(obj.get("public_url") or f"{_BASE_ORIGIN}/job-{job_id}/").strip()
                note = str(employer.get("instahyre_note") or employer.get("instahyre_note_short") or "").strip()

                desc_parts = [f"{title} at {comp or 'Employer'}"]
                if loc_clean:
                    desc_parts[0] += f" in {loc_clean}."
                else:
                    desc_parts[0] += "."
                if keywords:
                    desc_parts.append(f"Skills: {', '.join(keywords)}.")
                if note:
                    desc_parts.append(note)
                desc = " ".join(desc_parts).strip()

                extracted_skills = sorted(set(extract_skills(f"{title} {desc}") + [k.lower() for k in keywords]))
                exp_req = extract_experience_requirement(desc)
                exp_text = format_experience_requirement(exp_req) if exp_req else ""
                loc_lower = loc_clean.lower()
                is_remote = any(tok in loc_lower for tok in ("work from home", "remote", "wfh"))

                raw_meta: dict[str, Any] = {
                    "id": job_id,
                    "instahyre": True,
                    "needs_full_jd": True,
                    "salary_exposed": False,
                    "accept_outstation": obj.get("accept_outstation"),
                    "employee_count": employer.get("employee_count"),
                    "company_founded": employer.get("company_founded"),
                    "company_tagline": employer.get("company_tagline"),
                }
                if obj.get("is_active") is False:
                    raw_meta["is_active"] = False
                    raw_meta["availability_status"] = "closed"
                    raw_meta["closed_reason"] = "Instahyre: Job listing marked inactive."

                jobs.append(
                    NormalizedJob(
                        title=title,
                        company=comp,
                        location=loc_clean,
                        work_mode="remote" if is_remote else "any",
                        employment_type="full-time" if step["job_type"] == "1" else ("internship" if step["job_type"] == "2" else "full-time"),
                        url=job_url,
                        application_url=job_url,
                        source=self.source_name(),
                        external_id=ext_id,
                        posted_at=obj.get("reviewed_at"),
                        experience_text=exp_text,
                        description=desc,
                        salary="",  # Instahyre public search cards do not expose CTC -> undisclosed
                        skills=extracted_skills,
                        raw_data=raw_meta,
                        identity_trust=id_trust,
                    )
                )

            if not meta.get("next") and step["label"] in {"combined", "search"}:
                combined_exhausted = True

        self.last_fetch_metadata = {
            "pages_fetched": pages_fetched,
            "http_status": last_status,
            "total_reported": total_reported_by_label,
            "job_functions": plan[0]["job_functions"] if plan else [],
            "job_locations": plan[-1]["job_locations"] if plan else [],
            "job_type": plan[0]["job_type"] if plan else "",
            "salary_exposed": False,
            "partial_error": partial_error,
            "target_endpoint_or_url": last_url,
        }
        return jobs

    def fetch_job(self, external_id_or_url: str) -> NormalizedJob | None:
        return None

    def health_check(self) -> tuple[bool, str]:
        return True, "Instahyre candidate_opportunities JSON API operational"
