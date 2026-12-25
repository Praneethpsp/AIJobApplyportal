from datetime import datetime, timedelta
import pytest
from app.lifecycle import detect_quiet_applications, draft_followup_note, sweep_stale_applications


@pytest.fixture
def sample_applications():
    now = datetime.now()
    d12_ago = (now - timedelta(days=12)).isoformat()
    d4_ago = (now - timedelta(days=4)).isoformat()
    d65_ago = (now - timedelta(days=65)).isoformat()

    return [
        {
            "id": 1,
            "job_id": 101,
            "company": "Swiggy",
            "title": "Backend SDE-2",
            "status": "applied",
            "applied_at": d12_ago,
            "updated_at": d12_ago,
            "location": "Bangalore",
            "recruiter_name": "Priya Sharma",
            "recruiter_email": "priya.sharma@swiggy.example",
        },
        {
            "id": 2,
            "job_id": 102,
            "company": "Zomato",
            "title": "Senior Software Engineer",
            "status": "applied",
            "applied_at": d4_ago,
            "updated_at": d4_ago,
            "location": "Gurgaon",
        },
        {
            "id": 3,
            "job_id": 103,
            "company": "Flipkart",
            "title": "Software Engineer II",
            "status": "applied",
            "applied_at": d65_ago,
            "updated_at": d65_ago,
            "location": "Bangalore",
        },
        {
            "id": 4,
            "job_id": 104,
            "company": "Ola",
            "title": "Lead Engineer",
            "status": "rejected",
            "applied_at": d65_ago,
            "updated_at": d65_ago,
        },
    ]


def test_detect_quiet_applications(sample_applications):
    quiet = detect_quiet_applications(sample_applications, quiet_days_threshold=10)
    # Swiggy (12 days) and Flipkart (65 days) are quiet. Zomato is 4 days (not quiet). Ola is rejected (terminal).
    assert len(quiet) == 2
    companies = [q["company"] for q in quiet]
    assert "Swiggy" in companies
    assert "Flipkart" in companies
    assert "Zomato" not in companies
    assert "Ola" not in companies


def test_draft_followup_note_formats(sample_applications):
    app = sample_applications[0]
    candidate = {"name": "Alex Developer", "email": "alex@example.com"}

    drafts = draft_followup_note(app, candidate, channel="all")

    assert "email" in drafts
    assert "linkedin" in drafts
    assert "portal" in drafts

    email_note = drafts["email"]
    assert "Priya Sharma" in email_note["subject"] or "Swiggy" in email_note["subject"]
    assert "Alex Developer" in email_note["body"]
    assert "polite" in email_note["tone"] or "Polite" in email_note["tone"]

    linkedin_note = drafts["linkedin"]
    assert len(linkedin_note["body"]) <= 400  # Within LinkedIn connection note bounds


def test_sweep_stale_applications(sample_applications):
    stale = sweep_stale_applications(sample_applications, stale_days_threshold=60)
    # Only Flipkart is applied and >= 60 days quiet
    assert len(stale) == 1
    assert stale[0]["company"] == "Flipkart"
    assert stale[0]["days_quiet"] >= 60
