from __future__ import annotations

from typing import Any

# Supported application lifecycle statuses per Section 26
APPLICATION_STATUSES = [
    "discovered",
    "eligible",
    "saved",
    "preparing",
    "applied",
    "recruiter_viewed",
    "recruiter_contacted",
    "screening",
    "interview_1",
    "interview_2",
    "final_round",
    "offer",
    "rejected",
    "withdrawn",
    "closed",
    "no_response",
]


def normalize_status(status: str) -> str:
    return str(status).strip().lower()


def validate_status(status: str) -> bool:
    return normalize_status(status) in APPLICATION_STATUSES


def calculate_funnel_metrics(
    total_discovered: int,
    eligible_count: int,
    applications: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    Calculate full recruitment funnel metrics and conversion rates.
    """
    applied_count = sum(1 for a in applications if a.get("status") not in ["saved", "discovered", "eligible", "preparing"])
    response_count = sum(1 for a in applications if a.get("status") in [
        "recruiter_viewed", "recruiter_contacted", "screening", "interview_1", "interview_2", "final_round", "offer", "rejected"
    ])
    interview_count = sum(1 for a in applications if a.get("status") in ["screening", "interview_1", "interview_2", "final_round", "offer"])
    final_round_count = sum(1 for a in applications if a.get("status") in ["final_round", "offer"])
    offer_count = sum(1 for a in applications if a.get("status") == "offer")

    # Rates
    eligibility_rate = round((eligible_count / max(1, total_discovered)) * 100, 1)
    application_rate = round((applied_count / max(1, eligible_count)) * 100, 1)
    response_rate = round((response_count / max(1, applied_count)) * 100, 1)
    interview_rate = round((interview_count / max(1, applied_count)) * 100, 1)
    offer_rate = round((offer_count / max(1, applied_count)) * 100, 1)

    # Status breakdown
    status_counts: dict[str, int] = {st: 0 for st in APPLICATION_STATUSES}
    for a in applications:
        st = a.get("status", "saved")
        if st in status_counts:
            status_counts[st] += 1

    return {
        "funnel": {
            "discovered": total_discovered,
            "eligible": eligible_count,
            "applied": applied_count,
            "responses": response_count,
            "interviews": interview_count,
            "final_rounds": final_round_count,
            "offers": offer_count,
        },
        "rates": {
            "eligibility_rate": eligibility_rate,
            "application_rate": application_rate,
            "response_rate": response_rate,
            "interview_rate": interview_rate,
            "offer_rate": offer_rate,
        },
        "status_counts": status_counts,
    }
