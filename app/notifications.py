"""
Notification management and daily digest system.
Handles in-app notification creation, unread tracking, follow-up alerts,
strong match alerts, and daily digest generation.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone, timedelta
from typing import Any

from .config import settings
from .database import (
    add_notification,
    clear_all_notifications as db_clear_all_notifications,
    delete_notification as db_delete_notification,
    get_candidate,
    get_search_config,
    list_applications,
    list_jobs,
    list_matches,
    list_notifications as db_list_notifications,
    mark_all_notifications_read as db_mark_all_read,
    mark_notification_read as db_mark_read,
)

logger = logging.getLogger(__name__)


def create_notification(
    title: str,
    message: str,
    type_: str = "info",
    job_id: int | None = None,
    app_id: int | None = None,
    candidate_id: int | None = None,
) -> int:
    """Create a persistent notification record in SQLite."""
    return add_notification(title, message, type_, job_id, app_id, candidate_id=candidate_id)


def get_notifications(unread_only: bool = False, limit: int = 50, candidate_id: int | None = None) -> list[dict[str, Any]]:
    """Retrieve notifications, optionally filtered to unread only."""
    return db_list_notifications(unread_only=unread_only, limit=limit, candidate_id=candidate_id)


def mark_as_read(notification_id: int) -> None:
    """Mark a specific notification as read."""
    db_mark_read(notification_id)


def mark_all_as_read(candidate_id: int | None = None) -> None:
    """Mark all notifications as read."""
    db_mark_all_read(candidate_id=candidate_id)


def delete_notification(notification_id: int) -> None:
    """Delete a notification permanently."""
    db_delete_notification(notification_id)


def clear_all_notifications(candidate_id: int | None = None) -> None:
    """Delete all notifications permanently."""
    db_clear_all_notifications(candidate_id=candidate_id)


def check_and_notify_followups(candidate_id: int | None = None) -> list[dict[str, Any]]:
    """
    Scan all active applications and create notifications for follow-ups due today or overdue.
    Prevents duplicate notifications for the same job on the same day.
    """
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    existing_notifications = db_list_notifications(unread_only=False, limit=100, candidate_id=candidate_id)
    created: list[dict[str, Any]] = []

    apps = list_applications(candidate_id=candidate_id)
    for app in apps:
        f_date = app.get("next_followup_date")
        st = (app.get("status") or "").lower()
        if not f_date or st in ("offer", "rejected", "closed", "withdrawn"):
            continue

        job_id = app.get("job_id")
        title = app.get("title", "Role")
        company = app.get("company", "Company")

        # Check if already notified today for this job and type
        already_notified = any(
            n.get("job_id") == job_id
            and n.get("created_at", "").startswith(today_str)
            and ("Follow-up" in n.get("title", ""))
            for n in existing_notifications
        )
        if already_notified:
            continue

        if f_date == today_str:
            notif_id = create_notification(
                title=f"Follow-up Due Today: {title} at {company}",
                message=f"Scheduled follow-up reminder for today ({f_date}). Notes: {app.get('notes', 'None')}",
                type_="followup",
                job_id=job_id,
                candidate_id=candidate_id,
            )
            created.append({"id": notif_id, "title": title, "type": "today"})
        elif f_date < today_str:
            days_overdue = (datetime.now(timezone.utc).date() - datetime.strptime(f_date, "%Y-%m-%d").date()).days
            notif_id = create_notification(
                title=f"Overdue Follow-up ({days_overdue}d): {title} at {company}",
                message=f"Follow-up was scheduled for {f_date} and is now overdue. Review notes and outreach.",
                type_="overdue",
                job_id=job_id,
                candidate_id=candidate_id,
            )
            created.append({"id": notif_id, "title": title, "type": "overdue"})

    return created


def generate_daily_digest(candidate_id: int | None = None) -> dict[str, Any]:
    """
    Compile a comprehensive 24-hour job search and pipeline digest.
    Creates a digest notification and returns the summary telemetry.
    """
    now = datetime.now(timezone.utc)
    today_str = now.strftime("%Y-%m-%d")

    candidate = get_candidate(candidate_id) if candidate_id is not None else get_candidate()
    cand_id = int(candidate["id"]) if candidate else 1
    all_jobs = list_jobs(limit=None, include_description=False, max_age_days=settings.max_display_job_age_days)
    matches = list_matches(cand_id, eligible_only=True, include_description=False, max_age_days=settings.max_display_job_age_days)
    cfg = get_search_config(candidate_id=cand_id)
    raw_hide = cfg.get("hide_below_lpa")
    try:
        hide_below = float(raw_hide) if raw_hide is not None and str(raw_hide).strip() != "" and float(raw_hide) > 0 else None
    except (ValueError, TypeError):
        hide_below = None
    if hide_below:
        from .salary_estimator import passes_hide_below_lpa

        all_jobs = [j for j in all_jobs if passes_hide_below_lpa(j, candidate, hide_below)]
        matches = [m for m in matches if passes_hide_below_lpa(m, candidate, hide_below)]
    apps = list_applications(candidate_id=cand_id)

    # Recent eligible matches in the last 24h or highest scoring
    strong_matches = [m for m in matches if m.get("score", 0) >= 80.0]
    
    # Follow-ups due
    overdue_apps = [
        a for a in apps 
        if a.get("next_followup_date") and a.get("next_followup_date") <= today_str
        and (a.get("status") or "").lower() not in ("offer", "rejected", "closed", "withdrawn")
    ]

    active_applications = [
        a for a in apps
        if (a.get("status") or "").lower() not in ("saved", "discovered", "rejected", "closed", "withdrawn")
    ]

    digest_summary = {
        "generated_at": now.isoformat(),
        "date": today_str,
        "total_jobs_tracked": len(all_jobs),
        "total_eligible_matches": len(matches),
        "strong_matches_count": len(strong_matches),
        "top_matches": [
            {
                "job_id": m.get("job_id"),
                "title": m.get("title"),
                "company": m.get("company"),
                "score": round(m.get("score", 0), 1),
                "source": m.get("source"),
            }
            for m in strong_matches[:5]
        ],
        "active_applications_count": len(active_applications),
        "overdue_followups_count": len(overdue_apps),
    }

    # Create digest notification
    summary_text = (
        f"Daily Job Search Briefing for {today_str}: "
        f"{len(matches)} strictly eligible matches active, "
        f"{len(strong_matches)} strong matches (80%+ score). "
        f"{len(active_applications)} applications in flight with {len(overdue_apps)} follow-ups pending."
    )

    notif_id = create_notification(
        title=f"Daily Job Search Digest — {today_str}",
        message=summary_text,
        type_="digest",
        candidate_id=cand_id,
    )
    digest_summary["notification_id"] = notif_id

    logger.info(f"Daily digest generated: {digest_summary}")
    return digest_summary
