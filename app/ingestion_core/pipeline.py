from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from ..deduplication import canonicalize_url, has_high_description_similarity, slugify
from ..parsing import extract_experience_requirement
from ..portal_config import get_fx_rates_to_inr
from ..salary_estimator import normalize_company_name, parse_stated_range
from ..sources.base import NormalizedJob

_TITLE_NOISE_RE = re.compile(
    r"\s*(?:[-–—|/(\[]\s*(?:remote|wfh|hybrid|full[\s-]?time|part[\s-]?time|contract)\s*[)\]]?)\s*$",
    re.IGNORECASE,
)
_REMOTE_RE = re.compile(r"\b(remote|work\s*from\s*home|wfh|anywhere|distributed|worldwide|global\s+remote)\b", re.IGNORECASE)
_HYBRID_RE = re.compile(r"\bhybrid\b", re.IGNORECASE)
_ZERO_SAL_RE = re.compile(
    r"^\s*(?:0(?:\.0+)?\s*[-–—to]+\s*0(?:\.0+)?|0(?:\.0+)?)\s*(?:inr|lpa|lakhs?|rs\.?|usd|eur|gbp|\$|€|£)?\s*$",
    re.IGNORECASE,
)
_NOT_DISCLOSED_RE = re.compile(
    r"not\s+disclosed|undisclosed|confidential|competitive|doe|negotiable|tbd|n/?a",
    re.IGNORECASE,
)


class CTCBucket(str, Enum):
    CONFIRMED_MATCH = "CONFIRMED_MATCH"
    HIGH_PROBABILITY_UNDISCLOSED = "HIGH_PROBABILITY_UNDISCLOSED"
    AUTO_REJECT = "AUTO_REJECT"


@dataclass
class UserSearchProfile:
    """
    100% user-driven search & scoring profile derived dynamically from the active user's
    `search_configs` row in SQLite (plus optional CLI overrides).
    Contains ZERO hardcoded persona/salary/location/role/company assumptions.
    """
    target_roles: list[str] = field(default_factory=list)
    target_locations: list[str] = field(default_factory=list)
    target_country: str = ""
    work_modes: list[str] = field(default_factory=lambda: ["any"])
    experience_min: float | None = None
    experience_max: float | None = None
    min_salary: float | None = None
    salary_currency: str = "INR"
    salary_tolerance_pct: float = 10.0
    strict_ctc_filter: bool = True
    excluded_keywords: list[str] = field(default_factory=list)
    excluded_companies: list[str] = field(default_factory=list)
    priority_companies: list[str] = field(default_factory=list)
    fx_rates_to_inr: dict[str, float] = field(default_factory=get_fx_rates_to_inr)

    @classmethod
    def from_search_config(cls, config: dict[str, Any] | None) -> "UserSearchProfile":
        cfg = config or {}
        raw_min_sal = cfg.get("min_salary")
        min_sal_val: float | None = None
        if raw_min_sal is not None and str(raw_min_sal).strip() != "":
            try:
                parsed = float(raw_min_sal)
                min_sal_val = parsed if parsed > 0 else None
            except (TypeError, ValueError):
                min_sal_val = None

        raw_tol = cfg.get("salary_tolerance_pct")
        tol_val = 10.0
        if raw_tol is not None and str(raw_tol).strip() != "":
            try:
                tol_val = max(0.0, min(100.0, float(raw_tol)))
            except (TypeError, ValueError):
                tol_val = 10.0

        def _opt_float(val: Any) -> float | None:
            if val is None or str(val).strip() == "":
                return None
            try:
                return float(val)
            except (TypeError, ValueError):
                return None

        return cls(
            target_roles=[str(r).strip() for r in (cfg.get("target_roles") or []) if str(r).strip()],
            target_locations=[str(l).strip() for l in (cfg.get("target_locations") or []) if str(l).strip()],
            target_country=str(cfg.get("target_country") or "").strip(),
            work_modes=[str(w).strip().lower() for w in (cfg.get("work_modes") or ["any"]) if str(w).strip()],
            experience_min=_opt_float(cfg.get("experience_min")),
            experience_max=_opt_float(cfg.get("experience_max")),
            min_salary=min_sal_val,
            salary_currency=str(cfg.get("salary_currency") or "INR").strip().upper() or "INR",
            salary_tolerance_pct=tol_val,
            strict_ctc_filter=bool(cfg.get("strict_ctc_filter", True)),
            excluded_keywords=[str(k).strip() for k in (cfg.get("excluded_keywords") or []) if str(k).strip()],
            excluded_companies=[str(c).strip() for c in (cfg.get("excluded_companies") or []) if str(c).strip()],
            priority_companies=[str(c).strip() for c in (cfg.get("target_companies") or cfg.get("priority_companies") or []) if str(c).strip()],
            fx_rates_to_inr=get_fx_rates_to_inr(),
        )

    def min_salary_annual_inr(self) -> float | None:
        if self.min_salary is None or self.min_salary <= 0:
            return None
        curr = self.salary_currency.upper()
        if curr == "INR":
            # Existing UI stores INR min_salary in Lakhs Per Annum (e.g. 25 = 25,00,000 INR)
            return self.min_salary * 100000.0 if self.min_salary < 1000 else self.min_salary
        rate = self.fx_rates_to_inr.get(curr, 1.0)
        return self.min_salary * rate

    def hard_reject_floor_inr(self) -> float | None:
        min_inr = self.min_salary_annual_inr()
        if min_inr is None:
            return None
        return round(min_inr * max(0.0, 1.0 - self.salary_tolerance_pct / 100.0), 2)


@dataclass
class CanonicalJob:
    source_id: str
    external_job_id: str
    canonical_key: str
    title: str
    company: str
    company_slug: str
    location_raw: str
    is_remote: bool
    remote_scope: str
    salary_min_inr: float | None
    salary_max_inr: float | None
    salary_currency: str | None
    salary_disclosed: bool
    experience_min_yrs: float | None
    experience_max_yrs: float | None
    skills: list[str]
    posted_at: str | None
    apply_url: str
    source_url: str
    fetched_at: str
    ctc_bucket: str
    relevance_score: float
    filter_decision: str  # "keep" | "drop"
    drop_reason: str | None
    description: str = ""
    raw_salary_text: str = ""
    sources: list[dict[str, Any]] = field(default_factory=list)
    raw_data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_title(title: str) -> str:
    clean = (title or "").strip()
    for _ in range(3):
        updated = _TITLE_NOISE_RE.sub("", clean).strip()
        if updated == clean:
            break
        clean = updated
    clean = re.sub(r"\bsr\.?\b", "senior", clean, flags=re.IGNORECASE)
    clean = re.sub(r"\bsde[\s-]*ii\b", "sde-2", clean, flags=re.IGNORECASE)
    clean = re.sub(r"\bsde[\s-]*iii\b", "sde-3", clean, flags=re.IGNORECASE)
    return slugify(clean) or "untitled-role"


def _extract_primary_city(location_raw: str) -> str:
    raw = (location_raw or "").strip()
    if not raw:
        return "unknown"
    first = re.split(r"[,/|;]", raw)[0].strip()
    return slugify(first) or "unknown"


def detect_remote_scope(location_raw: str, work_mode: str = "", title: str = "") -> tuple[bool, str]:
    combined = f"{location_raw} {work_mode} {title}".lower()
    is_remote = str(work_mode or "").lower() == "remote" or bool(_REMOTE_RE.search(f"{location_raw} {title}"))
    is_hybrid = str(work_mode or "").lower() == "hybrid" or bool(_HYBRID_RE.search(combined))

    if is_remote:
        if any(k in combined for k in ("worldwide", "anywhere", "global", "all countries")):
            return True, "worldwide"
        if any(k in combined for k in ("apac", "asia pacific", "asia-pacific")):
            return True, "apac"
        if any(k in combined for k in ("india", "bengaluru", "bangalore", "hyderabad", "pune", "mumbai", "delhi", "noida", "gurgaon", "chennai")):
            return True, "india"
        return True, "unspecified"
    if is_hybrid:
        return False, "hybrid"
    if location_raw.strip():
        return False, "onsite"
    return False, "unknown"


def compute_canonical_key(company: str, title: str, is_remote: bool, city: str = "") -> str:
    norm_comp = normalize_company_name(company) if company else ""
    comp_slug = slugify(norm_comp or company) or "unknown-company"
    title_slug = normalize_title(title)
    loc_part = "remote" if is_remote else (slugify(city) or "unknown")
    return f"{comp_slug}::{title_slug}::{loc_part}"


def normalize_salary(
    salary_raw: str | None,
    *,
    fx_rates_to_inr: dict[str, float] | None = None,
) -> tuple[float | None, float | None, str | None, bool]:
    """
    Normalize raw salary string to annual INR values using FX rates from infra config.
    Treats `0-0 INR`, `Not Disclosed`, and empty strings as `salary_disclosed=False` (`None`).
    Returns: (min_inr, max_inr, currency, salary_disclosed)
    """
    raw = str(salary_raw or "").strip()
    if not raw or _ZERO_SAL_RE.match(raw) or _NOT_DISCLOSED_RE.search(raw):
        return None, None, None, False

    rates = fx_rates_to_inr or get_fx_rates_to_inr()
    eur_rate = float(rates.get("EUR", 91.0))
    gbp_rate = float(rates.get("GBP", 106.0))
    usd_rate = float(rates.get("USD", 84.0))

    eur_m = re.search(r"(?:€|EUR)\s*([\d,.]+)\s*(k)?(?:\s*[-–—to]+\s*(?:€|EUR)?\s*([\d,.]+)\s*(k)?)?", raw, re.IGNORECASE)
    if eur_m:
        lo = float(eur_m.group(1).replace(",", "")) * (1000.0 if eur_m.group(2) else 1.0)
        hi = float(eur_m.group(3).replace(",", "")) * (1000.0 if eur_m.group(4) else 1.0) if eur_m.group(3) else lo
        if hi <= 0:
            return None, None, None, False
        return round(lo * eur_rate, 2), round(hi * eur_rate, 2), "EUR", True

    gbp_m = re.search(r"(?:£|GBP)\s*([\d,.]+)\s*(k)?(?:\s*[-–—to]+\s*(?:£|GBP)?\s*([\d,.]+)\s*(k)?)?", raw, re.IGNORECASE)
    if gbp_m:
        lo = float(gbp_m.group(1).replace(",", "")) * (1000.0 if gbp_m.group(2) else 1.0)
        hi = float(gbp_m.group(3).replace(",", "")) * (1000.0 if gbp_m.group(4) else 1.0) if gbp_m.group(3) else lo
        if hi <= 0:
            return None, None, None, False
        return round(lo * gbp_rate, 2), round(hi * gbp_rate, 2), "GBP", True

    parsed = parse_stated_range(raw)
    if not parsed:
        if re.fullmatch(r"\d{4,8}", raw):
            val = float(raw)
            if val <= 0:
                return None, None, None, False
            if val >= 400000:
                return round(val, 2), round(val, 2), "INR", True
            return round(val * usd_rate, 2), round(val * usd_rate, 2), "USD", True
        return None, None, None, False

    lo, hi, unit = parsed
    if hi <= 0:
        return None, None, None, False
    if unit in ("LPA", "Lakh"):
        return round(lo * 100000.0, 2), round(hi * 100000.0, 2), "INR", True
    if unit == "USD":
        return round(lo * usd_rate, 2), round(hi * usd_rate, 2), "USD", True
    return None, None, None, False


def _extract_exp_bounds(experience_text: str, description: str) -> tuple[float | None, float | None]:
    req = extract_experience_requirement(experience_text or "") or extract_experience_requirement(description or "")
    if req is None:
        return None, None
    return float(req.minimum), (float(req.maximum) if req.maximum is not None else None)


def _matches_company_list(company: str, company_list: list[str]) -> bool:
    if not company or not company_list:
        return False
    norm = normalize_company_name(company).lower()
    raw_l = company.lower()
    for entry in company_list:
        e = entry.strip().lower()
        if not e:
            continue
        if norm == e or re.search(rf"\b{re.escape(e)}\b", raw_l):
            return True
    return False


def _work_mode_allowed(is_remote: bool, remote_scope: str, work_modes: list[str]) -> tuple[bool, str | None]:
    modes = {m.strip().lower().replace("_", "-") for m in (work_modes or []) if m.strip()}
    if not modes or "any" in modes:
        return True, None
    if is_remote and "remote" in modes:
        return True, None
    if remote_scope == "hybrid" and ("hybrid" in modes or "hybrid-optional" in modes):
        return True, None
    if remote_scope == "onsite" and ("onsite" in modes or "on-site" in modes):
        return True, None
    if remote_scope == "unknown":
        return True, None
    return False, f"work_mode_mismatch"


_ROLE_COMPOUND_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    (r"\bfullstack\b", "full stack"),
    (r"\bfrontend\b", "front end"),
    (r"\bbackend\b", "back end"),
    (r"\bdevops\b", "dev ops"),
    (r"\bmlops\b", "ml ops"),
    (r"\bgenai\b", "gen ai"),
)
_ROLE_SEP_RE = re.compile(r"[-–—_/.,()\[\]|&+]+")
_SLASH_PAIR_RE = re.compile(r"\b([a-z0-9]+)\s*/\s*([a-z0-9]+)\b", re.IGNORECASE)


def _normalize_role_text(text: str) -> str:
    """Normalize case, hyphens, slashes, punctuation, and compound tech tokens."""
    norm = _ROLE_SEP_RE.sub(" ", (text or "").lower())
    for pat, repl in _ROLE_COMPOUND_REPLACEMENTS:
        norm = re.sub(pat, repl, norm)
    return " ".join(norm.split())


def _expand_role_title_variants(title: str) -> list[str]:
    """
    Build normalized title variants, expanding simple `X / Y` pairs (e.g. `AI / ML Engineer`)
    into `ai engineer` and `ml engineer` so dynamic user roles match cleanly.
    """
    raw_low = (title or "").lower()
    variants = [_normalize_role_text(raw_low)]
    match = _SLASH_PAIR_RE.search(raw_low)
    if match:
        left = raw_low[:match.start()] + match.group(1) + raw_low[match.end():]
        right = raw_low[:match.start()] + match.group(2) + raw_low[match.end():]
        for candidate in (left, right):
            v = _normalize_role_text(candidate)
            if v and v not in variants:
                variants.append(v)
    return [v for v in variants if v]


def _role_phrase_in_title(norm_role: str, variant: str) -> bool:
    if not norm_role or not variant:
        return False
    # Allow optional trailing level digit for compact acronyms like SDE -> SDE2 / SDE-2
    if norm_role in {"sde", "swe"}:
        return bool(re.search(rf"\b{re.escape(norm_role)}\d*\b", variant))
    return bool(re.search(rf"\b{re.escape(norm_role)}\b", variant))


def _title_matches_user_roles(title: str, target_roles: list[str]) -> bool:
    if not target_roles:
        return True
    variants = _expand_role_title_variants(title)
    if not variants:
        return False
    for role in target_roles:
        norm_role = _normalize_role_text(role)
        if not norm_role:
            continue
        if any(_role_phrase_in_title(norm_role, v) for v in variants):
            return True
    return False


def from_normalized_job(
    job: NormalizedJob,
    profile: UserSearchProfile | dict[str, Any] | None = None,
    *,
    fetched_at: str | None = None,
) -> CanonicalJob:
    prof = (
        profile
        if isinstance(profile, UserSearchProfile)
        else UserSearchProfile.from_search_config(profile)
    )
    ts = fetched_at or datetime.now(timezone.utc).isoformat()
    norm_comp = normalize_company_name(job.company) if job.company else ""
    comp_slug = slugify(norm_comp or job.company) or "unknown-company"
    is_remote, remote_scope = detect_remote_scope(job.location, job.work_mode, job.title)
    city = _extract_primary_city(job.location)
    canon_key = compute_canonical_key(job.company, job.title, is_remote, city)

    sal_min_inr, sal_max_inr, sal_curr, sal_disclosed = normalize_salary(
        job.salary,
        fx_rates_to_inr=prof.fx_rates_to_inr,
    )
    exp_min, exp_max = _extract_exp_bounds(job.experience_text, job.description)

    title_l = (job.title or "").lower()
    combined_l = f"{job.title or ''} {job.description or ''}".lower()
    excluded_kw_hit = next(
        (kw for kw in prof.excluded_keywords if kw.strip() and kw.strip().lower() in title_l),
        None,
    )
    excluded_comp_hit = _matches_company_list(job.company, prof.excluded_companies)
    is_priority_comp = _matches_company_list(job.company, prof.priority_companies)
    role_matched = _title_matches_user_roles(job.title, prof.target_roles)
    # Also honor target_locations + target_country dynamically in pipeline when location is strictly foreign-only
    loc_drop_reason: str | None = None
    if prof.target_locations and prof.target_country and job.location:
        from ..location import location_matches

        if not location_matches(job.location, prof.target_locations, prof.target_country):
            loc_drop_reason = "outside_region"

    # Experience range check only when user explicitly configured bounds
    exp_drop_reason: str | None = None
    if prof.experience_min is not None and exp_max is not None and exp_max < prof.experience_min:
        exp_drop_reason = "experience_too_low"
    elif prof.experience_max is not None and exp_min is not None and exp_min > prof.experience_max:
        exp_drop_reason = "experience_too_high"

    min_sal_inr = prof.min_salary_annual_inr()
    hard_floor_inr = prof.hard_reject_floor_inr()

    bucket = CTCBucket.HIGH_PROBABILITY_UNDISCLOSED
    decision = "keep"
    drop_reason: str | None = None
    score = 60.0

    mode_ok, mode_drop_reason = _work_mode_allowed(is_remote, remote_scope, prof.work_modes)
    if excluded_comp_hit:
        bucket = CTCBucket.AUTO_REJECT
        decision = "drop"
        drop_reason = "excluded_company"
        score = 5.0
    elif excluded_kw_hit:
        bucket = CTCBucket.AUTO_REJECT
        decision = "drop"
        drop_reason = "excluded_keyword"
        score = 10.0
    elif not mode_ok:
        bucket = CTCBucket.AUTO_REJECT
        decision = "drop"
        drop_reason = mode_drop_reason or "work_mode_mismatch"
        score = 15.0
    elif loc_drop_reason:
        bucket = CTCBucket.AUTO_REJECT
        decision = "drop"
        drop_reason = loc_drop_reason
        score = 18.0
    elif exp_drop_reason:
        bucket = CTCBucket.AUTO_REJECT
        decision = "drop"
        drop_reason = exp_drop_reason
        score = 20.0
    elif min_sal_inr is None:
        # User did NOT set a minimum salary — never reject for missing or low salary
        bucket = CTCBucket.CONFIRMED_MATCH if sal_disclosed else CTCBucket.HIGH_PROBABILITY_UNDISCLOSED
        decision = "keep"
        score = 72.0 if role_matched else 55.0
    elif sal_disclosed and sal_max_inr is not None:
        if sal_max_inr >= min_sal_inr:
            bucket = CTCBucket.CONFIRMED_MATCH
            decision = "keep"
            score = 90.0 if role_matched else 78.0
        elif hard_floor_inr is not None and sal_max_inr < hard_floor_inr:
            bucket = CTCBucket.AUTO_REJECT
            decision = "drop"
            drop_reason = "salary_too_low"
            score = 20.0
        else:
            # Within user's configurable tolerance band (e.g. 10% below min_salary)
            bucket = CTCBucket.HIGH_PROBABILITY_UNDISCLOSED
            decision = "keep"
            score = 70.0
    else:
        # Undisclosed salary (including normalized 0-0 INR -> null)
        exp_meets_user = (
            prof.experience_min is not None
            and exp_min is not None
            and exp_min >= prof.experience_min
        )
        if not prof.strict_ctc_filter or is_priority_comp or role_matched or exp_meets_user or not prof.target_roles:
            bucket = CTCBucket.HIGH_PROBABILITY_UNDISCLOSED
            decision = "keep"
            score = 74.0 if role_matched else 62.0
        else:
            bucket = CTCBucket.AUTO_REJECT
            decision = "drop"
            drop_reason = "undisclosed_low_signal"
            score = 30.0

    if decision == "keep":
        if is_priority_comp:
            score = min(100.0, score + 12.0)
        if role_matched and prof.target_roles:
            score = min(100.0, score + 6.0)
        if is_remote and any(m in {"remote", "any"} for m in prof.work_modes):
            score = min(100.0, score + 4.0)
        # Mild check if user-configured location matches when locations are set
        if prof.target_locations and any(loc.lower() in combined_l or loc.lower() in (job.location or "").lower() for loc in prof.target_locations):
            score = min(100.0, score + 3.0)

    ext_id = job.external_id or f"{job.source}-{canon_key}"
    apply_url = job.application_url or job.url or ""
    source_entry = {
        "portal": job.source,
        "apply_url": apply_url,
        "posted_at": job.posted_at,
        "external_job_id": ext_id,
    }

    return CanonicalJob(
        source_id=job.source,
        external_job_id=ext_id,
        canonical_key=canon_key,
        title=job.title,
        company=job.company,
        company_slug=comp_slug,
        location_raw=job.location,
        is_remote=is_remote,
        remote_scope=remote_scope,
        salary_min_inr=sal_min_inr,
        salary_max_inr=sal_max_inr,
        salary_currency=sal_curr,
        salary_disclosed=sal_disclosed,
        experience_min_yrs=exp_min,
        experience_max_yrs=exp_max,
        skills=list(job.skills or []),
        posted_at=job.posted_at,
        apply_url=apply_url,
        source_url=job.url or apply_url,
        fetched_at=ts,
        ctc_bucket=bucket.value,
        relevance_score=round(min(100.0, max(0.0, score)), 1),
        filter_decision=decision,
        drop_reason=drop_reason,
        description=job.description or "",
        raw_salary_text=job.salary or "",
        sources=[source_entry],
        raw_data=dict(job.raw_data or {}),
    )


from_legacy_normalized_job = from_normalized_job


def score_and_filter_jobs(
    jobs: list[NormalizedJob],
    profile: UserSearchProfile | dict[str, Any] | None = None,
) -> tuple[list[CanonicalJob], list[CanonicalJob], dict[str, Any]]:
    prof = (
        profile
        if isinstance(profile, UserSearchProfile)
        else UserSearchProfile.from_search_config(profile)
    )
    kept: list[CanonicalJob] = []
    dropped: list[CanonicalJob] = []
    dropped_reasons: dict[str, int] = {}
    confirmed = 0
    undisclosed_hp = 0

    for j in jobs:
        cj = from_normalized_job(j, prof)
        if cj.filter_decision == "keep":
            kept.append(cj)
            if cj.ctc_bucket == CTCBucket.CONFIRMED_MATCH.value:
                confirmed += 1
            else:
                undisclosed_hp += 1
        else:
            dropped.append(cj)
            reason = cj.drop_reason or "other"
            dropped_reasons[reason] = dropped_reasons.get(reason, 0) + 1

    telemetry = {
        "raw_found": len(jobs),
        "kept_count": len(kept),
        "kept_confirmed_ctc": confirmed,
        "kept_undisclosed_high_prob": undisclosed_hp,
        "dropped_count": len(dropped),
        "dropped_reasons": dropped_reasons,
    }
    return kept, dropped, telemetry


def _collect_canonical_identities(job: CanonicalJob) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    id_pairs: set[tuple[str, str]] = set()
    url_pairs: set[tuple[str, str]] = set()

    src = (job.source_id or "").strip().lower()
    ext = (job.external_job_id or "").strip()
    canon_url = canonicalize_url(job.apply_url or job.source_url or "")
    if src and ext:
        id_pairs.add((src, ext))
    if src and canon_url:
        url_pairs.add((src, canon_url))

    for s in job.sources:
        s_portal = str(s.get("portal") or "").strip().lower()
        if not s_portal:
            continue
        s_ext = str(s.get("external_job_id") or "").strip()
        s_url = canonicalize_url(str(s.get("apply_url") or ""))
        if s_ext:
            id_pairs.add((s_portal, s_ext))
        if s_url:
            url_pairs.add((s_portal, s_url))
    return id_pairs, url_pairs


def _has_same_source_conflict(
    group_ids: set[tuple[str, str]],
    group_urls: set[tuple[str, str]],
    incoming_ids: set[tuple[str, str]],
    incoming_urls: set[tuple[str, str]],
) -> bool:
    for inc_src, inc_ext in incoming_ids:
        for ex_src, ex_ext in group_ids:
            if ex_src == inc_src and ex_ext != inc_ext:
                return True
    for inc_src, inc_url in incoming_urls:
        for ex_src, ex_url in group_urls:
            if ex_src == inc_src and ex_url != inc_url:
                return True
    return False


def deduplicate_across_portals(jobs: list[CanonicalJob]) -> tuple[list[CanonicalJob], int]:
    buckets: dict[str, list[int]] = {}
    unique_jobs: list[CanonicalJob] = []
    group_ids: list[set[tuple[str, str]]] = []
    group_urls: list[set[tuple[str, str]]] = []
    duplicates_merged = 0

    for job in jobs:
        inc_ids, inc_urls = _collect_canonical_identities(job)
        inc_canon_urls = {u for _p, u in inc_urls if u}
        candidate_indices = buckets.get(job.canonical_key)
        match_idx: int | None = None
        if candidate_indices:
            for idx in candidate_indices:
                if _has_same_source_conflict(group_ids[idx], group_urls[idx], inc_ids, inc_urls):
                    continue
                existing = unique_jobs[idx]
                existing_canon_urls = {u for _p, u in group_urls[idx] if u}
                urls_match = bool(inc_canon_urls and existing_canon_urls and (inc_canon_urls & existing_canon_urls))
                desc_similar = has_high_description_similarity(existing.description or "", job.description or "")
                if urls_match or desc_similar:
                    match_idx = idx
                    break

        if match_idx is None:
            new_idx = len(unique_jobs)
            unique_jobs.append(job)
            group_ids.append(set(inc_ids))
            group_urls.append(set(inc_urls))
            buckets.setdefault(job.canonical_key, []).append(new_idx)
            continue

        match = unique_jobs[match_idx]
        group_ids[match_idx].update(inc_ids)
        group_urls[match_idx].update(inc_urls)
        duplicates_merged += 1
        seen_pairs = {
            (s.get("portal"), canonicalize_url(str(s.get("apply_url") or "")))
            for s in match.sources
        }
        for s in job.sources:
            pair = (s.get("portal"), canonicalize_url(str(s.get("apply_url") or "")))
            if pair not in seen_pairs:
                match.sources.append(s)
                seen_pairs.add(pair)

        if not match.salary_disclosed and job.salary_disclosed:
            match.salary_min_inr = job.salary_min_inr
            match.salary_max_inr = job.salary_max_inr
            match.salary_currency = job.salary_currency
            match.salary_disclosed = True
            match.raw_salary_text = job.raw_salary_text
            match.ctc_bucket = job.ctc_bucket
        if len(job.description) > len(match.description):
            match.description = job.description
        if job.relevance_score > match.relevance_score:
            match.relevance_score = job.relevance_score
        if job.filter_decision == "keep" and match.filter_decision != "keep":
            match.filter_decision = "keep"
            match.drop_reason = None
        match.skills = sorted(set(match.skills) | set(job.skills))

    return unique_jobs, duplicates_merged


def to_legacy_job_dict(cj: CanonicalJob) -> dict[str, Any]:
    return {
        "external_id": cj.external_job_id,
        "canonical_key": cj.canonical_key,
        "title": cj.title,
        "company": cj.company,
        "location": cj.location_raw,
        "work_mode": "remote" if cj.is_remote else ("hybrid" if cj.remote_scope == "hybrid" else "any"),
        "employment_type": "full-time",
        "url": cj.source_url,
        "application_url": cj.apply_url,
        "source": cj.source_id,
        "posted_at": cj.posted_at,
        "experience_text": (
            f"{cj.experience_min_yrs:g}-{cj.experience_max_yrs:g} years"
            if cj.experience_min_yrs is not None and cj.experience_max_yrs is not None
            else (f"{cj.experience_min_yrs:g}+ years" if cj.experience_min_yrs is not None else "")
        ),
        "description": cj.description,
        "salary": cj.raw_salary_text if cj.salary_disclosed else "",
        "salary_min_inr": cj.salary_min_inr,
        "salary_max_inr": cj.salary_max_inr,
        "salary_currency": cj.salary_currency,
        "salary_disclosed": cj.salary_disclosed,
        "ctc_bucket": cj.ctc_bucket,
        "skills": cj.skills,
        "sources": cj.sources,
        "raw": cj.raw_data,
    }
