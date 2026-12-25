from __future__ import annotations

import re
from typing import Any

from .availability import detect_unavailable_from_job
from .job_intelligence import (
    analyze_job_intelligence,
    analyze_role_clarity,
    evaluate_legitimacy,
    evaluate_trust_signals,
    extract_two_pass_requirements,
    matches_negative_filter,
    parse_posting_age_days,
)
from .location import location_matches
from .parsing import (
    DEFAULT_SKILL_ALIASES,
    ExperienceRequirement,
    extract_experience_requirement,
    extract_skills,
    normalize_text,
)


def _build_alias_lookup() -> dict[str, str]:
    lookup: dict[str, str] = {}
    for canonical, terms in DEFAULT_SKILL_ALIASES.items():
        lookup[canonical] = canonical
        for term in terms:
            lookup[normalize_text(term)] = canonical
    return lookup


ALIASES = _build_alias_lookup()


def job_matching_skills(job_description: str, candidate_skills: list[str]) -> list[str]:
    """
    Extract skills present in the job description that explicitly match the candidate's skills.
    Semantic approximations are disallowed.
    """
    job_skills = set(extract_skills(job_description))
    matched = []
    for c_skill in candidate_skills:
        c_canon = ALIASES.get(normalize_text(c_skill), normalize_text(c_skill))
        if c_canon in job_skills:
            matched.append(c_skill)
    return sorted(set(matched))


def _required_experience_candidate_value(req: ExperienceRequirement, candidate: dict[str, Any]) -> float:
    """
    Get candidate experience corresponding to the required scope.
    Strict Rule: If req is skill-specific, candidate MUST have explicit experience for that skill.
    Total experience CANNOT fall back to satisfy a skill-specific requirement.
    """
    if req.scope == "total":
        return float(candidate.get("total_experience") or candidate.get("total_experience_years") or 0.0)

    canonical = ALIASES.get(normalize_text(req.scope), normalize_text(req.scope))
    skill_experience = candidate.get("skill_experience", {}) or {}

    if canonical in skill_experience:
        return float(skill_experience[canonical])
    if req.scope in skill_experience:
        return float(skill_experience[req.scope])

    return -1.0


def _experience_passes(req: ExperienceRequirement | None, candidate: dict[str, Any]) -> tuple[bool, str]:
    """Evaluate candidate experience against parsed JD experience requirement."""
    if req is None:
        return False, "No numeric experience requirement could be parsed from the JD."

    value = _required_experience_candidate_value(req, candidate)
    if value < 0:
        return False, f"Candidate experience for required scope '{req.scope}' is not established in the resume."

    if value < req.minimum:
        return False, f"Candidate has {value:g} years for '{req.scope}', below the required minimum of {req.minimum:g}."

    if req.maximum is not None and value > req.maximum:
        return False, f"Candidate has {value:g} years for '{req.scope}', above the maximum of {req.maximum:g}."

    if req.maximum is None:
        return True, f"Experience {value:g} years satisfies the minimum requirement of {req.minimum:g}+ years for '{req.scope}'."

    return True, f"Experience {value:g} years is within the required {req.minimum:g}-{req.maximum:g} years for '{req.scope}'."


def _compute_role_archetype_alignment(candidate: dict[str, Any], job: dict[str, Any], two_pass: list[dict[str, Any]]) -> tuple[float, bool]:
    """
    Compute 0..25 real role & responsibility alignment replacing naive English verb checks:
    - Target role / archetype match between job title and candidate target_roles
    - Engineering scope/deliverables/success clarity signals in JD
    - Critical/high Two-Pass JD requirements satisfied
    """
    title_l = normalize_text(job.get("title", ""))
    desc_l = normalize_text(job.get("description", ""))
    prefs = candidate.get("preferences") or {}
    target_roles = [normalize_text(r) for r in (candidate.get("target_roles") or prefs.get("target_roles") or []) if str(r).strip()]

    title_fit = 0.6  # Neutral when no explicit target_roles configured
    archetype_aligned = True
    if target_roles:
        exact_or_sub = any(tr in title_l or title_l in tr for tr in target_roles)
        role_tokens = {tok for r in target_roles for tok in r.split() if len(tok) >= 3 and tok not in {"and", "the", "for", "with"}}
        title_tokens = {tok for tok in title_l.split() if len(tok) >= 2}
        overlap = len(role_tokens & title_tokens) / max(1, len(role_tokens)) if role_tokens else 0.0
        desc_overlap = sum(1 for tok in role_tokens if tok in desc_l[:1000]) / max(1, len(role_tokens)) if role_tokens else 0.0
        if exact_or_sub or overlap >= 0.5:
            title_fit = 1.0
        elif overlap > 0 or desc_overlap >= 0.4:
            title_fit = 0.72
        else:
            title_fit = 0.25
            archetype_aligned = False

    clarity = analyze_role_clarity(job.get("description", ""), job.get("title", ""))
    clarity_ratio = min(1.0, (clarity["clarity_score"] + 1) / 5.0)

    crit_rows = [r for r in two_pass if r["importance"] in {"critical", "high"}]
    if crit_rows:
        crit_met = sum(1 for r in crit_rows if r["status"] == "met") / len(crit_rows)
    else:
        crit_met = 0.75

    weighted = (0.45 * title_fit) + (0.30 * crit_met) + (0.25 * clarity_ratio)
    return round(25.0 * min(1.0, weighted), 1), archetype_aligned


def score_eligible_job(
    candidate: dict[str, Any],
    job: dict[str, Any],
    matched_skills: list[str],
    req: ExperienceRequirement,
    search_config: dict[str, Any] | None = None,
) -> tuple[float, dict[str, Any]]:
    """
    Calculate evidence-grounded 100-point ranking score for ELIGIBLE jobs ONLY:
    - Skill coverage & JD critical density: 35%
    - Role / archetype & responsibility alignment: 25%
    - Experience fit (sweet-spot & stretch decay): 15%
    - Location & Work mode fit: 10%
    - Recency & Legitimacy / Trust hygiene: 10%
    - Company preference & comp reliability: 5%
    Total: 100%
    """
    prefs = candidate.get("preferences") or {}
    two_pass = extract_two_pass_requirements(str(job.get("title") or ""), str(job.get("description") or ""), candidate=candidate)

    # 1. Weighted Skill Coverage (35%) — combines JD critical requirements hit rate + candidate skill coverage
    candidate_skills = set(candidate.get("skills") or candidate.get("skills_json") or [])
    matched = set(matched_skills)
    cand_ratio = min(1.0, (len(matched) / max(1, len(candidate_skills))) * 1.45)
    if two_pass:
        weights = {"critical": 3.0, "high": 2.0, "meaningful": 1.2, "preferred": 0.6}
        total_w = sum(weights.get(r["importance"], 1.0) for r in two_pass)
        hit_w = sum(weights.get(r["importance"], 1.0) for r in two_pass if r["status"] == "met")
        jd_crit_ratio = hit_w / max(0.1, total_w)
        skill_score = 35.0 * min(1.0, 0.55 * jd_crit_ratio + 0.45 * cand_ratio + (0.12 if len(matched) >= 3 else 0.0))
    else:
        skill_score = 35.0 * cand_ratio

    # 2. Role, Archetype & Clarity Responsibility Alignment (25%)
    responsibility_score, archetype_aligned = _compute_role_archetype_alignment(candidate, job, two_pass)

    # 3. Experience Fit (15%) — peaks near range midpoint; tapers slightly on heavy overqualification
    exp_val = _required_experience_candidate_value(req, candidate)
    if req.maximum is not None and req.maximum > req.minimum:
        mid = (req.minimum + req.maximum) / 2.0
        dist = abs(exp_val - mid)
        exp_score = max(6.0, 15.0 - dist * 2.5)
    else:
        if exp_val < req.minimum:
            exp_score = 0.0
        else:
            surplus = exp_val - req.minimum
            if surplus <= 4.0:
                exp_score = 15.0
            else:
                exp_score = max(8.0, 15.0 - (surplus - 4.0) * 1.0)

    # 4. Location & Work Mode Fit (10%)
    job_loc = normalize_text(job.get("location", ""))
    job_mode = normalize_text(job.get("work_mode", "any"))
    target_locs = [normalize_text(l) for l in (candidate.get("target_locations") or prefs.get("target_locations") or [])]
    cfg_modes = [normalize_text(m) for m in ((search_config or {}).get("work_modes") or prefs.get("work_modes") or []) if m]
    loc_score = 5.0
    if any(tl in job_loc or job_loc in tl for tl in target_locs if tl) or "remote" in job_loc:
        loc_score = 10.0
    elif job_mode in ["remote", "hybrid"]:
        loc_score = 8.0
    if cfg_modes and "any" not in cfg_modes and job_mode != "any" and job_mode not in cfg_modes:
        loc_score = max(2.0, loc_score - 5.0)

    # 5. Real Date Recency + Posting Legitimacy (10%)
    age_days = parse_posting_age_days(job.get("posted_at"))
    if age_days is None:
        freshness_pts = 5.0
    elif age_days <= 7:
        freshness_pts = 10.0
    elif age_days <= 14:
        freshness_pts = 8.5
    elif age_days <= 30:
        freshness_pts = 6.0
    else:
        freshness_pts = 2.0

    trust_info = evaluate_trust_signals(job)
    legitimacy = evaluate_legitimacy(job, trust_info=trust_info)
    if legitimacy["legitimacy_tier"] == "Suspicious":
        recency_score = max(0.0, freshness_pts * 0.25)
    elif legitimacy["legitimacy_tier"] == "Proceed with Caution":
        recency_score = round(freshness_pts * 0.7, 1)
    else:
        recency_score = round(freshness_pts, 1)

    # 6. Company Preference & ATS Channel (5%)
    company_score = 3.0
    target_comps = [
        normalize_text(c)
        for c in ((search_config or {}).get("target_companies") or prefs.get("target_companies") or [])
        if c
    ]
    comp_l = normalize_text(job.get("company", ""))
    if any(tc in comp_l for tc in target_comps):
        company_score = 5.0
    elif str(job.get("via_channel") or "") == "Direct Employer ATS":
        company_score = 4.5

    total_score = round(min(100.0, skill_score + responsibility_score + exp_score + loc_score + recency_score + company_score), 2)

    breakdown: dict[str, Any] = {
        "skill_coverage": round(skill_score, 1),
        "responsibility_alignment": round(responsibility_score, 1),
        "experience_fit": round(exp_score, 1),
        "location_work_mode": round(loc_score, 1),
        "recency": round(recency_score, 1),
        "company_preference": round(company_score, 1),
        "archetype_aligned": archetype_aligned,
        "age_days": age_days,
        "legitimacy_tier": legitimacy["legitimacy_tier"],
        "trust_score": trust_info["trust_score"],
    }

    return total_score, breakdown


def _fail_result(
    decision: str,
    reason: str,
    jd_status: str,
    matched: list[str],
    missing: list[str],
    comp_analysis: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "eligible": False,
        "score": 0.0,
        "decision": decision,
        "jd_status": jd_status,
        "reasons": [reason],
        "matched_skills": matched,
        "missing_skills": missing,
        "score_breakdown": {},
    }
    if comp_analysis is not None:
        out["compensation_analysis"] = comp_analysis
    return out


def evaluate_match(
    candidate: dict[str, Any],
    job: dict[str, Any],
    require_experience: bool = True,
    min_skill_match: int = 1,
    min_salary: float | None = None,
    strict_ctc: bool = False,
    search_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Deterministic Strict Matching Engine enhanced with Career-Ops Pre-Eval Gates:
    Pre-Gates (optional when configured): Blacklist, Dealbreakers, Negative Title/JD Filters, Max Age, Work Mode
    Hard Gates:
    -1. Availability Gate
     0. Location Allowlist Gate
     1. CTC Compensation Gate
     2. Full JD Quality Gate
     3. Explicit Skill Existence Gate (Never bypassed)
     4. Experience Range Gate (Skill-specific never falls back to total)
    """
    description = job.get("description", "")
    title = job.get("title", "")
    company = job.get("company", "")
    url = str(job.get("application_url") or job.get("url") or "").lower()
    jd_status = job.get("jd_status")

    if not jd_status:
        text_clean = description.strip()
        if not text_clean:
            jd_status = "FAILED_TO_FETCH"
        elif (
            text_clean.startswith("Job discovered via web index")
            or "Discovered via LinkedIn search for" in text_clean
            or "Discovered via Naukri search for" in text_clean
            or "Discovered via Indeed search for" in text_clean
        ):
            jd_status = "SNIPPET_ONLY"
        elif len(text_clean) >= 50:
            jd_status = "FULL_JD_AVAILABLE"
        else:
            jd_status = "SNIPPET_ONLY"

    candidate_skills = list(candidate.get("skills") or candidate.get("skills_json") or [])
    matched = job_matching_skills(description, candidate_skills)
    missing = sorted(set(candidate_skills) - set(matched))
    reasons: list[str] = []

    prefs = candidate.get("preferences") or {}
    cfg = search_config or {}

    # HARD GATE -1: Availability / Active Posting Gate
    is_closed, closed_reason = detect_unavailable_from_job(job)
    if is_closed:
        return _fail_result("ignore", f"Availability Gate Failed: {closed_reason}", jd_status, matched, missing)

    # PRE-GATE A: Company & Domain Blacklist Gate
    excl_companies = [normalize_text(c) for c in (cfg.get("excluded_companies") or prefs.get("excluded_companies") or []) if str(c).strip()]
    excl_domains = [str(d).strip().lower() for d in (cfg.get("excluded_domains") or prefs.get("excluded_domains") or []) if str(d).strip()]
    comp_norm = normalize_text(company)
    if comp_norm and any(ec == comp_norm or ec in comp_norm for ec in excl_companies):
        return _fail_result("ignore", f"Blacklist Gate Failed: '{company}' is on excluded companies blacklist.", jd_status, matched, missing)
    if url and any(dom in url for dom in excl_domains):
        return _fail_result("ignore", f"Blacklist Gate Failed: Posting domain matches excluded domain list.", jd_status, matched, missing)

    # PRE-GATE B: Negative Title/Content Filter (`word:`, `stem:`, `a + b`)
    excl_keywords = list(cfg.get("excluded_keywords") or prefs.get("excluded_keywords") or [])
    if excl_keywords:
        neg_hit = matches_negative_filter(f"{title}\n{description}", excl_keywords)
        if neg_hit:
            return _fail_result("ignore", f"Negative Filter Failed: Matched excluded pattern '{neg_hit}'.", jd_status, matched, missing)

    # PRE-GATE C: Walk-Away Dealbreakers
    dealbreakers = [str(d).strip() for d in (cfg.get("dealbreakers") or prefs.get("dealbreakers") or []) if str(d).strip()]
    if dealbreakers:
        db_hit = matches_negative_filter(f"{title}\n{description}\n{job.get('location', '')}\n{job.get('work_mode', '')}", dealbreakers)
        if db_hit:
            return _fail_result("ignore", f"Dealbreaker Gate Failed: Verbatim match on walk-away rule '{db_hit}'.", jd_status, matched, missing)

    # PRE-GATE D: Max Posting Age Guard
    max_age = cfg.get("max_posting_age_days") or prefs.get("max_posting_age_days")
    if max_age is not None:
        try:
            max_age_int = int(max_age)
            if max_age_int > 0:
                age_days = parse_posting_age_days(job.get("posted_at"))
                if age_days is not None and age_days > max_age_int:
                    return _fail_result("ignore", f"Freshness Gate Failed: Posting is {age_days} days old (limit: {max_age_int} days).", jd_status, matched, missing)
        except (ValueError, TypeError):
            pass

    # HARD GATE 0: Deterministic Location Allowlist Gate
    target_locations = candidate.get("target_locations") or prefs.get("target_locations") or cfg.get("target_locations")
    target_country = candidate.get("target_country") or prefs.get("target_country") or cfg.get("target_country", "India")
    if target_locations:
        job_loc = job.get("location", "")
        if not location_matches(job_loc, target_locations, target_country):
            return _fail_result(
                "ignore",
                f"Location Gate Failed: '{job_loc}' is outside configured target locations ({', '.join(target_locations)}) in {target_country}.",
                jd_status, matched, missing,
            )

    # HARD GATE CTC: Expected CTC & Compensation Intelligence Gate
    target_min_sal = min_salary
    if target_min_sal is None:
        target_min_sal = candidate.get("min_salary") or prefs.get("min_salary") or cfg.get("min_salary")
    if target_min_sal is not None:
        try:
            target_min_sal = float(target_min_sal)
            if target_min_sal <= 0:
                target_min_sal = None
        except (ValueError, TypeError):
            target_min_sal = None

    is_strict_ctc = strict_ctc or bool(candidate.get("strict_ctc_filter", False)) or bool(cfg.get("strict_ctc_filter", False))
    if not strict_ctc and "strict_ctc_filter" not in candidate and "strict_ctc_filter" not in cfg and target_min_sal is not None:
        is_strict_ctc = True

    comp_analysis = None
    if target_min_sal is not None and target_min_sal > 0:
        from .salary_estimator import evaluate_ctc_gate
        ctc_pass, ctc_reason, comp_analysis = evaluate_ctc_gate(job, candidate, target_min_sal)
        if not ctc_pass and is_strict_ctc:
            return _fail_result("ignore", f"CTC Gate Failed: {ctc_reason}", jd_status, matched, missing, comp_analysis=comp_analysis)
        elif ctc_pass:
            reasons.append(f"CTC Gate Passed: {ctc_reason}")
        else:
            reasons.append(f"CTC Warning: {ctc_reason}")

    # QUALITY GATE: Snippet without full content & skills -> mark INSUFFICIENT_JD
    if jd_status in ("SNIPPET_ONLY", "FAILED_TO_FETCH") and len(matched) < min_skill_match:
        return _fail_result(
            "insufficient_jd",
            f"Full JD Unavailable ({jd_status}) — not evaluated against strict skill gate until complete job description is fetched.",
            jd_status, matched, missing,
        )

    # HARD GATE A: Skill existence (never bypassed)
    if len(matched) < min_skill_match:
        return _fail_result(
            "ignore",
            f"Skill Gate Failed: No skill explicitly present in candidate resume was found in the JD (Matched: {len(matched)}, Required: {min_skill_match}).",
            jd_status, matched, missing,
        )

    reasons.append(f"Skill Gate Passed: {len(matched)} resume skill(s) explicitly found in the JD: {', '.join(matched)}.")

    # HARD GATE B: Experience requirement
    req = None
    if job.get("experience_text"):
        req = extract_experience_requirement(job.get("experience_text", ""))
    if req is None:
        req = extract_experience_requirement(description)

    if require_experience:
        if req is None:
            return _fail_result("ignore", "Experience Gate Failed: No usable numeric experience requirement could be parsed from the JD.", jd_status, matched, missing)
        passes, reason = _experience_passes(req, candidate)
        if not passes:
            return _fail_result("ignore", f"Experience Gate Failed: {reason}", jd_status, matched, missing)
        reasons.append(f"Experience Gate Passed: {reason}")
    else:
        if req:
            passes, reason = _experience_passes(req, candidate)
            if not passes:
                return _fail_result("ignore", f"Experience Gate Failed: {reason}", jd_status, matched, missing)
            reasons.append(f"Experience Gate Passed: {reason}")
        else:
            reasons.append("Experience Gate: No conflicting requirement detected (require_experience=false).")

    # RANKING: Evaluated ONLY for eligible jobs
    dummy_req = req or ExperienceRequirement(scope="total", minimum=0.0, maximum=None, raw="none")
    score, breakdown = score_eligible_job(candidate, job, matched, dummy_req, search_config=cfg)
    reasons.append(
        f"Ranking Score: {score:.1f}/100 ({score / 20.0:.2f}/5★) — Skill ({breakdown['skill_coverage']}), "
        f"Role/Scope ({breakdown['responsibility_alignment']}), Exp ({breakdown['experience_fit']}), "
        f"Legitimacy: {breakdown['legitimacy_tier']}."
    )

    if comp_analysis is None:
        from .salary_estimator import estimate_compensation
        comp_analysis = estimate_compensation(job, candidate)

    intelligence = analyze_job_intelligence(
        job=job,
        candidate=candidate,
        search_config=cfg,
        score_100=score,
        comp_analysis=comp_analysis,
        archetype_aligned=bool(breakdown.get("archetype_aligned", True)),
    )

    return {
        "eligible": True,
        "score": score,
        "decision": "apply",
        "jd_status": jd_status,
        "reasons": reasons,
        "matched_skills": matched,
        "missing_skills": missing,
        "score_breakdown": breakdown,
        "compensation_analysis": comp_analysis,
        "intelligence": intelligence,
    }
