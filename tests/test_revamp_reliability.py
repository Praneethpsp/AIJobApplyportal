import os
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import PROJECT_ROOT, resolve_db_path
from app.database import (
    add_notification,
    clear_all_notifications,
    create_candidate,
    delete_notification,
    exclude_match,
    get_conn,
    get_search_config,
    init_db,
    list_candidates_with_stats,
    list_notifications,
    save_search_config,
    save_tailored_resume,
    soft_delete_candidate,
    upsert_job,
    upsert_match,
)
from app.main import app
from app.salary_estimator import _current_db_path, init_salary_reviews_db
from app.scheduler import BackgroundScheduler


def test_resolve_db_path_uses_project_root_for_relative_paths():
    resolved = resolve_db_path("data/custom.db")
    assert resolved == str((PROJECT_ROOT / "data/custom.db").resolve())
    assert Path(resolved).is_absolute()

    abs_path = "/tmp/my_abs_job_agent.db"
    assert resolve_db_path(abs_path) == abs_path


def test_salary_estimator_uses_configured_db_path(tmp_path, monkeypatch):
    test_db = str(tmp_path / "salary_iso.db")
    monkeypatch.setenv("JOB_AGENT_DB", test_db)
    assert _current_db_path() == os.path.abspath(test_db)
    init_salary_reviews_db()
    assert os.path.exists(test_db)


def test_scheduler_config_persists_in_database(tmp_path, monkeypatch):
    test_db = str(tmp_path / "sched_persist.db")
    monkeypatch.setenv("JOB_AGENT_DB", test_db)
    init_db()

    sched1 = BackgroundScheduler()
    sched1.update_config(interval_minutes=60, enabled=False)

    sched2 = BackgroundScheduler()
    sched2.init_from_config()
    status = sched2.get_status()
    assert status["interval_minutes"] == 60
    assert status["enabled"] is False


def test_search_config_replace_vs_accumulate(tmp_path, monkeypatch):
    test_db = str(tmp_path / "search_cfg_mode.db")
    monkeypatch.setenv("JOB_AGENT_DB", test_db)
    init_db()

    save_search_config({"target_roles": ["Role A", "Role B"], "target_locations": ["Bangalore", "Remote"]}, accumulate_roles=False)
    cfg = get_search_config()
    assert cfg["target_roles"] == ["Role A", "Role B"]

    save_search_config({"target_roles": ["Role B"], "target_locations": ["Remote"]}, accumulate_roles=False)
    cfg_replaced = get_search_config()
    assert cfg_replaced["target_roles"] == ["Role B"]
    assert cfg_replaced["target_locations"] == ["Remote"]

    save_search_config({"target_roles": ["Role C"], "target_locations": ["Pune"]}, accumulate_roles=True)
    cfg_accum = get_search_config()
    assert "Role C" in cfg_accum["target_roles"]
    assert "Role B" in cfg_accum["target_roles"]


def test_health_ats_audit_and_compact_ignored_endpoint(tmp_path, monkeypatch):
    test_db = str(tmp_path / "api_revamp.db")
    monkeypatch.setenv("JOB_AGENT_DB", test_db)
    init_db()

    with TestClient(app) as client:
        h = client.get("/health")
        assert h.status_code == 200
        assert h.json()["database"] == "ok"

        cand = client.post("/api/candidates", json={
            "name": "Taylor Engineer",
            "email": "taylor@example.com",
            "total_experience": 5.0,
            "skills": ["Python", "FastAPI"],
            "source_text": "",
        }).json()
        cid = cand["candidate_id"]
        headers = {"X-Candidate-Id": str(cid)}

        job_id = upsert_job({
            "external_id": "revamp-ignored-1",
            "title": "Rust Kernel Developer",
            "company": "SystemsCo",
            "location": "Bangalore",
            "description": "Long JD text " * 100,
        })
        upsert_match(cid, job_id, {
            "eligible": False,
            "score": 12.0,
            "decision": "hard_skill_failed",
            "reasons": ["Skill Gate Failed"],
            "matched_skills": [],
            "missing_skills": ["Rust"],
        })

        # Compact ignored list excludes full raw JD description and supports pagination
        ignored = client.get("/api/matches/ignored?limit=10&offset=0", headers=headers).json()
        assert len(ignored) == 1
        assert "description" not in ignored[0]
        assert "description_snippet" in ignored[0]
        assert len(ignored[0]["description_snippet"]) <= 320

        # Aggregated candidate stats match without N+1
        stats = list_candidates_with_stats()
        row = next(r for r in stats if r["id"] == cid)
        assert row["matches_count"] >= 1

        # ATS audit fallback reads tailored_text with (job_id, candidate_id) order & total_experience
        save_tailored_resume(job_id, cid, "# Taylor Engineer\nPython FastAPI 5 years", ["Python"])
        audit = client.post("/api/resumes/ats-audit", headers=headers)
        assert audit.status_code == 200
        assert "score" in audit.json()


def test_notifications_hard_delete_and_candidate_isolation(tmp_path, monkeypatch):
    test_db = str(tmp_path / "notif_hard_delete.db")
    monkeypatch.setenv("JOB_AGENT_DB", test_db)
    init_db()

    c1 = create_candidate({"name": "User One", "email": "one@example.com"})
    c2 = create_candidate({"name": "User Two", "email": "two@example.com"})

    n1 = add_notification("Alert 1", "Body 1", "match", candidate_id=c1)
    n2 = add_notification("Alert 2", "Body 2", "digest", candidate_id=None)
    n3 = add_notification("Alert 3", "Body 3", "match", candidate_id=c2)
    n_legacy = add_notification("Legacy Deleted", "Old soft-deleted", "match", candidate_id=c1)
    with get_conn() as conn:
        conn.execute("UPDATE notifications SET is_deleted=1 WHERE id=?", (n_legacy,))

    # Single delete performs a hard DELETE
    delete_notification(n1)
    with get_conn() as conn:
        assert conn.execute("SELECT 1 FROM notifications WHERE id=?", (n1,)).fetchone() is None

    # Clear all hard-deletes candidate c1 + NULL rows (including legacy soft-deleted rows) while keeping c2
    clear_all_notifications(candidate_id=c1)
    with get_conn() as conn:
        remaining_ids = [r[0] for r in conn.execute("SELECT id FROM notifications").fetchall()]
    assert remaining_ids == [n3]

    # API DELETE /api/notifications leaves zero rows and GET returns []
    with TestClient(app) as client:
        headers_c2 = {"X-Candidate-Id": str(c2)}
        assert len(client.get("/api/notifications", headers=headers_c2).json()) == 1
        assert client.delete("/api/notifications", headers=headers_c2).status_code == 200
        assert client.get("/api/notifications", headers=headers_c2).json() == []
    with get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM notifications").fetchone()[0] == 0


def test_get_search_config_prefers_active_candidate_over_deleted(tmp_path, monkeypatch):
    test_db = str(tmp_path / "search_cfg_active.db")
    monkeypatch.setenv("JOB_AGENT_DB", test_db)
    init_db()

    active_id = create_candidate({"name": "Active User", "email": "active@example.com"})
    deleted_id = create_candidate({"name": "Deleted User", "email": "deleted@example.com"})

    save_search_config(
        {"target_roles": ["Java Engineer"], "last_scheduled_scan_at": "2026-12-24T14:00:00+00:00"},
        candidate_id=active_id,
    )
    save_search_config(
        {"target_roles": ["Old Role"], "last_scheduled_scan_at": None},
        candidate_id=deleted_id,
    )
    assert soft_delete_candidate(deleted_id) is True

    # Ensure active candidate has latest updated_at so get_candidate() selects it
    with get_conn() as conn:
        conn.execute("UPDATE candidate_profiles SET updated_at='2026-12-24 15:00:00' WHERE id=?", (active_id,))

    cfg = get_search_config()
    assert cfg["candidate_id"] == active_id
    assert cfg["last_scheduled_scan_at"] == "2026-12-24T14:00:00+00:00"


def test_scheduler_does_not_renotify_cleared_strong_or_excluded_matches(tmp_path, monkeypatch):
    from app.sources.base import NormalizedJob
    import app.scheduler as sched_mod

    test_db = str(tmp_path / "sched_dedup.db")
    monkeypatch.setenv("JOB_AGENT_DB", test_db)
    init_db()

    cand_id = create_candidate({
        "name": "Dev User",
        "email": "dev@example.com",
        "total_experience": 4.0,
        "skills": ["Java", "Spring Boot", "Kafka"],
        "target_roles": ["Java Backend Engineer"],
        "target_locations": ["Bangalore"],
    })
    save_search_config(
        {
            "target_roles": ["Java Backend Engineer"],
            "target_locations": ["Bangalore"],
            "require_experience": True,
            "min_skill_match": 1,
        },
        candidate_id=cand_id,
    )

    job_new = NormalizedJob(
        external_id="sched-strong-1",
        title="Java Backend Engineer",
        company="Acme",
        location="Bangalore",
        url="https://example.com/jobs/1",
        source="sample",
        description="Java Spring Boot Kafka microservices role requiring 3-5 years experience building scalable backend APIs.",
        experience_text="3-5 years",
        skills=["Java", "Spring Boot", "Kafka"],
    )
    job_excluded = NormalizedJob(
        external_id="sched-excluded-1",
        title="Java Backend Engineer",
        company="ExcludedCo",
        location="Bangalore",
        url="https://example.com/jobs/2",
        source="sample",
        description="Java Spring Boot Kafka microservices role requiring 3-5 years experience building scalable backend APIs.",
        experience_text="3-5 years",
        skills=["Java", "Spring Boot", "Kafka"],
    )
    excluded_id = upsert_job({**job_excluded.to_dict(), "jd_status": "FULL_JD_AVAILABLE"})
    exclude_match(cand_id, excluded_id, "Not relevant")

    monkeypatch.setattr(sched_mod.source_manager, "run_discovery", lambda cfg: ([job_new, job_excluded], {}))
    monkeypatch.setattr(
        sched_mod,
        "fetch_full_job_description",
        lambda jd, check_availability=True: {**jd, "jd_status": "FULL_JD_AVAILABLE"},
    )

    sched = BackgroundScheduler()
    res1 = sched.run_scheduled_scan()
    assert res1["stats"]["notifications_sent"] == 1
    notifs = list_notifications(candidate_id=cand_id)
    assert len(notifs) == 1
    assert "Acme" in notifs[0]["title"]

    # Hard-delete notifications, re-run scan -> same strong match must NOT be re-notified
    clear_all_notifications(candidate_id=cand_id)
    assert list_notifications(candidate_id=cand_id) == []

    res2 = sched.run_scheduled_scan()
    assert res2["stats"]["notifications_sent"] == 0
    assert list_notifications(candidate_id=cand_id) == []
    with get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM notifications").fetchone()[0] == 0
