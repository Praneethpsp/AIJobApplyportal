from __future__ import annotations

import hashlib
import logging
import math
import random
import re
import time
from datetime import date, datetime
from typing import Any

from ..identity import IdentityTrust
from ..parsing import extract_experience_requirement, extract_skills, format_experience_requirement
from ..portal_config import get_portal_config
from ..telemetry import is_debug_scraper_enabled
from .base import JobSource, NormalizedJob, SourceBlockedException, SourceMode

logger = logging.getLogger(__name__)

_FRESHNESS_HOURS_MAP = {
    "24h": 24,
    "1d": 24,
    "3d": 72,
    "7d": 168,
    "1w": 168,
    "14d": 336,
    "30d": 720,
    "1m": 720,
}

_COUNTRY_ALIASES = {
    "united states": "usa",
    "u.s.": "usa",
    "u.s.a.": "usa",
    "us": "usa",
    "united kingdom": "uk",
    "great britain": "uk",
    "gb": "uk",
    "uae": "united arab emirates",
    "south korea": "south korea",
    "czechia": "czech republic",
    "in": "india",
}


def _clean_val(val: Any) -> Any:
    """Safely convert pandas NaN / NaT / NA / inf values to None."""
    if val is None:
        return None
    if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        return None
    # Check pandas NA/NaT without hard import at module import time
    try:
        import pandas as pd

        if pd.isna(val):
            return None
    except Exception:
        pass
    if isinstance(val, str):
        s = val.strip()
        if not s or s.lower() in {"nan", "nat", "none", "null"}:
            return None
        return s
    return val


def _to_iso_date(val: Any) -> str | None:
    cleaned = _clean_val(val)
    if cleaned is None:
        return None
    if isinstance(cleaned, (datetime, date)):
        return cleaned.isoformat()
    return str(cleaned)


def resolve_indeed_country(raw_country: str | None) -> tuple[str, bool]:
    """
    Map user `target_country` dynamically against `jobspy.model.Country`.
    Returns: (country_indeed_str, matched_exact).
    """
    raw = str(raw_country or "").strip()
    if not raw:
        return "usa", False
    norm = re.sub(r"\s+", " ", raw.lower()).strip()
    norm = _COUNTRY_ALIASES.get(norm, norm)
    try:
        from jobspy.model import Country

        # Build lookup against both enum name and tuple/string values
        for member in Country:
            names = [member.name.lower().replace("_", " ")]
            val = member.value
            if isinstance(val, tuple):
                names.extend(str(x).strip().lower() for x in val[0].split(",")) if isinstance(val[0], str) else None
                preferred = val[0].split(",")[0].strip().lower() if isinstance(val[0], str) else member.name.lower()
            else:
                names.append(str(val).strip().lower())
                preferred = str(val).strip().lower()
            if norm in names:
                return preferred, True
    except Exception as exc:
        logger.debug("Country enum lookup fallback for '%s': %s", raw, exc)
    logger.warning("Indeed country '%s' not found in JobSpy Country enum; falling back to 'usa'.", raw)
    return "usa", False


def _format_jobspy_salary(
    min_amount: Any,
    max_amount: Any,
    currency: Any,
    interval: Any,
) -> str:
    lo = _clean_val(min_amount)
    hi = _clean_val(max_amount)
    if lo is None and hi is None:
        return ""
    try:
        lo_f = float(lo) if lo is not None else None
        hi_f = float(hi) if hi is not None else None
    except (TypeError, ValueError):
        return ""
    if (lo_f is None or lo_f <= 0) and (hi_f is None or hi_f <= 0):
        return ""

    iv = str(_clean_val(interval) or "yearly").lower()
    mult = 1.0
    if "hour" in iv:
        mult = 2080.0
    elif "month" in iv:
        # Guard against employer typos where annual INR CTC (e.g. 400000-1200000) is tagged 'monthly'
        sample_max = hi_f if (hi_f is not None and hi_f > 0) else (lo_f or 0.0)
        curr_check = str(_clean_val(currency) or "USD").upper()
        if curr_check == "INR" and sample_max >= 250000:
            mult = 1.0
        else:
            mult = 12.0
    elif "week" in iv:
        mult = 52.0
    elif "day" in iv:
        mult = 260.0

    curr = str(_clean_val(currency) or "USD").upper()
    lo_a = (lo_f * mult) if (lo_f is not None and lo_f > 0) else None
    hi_a = (hi_f * mult) if (hi_f is not None and hi_f > 0) else None

    if curr == "INR":
        lo_lpa = round(lo_a / 100000.0, 1) if lo_a else None
        hi_lpa = round(hi_a / 100000.0, 1) if hi_a else None
        if lo_lpa and hi_lpa and hi_lpa != lo_lpa:
            return f"{lo_lpa:g} - {hi_lpa:g} LPA"
        return f"{(hi_lpa or lo_lpa):g} LPA"

    lo_i = int(round(lo_a)) if lo_a else None
    hi_i = int(round(hi_a)) if hi_a else None
    if lo_i and hi_i and hi_i != lo_i:
        return f"{curr} {lo_i:,} - {hi_i:,}/yr"
    val = hi_i or lo_i
    return f"{curr} {val:,}/yr" if val else ""


def build_indeed_query_plan(
    search_config: dict[str, Any],
    *,
    max_queries: int = 4,
) -> list[dict[str, Any]]:
    """
    Build clean Indeed JobSpy query items strictly from user search_configs:
    - Never injects salary/CTC terms into search_term.
    - When `work_modes` is `any` (or empty) and `target_locations` mixes "Remote" with cities,
      sets `is_remote=True` ONLY on the "Remote" query (with location=target_country).
    - When `work_modes` is strictly `["remote"]`, passes `is_remote=True` on all queries.
    """
    roles = [str(r).strip() for r in (search_config.get("target_roles") or []) if str(r).strip()]
    locations = [str(l).strip() for l in (search_config.get("target_locations") or []) if str(l).strip()]
    country = str(search_config.get("target_country") or "").strip()
    raw_modes = [str(m).strip().lower() for m in (search_config.get("work_modes") or []) if str(m).strip()]

    effective_roles = roles[:2] if roles else ["Software Engineer"]
    effective_locs = locations[:3] if locations else ([country] if country else [""])

    explicit_modes = {m for m in raw_modes if m and m != "any"}
    strict_remote = explicit_modes == {"remote"}
    is_any_mode = not explicit_modes

    plan: list[dict[str, Any]] = []
    seen: set[tuple[str, str, bool]] = set()
    for role in effective_roles:
        for loc in effective_locs:
            loc_l = loc.lower()
            is_remote_loc = any(tok in loc_l for tok in ("remote", "work from home", "wfh", "anywhere"))
            if strict_remote:
                q_loc = country if is_remote_loc else (loc or country)
                q_remote = True
            elif is_any_mode:
                if is_remote_loc:
                    q_loc = country
                    q_remote = True
                else:
                    q_loc = loc
                    q_remote = False
            else:
                q_loc = country if is_remote_loc else loc
                q_remote = is_remote_loc

            key = (role.lower(), q_loc.lower(), q_remote)
            if key in seen:
                continue
            seen.add(key)
            plan.append({
                "search_term": role,
                "raw_loc": loc,
                "location": q_loc,
                "is_remote": q_remote,
            })
            if len(plan) >= max(1, int(max_queries)):
                return plan
    return plan


class IndeedSource(JobSource):
    """
    Tier 1 Indeed Connector backed by `python-jobspy` (Indeed mobile GraphQL client).
    Replaces Cloudflare-blocked web HTML scraping with clean structured fields,
    dynamic country/location/work-mode mapping, and zero remote CTC filtering.
    """

    def __init__(self) -> None:
        self.last_fetch_metadata: dict[str, Any] = {}

    def source_name(self) -> str:
        return "indeed"

    def display_name(self) -> str:
        return "Indeed"

    def mode(self) -> str:
        return SourceMode.API

    def is_enabled(self) -> bool:
        return True

    @staticmethod
    def _resolve_hours_old(search_config: dict[str, Any], pcfg: Any) -> int:
        freshness = str(search_config.get("freshness") or "").strip().lower()
        if freshness in _FRESHNESS_HOURS_MAP:
            return _FRESHNESS_HOURS_MAP[freshness]
        if pcfg is not None:
            extra = getattr(pcfg, "model_extra", None) or {}
            raw = extra.get("default_hours_old")
            if raw is not None:
                try:
                    return max(1, int(raw))
                except (TypeError, ValueError):
                    pass
        return 168

    def search(self, search_config: dict[str, Any]) -> list[NormalizedJob]:
        try:
            from jobspy import scrape_jobs
        except ImportError as exc:
            raise RuntimeError(
                "python-jobspy is not installed. Run `pip install python-jobspy`."
            ) from exc

        pcfg = get_portal_config(self.source_name())
        extra = (getattr(pcfg, "model_extra", None) or {}) if pcfg is not None else {}
        max_queries = max(1, int(pcfg.max_pages if pcfg else 4))
        results_wanted = max(5, int(extra.get("results_wanted") or 25))
        delay_min_s = max(0.0, int(pcfg.delay_min_ms if pcfg else 1500) / 1000.0)
        delay_max_s = max(delay_min_s, int(pcfg.delay_max_ms if pcfg else 3500) / 1000.0)
        hours_old = self._resolve_hours_old(search_config, pcfg)

        raw_country = str(search_config.get("target_country") or "").strip()
        country_indeed, country_matched = resolve_indeed_country(raw_country)
        queries = build_indeed_query_plan(search_config, max_queries=max_queries)

        jobs: list[NormalizedJob] = []
        seen_ids: set[str] = set()
        queries_run = 0
        errors: list[str] = []

        for idx, q in enumerate(queries):
            if idx > 0 and delay_max_s > 0:
                time.sleep(random.uniform(delay_min_s, delay_max_s))
            queries_run += 1

            try:
                if is_debug_scraper_enabled():
                    logger.info(
                        "[DEBUG_SCRAPER] indeed jobspy query %d/%d: term=%r loc=%r is_remote=%s country=%s hours_old=%d results_wanted=%d",
                        idx + 1,
                        len(queries),
                        q["search_term"],
                        q["location"],
                        q["is_remote"],
                        country_indeed,
                        hours_old,
                        results_wanted,
                    )
                df = scrape_jobs(
                    site_name=["indeed"],
                    search_term=q["search_term"],
                    location=q["location"] or None,
                    is_remote=q["is_remote"],
                    results_wanted=results_wanted,
                    country_indeed=country_indeed,
                    hours_old=hours_old,
                    enforce_annual_salary=False,
                    description_format="markdown",
                    verbose=2 if is_debug_scraper_enabled() else 0,
                )
            except Exception as exc:
                msg = f"{type(exc).__name__}: {exc}"
                low = msg.lower()
                if any(tok in low for tok in ("403", "cloudflare", "captcha", "blocked")):
                    if not jobs:
                        raise SourceBlockedException(
                            f"Indeed GraphQL WAF/403 block: {msg}",
                            mode=SourceMode.BLOCKED,
                            url="https://www.indeed.com/",
                        ) from exc
                    errors.append(msg)
                    break
                if any(tok in low for tok in ("429", "rate limit", "too many")):
                    if not jobs:
                        raise SourceBlockedException(
                            f"Indeed rate limited (HTTP 429): {msg}",
                            mode=SourceMode.BLOCKED,
                            url="https://www.indeed.com/",
                        ) from exc
                    errors.append(msg)
                    break
                errors.append(msg)
                logger.warning("Indeed JobSpy query failed for %r/%r: %s", q["search_term"], q["location"], msg)
                continue

            if df is None or len(df) == 0:
                continue

            for row in df.to_dict(orient="records"):
                title = str(_clean_val(row.get("title")) or "").strip()
                if not title:
                    continue
                job_id = _clean_val(row.get("id"))
                job_url = str(_clean_val(row.get("job_url")) or "").strip()
                direct_url = str(_clean_val(row.get("job_url_direct")) or "").strip()
                job_id_str = str(job_id).strip() if job_id is not None else ""
                if job_id_str:
                    ext_id = f"indeed-{job_id_str}"
                    id_trust = IdentityTrust.VERIFIED_NATIVE.value
                else:
                    basis = f"{job_url}|{title}".lower().encode("utf-8")
                    ext_id = f"indeed-sha256-{hashlib.sha256(basis).hexdigest()[:16]}"
                    id_trust = IdentityTrust.UNTRUSTED.value
                if ext_id in seen_ids:
                    continue
                seen_ids.add(ext_id)

                company = str(_clean_val(row.get("company")) or "").strip()
                loc_raw = str(_clean_val(row.get("location")) or q["raw_loc"] or "").strip()
                is_rem_val = _clean_val(row.get("is_remote"))
                is_remote = bool(is_rem_val) if is_rem_val is not None else bool(q["is_remote"])
                if is_remote and loc_raw and "remote" not in loc_raw.lower():
                    loc_display = f"Remote - {loc_raw}"
                elif is_remote and not loc_raw:
                    loc_display = f"Remote - {raw_country}" if raw_country else "Remote"
                elif (
                    not is_remote
                    and loc_raw
                    and re.fullmatch(r"[A-Z]{2},\s*.+", loc_raw)
                    and q["raw_loc"]
                    and q["raw_loc"].lower() not in {"remote", raw_country.lower()}
                ):
                    # JobSpy 1.5.0 drops the city name on some regional Indeed rows (e.g. returning 'KA, India' for 'Bangalore')
                    loc_display = f"{q['raw_loc']} ({loc_raw})"
                else:
                    loc_display = loc_raw

                desc = str(_clean_val(row.get("description")) or f"{title} at {company} ({loc_display}).").strip()
                salary_text = _format_jobspy_salary(
                    row.get("min_amount"),
                    row.get("max_amount"),
                    row.get("currency"),
                    row.get("interval"),
                )
                emp_type_raw = str(_clean_val(row.get("job_type")) or "full-time").lower()
                if "intern" in emp_type_raw:
                    emp_type = "internship"
                elif "contract" in emp_type_raw or "temp" in emp_type_raw:
                    emp_type = "contract"
                elif "part" in emp_type_raw:
                    emp_type = "part-time"
                else:
                    emp_type = "full-time"

                exp_req = extract_experience_requirement(desc)
                exp_text = format_experience_requirement(exp_req) if exp_req else ""
                extracted_skills = extract_skills(f"{title} {desc}")

                jobs.append(
                    NormalizedJob(
                        title=title,
                        company=company,
                        location=loc_display,
                        work_mode="remote" if is_remote else "any",
                        employment_type=emp_type,
                        url=job_url,
                        application_url=direct_url or job_url,
                        source=self.source_name(),
                        external_id=ext_id,
                        identity_trust=id_trust,
                        posted_at=_to_iso_date(row.get("date_posted")),
                        experience_text=exp_text,
                        description=desc,
                        salary=salary_text,
                        skills=extracted_skills,
                        raw_data={
                            "jobspy_indeed": True,
                            "country_indeed": country_indeed,
                            "job_url_direct": direct_url,
                            "needs_full_jd": len(desc) < 200,
                        },
                    )
                )

        if not jobs and errors:
            raise RuntimeError(f"Indeed JobSpy failed across all queries: {'; '.join(errors[:2])}")

        self.last_fetch_metadata = {
            "pages_fetched": queries_run,
            "http_status": 200 if jobs or not errors else None,
            "country_indeed": country_indeed,
            "country_matched": country_matched,
            "hours_old": hours_old,
            "results_wanted": results_wanted,
            "query_plan": queries,
            "errors": errors,
            "target_endpoint_or_url": f"jobspy://indeed?country={country_indeed}&hours_old={hours_old}",
        }
        return jobs

    def fetch_job(self, external_id_or_url: str) -> NormalizedJob | None:
        return None

    def health_check(self) -> tuple[bool, str]:
        try:
            import jobspy  # noqa: F401
            return True, "Indeed JobSpy mobile GraphQL connector operational"
        except ImportError:
            return False, "python-jobspy not installed"
