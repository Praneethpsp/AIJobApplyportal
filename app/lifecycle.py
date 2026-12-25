from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def calculate_days_quiet(applied_at_str: str | None, last_event_str: str | None = None) -> int:
    """Calculates number of days since the application or last recorded event."""
    target_str = last_event_str or applied_at_str
    if not target_str:
        return 0
    try:
        # Handles ISO format and standard 'YYYY-MM-DD HH:MM:SS'
        clean_str = target_str.replace("Z", "+00:00")
        if "T" in clean_str:
            dt = datetime.fromisoformat(clean_str)
        else:
            dt = datetime.strptime(clean_str.split(".")[0], "%Y-%m-%d %H:%M:%S")
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        return max(0, (now - dt).days)
    except Exception:
        return 0


def detect_quiet_applications(
    applications: list[dict[str, Any]],
    threshold_days: int = 10,
    **kwargs: Any,
) -> list[dict[str, Any]]:
    """
    Identifies active applications (applied, screening, interview) that have been
    quiet for >= threshold_days and have fewer than 2 logged follow-ups.
    """
    eff_threshold = kwargs.get("quiet_days_threshold", threshold_days)
    quiet_apps = []
    active_statuses = {"applied", "screening", "interview_1", "interview_2", "technical", "interview"}

    for app in applications:
        status = (app.get("status") or "").lower()
        if status not in active_statuses:
            continue

        days_quiet = calculate_days_quiet(app.get("applied_at"), app.get("updated_at"))
        followup_count = app.get("followup_count", 0)

        # Check notes for 'followed up' markers
        notes = app.get("notes") or ""
        logged_markers = notes.lower().count("followed up")
        total_followups = max(followup_count, logged_markers)

        if days_quiet >= eff_threshold and total_followups < 2:
            quiet_apps.append({
                **app,
                "days_quiet": days_quiet,
                "followups_sent": total_followups,
                "urgency": "High" if days_quiet >= 18 else "Moderate",
            })

    quiet_apps.sort(key=lambda x: x["days_quiet"], reverse=True)
    return quiet_apps


def draft_followup_note(
    application: dict[str, Any],
    candidate: dict[str, Any] | None = None,
    channel: str = "email",
) -> dict[str, Any]:
    """
    Drafts a polite, professional, concise (60-120 words) follow-up note.
    Supports email, linkedin, portal, or 'all' channels.
    """
    company = application.get("company", "the team")
    role = application.get("title") or application.get("role", "Software Engineer")
    recruiter = application.get("company_contact") or application.get("recruiter_name") or "Hiring Team"
    cand_name = candidate.get("name", "Applicant") if candidate else "Applicant"
    cand_phone = candidate.get("phone", "") if candidate else ""
    cand_email = candidate.get("email", "") if candidate else ""

    greeting = f"Dear {recruiter}," if recruiter != "Hiring Team" else "Dear Hiring Team,"

    # Build individual notes
    linkedin_body = (
        f"Hi {recruiter.split()[0] if recruiter != 'Hiring Team' else 'there'},\n\n"
        f"I hope you're having a productive week! I recently applied for the {role} role at {company} and wanted "
        f"to briefly reiterate my strong interest. Given my background with enterprise systems and scalable architecture, "
        f"I'm eager to contribute to your team. Could you share a quick update on your hiring timeline?\n\n"
        f"Thank you for your time and consideration!\n\nBest,\n{cand_name}"
    )
    linkedin_note = {
        "channel": "linkedin",
        "subject": "",
        "body": linkedin_body,
        "word_count": str(len(linkedin_body.split())),
        "tone": "Polite & Professional",
    }

    portal_body = (
        f"Hello {company} Hiring Team,\n\n"
        f"I am writing to check in on the status of my application for the {role} position. "
        f"I remain very interested in the opportunity to contribute my technical background in scalable software development "
        f"to your engineering organization. Please let me know if any additional information or portfolio samples would be helpful.\n\n"
        f"Best regards,\n{cand_name}"
    )
    portal_note = {
        "channel": "portal",
        "subject": "",
        "body": portal_body,
        "word_count": str(len(portal_body.split())),
        "tone": "Polite & Professional",
    }

    email_subject = f"Following Up: Application for {role} at {company} – {cand_name}"
    email_body = (
        f"{greeting}\n\n"
        f"I hope this note finds you well.\n\n"
        f"I am writing to follow up on my application submitted for the {role} role at {company}. "
        f"I remain very enthusiastic about the opportunity to bring my hands-on experience in scalable architecture, "
        f"resilient API development, and software engineering to your team.\n\n"
        f"Could you kindly let me know if you have an update regarding the review timeline or next steps in the process? "
        f"I would be glad to provide any supplementary details or code references if helpful.\n\n"
        f"Thank you very much for your time and consideration.\n\n"
        f"Warm regards,\n{cand_name}\n{cand_email} | {cand_phone}".strip()
    )
    email_note = {
        "channel": "email",
        "subject": email_subject,
        "body": email_body,
        "word_count": str(len(email_body.split())),
        "tone": "Polite & Professional",
    }

    if channel.lower() == "linkedin":
        return linkedin_note
    if channel.lower() == "portal":
        return portal_note
    if channel.lower() in ("all", "all_formats"):
        return {
            "email": email_note,
            "linkedin": linkedin_note,
            "portal": portal_note,
        }

    return email_note


def sweep_stale_applications(
    applications: list[dict[str, Any]],
    threshold_days: int = 60,
    **kwargs: Any,
) -> list[dict[str, Any]]:
    """
    Identifies open applications that have remained quiet for >= threshold_days
    and qualify for batch archiving to 'no_response'.
    """
    eff_threshold = kwargs.get("stale_days_threshold", threshold_days)
    stale = []
    open_statuses = {"applied", "screening", "interview_1", "interview_2", "technical", "interview"}

    for app in applications:
        status = (app.get("status") or "").lower()
        if status in open_statuses:
            days_quiet = calculate_days_quiet(app.get("applied_at"), app.get("updated_at"))
            if days_quiet >= eff_threshold:
                stale.append({
                    "id": app.get("id"),
                    "job_id": app.get("job_id"),
                    "company": app.get("company"),
                    "title": app.get("title") or app.get("role"),
                    "applied_at": app.get("applied_at"),
                    "current_status": status,
                    "proposed_status": "no_response",
                    "days_quiet": days_quiet,
                })

    stale.sort(key=lambda x: x["days_quiet"], reverse=True)
    return stale
