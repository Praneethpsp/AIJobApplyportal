from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.database import (
    exclude_match,
    get_conn,
    list_excluded_matches,
    list_jobs,
    list_matches,
    restore_match,
    save_candidate,
    save_search_config,
    upsert_application,
    upsert_job,
    upsert_match,
)
from app.job_intelligence import is_within_max_job_age
from app.main import app


def test_is_within_max_job_age_rules():
    now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)

    assert is_within_max_job_age({"posted_at": "2026-10-25T12:00:00+00:00"}, 60, now=now) is True
    assert is_within_max_job_age({"posted_at": "2026-10-24T12:00:00+00:00"}, 60, now=now) is False
    # posted_at takes precedence over created_at
    assert (
        is_within_max_job_age(
            {"posted_at": "2026-09-01", "created_at": "2026-12-20 10:00:00"},
            60,
            now=now,
        )
        is False
    )
    # Missing posted_at falls back to created_at / job_created_at
    assert is_within_max_job_age({"posted_at": None, "created_at": "2026-12-01 00:00:00"}, 60, now=now) is True
    assert is_within_max_job_age({"posted_at": None, "job_created_at": "2026-09-20 00:00:00"}, 60, now=now) is False
    # Unix epoch & relative labels
    epoch_old = str(int((now - timedelta(days=75)).timestamp()))
    assert is_within_max_job_age({"posted_at": epoch_old}, 60, now=now) is False
    assert is_within_max_job_age({"posted_at": "3 months ago"}, 60, now=now) is False
    assert is_within_max_job_age({"posted_at": "2 weeks ago"}, 60, now=now) is True
    # No date or disabled window keeps record
    assert is_within_max_job_age({}, 60, now=now) is True
    assert is_within_max_job_age({"posted_at": "2020-01-01"}, 0, now=now) is True
    assert is_within_max_job_age({"posted_at": "2020-01-01"}, None, now=now) is True


def test_api_enforces_60_day_retention_and_preserves_applications():
    now = datetime.now(timezone.utc)
    recent_iso = (now - timedelta(days=5)).isoformat()
    old_iso = (now - timedelta(days=75)).isoformat()
    old_created = (now - timedelta(days=90)).strftime("%Y-%m-%d %H:%M:%S")

    cand_id = save_candidate({"name": "Retention User", "skills": ["Python", "FastAPI"], "total_experience": 4})

    recent_job_id = upsert_job({
        "external_id": "ret-recent-1",
        "title": "Recent Python Engineer",
        "company": "FreshCo",
        "location": "Remote",
        "posted_at": recent_iso,
        "description": "3-5 years Python FastAPI experience.",
    })
    old_posted_job_id = upsert_job({
        "external_id": "ret-old-1",
        "title": "Old Python Engineer",
        "company": "OldCo",
        "location": "Remote",
        "posted_at": old_iso,
        "description": "3-5 years Python FastAPI experience.",
    })
    old_undated_job_id = upsert_job({
        "external_id": "ret-old-undated-1",
        "title": "Old Undated Engineer",
        "company": "UndatedOldCo",
        "location": "Remote",
        "posted_at": None,
        "description": "3-5 years Python FastAPI experience.",
    })
    old_excluded_job_id = upsert_job({
        "external_id": "ret-old-excl-1",
        "title": "Old Excluded Engineer",
        "company": "ExcludedOldCo",
        "location": "Remote",
        "posted_at": old_iso,
        "description": "3-5 years Python FastAPI experience.",
    })
    old_ignored_job_id = upsert_job({
        "external_id": "ret-old-ign-1",
        "title": "Old Ignored Engineer",
        "company": "IgnoredOldCo",
        "location": "Remote",
        "posted_at": old_iso,
        "description": "Ruby on Rails only.",
    })

    with get_conn() as conn:
        conn.execute("UPDATE jobs SET created_at=? WHERE id=?", (old_created, old_undated_job_id))

    upsert_match(cand_id, recent_job_id, {"eligible": True, "score": 88.0, "decision": "apply"})
    upsert_match(cand_id, old_posted_job_id, {"eligible": True, "score": 85.0, "decision": "apply"})
    upsert_match(cand_id, old_undated_job_id, {"eligible": True, "score": 82.0, "decision": "apply"})
    upsert_match(cand_id, old_ignored_job_id, {"eligible": False, "score": 0.0, "decision": "ignore"})
    exclude_match(cand_id, old_excluded_job_id, reason="Not relevant")

    upsert_application(
        old_posted_job_id,
        {"status": "applied", "notes": "Still awaiting response", "applied_at": old_iso},
        candidate_id=cand_id,
    )

    # DB limit must apply AFTER retention filter
    assert [j["id"] for j in list_jobs(limit=1, max_age_days=60)] == [recent_job_id]
    assert len(list_matches(cand_id, max_age_days=60)) == 1
    assert len(list_excluded_matches(cand_id, max_age_days=60)) == 0

    with TestClient(app) as client:
        jobs_default = client.get("/api/jobs").json()
        assert [j["id"] for j in jobs_default] == [recent_job_id]
        jobs_all = client.get("/api/jobs?include_older=true").json()
        assert len(jobs_all) == 5

        matches_default = client.get(f"/api/matches?candidate_id={cand_id}").json()
        assert [m["job_id"] for m in matches_default] == [recent_job_id]
        matches_all = client.get(f"/api/matches?candidate_id={cand_id}&include_older=true").json()
        assert len(matches_all) == 4

        ignored_default = client.get(f"/api/matches/ignored?candidate_id={cand_id}").json()
        assert ignored_default == []
        ignored_all = client.get(f"/api/matches/ignored?candidate_id={cand_id}&include_older=true").json()
        assert [m["job_id"] for m in ignored_all] == [old_ignored_job_id]

        excluded_default = client.get(f"/api/matches/excluded?candidate_id={cand_id}").json()
        assert excluded_default == []
        excluded_all = client.get(f"/api/matches/excluded?candidate_id={cand_id}&include_older=true").json()
        assert [m["job_id"] for m in excluded_all] == [old_excluded_job_id]

        dash = client.get(f"/api/dashboard?candidate_id={cand_id}").json()
        assert dash["total_jobs"] == 1
        assert dash["eligible_count"] == 1
        assert dash["ignored_count"] == 0
        assert dash["applications_count"] == 1

        status = client.get(f"/api/search/status?candidate_id={cand_id}").json()
        assert status["stats"]["total_jobs"] == 1
        assert status["stats"]["total_matches"] == 1
        assert status["stats"]["eligible_matches"] == 1

        # Active application on old job stays visible in tracker
        apps = client.get(f"/api/applications?candidate_id={cand_id}").json()
        assert any(a["job_id"] == old_posted_job_id for a in apps)


def test_restore_match_enforces_search_config_max_posting_age():
    cand_id = save_candidate({"name": "Restore Test", "skills": ["Python"], "total_experience": 4})
    save_search_config(
        {
            "target_roles": ["Python Developer"],
            "target_locations": ["Remote"],
            "max_posting_age_days": 7,
            "require_experience": False,
        },
        candidate_id=cand_id,
    )
    old_job_id = upsert_job({
        "external_id": "ret-restore-old",
        "title": "Python Developer",
        "company": "OldRestoreCo",
        "location": "Remote",
        "posted_at": (datetime.now(timezone.utc) - timedelta(days=30)).isoformat(),
        "description": "Python backend API development role with full job description.",
        "jd_status": "FULL_JD_AVAILABLE",
    })
    exclude_match(cand_id, old_job_id)
    restored = restore_match(cand_id, old_job_id)
    assert restored["eligible"] is False
    assert any("Freshness Gate Failed" in r for r in restored.get("reasons", []))
