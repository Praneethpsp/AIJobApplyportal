from __future__ import annotations

import json
from fastapi.testclient import TestClient
from app.main import app
from app.database import (
    upsert_job,
    upsert_match,
    exclude_match,
    restore_match,
    list_matches,
    list_excluded_matches,
    create_candidate,
    get_conn,
)

client = TestClient(app)


def test_exclude_and_restore_match():
    # 1. Create a candidate
    cand_id = create_candidate({
        "name": "Exclude Test Candidate",
        "email": "exclude_test@example.com",
        "skills": ["Python", "FastAPI"],
        "total_experience": 4.0,
    })

    # 2. Insert a job
    with get_conn() as conn:
        cursor = conn.execute(
            """
            INSERT INTO jobs (title, company, location, experience_text, jd_status, description, source, is_deleted)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                "Senior Python Developer",
                "Acme Corp",
                "Bangalore",
                "3-5 years",
                "fetched",
                "Looking for a Python and FastAPI engineer with 4 years exp.",
                "linkedin",
            ),
        )
        job_id = cursor.lastrowid

    # 3. Initially match the candidate
    match_result = {
        "eligible": True,
        "score": 90.0,
        "decision": "apply",
        "reasons": ["Skill match passed", "Experience in range"],
        "matched_skills": ["Python", "FastAPI"],
        "missing_skills": [],
        "score_breakdown": {"skill": 50, "experience": 40},
    }
    upsert_match(cand_id, job_id, match_result)

    # Verify job appears in eligible matches
    matches = list_matches(cand_id, eligible_only=True)
    assert any(m["job_id"] == job_id for m in matches)

    # 4. Exclude the match using 'No longer exists / Not relevant'
    exclude_match(cand_id, job_id, reason="No longer exists / Not relevant")

    # Verify job is excluded from eligible matches
    matches_after_exclude = list_matches(cand_id, eligible_only=True)
    assert not any(m["job_id"] == job_id for m in matches_after_exclude)

    # Verify job is listed in excluded matches
    excluded = list_excluded_matches(cand_id)
    assert any(m["job_id"] == job_id for m in excluded)

    # 5. Verify upsert_match does not re-enable the excluded match
    upsert_match(cand_id, job_id, match_result)
    matches_after_rematch = list_matches(cand_id, eligible_only=True)
    assert not any(m["job_id"] == job_id for m in matches_after_rematch)

    # 6. Test restore_match
    restore_match(cand_id, job_id)
    matches_after_restore = list_matches(cand_id, eligible_only=True)
    assert any(m["job_id"] == job_id for m in matches_after_restore)


def test_exclude_match_api():
    # Create candidate and job
    cand_id = create_candidate({
        "name": "API Exclude Candidate",
        "email": "api_exclude@example.com",
        "skills": ["React", "JavaScript"],
        "total_experience": 3.0,
    })

    with get_conn() as conn:
        cursor = conn.execute(
            """
            INSERT INTO jobs (title, company, location, experience_text, jd_status, description, source, is_deleted)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                "Frontend Engineer",
                "Beta Tech",
                "Remote",
                "2-4 years",
                "fetched",
                "Looking for a React developer.",
                "naukri",
            ),
        )
        job_id = cursor.lastrowid

    # Add match
    match_result = {
        "eligible": True,
        "score": 85.0,
        "decision": "apply",
        "reasons": ["Skill match passed"],
        "matched_skills": ["React"],
        "missing_skills": [],
        "score_breakdown": {"skill": 50, "experience": 35},
    }
    upsert_match(cand_id, job_id, match_result)

    # Call API to exclude
    resp = client.post(
        f"/api/matches/{job_id}/exclude?candidate_id={cand_id}",
        json={"reason": "no_longer_exists_not_relevant", "notes": "No longer exists / Not relevant"}
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "excluded"

    # Check /api/matches?eligible_only=true doesn't return it
    matches_resp = client.get(f"/api/matches?eligible_only=true&candidate_id={cand_id}")
    assert matches_resp.status_code == 200
    assert not any(m.get("job_id") == job_id for m in matches_resp.json())

    # Check /api/matches/excluded returns it
    excluded_resp = client.get(f"/api/matches/excluded?candidate_id={cand_id}")
    assert excluded_resp.status_code == 200
    assert any(m.get("job_id") == job_id for m in excluded_resp.json())

    # Call API to restore
    restore_resp = client.post(f"/api/matches/{job_id}/restore?candidate_id={cand_id}")
    assert restore_resp.status_code == 200
    assert restore_resp.json()["status"] == "restored"

    # Check /api/matches?eligible_only=true returns it again
    restored_matches = client.get(f"/api/matches?eligible_only=true&candidate_id={cand_id}").json()
    assert any(m.get("job_id") == job_id for m in restored_matches)
