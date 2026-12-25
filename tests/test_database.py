import os
import sqlite3
import pytest
from app.config import settings
from app.database import (
    init_db,
    get_conn,
    migrate_schema,
    save_candidate,
    update_candidate,
    get_candidate,
    get_search_config,
    save_search_config,
    upsert_job,
    list_jobs,
    get_job,
    find_job_by_dedup_key,
    list_sources,
    set_source_enabled,
    update_source_status,
    record_source_run,
    list_source_runs,
    upsert_match,
    list_matches,
    upsert_application,
    list_applications,
    get_application_events,
    add_notification,
    list_notifications,
    mark_notification_read,
)


def test_database_init_and_tables():
    with get_conn() as conn:
        cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {row["name"] for row in cursor.fetchall()}
        
    expected_tables = {
        "candidate_profiles",
        "search_configs",
        "jobs",
        "job_sources",
        "source_runs",
        "matches",
        "applications",
        "application_events",
        "tailored_resumes",
        "notifications",
        "skill_aliases",
    }
    assert expected_tables.issubset(tables)


def test_migration_from_v1_to_v2():
    test_db_path = "/tmp/job_agent_migration_test.db"
    try:
        os.remove(test_db_path)
    except FileNotFoundError:
        pass

    # Create old v1 schema
    conn = sqlite3.connect(test_db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE candidate_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL DEFAULT '',
            total_experience REAL NOT NULL DEFAULT 0,
            skills_json TEXT NOT NULL DEFAULT '[]',
            skill_experience_json TEXT NOT NULL DEFAULT '{}',
            source_text TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            external_id TEXT UNIQUE,
            title TEXT NOT NULL,
            company TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL DEFAULT '',
            url TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'manual',
            posted_at TEXT,
            experience_text TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL,
            raw_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO candidate_profiles (name, email, total_experience) VALUES ('Old Candidate', 'old@example.com', 3.5);
        INSERT INTO jobs (external_id, title, company, description) VALUES ('v1-job', 'Engineer', 'Legacy Corp', 'Java JD');
    """)
    conn.commit()

    # Run migration function on existing connection
    migrate_schema(conn)

    # Verify existing data is intact
    cand = conn.execute("SELECT * FROM candidate_profiles WHERE email='old@example.com'").fetchone()
    assert cand is not None
    assert cand["name"] == "Old Candidate"
    assert cand["phone"] == ""  # New column present with default

    job = conn.execute("SELECT * FROM jobs WHERE external_id='v1-job'").fetchone()
    assert job is not None
    assert job["company"] == "Legacy Corp"
    assert job["work_mode"] == "any"  # New column present with default

    conn.close()
    try:
        os.remove(test_db_path)
    except FileNotFoundError:
        pass


def test_candidate_profile_crud():
    profile = {
        "name": "Jordan Dev",
        "email": "jordan@example.com",
        "phone": "+1-555-0100",
        "total_experience": 5.0,
        "skills": ["Python", "FastAPI", "PostgreSQL"],
        "skill_categories": {"Languages": ["Python"], "Frameworks": ["FastAPI"]},
        "skill_experience": {"Python": 5.0, "FastAPI": 3.0},
        "education": [{"degree": "B.S. CS", "year": "2020"}],
        "projects": [{"title": "Agent System", "technologies": ["Python"]}],
        "target_roles": ["Backend Engineer"],
        "target_locations": ["Remote"],
        "preferences": {"work_modes": ["remote"]},
        "source_text": "Sample resume content",
    }
    cand_id = save_candidate(profile)
    assert cand_id > 0

    retrieved = get_candidate()
    assert retrieved is not None
    assert retrieved["name"] == "Jordan Dev"
    assert retrieved["phone"] == "+1-555-0100"
    assert retrieved["skills"] == ["Python", "FastAPI", "PostgreSQL"]
    assert retrieved["skill_experience"]["Python"] == 5.0

    # Update candidate
    profile["name"] = "Jordan Developer Pro"
    update_candidate(profile)
    updated = get_candidate()
    assert updated["name"] == "Jordan Developer Pro"


def test_search_config_crud():
    cfg = get_search_config()
    assert cfg is not None
    assert "target_roles" in cfg

    new_cfg = {
        "target_roles": ["Lead Engineer", "Senior Backend Developer"],
        "target_locations": ["Hyderabad", "Remote"],
        "experience_min": 4.0,
        "experience_max": 8.0,
        "employment_types": ["full-time"],
        "work_modes": ["remote", "hybrid"],
        "freshness": "7d",
        "target_companies": ["Google", "Stripe"],
        "excluded_companies": ["BadCo"],
        "min_salary": 150000.0,
        "enabled_sources": ["naukri", "linkedin"],
        "require_experience": True,
        "min_skill_match": 2,
    }
    save_search_config(new_cfg)
    saved = get_search_config()
    assert saved["target_roles"] == ["Lead Engineer", "Senior Backend Developer"]
    assert saved["experience_min"] == 4.0
    assert saved["min_skill_match"] == 2
    assert "Google" in saved["target_companies"]


def test_job_and_dedup_crud():
    job_data = {
        "external_id": "test-job-101",
        "dedup_key": "acme:backendengineer:remote",
        "title": "Backend Engineer",
        "company": "Acme Inc",
        "location": "Remote",
        "work_mode": "remote",
        "employment_type": "full-time",
        "url": "https://example.com/job/101",
        "application_url": "https://example.com/job/101/apply",
        "source": "company_careers",
        "posted_at": "2026-09-01",
        "experience_text": "3-5 years",
        "description": "Looking for Java and AWS engineer",
        "salary": "$140,000",
        "skills": ["Java", "AWS"],
        "raw": {"key": "value"},
    }
    job_id = upsert_job(job_data)
    assert job_id > 0

    fetched = get_job(job_id)
    assert fetched is not None
    assert fetched["title"] == "Backend Engineer"
    assert fetched["company"] == "Acme Inc"
    assert fetched["dedup_key"] == "acme:backendengineer:remote"

    by_dedup = find_job_by_dedup_key("acme:backendengineer:remote")
    assert by_dedup is not None
    assert by_dedup["id"] == job_id


def test_sources_and_runs_crud():
    sources = list_sources()
    assert len(sources) >= 5
    source_names = [s["name"] for s in sources]
    assert "naukri" in source_names
    assert "linkedin" in source_names

    set_source_enabled("naukri", False)
    sources_after = list_sources()
    naukri = next(s for s in sources_after if s["name"] == "naukri")
    assert naukri["enabled"] == 0

    update_source_status("naukri", success=True, items_found=15)
    sources_updated = list_sources()
    naukri_up = next(s for s in sources_updated if s["name"] == "naukri")
    assert naukri_up["items_found"] >= 15

    run_id = record_source_run(
        source_name="naukri",
        status="success",
        found=15,
        saved=15,
        failed=0,
        duration_ms=450,
    )
    assert run_id > 0
    runs = list_source_runs()
    assert len(runs) >= 1
    assert runs[0]["source_name"] == "naukri"


def test_matches_and_applications_crud():
    # Setup candidate & job
    cand_id = save_candidate({"name": "Test User", "skills": ["Java"]})
    job_id = upsert_job({"external_id": "match-job-1", "title": "Java Role", "description": "Java experience"})

    # Upsert match
    match_result = {
        "eligible": True,
        "score": 92.5,
        "decision": "apply",
        "reasons": ["Skill gate passed", "Experience gate passed"],
        "matched_skills": ["Java"],
        "missing_skills": [],
        "score_breakdown": {"skill_coverage": 35.0, "experience_fit": 15.0},
    }
    upsert_match(cand_id, job_id, match_result)
    matches = list_matches(cand_id)
    assert len(matches) == 1
    assert matches[0]["eligible"] == 1
    assert matches[0]["score"] == 92.5

    # Upsert application
    app_data = {
        "status": "applied",
        "notes": "Submitted through portal",
        "applied_at": "2026-09-02T10:00:00Z",
        "next_followup_date": "2026-09-09",
    }
    upsert_application(job_id, app_data)
    apps = list_applications()
    assert len(apps) == 1
    assert apps[0]["status"] == "applied"
    assert apps[0]["next_followup_date"] == "2026-09-09"

    # Check event logging
    events = get_application_events(apps[0]["id"])
    assert len(events) >= 1


def test_notifications_crud():
    notif_id = add_notification(
        title="New Match",
        message="High scoring job available",
        type_="match",
    )
    assert notif_id > 0

    all_notifs = list_notifications()
    assert len(all_notifs) >= 1
    assert all_notifs[0]["read"] == 0

    mark_notification_read(notif_id)
    unread = list_notifications(unread_only=True)
    assert not any(n["id"] == notif_id for n in unread)
