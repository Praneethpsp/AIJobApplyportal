"""
Analytics, Outcome Calibration, and Recruitment Funnel Calculation Engine.

Includes Career-Ops pattern analytics & calibration (patterns.md + calibrate.mjs):
- `decided_rate` vs `conversion_rate` (excludes in-flight pending apps from yield denominator)
- Score-Band Calibration (`separating` / `flat` / `inverted` / `insufficient` + min score floor)
- ATS Vendor Yield & Monoculture Alert (`Greenhouse`, `Lever`, `Ashby`, `Workday`, `Naukri`, etc.)
- Discovery Channel (`via`) Yield (`Direct Employer ATS` vs `Aggregator` vs `Referral`)
- Rejection Blockers & Missing Tech Stack Gaps aggregation
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

from .employer_confirm import detect_ats_vendor, detect_via_channel
from .tracker import APPLICATION_STATUSES

POSITIVE_OUTCOME_STATUSES = {
    "recruiter_contacted",
    "screening",
    "interview_1",
    "interview_2",
    "final_round",
    "offer",
}
NEGATIVE_OUTCOME_STATUSES = {"rejected", "closed", "no_response"}
IN_FLIGHT_SUBMITTED_STATUSES = {"applied", "recruiter_viewed"}
PRE_SUBMIT_STATUSES = {"saved", "preparing", "discovered", "eligible", "withdrawn"}

MIN_CALIBRATION_BAND_N = 5


def calculate_outcome_calibration(
    all_matches: list[dict[str, Any]],
    applications: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    Correlate match scores against decided application outcomes across 5 bands.
    Excludes in-flight applications so unanswered apps do not distort signal.
    Requires MIN_CALIBRATION_BAND_N decided outcomes in comparable bands before declaring a trend.
    """
    score_by_job = {m.get("job_id"): float(m.get("score") or 0.0) for m in all_matches if m.get("job_id") is not None}

    band_defs = [
        ("90-100 (4.5★+)", 90.0, 101.0),
        ("80-89 (4.0-4.4★)", 80.0, 90.0),
        ("70-79 (3.5-3.9★)", 70.0, 80.0),
        ("60-69 (3.0-3.4★)", 60.0, 70.0),
        ("<60 (<3.0★)", 0.0, 60.0),
    ]
    bins: dict[str, dict[str, Any]] = {
        label: {"band": label, "min_score": lo, "submitted": 0, "in_flight": 0, "positive": 0, "rejected": 0, "decided": 0, "decided_rate": 0.0}
        for label, lo, _ in band_defs
    }

    submitted_total = 0
    in_flight_total = 0
    decided_total = 0
    positive_total = 0

    for app in applications:
        st = (app.get("status") or "saved").lower()
        if st in PRE_SUBMIT_STATUSES:
            continue
        score = float(app.get("score_at_apply") or score_by_job.get(app.get("job_id"), 75.0))
        target_label = band_defs[-1][0]
        for label, lo, hi in band_defs:
            if lo <= score < hi:
                target_label = label
                break

        b = bins[target_label]
        b["submitted"] += 1
        submitted_total += 1
        if st in POSITIVE_OUTCOME_STATUSES:
            b["positive"] += 1
            b["decided"] += 1
            decided_total += 1
            positive_total += 1
        elif st in NEGATIVE_OUTCOME_STATUSES:
            b["rejected"] += 1
            b["decided"] += 1
            decided_total += 1
        else:
            b["in_flight"] += 1
            in_flight_total += 1

    bands_list: list[dict[str, Any]] = []
    for label, _, _ in band_defs:
        b = bins[label]
        b["decided_rate"] = round((b["positive"] / b["decided"]) * 100.0, 1) if b["decided"] > 0 else 0.0
        bands_list.append(b)

    overall_conversion_rate = round((positive_total / submitted_total) * 100.0, 1) if submitted_total > 0 else 0.0
    overall_decided_rate = round((positive_total / decided_total) * 100.0, 1) if decided_total > 0 else 0.0

    # Calibration trend verdict (separating / flat / inverted / insufficient)
    high_decided = bins["90-100 (4.5★+)"]["decided"] + bins["80-89 (4.0-4.4★)"]["decided"]
    high_pos = bins["90-100 (4.5★+)"]["positive"] + bins["80-89 (4.0-4.4★)"]["positive"]
    low_decided = bins["70-79 (3.5-3.9★)"]["decided"] + bins["60-69 (3.0-3.4★)"]["decided"] + bins["<60 (<3.0★)"]["decided"]
    low_pos = bins["70-79 (3.5-3.9★)"]["positive"] + bins["60-69 (3.0-3.4★)"]["positive"] + bins["<60 (<3.0★)"]["positive"]

    recommended_min_score = 80.0
    if high_decided < MIN_CALIBRATION_BAND_N or low_decided < MIN_CALIBRATION_BAND_N:
        verdict = "insufficient"
        guidance = (
            f"Need at least {MIN_CALIBRATION_BAND_N} decided outcomes both >=80 and <80 to calibrate weights statistically "
            f"(currently {high_decided} high, {low_decided} lower)."
        )
    else:
        high_rate = high_pos / high_decided
        low_rate = low_pos / low_decided
        diff = high_rate - low_rate
        if diff >= 0.10:
            verdict = "separating"
            if bins["90-100 (4.5★+)"]["decided"] >= MIN_CALIBRATION_BAND_N and (
                bins["90-100 (4.5★+)"]["decided_rate"] > bins["80-89 (4.0-4.4★)"]["decided_rate"] + 15
            ):
                recommended_min_score = 85.0
            guidance = f"Scoring separates signal cleanly: >=80 matches convert at {high_rate * 100:.1f}% vs {low_rate * 100:.1f}% below 80."
        elif diff <= -0.08:
            verdict = "inverted"
            guidance = "Lower-scored roles are out-converting >=80 roles — review target role alignment or missing resume keywords."
        else:
            verdict = "flat"
            guidance = "Positive rates are flat across score bands — tighten negative filters, dealbreakers, or recruiter proof framing."

    return {
        "verdict": verdict,
        "guidance": guidance,
        "recommended_min_score": recommended_min_score,
        "submitted_total": submitted_total,
        "decided_total": decided_total,
        "in_flight_total": in_flight_total,
        "positive_total": positive_total,
        "overall_conversion_rate": overall_conversion_rate,
        "overall_decided_rate": overall_decided_rate,
        "bands": bands_list,
    }


def calculate_funnel_analytics(
    all_jobs: list[dict[str, Any]],
    all_matches: list[dict[str, Any]],
    applications: list[dict[str, Any]],
    recent_events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Compute comprehensive telemetry across discovery, eligibility, decided outcomes,
    ATS vendor monocultures, acquisition channels, rejection blockers, and score calibration.
    """
    total_discovered = len(all_jobs)
    eligible_jobs = [m for m in all_matches if m.get("eligible")]
    total_eligible = len(eligible_jobs)
    jobs_by_id = {j.get("id"): j for j in all_jobs if j.get("id") is not None}

    # 1. Stage Counts
    saved_count = sum(1 for a in applications if a.get("status") in ("saved", "preparing"))
    applied_count = sum(1 for a in applications if a.get("status") not in ("saved", "preparing", "discovered", "eligible"))
    recruiter_contact_count = sum(1 for a in applications if a.get("status") in (
        "recruiter_viewed", "recruiter_contacted", "screening", "interview_1", "interview_2", "final_round", "offer", "rejected"
    ))
    screening_count = sum(1 for a in applications if a.get("status") in (
        "screening", "interview_1", "interview_2", "final_round", "offer"
    ))
    interview_count = sum(1 for a in applications if a.get("status") in (
        "interview_1", "interview_2", "final_round", "offer"
    ))
    final_round_count = sum(1 for a in applications if a.get("status") in ("final_round", "offer"))
    offer_count = sum(1 for a in applications if a.get("status") == "offer")
    rejected_count = sum(1 for a in applications if a.get("status") in ("rejected", "closed", "no_response"))

    # 2. Conversion & Decided Rates
    eligibility_rate = round((total_eligible / max(1, total_discovered)) * 100, 1)
    application_rate = round((applied_count / max(1, total_eligible)) * 100, 1)
    response_rate = round((recruiter_contact_count / max(1, applied_count)) * 100, 1)
    interview_rate = round((interview_count / max(1, applied_count)) * 100, 1)
    offer_rate = round((offer_count / max(1, applied_count)) * 100, 1)

    calibration = calculate_outcome_calibration(all_matches, applications)

    # 3. Granular Status Breakdown
    status_counts: dict[str, int] = {st: 0 for st in APPLICATION_STATUSES}
    for a in applications:
        st = (a.get("status") or "saved").lower()
        if st in status_counts:
            status_counts[st] += 1
        else:
            status_counts["saved"] += 1

    # 4. Source-Wise Performance Matrix
    source_stats: dict[str, dict[str, int]] = defaultdict(lambda: {
        "discovered": 0, "eligible": 0, "applied": 0, "responses": 0, "interviews": 0, "offers": 0,
    })
    for j in all_jobs:
        source_stats[j.get("source") or "other"]["discovered"] += 1
    for m in eligible_jobs:
        source_stats[m.get("source") or "other"]["eligible"] += 1
    for a in applications:
        src = a.get("source") or "other"
        st = (a.get("status") or "").lower()
        if st not in ("saved", "preparing", "discovered", "eligible"):
            source_stats[src]["applied"] += 1
        if st in ("recruiter_viewed", "recruiter_contacted", "screening", "interview_1", "interview_2", "final_round", "offer", "rejected"):
            source_stats[src]["responses"] += 1
        if st in ("screening", "interview_1", "interview_2", "final_round", "offer"):
            source_stats[src]["interviews"] += 1
        if st == "offer":
            source_stats[src]["offers"] += 1

    source_performance = []
    for src, st in sorted(source_stats.items(), key=lambda x: (x[1]["discovered"], x[1]["eligible"]), reverse=True):
        app_cnt = st["applied"]
        resp_cnt = st["responses"]
        source_performance.append({
            "source": src,
            "discovered": st["discovered"],
            "eligible": st["eligible"],
            "applied": app_cnt,
            "responses": resp_cnt,
            "interviews": st["interviews"],
            "offers": st["offers"],
            "conversion_rate": round((resp_cnt / max(1, app_cnt)) * 100, 1) if app_cnt > 0 else 0.0,
        })

    # 5. ATS Vendor & Acquisition Channel ('via') Yield (career-ops patterns.md)
    vendor_stats: dict[str, dict[str, int]] = defaultdict(lambda: {"discovered": 0, "eligible": 0, "applied": 0, "decided": 0, "positives": 0, "rejected": 0})
    via_stats: dict[str, dict[str, int]] = defaultdict(lambda: {"discovered": 0, "eligible": 0, "applied": 0, "decided": 0, "positives": 0, "rejected": 0})

    for j in all_jobs:
        vendor = j.get("ats_vendor") or detect_ats_vendor(str(j.get("application_url") or j.get("url") or ""), str(j.get("source") or ""))
        via = j.get("via_channel") or detect_via_channel(j)
        vendor_stats[vendor]["discovered"] += 1
        via_stats[via]["discovered"] += 1

    for m in eligible_jobs:
        j = jobs_by_id.get(m.get("job_id")) or m
        vendor = j.get("ats_vendor") or detect_ats_vendor(str(j.get("application_url") or j.get("url") or ""), str(j.get("source") or ""))
        via = j.get("via_channel") or detect_via_channel(j)
        vendor_stats[vendor]["eligible"] += 1
        via_stats[via]["eligible"] += 1

    for a in applications:
        st = (a.get("status") or "").lower()
        if st in PRE_SUBMIT_STATUSES:
            continue
        j = jobs_by_id.get(a.get("job_id")) or a
        vendor = j.get("ats_vendor") or detect_ats_vendor(str(j.get("application_url") or j.get("url") or ""), str(j.get("source") or ""))
        via = (a.get("via") or "").strip() or j.get("via_channel") or detect_via_channel(j)
        for bucket in (vendor_stats[vendor], via_stats[via]):
            bucket["applied"] += 1
            if st in POSITIVE_OUTCOME_STATUSES:
                bucket["decided"] += 1
                bucket["positives"] += 1
            elif st in NEGATIVE_OUTCOME_STATUSES:
                bucket["decided"] += 1
                bucket["rejected"] += 1

    vendor_analysis = [
        {
            "vendor": vendor,
            **vdata,
            "decided_rate": round((vdata["positives"] / vdata["decided"]) * 100.0, 1) if vdata["decided"] > 0 else 0.0,
            "monoculture_alert": vdata["rejected"] >= 4 and vdata["positives"] == 0,
        }
        for vendor, vdata in sorted(vendor_stats.items(), key=lambda x: (x[1]["applied"], x[1]["discovered"]), reverse=True)
    ]

    via_channel_analysis = [
        {
            "channel": chan,
            **cdata,
            "decided_rate": round((cdata["positives"] / cdata["decided"]) * 100.0, 1) if cdata["decided"] > 0 else 0.0,
        }
        for chan, cdata in sorted(via_stats.items(), key=lambda x: (x[1]["applied"], x[1]["discovered"]), reverse=True)
    ]

    # 6. Top Blockers & Missing Tech Stack Gaps
    blocker_counts: Counter[str] = Counter()
    for a in applications:
        br = (a.get("blocker_reason") or "").strip()
        if br:
            blocker_counts[br] += 1
    blocker_analysis = [{"blocker": k, "count": v} for k, v in blocker_counts.most_common(8)]

    gap_counts: Counter[str] = Counter()
    for m in eligible_jobs:
        for sk in (m.get("missing_skills") or []):
            gap_counts[sk] += 1
    tech_stack_gaps = [{"skill": k, "count": v} for k, v in gap_counts.most_common(10)]

    # 7. Role Category Performance
    def classify_role(title: str) -> str:
        t = (title or "").lower()
        if "java" in t or "spring" in t:
            return "Java Developer"
        if "backend" in t:
            return "Backend Engineer"
        if "full stack" in t or "fullstack" in t:
            return "Full Stack Engineer"
        if "frontend" in t or "react" in t:
            return "Frontend Engineer"
        if "devops" in t or "sre" in t or "cloud" in t:
            return "DevOps / SRE"
        if "data" in t or "ai" in t or "ml" in t:
            return "Data / AI / ML"
        return "Software Engineer"

    role_stats: dict[str, dict[str, int]] = defaultdict(lambda: {"discovered": 0, "eligible": 0, "applied": 0, "interviews": 0, "offers": 0})
    for j in all_jobs:
        role_stats[classify_role(j.get("title", ""))]["discovered"] += 1
    for m in eligible_jobs:
        role_stats[classify_role(m.get("title", ""))]["eligible"] += 1
    for a in applications:
        r = classify_role(a.get("title", ""))
        st = (a.get("status") or "").lower()
        if st not in ("saved", "preparing"):
            role_stats[r]["applied"] += 1
        if st in ("screening", "interview_1", "interview_2", "final_round", "offer"):
            role_stats[r]["interviews"] += 1
        if st == "offer":
            role_stats[r]["offers"] += 1

    role_performance = [
        {
            "role": role,
            "discovered": data["discovered"],
            "eligible": data["eligible"],
            "applied": data["applied"],
            "interviews": data["interviews"],
            "offers": data["offers"],
            "eligibility_rate": round((data["eligible"] / max(1, data["discovered"])) * 100, 1),
        }
        for role, data in sorted(role_stats.items(), key=lambda x: x[1]["discovered"], reverse=True)
    ]

    # 8. Overdue Follow-ups
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    overdue_followups = []
    for a in applications:
        f_date = a.get("next_followup_date")
        st = (a.get("status") or "").lower()
        if f_date and f_date <= today_str and st not in ("offer", "rejected", "closed", "withdrawn"):
            overdue_followups.append({
                "job_id": a.get("job_id"),
                "title": a.get("title", "Software Engineer"),
                "company": a.get("company", "Company"),
                "status": a.get("status", "applied"),
                "next_followup_date": f_date,
                "notes": a.get("notes", ""),
                "days_overdue": (datetime.now(timezone.utc).date() - datetime.strptime(f_date, "%Y-%m-%d").date()).days,
            })
    overdue_followups.sort(key=lambda x: x["days_overdue"], reverse=True)

    stages = {
        "discovered": total_discovered,
        "eligible": total_eligible,
        "saved": saved_count,
        "applied": applied_count,
        "recruiter_contact": recruiter_contact_count,
        "screening": screening_count,
        "interview": interview_count,
        "final_round": final_round_count,
        "offer": offer_count,
        "rejected": rejected_count,
        "decided": calibration["decided_total"],
        "in_flight": calibration["in_flight_total"],
    }
    rates = {
        "eligibility_rate": eligibility_rate,
        "application_rate": application_rate,
        "response_rate": response_rate,
        "interview_rate": interview_rate,
        "offer_rate": offer_rate,
        "conversion_rate": calibration["overall_conversion_rate"],
        "decided_rate": calibration["overall_decided_rate"],
    }

    return {
        "funnel_stages": stages,
        "conversion_rates": rates,
        "counts": stages,
        "rates": rates,
        "status_counts": status_counts,
        "source_performance": source_performance,
        "vendor_analysis": vendor_analysis,
        "via_channel_analysis": via_channel_analysis,
        "blocker_analysis": blocker_analysis,
        "tech_stack_gaps": tech_stack_gaps,
        "score_calibration": calibration,
        "role_performance": role_performance,
        "overdue_followups": overdue_followups,
        "overdue_count": len(overdue_followups),
        "recent_activity": recent_events or [],
    }
