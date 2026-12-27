from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.database import (
    _INITIALIZED_DBS,
    get_application,
    get_application_by_job,
    get_application_events,
    get_application_events_by_job,
    get_conn,
    get_job,
    init_db,
    list_applications,
    list_jobs,
    list_recent_application_events,
    save_candidate,
    soft_delete_application,
    soft_delete_application_by_id,
    upsert_application,
    upsert_job,
)
from app.ingestion import import_csv, import_json, import_json_url, import_rss_url
from app.main import app


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point settings.db_path / JOB_AGENT_DB at a fresh disposable SQLite DB."""
    db_file = tmp_path / "phase2_di_test.db"
    monkeypatch.setenv("JOB_AGENT_DB", str(db_file))
    _INITIALIZED_DBS.clear()
    init_db()
    assert Path(settings.db_path).resolve() == db_file.resolve()
    yield db_file
    _INITIALIZED_DBS.clear()


# --- DI-01: Import identifier collisions ---


def test_di01_idless_csv_files_do_not_collide_and_reimport_is_idempotent(isolated_db: Path):
    csv_a = (
        "title,company,location,description,url\n"
        "Backend Engineer,Acme Corp,Bengaluru,Build Python APIs,https://acme.example/jobs/1\n"
    )
    csv_b = (
        "title,company,location,description,url\n"
        "Staff Data Engineer,Beta Labs,Hyderabad,Build Spark pipelines,https://beta.example/jobs/1\n"
    )

    jobs_a = import_csv(csv_a)
    jobs_b = import_csv(csv_b)
    assert not jobs_a[0]["external_id"].startswith("csv-1")
    assert not jobs_b[0]["external_id"].startswith("csv-1")
    assert ":sha256:" in jobs_a[0]["external_id"]
    assert ":sha256:" in jobs_b[0]["external_id"]
    assert jobs_a[0]["external_id"] != jobs_b[0]["external_id"]

    with TestClient(app) as client:
        r1 = client.post("/api/jobs/import", json={"format": "csv", "content": csv_a})
        r2 = client.post("/api/jobs/import", json={"format": "csv", "content": csv_b})
        r3 = client.post("/api/jobs/import", json={"format": "csv", "content": csv_a})
        assert r1.status_code == 200 and r2.status_code == 200 and r3.status_code == 200
        assert r1.json()["job_ids"] != r2.json()["job_ids"]
        assert r3.json()["job_ids"] == r1.json()["job_ids"]

    stored = list_jobs(limit=50)
    assert len(stored) == 2
    assert {j["company"] for j in stored} == {"Acme Corp", "Beta Labs"}


def test_di01_idless_json_and_source_namespacing(isolated_db: Path):
    json_a = json.dumps([
        {
            "title": "Platform Engineer",
            "company": "Alpha Inc",
            "location": "Remote",
            "description": "Kubernetes and Go",
        }
    ])
    json_b = json.dumps([
        {
            "title": "ML Engineer",
            "company": "Gamma AI",
            "location": "Pune",
            "description": "PyTorch training infrastructure",
        }
    ])

    ids_a1 = [upsert_job(j) for j in import_json(json_a)]
    ids_b = [upsert_job(j) for j in import_json(json_b)]
    ids_a2 = [upsert_job(j) for j in import_json(json_a)]
    assert ids_a1 != ids_b
    assert ids_a1 == ids_a2

    # Same external ID from different sources must not collide
    sourced_jobs = import_json(json.dumps([
        {"id": 0, "source": "greenhouse", "title": "Role Zero GH", "company": "GHCo", "description": "GH JD"},
        {"id": 0, "source": "lever", "title": "Role Zero Lever", "company": "LeverCo", "description": "Lever JD"},
        {"external_id": "greenhouse:99", "source": "greenhouse", "title": "Already Prefixed", "company": "GHCo", "description": "JD"},
    ]))
    assert sourced_jobs[0]["external_id"] == "greenhouse:0"
    assert sourced_jobs[1]["external_id"] == "lever:0"
    assert sourced_jobs[2]["external_id"] == "greenhouse:99"
    gh_id = upsert_job(sourced_jobs[0])
    lv_id = upsert_job(sourced_jobs[1])
    assert gh_id != lv_id


def test_di01_rss_and_json_url_context_namespacing_and_idless_stability(
    isolated_db: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    rss_a = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Feed A</title>
      <item><title>Backend A</title><author>Alpha</author><description>Python role A</description></item>
      <item><guid>42</guid><title>Guided A</title><author>Alpha</author><description>Guided role A</description></item>
    </channel></rss>"""
    rss_b = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Feed B</title>
      <item><title>Backend B</title><author>Beta</author><description>Go role B</description></item>
      <item><guid>42</guid><title>Guided B</title><author>Beta</author><description>Guided role B</description></item>
    </channel></rss>"""
    json_feed_a = json.dumps([{"id": "10", "title": "Feed JSON A", "company": "FA", "description": "Desc A"}])
    json_feed_b = json.dumps([{"id": "10", "title": "Feed JSON B", "company": "FB", "description": "Desc B"}])

    responses = {
        "https://feed-a.example/jobs.rss": rss_a,
        "https://feed-b.example/jobs.rss": rss_b,
        "https://feed-a.example/jobs.json": json_feed_a,
        "https://feed-b.example/jobs.json": json_feed_b,
    }

    def fake_get(url: str, **kwargs):
        resp = MagicMock()
        resp.text = responses[url]
        resp.raise_for_status = MagicMock()
        return resp

    monkeypatch.setattr(httpx, "get", fake_get)

    ra1 = import_rss_url("https://feed-a.example/jobs.rss")
    rb = import_rss_url("https://feed-b.example/jobs.rss")
    ra2 = import_rss_url("https://feed-a.example/jobs.rss")
    assert ra1[0]["external_id"] != rb[0]["external_id"]
    assert ra1[1]["external_id"] != rb[1]["external_id"]
    assert ra1[0]["external_id"] == ra2[0]["external_id"]
    assert ra1[1]["external_id"] == ra2[1]["external_id"]
    assert not ra1[0]["external_id"].startswith("rss-1")

    ja = import_json_url("https://feed-a.example/jobs.json")
    jb = import_json_url("https://feed-b.example/jobs.json")
    assert ja[0]["external_id"] != jb[0]["external_id"]


def test_di01_preserves_existing_legacy_external_ids(isolated_db: Path):
    legacy_job_id = upsert_job({
        "external_id": "json-1",
        "title": "Legacy Job",
        "company": "Old Corp",
        "description": "Original legacy record",
    })
    cand_id = save_candidate({"name": "Alice", "skills": ["Python"]})
    upsert_application(legacy_job_id, {"status": "applied", "notes": "Keep me linked"}, candidate_id=cand_id)

    # Importing a new ID-less JSON record must NOT overwrite legacy 'json-1'
    new_jobs = import_json(json.dumps([
        {"title": "New Job", "company": "New Corp", "description": "Brand new import"}
    ]))
    new_job_id = upsert_job(new_jobs[0])

    assert new_job_id != legacy_job_id
    assert get_job(legacy_job_id)["external_id"] == "json-1"
    assert get_job(legacy_job_id)["title"] == "Legacy Job"
    linked_app = get_application_by_job(legacy_job_id, candidate_id=cand_id)
    assert linked_app is not None
    assert linked_app["notes"] == "Keep me linked"

    # Empty-string external_id must normalize to NULL and not overwrite unrelated rows
    blank_a = upsert_job({"external_id": "   ", "title": "Blank A", "description": "A"})
    blank_b = upsert_job({"external_id": "", "title": "Blank B", "description": "B"})
    assert blank_a != blank_b


# --- DI-04, DI-05, DI-06: Partial updates, applied_at preservation, null/empty/omitted ---


def test_di04_status_only_update_preserves_all_other_tracker_fields(isolated_db: Path):
    cand_id = save_candidate({"name": "Bob", "skills": ["Python"]})
    job_id = upsert_job({"external_id": "app-partial-1", "title": "SWE", "company": "Acme", "description": "JD"})
    original_applied_at = "2026-09-10T08:15:00+00:00"

    with TestClient(app) as client:
        create_res = client.post(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={
                "status": "applied",
                "notes": "Spoke with HM; strong backend fit",
                "recruiter_name": "Priya Sharma",
                "recruiter_contact": "priya@acme.example",
                "referral": "Vikram K",
                "next_followup_date": "2026-12-30",
                "screening_answers": {"notice_period": "30 days", "expected_ctc": "45 LPA"},
                "resume_version": "v3-backend",
                "resume_variant": "backend-staff",
                "outreach_message": "Hi Priya",
                "cover_letter": "Dear Team",
                "via": "Referral",
                "blocker_reason": "",
                "applied_at": original_applied_at,
            },
        )
        assert create_res.status_code == 200

        # Status-only update via POST and PATCH must preserve every omitted field
        r_status = client.post(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "screening"},
        )
        assert r_status.status_code == 200
        assert r_status.json()["application_status"] == "screening"
        assert r_status.json()["applied_at"] == original_applied_at

        app_rec = get_application_by_job(job_id, candidate_id=cand_id)
        assert app_rec["status"] == "screening"
        assert app_rec["notes"] == "Spoke with HM; strong backend fit"
        assert app_rec["recruiter_name"] == "Priya Sharma"
        assert app_rec["recruiter_contact"] == "priya@acme.example"
        assert app_rec["referral"] == "Vikram K"
        assert app_rec["next_followup_date"] == "2026-12-30"
        assert app_rec["screening_answers"] == {"notice_period": "30 days", "expected_ctc": "45 LPA"}
        assert app_rec["resume_version"] == "v3-backend"
        assert app_rec["resume_variant"] == "backend-staff"
        assert app_rec["outreach_message"] == "Hi Priya"
        assert app_rec["cover_letter"] == "Dear Team"
        assert app_rec["via"] == "Referral"
        assert app_rec["applied_at"] == original_applied_at

        # PATCH notes-only update must preserve status & applied_at and log accurate events
        r_notes = client.patch(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"notes": "Round 1 scheduled for Friday"},
        )
        assert r_notes.status_code == 200
        assert r_notes.json()["application_status"] == "screening"
        assert r_notes.json()["applied_at"] == original_applied_at

        events = get_application_events_by_job(job_id, candidate_id=cand_id)
        assert not any("to None" in e["description"] for e in events)
        assert any(e["event_type"] == "note_updated" for e in events)


def test_di05_applied_date_lifecycle_and_explicit_edit(isolated_db: Path):
    cand_id = save_candidate({"name": "Carol", "skills": ["Go"]})
    job_id = upsert_job({"external_id": "applied-date-1", "title": "Go Eng", "company": "GoCo", "description": "Go JD"})

    with TestClient(app) as client:
        # Created as saved -> applied_at must be NULL
        r1 = client.post(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "saved", "notes": "Interesting role"},
        )
        assert r1.status_code == 200
        assert r1.json()["applied_at"] == ""
        assert get_application_by_job(job_id, candidate_id=cand_id)["applied_at"] is None

        # First transition to applied -> sets applied_at automatically
        r2 = client.post(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "applied"},
        )
        assert r2.status_code == 200
        first_applied_at = r2.json()["applied_at"]
        assert first_applied_at

        # Repeated status=applied, notes edit, and recruiter edit must all preserve first_applied_at
        r3 = client.post(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "applied"},
        )
        r4 = client.patch(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"notes": "Updated notes while applied"},
        )
        r5 = client.patch(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"recruiter_name": "Neha", "recruiter_contact": "neha@goco.example"},
        )
        assert r3.json()["applied_at"] == first_applied_at
        assert r4.json()["applied_at"] == first_applied_at
        assert r5.json()["applied_at"] == first_applied_at

        # Explicit applied_at edit succeeds
        manual_date = "2026-08-01T12:00:00+00:00"
        r6 = client.patch(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"applied_at": manual_date},
        )
        assert r6.status_code == 200
        assert r6.json()["applied_at"] == manual_date
        assert get_application_by_job(job_id, candidate_id=cand_id)["applied_at"] == manual_date

        # Explicit null clears nullable applied_at
        r7 = client.patch(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"applied_at": None},
        )
        assert r7.status_code == 200
        assert get_application_by_job(job_id, candidate_id=cand_id)["applied_at"] is None


def test_di06_blank_recruiter_fields_and_intentional_clearing_semantics(isolated_db: Path):
    cand_id = save_candidate({"name": "Dan", "skills": ["Java"]})
    job_id = upsert_job({"external_id": "di06-1", "title": "Java Dev", "company": "JavaCo", "description": "Java JD"})

    with TestClient(app) as client:
        # Blank recruiter fields as empty strings succeed (matches fixed TrackerTab behavior)
        r1 = client.post(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={
                "status": "applied",
                "notes": "Initial",
                "recruiter_name": "",
                "recruiter_contact": "",
                "next_followup_date": "2026-12-31",
                "via": "Direct ATS",
            },
        )
        assert r1.status_code == 200

        # Invalid null on string-only fields is rejected (no silent null coercion)
        r_bad = client.patch(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"recruiter_name": None},
        )
        assert r_bad.status_code == 422

        r_bad_status = client.patch(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": None},
        )
        assert r_bad_status.status_code == 422

        # Set recruiter details, then intentionally clear recruiter_name with "" and date with null
        client.patch(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"recruiter_name": "Arjun", "recruiter_contact": "arjun@javaco.example"},
        )
        r_clear = client.patch(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"recruiter_name": "", "via": "", "next_followup_date": None},
        )
        assert r_clear.status_code == 200
        saved = get_application_by_job(job_id, candidate_id=cand_id)
        assert saved["recruiter_name"] == ""
        assert saved["recruiter_contact"] == "arjun@javaco.example"
        assert saved["via"] == ""
        assert saved["next_followup_date"] is None
        assert saved["notes"] == "Initial"


def test_di04_stale_sweep_appends_safely_and_is_idempotent(isolated_db: Path):
    cand_id = save_candidate({"name": "Eve", "skills": ["Python"]})
    job_id = upsert_job({"external_id": "stale-1", "title": "Old Role", "company": "SlowCo", "description": "Python JD"})
    old_ts = (datetime.now(timezone.utc) - timedelta(days=90)).strftime("%Y-%m-%d %H:%M:%S")
    old_iso = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()

    upsert_application(
        job_id,
        {
            "status": "applied",
            "notes": "User note: referred by ex-colleague",
            "recruiter_name": "Meera",
            "recruiter_contact": "meera@slowco.example",
            "referral": "Sam",
            "resume_version": "v4",
            "next_followup_date": "2026-10-01",
            "applied_at": old_iso,
        },
        candidate_id=cand_id,
    )
    with get_conn() as conn:
        conn.execute("UPDATE applications SET updated_at=? WHERE candidate_id=? AND job_id=?", (old_ts, cand_id, job_id))

    with TestClient(app) as client:
        r1 = client.post(
            "/api/applications/stale-sweep",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"threshold_days": 60, "execute": True},
        )
        assert r1.status_code == 200
        assert r1.json()["updated_count"] == 1

        after = get_application_by_job(job_id, candidate_id=cand_id)
        assert after["status"] == "no_response"
        assert "User note: referred by ex-colleague" in after["notes"]
        assert "[System: Stale Sweep]" in after["notes"]
        assert after["recruiter_name"] == "Meera"
        assert after["recruiter_contact"] == "meera@slowco.example"
        assert after["referral"] == "Sam"
        assert after["resume_version"] == "v4"
        assert after["next_followup_date"] == "2026-10-01"
        assert after["applied_at"] == old_iso

        # Repeated sweep must not append duplicate messages
        r2 = client.post(
            "/api/applications/stale-sweep",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"threshold_days": 60, "execute": True},
        )
        assert r2.status_code == 200
        assert r2.json()["updated_count"] == 0
        assert get_application_by_job(job_id, candidate_id=cand_id)["notes"] == after["notes"]

        # Even if user reopens the app and stale sweep runs again, notes are preserved without duplicate lines
        client.patch(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "applied"},
        )
        with get_conn() as conn:
            conn.execute("UPDATE applications SET updated_at=? WHERE candidate_id=? AND job_id=?", (old_ts, cand_id, job_id))
        r3 = client.post(
            "/api/applications/stale-sweep",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"threshold_days": 60, "execute": True},
        )
        assert r3.status_code == 200
        after_reopen = get_application_by_job(job_id, candidate_id=cand_id)
        assert after_reopen["notes"].count("[System: Stale Sweep]") == 1
        assert "User note: referred by ex-colleague" in after_reopen["notes"]


# --- DI-07: Application ID vs Job ID confusion ---


def test_di07_overlapping_app_id_and_job_id_never_mix_or_delete_unrelated(isolated_db: Path):
    cand_a = save_candidate({"name": "Cand A", "email": "a@example.com", "skills": ["Python"]}, is_new=True)
    cand_b = save_candidate({"name": "Cand B", "email": "b@example.com", "skills": ["Go"]}, is_new=True)
    assert cand_a != cand_b

    job_1 = upsert_job({"external_id": "overlap-j1", "title": "Job One Alpha", "company": "AlphaCo", "description": "Python role"})
    job_2 = upsert_job({"external_id": "overlap-j2", "title": "Job Two Beta", "company": "BetaCo", "description": "Go role"})
    assert job_1 == 1 and job_2 == 2

    # Application for job_2 gets applications.id == 1 (overlapping with job_1.id == 1!)
    upsert_application(
        job_2,
        {"status": "applied", "notes": "Secret note for Job Two", "recruiter_name": "Beta Recruiter"},
        candidate_id=cand_a,
    )
    app_for_job_2 = get_application_by_job(job_2, candidate_id=cand_a)
    assert app_for_job_2 is not None
    assert app_for_job_2["id"] == 1
    assert app_for_job_2["job_id"] == 2

    # Cand B applies to job_1 (apps.id == 2)
    upsert_application(
        job_1,
        {"status": "screening", "notes": "Cand B private note", "recruiter_name": "Alpha Recruiter B"},
        candidate_id=cand_b,
    )

    # DB-layer explicit contracts
    assert get_application(1, candidate_id=cand_a)["job_id"] == 2  # app ID 1 -> job 2
    assert get_application(2, candidate_id=cand_a) is None  # no app ID 2 for Cand A
    assert get_application_by_job(1, candidate_id=cand_a) is None  # Cand A has no app for job 1
    assert get_application_by_job(2, candidate_id=cand_a)["id"] == 1
    assert get_application_events(1, candidate_id=cand_a)  # app ID 1 events for Cand A
    assert get_application_events(1, candidate_id=cand_b) == []  # Cand B cannot see Cand A's app 1 events
    assert get_application_events_by_job(1, candidate_id=cand_a) == []  # job 1 has no app for Cand A
    assert len(get_application_events_by_job(2, candidate_id=cand_a)) >= 1

    with TestClient(app) as client:
        # Events endpoint scoped strictly by (candidate_id, job_id)
        ev_a_j1 = client.get(f"/api/applications/{job_1}/events", headers={"X-Candidate-Id": str(cand_a)})
        assert ev_a_j1.status_code == 200 and ev_a_j1.json() == []
        ev_a_j2 = client.get(f"/api/applications/{job_2}/events", headers={"X-Candidate-Id": str(cand_a)})
        assert ev_a_j2.status_code == 200 and all(e["job_id"] == job_2 for e in ev_a_j2.json())

        # Follow-up draft for job_1 as Cand A must NOT leak Cand A's app for job_2 (id==1) or Cand B's app!
        draft = client.post(
            f"/api/applications/{job_1}/followup-draft",
            headers={"X-Candidate-Id": str(cand_a)},
            json={"channel": "email"},
        )
        assert draft.status_code == 200
        assert "AlphaCo" in draft.json()["body"]
        assert "BetaCo" not in draft.json()["body"]
        assert "Beta Recruiter" not in draft.json()["body"]
        assert "Alpha Recruiter B" not in draft.json()["body"]

        # Interview prep for job_1 must be for AlphaCo / Job One Alpha (never BetaCo)
        prep = client.post(
            f"/api/applications/{job_1}/interview-prep",
            headers={"X-Candidate-Id": str(cand_a)},
            json={"stage": "technical"},
        )
        assert prep.status_code == 200
        assert "AlphaCo" in prep.json()["markdown_pack"]
        assert "BetaCo" not in prep.json()["markdown_pack"]

        # Deleting /api/applications/1 (job_1) for Cand A must NOT delete app.id==1 (job_2)!
        del_resp = client.delete(f"/api/applications/{job_1}", headers={"X-Candidate-Id": str(cand_a)})
        assert del_resp.status_code == 404
        assert get_application_by_job(job_2, candidate_id=cand_a) is not None
        assert get_application_by_job(job_1, candidate_id=cand_b) is not None

        # Direct soft_delete_application(job_id=1) must not delete app.id=1 (job_2)
        assert soft_delete_application(job_1, candidate_id=cand_a) is False
        assert get_application_by_job(job_2, candidate_id=cand_a) is not None

        # Deleting by explicit application ID hides it from normal reads and event queries
        assert soft_delete_application_by_id(app_for_job_2["id"], candidate_id=cand_a) is True
        assert get_application(app_for_job_2["id"], candidate_id=cand_a) is None
        assert get_application_by_job(job_2, candidate_id=cand_a) is None
        assert get_application_events(app_for_job_2["id"], candidate_id=cand_a) == []
        assert get_application_events_by_job(job_2, candidate_id=cand_a) == []
        assert list_applications(candidate_id=cand_a) == []
        recent = list_recent_application_events(limit=20, candidate_id=cand_a)
        assert recent == []


# --- Group 1A Independent Review Corrections ---


def test_group1a_status_case_normalization_and_applied_reentry_lifecycle(isolated_db: Path):
    cand_id = save_candidate({"name": "Norm User", "skills": ["Python"]}, is_new=True)
    variants = ["applied", "Applied", "APPLIED", " Applied "]

    with TestClient(app) as client:
        for idx, raw_status in enumerate(variants, start=1):
            job_id = upsert_job({
                "external_id": f"norm-status-{idx}",
                "title": f"Role {idx}",
                "company": "NormCo",
                "description": "Python JD",
            })
            resp = client.post(
                f"/api/applications/{job_id}",
                headers={"X-Candidate-Id": str(cand_id)},
                json={"status": raw_status},
            )
            assert resp.status_code == 200, f"Failed for {raw_status!r}: {resp.text}"
            body = resp.json()
            assert body["application_status"] == "applied"
            assert body["applied_at"]
            stored = get_application_by_job(job_id, candidate_id=cand_id)
            assert stored["status"] == "applied"
            assert stored["applied_at"] == body["applied_at"]

        # Lifecycle: applied -> screening -> Applied must keep original applied_at
        lc_job = upsert_job({
            "external_id": "norm-lifecycle-1",
            "title": "Lifecycle Eng",
            "company": "CycleCo",
            "description": "JD",
        })
        r1 = client.post(
            f"/api/applications/{lc_job}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": " Applied "},
        )
        assert r1.status_code == 200
        orig_applied_at = r1.json()["applied_at"]
        assert orig_applied_at

        r2 = client.patch(
            f"/api/applications/{lc_job}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": " SCREENING "},
        )
        assert r2.status_code == 200
        assert r2.json()["application_status"] == "screening"
        assert r2.json()["applied_at"] == orig_applied_at

        r3 = client.post(
            f"/api/applications/{lc_job}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "APPLIED"},
        )
        assert r3.status_code == 200
        assert r3.json()["application_status"] == "applied"
        assert r3.json()["applied_at"] == orig_applied_at

        # Direct DB upsert with mixed casing also normalizes and sets applied_at
        db_job = upsert_job({
            "external_id": "norm-db-1",
            "title": "DB Eng",
            "company": "DBCo",
            "description": "JD",
        })
        upsert_application(db_job, {"status": " Applied "}, candidate_id=cand_id)
        db_app = get_application_by_job(db_job, candidate_id=cand_id)
        assert db_app["status"] == "applied"
        assert db_app["applied_at"]


def test_group1a_legacy_post_null_applied_at_vs_explicit_patch_clear(isolated_db: Path):
    cand_id = save_candidate({"name": "Compat User", "skills": ["Go"]}, is_new=True)
    job_id = upsert_job({"external_id": "compat-1", "title": "Go Eng", "company": "CompatCo", "description": "Go JD"})

    with TestClient(app) as client:
        # Creation via legacy POST with applied_at=null and status=applied auto-sets initial applied_at
        r_create = client.post(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "applied", "notes": "First save", "applied_at": None},
        )
        assert r_create.status_code == 200
        orig_date = r_create.json()["applied_at"]
        assert orig_date

        # Legacy full-payload POST sending applied_at=null preserves existing applied_at
        r_legacy_null = client.post(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "applied", "notes": "Edited note from old client", "applied_at": None},
        )
        assert r_legacy_null.status_code == 200
        assert r_legacy_null.json()["applied_at"] == orig_date
        assert get_application_by_job(job_id, candidate_id=cand_id)["notes"] == "Edited note from old client"

        # Legacy POST sending applied_at="" also preserves existing applied_at
        r_legacy_empty = client.post(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "applied", "applied_at": ""},
        )
        assert r_legacy_empty.status_code == 200
        assert r_legacy_empty.json()["applied_at"] == orig_date

        # Explicit non-empty applied_at edit works on both POST and PATCH
        edited_post = "2026-07-15T09:00:00+00:00"
        r_edit = client.post(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "applied", "applied_at": edited_post},
        )
        assert r_edit.status_code == 200
        assert r_edit.json()["applied_at"] == edited_post

        # PATCH explicit null clears applied_at
        r_patch_clear = client.patch(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"applied_at": None},
        )
        assert r_patch_clear.status_code == 200
        assert r_patch_clear.json()["applied_at"] == ""
        assert get_application_by_job(job_id, candidate_id=cand_id)["applied_at"] is None


def test_group1a_multi_profile_recent_events_isolation_across_endpoints(isolated_db: Path):
    cand_a = save_candidate({"name": "Alice Iso", "email": "alice.iso@example.com", "skills": ["Python"]}, is_new=True)
    cand_b = save_candidate({"name": "Bob Iso", "email": "bob.iso@example.com", "skills": ["Go"]}, is_new=True)
    cand_c = save_candidate({"name": "Cara Empty", "email": "cara.iso@example.com", "skills": ["Rust"]}, is_new=True)

    job_a = upsert_job({"external_id": "iso-a", "title": "Alice Role", "company": "AliceCorp", "description": "Python"})
    job_b = upsert_job({"external_id": "iso-b", "title": "Bob Role", "company": "BobCorp", "description": "Go"})
    job_a_del = upsert_job({"external_id": "iso-a-del", "title": "Deleted Alice Role", "company": "GoneCorp", "description": "Python"})

    upsert_application(job_a, {"status": "applied", "notes": "Alice secret"}, candidate_id=cand_a)
    upsert_application(job_a_del, {"status": "saved", "notes": "To be deleted"}, candidate_id=cand_a)
    assert soft_delete_application(job_a_del, candidate_id=cand_a) is True
    upsert_application(job_b, {"status": "screening", "notes": "Bob secret"}, candidate_id=cand_b)

    with TestClient(app) as client:
        for cand_id, expected_jobs, forbidden_jobs in (
            (cand_a, {job_a}, {job_b, job_a_del}),
            (cand_b, {job_b}, {job_a, job_a_del}),
            (cand_c, set(), {job_a, job_b, job_a_del}),
        ):
            headers = {"X-Candidate-Id": str(cand_id)}

            dash = client.get("/api/dashboard?include_older=true&include_low_ctc=true", headers=headers)
            assert dash.status_code == 200
            dash_events = dash.json()["funnel_metrics"]["recent_activity"]
            assert {e["job_id"] for e in dash_events} == expected_jobs
            assert not ({e["job_id"] for e in dash_events} & forbidden_jobs)

            funnel = client.get("/api/applications/funnel?include_older=true&include_low_ctc=true", headers=headers)
            assert funnel.status_code == 200
            funnel_events = funnel.json()["recent_activity"]
            assert {e["job_id"] for e in funnel_events} == expected_jobs
            assert not ({e["job_id"] for e in funnel_events} & forbidden_jobs)

            hist = client.get("/api/history?limit=20", headers=headers)
            assert hist.status_code == 200
            hist_events = hist.json()["application_events"]
            assert {e["job_id"] for e in hist_events} == expected_jobs
            assert not ({e["job_id"] for e in hist_events} & forbidden_jobs)

    # list_recent_application_events must require candidate_id (no optional default leak)
    with pytest.raises(TypeError):
        list_recent_application_events(limit=10)  # type: ignore[call-arg]


def test_group1a_import_prefix_normalization_and_deterministic_rss_hashes(isolated_db: Path):
    # 1. Already-namespaced ID with source_context must not repeat namespace
    ctx_url = "https://boards.greenhouse.io/acme"
    j1 = import_json(
        json.dumps([{"external_id": "greenhouse:99", "source": "greenhouse", "title": "R1", "company": "Acme", "description": "D1"}]),
        source_context=ctx_url,
    )[0]
    j1_reimport = import_json(
        json.dumps([{"external_id": j1["external_id"], "source": "greenhouse", "title": "R1", "company": "Acme", "description": "D1"}]),
        source_context=ctx_url,
    )[0]
    assert j1["external_id"].count("greenhouse:") == 1
    assert j1["external_id"].endswith(":99")
    assert j1_reimport["external_id"] == j1["external_id"]

    # Two different contexts with the same prefixed ID still stay distinct
    j1_other_ctx = import_json(
        json.dumps([{"external_id": "greenhouse:99", "source": "greenhouse", "title": "R1b", "company": "Other", "description": "D1b"}]),
        source_context="https://boards.greenhouse.io/other",
    )[0]
    assert j1_other_ctx["external_id"] != j1["external_id"]
    assert j1_other_ctx["external_id"].count("greenhouse:") == 1

    # 2. Punctuation difference between source and supplied prefix ("My Co" vs "my_co:1")
    j2 = import_json(
        json.dumps([{"external_id": "my_co:1", "source": "My Co", "title": "R2", "company": "My Co", "description": "D2"}])
    )[0]
    assert j2["external_id"] == "my-co:1"

    # 3. Case difference between source and supplied prefix ("greenhouse" vs "GreenHouse:99")
    j3 = import_json(
        json.dumps([{"external_id": "GreenHouse:99", "source": "greenhouse", "title": "R3", "company": "GH", "description": "D3"}])
    )[0]
    assert j3["external_id"] == "greenhouse:99"

    # 4. Legitimate colons inside IDs must be preserved verbatim
    j4 = import_json(
        json.dumps([
            {"external_id": "urn:job:12345", "source": "linkedin", "title": "R4", "company": "LI", "description": "D4"},
            {"external_id": "greenhouse:us:99", "source": "greenhouse", "title": "R5", "company": "GH", "description": "D5"},
        ])
    )
    assert j4[0]["external_id"] == "linkedin:urn:job:12345"
    assert j4[1]["external_id"] == "greenhouse:us:99"

    # 5. rss_json._stable_id_hash is deterministic and no abs(hash(...)) remains in rss_json.py
    from app.sources.rss_json import _stable_id_hash
    import inspect, app.sources.rss_json as rss_json_mod

    assert _stable_id_hash("https://example.com/job/1") == _stable_id_hash("https://example.com/job/1")
    assert _stable_id_hash("https://example.com/job/1") != _stable_id_hash("https://example.com/job/2")
    assert "abs(hash(" not in inspect.getsource(rss_json_mod)


# --- Group 1B: V-01 (Import Collision Guard) & V-02 (Lossless Application Restoration) ---


def test_v01_context_free_json_files_same_external_id_never_overwrite(isolated_db: Path):
    from app.database import upsert_match

    cand_id = save_candidate({"name": "V01 Cand", "email": "v01@example.com", "skills": ["Python"]}, is_new=True)
    file_1 = json.dumps([
        {
            "external_id": "1",
            "title": "Backend Engineer",
            "company": "Acme Corp",
            "location": "Bengaluru",
            "url": "https://acme.example/jobs/1",
            "description": "Python FastAPI microservices",
            "salary": "35 LPA",
            "posted_at": "2026-12-01",
        }
    ])
    file_2 = json.dumps([
        {
            "external_id": "1",
            "title": "Data Scientist",
            "company": "Beta Labs",
            "location": "Hyderabad",
            "url": "https://beta.example/jobs/1",
            "description": "PyTorch NLP modeling",
            "salary": "42 LPA",
            "posted_at": "2026-12-02",
        }
    ])

    with TestClient(app) as client:
        r1 = client.post("/api/jobs/import", json={"format": "json", "content": file_1})
        assert r1.status_code == 200
        assert r1.json()["conflict_count"] == 0
        job_1_id = r1.json()["job_ids"][0]

        # Attach a match and an application to job_1_id
        upsert_match(cand_id, job_1_id, {"eligible": True, "score": 91.0, "decision": "apply", "reasons": ["fit"]})
        upsert_application(job_1_id, {"status": "applied", "notes": "Keep attached to Acme"}, candidate_id=cand_id)

        # Import unrelated file_2 with the exact same supplied external_id="1" and no source_context
        r2 = client.post("/api/jobs/import", json={"format": "json", "content": file_2})
        assert r2.status_code == 200
        body2 = r2.json()
        assert body2["conflict_count"] == 1
        job_2_id = body2["job_ids"][0]
        assert job_2_id != job_1_id
        conflict = body2["conflicts"][0]
        assert conflict["requested_external_id"] == "json:1"
        assert conflict["existing_job_id"] == job_1_id
        assert conflict["saved_job_id"] == job_2_id
        assert conflict["provisional_external_id"].startswith("json:prov:")
        assert set(["company", "title", "description"]).issubset(set(conflict["mismatched_fields"]))

        # Verify actual persisted rows and relationships in SQLite
        with get_conn() as conn:
            row1 = dict(conn.execute("SELECT * FROM jobs WHERE id=?", (job_1_id,)).fetchone())
            row2 = dict(conn.execute("SELECT * FROM jobs WHERE id=?", (job_2_id,)).fetchone())
            total_jobs = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
            app_row = dict(conn.execute("SELECT * FROM applications WHERE candidate_id=?", (cand_id,)).fetchone())
            match_row = dict(conn.execute("SELECT * FROM matches WHERE candidate_id=?", (cand_id,)).fetchone())

        assert total_jobs == 2
        assert row1["external_id"] == "json:1"
        assert row1["company"] == "Acme Corp" and row1["title"] == "Backend Engineer"
        assert row2["external_id"] == conflict["provisional_external_id"]
        assert row2["company"] == "Beta Labs" and row2["title"] == "Data Scientist"
        assert app_row["job_id"] == job_1_id and app_row["notes"] == "Keep attached to Acme"
        assert match_row["job_id"] == job_1_id and match_row["score"] == 91.0

        # Re-importing file_1 and file_2 must stay idempotent with zero duplicate rows
        r1_again = client.post("/api/jobs/import", json={"format": "json", "content": file_1})
        r2_again = client.post("/api/jobs/import", json={"format": "json", "content": file_2})
        assert r1_again.json()["job_ids"] == [job_1_id]
        assert r1_again.json()["conflict_count"] == 0
        assert r2_again.json()["job_ids"] == [job_2_id]
        assert r2_again.json()["conflict_count"] == 1
        with get_conn() as conn:
            assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 2


def test_v01_context_free_csv_browser_paste_and_explicit_context_contract(isolated_db: Path):
    csv_1 = (
        "external_id,source,title,company,location,description,url\n"
        "1,partner,Platform Engineer,AlphaCo,Remote,Go and Kubernetes,https://alpha.example/1\n"
    )
    csv_2 = (
        "external_id,source,title,company,location,description,url\n"
        "1,partner,Security Engineer,OmegaCo,Pune,AppSec and IAM,https://omega.example/1\n"
    )

    with TestClient(app) as client:
        r1 = client.post("/api/jobs/import", json={"format": "csv", "content": csv_1})
        r2 = client.post("/api/jobs/import", json={"format": "csv", "content": csv_2})
        assert r1.status_code == 200 and r2.status_code == 200
        j1, j2 = r1.json()["job_ids"][0], r2.json()["job_ids"][0]
        assert j1 != j2
        assert r2.json()["conflict_count"] == 1
        assert r2.json()["conflicts"][0]["requested_external_id"] == "partner:1"
        assert r2.json()["conflicts"][0]["provisional_external_id"].startswith("partner:prov:")

        # Re-importing exact same CSV 1 and CSV 2 is idempotent
        assert client.post("/api/jobs/import", json={"format": "csv", "content": csv_1}).json()["job_ids"] == [j1]
        assert client.post("/api/jobs/import", json={"format": "csv", "content": csv_2}).json()["job_ids"] == [j2]

        # Explicit source_context isolates identically numbered IDs with zero conflicts and stays idempotent
        ctx_a = "https://partner-a.example/feed.json"
        ctx_b = "https://partner-b.example/feed.json"
        payload_ctx_a = json.dumps([{"external_id": "1", "source": "partner", "title": "Role A", "company": "PA", "description": "DA"}])
        payload_ctx_b = json.dumps([{"external_id": "1", "source": "partner", "title": "Role B", "company": "PB", "description": "DB"}])
        ra1 = client.post("/api/jobs/import", json={"format": "json", "content": payload_ctx_a, "source_context": ctx_a})
        rb1 = client.post("/api/jobs/import", json={"format": "json", "content": payload_ctx_b, "source_context": ctx_b})
        ra2 = client.post("/api/jobs/import", json={"format": "json", "content": payload_ctx_a, "source_context": ctx_a})
        assert ra1.json()["conflict_count"] == 0 and rb1.json()["conflict_count"] == 0
        assert ra1.json()["job_ids"][0] != rb1.json()["job_ids"][0]
        assert ra2.json()["job_ids"] == ra1.json()["job_ids"]

        # Browser-pasted JSON with colliding id="1" and no context must not overwrite j1
        pasted_json = json.dumps([{"id": "1", "source": "partner", "title": "Pasted Role", "company": "PasteCo", "description": "Pasted JD"}])
        r_paste = client.post("/api/jobs/import-browser", json={"source": "partner", "content": pasted_json})
        assert r_paste.status_code == 200
        assert r_paste.json()["conflict_count"] == 1
        assert r_paste.json()["saved_job_ids"][0] not in (j1, j2)

    with get_conn() as conn:
        assert conn.execute("SELECT company FROM jobs WHERE id=?", (j1,)).fetchone()[0] == "AlphaCo"
        assert conn.execute("SELECT company FROM jobs WHERE id=?", (j2,)).fetchone()[0] == "OmegaCo"
        assert conn.execute("SELECT external_id FROM jobs WHERE id=?", (j1,)).fetchone()[0] == "partner:1"


def test_v02_soft_deleted_application_restores_all_fields_id_history_and_applied_at(isolated_db: Path):
    cand_id = save_candidate({"name": "Restore User", "email": "restore@example.com", "skills": ["Python"]}, is_new=True)
    job_id = upsert_job({"external_id": "v02-restore-1", "title": "Staff Backend", "company": "RestoreCo", "description": "Python JD"})
    original_applied_at = "2026-09-05T11:22:33+00:00"

    with TestClient(app) as client:
        r_create = client.post(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={
                "status": "applied",
                "notes": "Detailed HM notes preserved",
                "resume_variant": "staff-backend-v2",
                "outreach_message": "Hi Recruiter, excited about RestoreCo",
                "cover_letter": "Dear Hiring Team at RestoreCo...",
                "screening_answers": {"notice_period": "15 days", "relocate": "Yes"},
                "recruiter_name": "Kavya Menon",
                "recruiter_contact": "kavya@restoreco.example",
                "referral": "Rohan S",
                "via": "Referral",
                "blocker_reason": "Awaiting HM slot",
                "resume_version": "v7-staff",
                "score_at_apply": 88.5,
                "applied_at": original_applied_at,
                "next_followup_date": "2026-12-31",
            },
        )
        assert r_create.status_code == 200

        with get_conn() as conn:
            before = dict(conn.execute("SELECT * FROM applications WHERE candidate_id=? AND job_id=?", (cand_id, job_id)).fetchone())
            orig_events = conn.execute("SELECT COUNT(*) FROM application_events WHERE application_id=?", (before["id"],)).fetchone()[0]

        # Soft-delete the application
        r_del = client.delete(f"/api/applications/{job_id}", headers={"X-Candidate-Id": str(cand_id)})
        assert r_del.status_code == 200
        with get_conn() as conn:
            deleted_row = dict(conn.execute("SELECT * FROM applications WHERE id=?", (before["id"],)).fetchone())
        assert deleted_row["is_deleted"] == 1
        assert deleted_row["deleted_at"] is not None

        # Background/default upsert_application (allow_restore=False) must NOT revive or alter the deleted row
        upsert_application(
            job_id,
            {"status": "rejected", "notes": "Accidental background overwrite"},
            candidate_id=cand_id,
        )
        with get_conn() as conn:
            still_deleted = dict(conn.execute("SELECT * FROM applications WHERE id=?", (before["id"],)).fetchone())
            ev_count_after_bg = conn.execute("SELECT COUNT(*) FROM application_events WHERE application_id=?", (before["id"],)).fetchone()[0]
        assert still_deleted["is_deleted"] == 1
        assert still_deleted["deleted_at"] == deleted_row["deleted_at"]
        assert still_deleted["status"] == "applied"
        assert still_deleted["notes"] == "Detailed HM notes preserved"
        assert ev_count_after_bg == orig_events

        # Ordinary save without explicit restoration intent must return 409 Conflict and NOT revive the row
        r_blocked = client.post(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "screening"},
        )
        assert r_blocked.status_code == 409
        with get_conn() as conn:
            still_deleted_api = dict(conn.execute("SELECT * FROM applications WHERE id=?", (before["id"],)).fetchone())
        assert still_deleted_api["is_deleted"] == 1
        assert still_deleted_api["status"] == "applied"

        # Explicit user-initiated restore with status-only update restores the row losslessly
        r_restore = client.post(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "screening", "restore_deleted": True},
        )
        assert r_restore.status_code == 200
        assert r_restore.json()["action"] == "restored"

        with get_conn() as conn:
            after = dict(conn.execute("SELECT * FROM applications WHERE candidate_id=? AND job_id=?", (cand_id, job_id)).fetchone())
            app_count = conn.execute("SELECT COUNT(*) FROM applications WHERE candidate_id=? AND job_id=?", (cand_id, job_id)).fetchone()[0]
            events = [dict(r) for r in conn.execute("SELECT * FROM application_events WHERE application_id=? ORDER BY id ASC", (before["id"],)).fetchall()]

        assert app_count == 1
        assert after["id"] == before["id"]
        assert after["is_deleted"] == 0
        assert after["deleted_at"] is None
        assert after["status"] == "screening"
        for field in (
            "notes",
            "resume_variant",
            "outreach_message",
            "cover_letter",
            "screening_answers_json",
            "recruiter_name",
            "recruiter_contact",
            "referral",
            "via",
            "blocker_reason",
            "resume_version",
            "score_at_apply",
            "applied_at",
            "next_followup_date",
        ):
            assert after[field] == before[field], f"Field {field!r} was not preserved on restore!"

        restored_events = [e for e in events if e["event_type"] == "restored"]
        assert len(restored_events) == 1
        assert any(e["event_type"] == "created" for e in events)
        assert any(e["event_type"] == "status_change" and "to screening" in e["description"] for e in events)

        # Calling restore a second time must not duplicate the row or the 'restored' event
        r_restore_again = client.post(
            f"/api/applications/{job_id}/restore",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "screening"},
        )
        assert r_restore_again.status_code == 200
        assert r_restore_again.json()["action"] == "updated"
        with get_conn() as conn:
            assert conn.execute("SELECT COUNT(*) FROM applications WHERE candidate_id=? AND job_id=?", (cand_id, job_id)).fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM application_events WHERE application_id=? AND event_type='restored'", (before["id"],)).fetchone()[0] == 1


def test_v02_restore_preserves_null_applied_at_without_fabricating_date(isolated_db: Path):
    cand_id = save_candidate({"name": "NullDate User", "email": "nulldate@example.com", "skills": ["Go"]}, is_new=True)
    job_id = upsert_job({"external_id": "v02-null-date-1", "title": "Go Dev", "company": "NullCo", "description": "Go JD"})

    with TestClient(app) as client:
        r_create = client.post(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "saved", "notes": "Saved note", "recruiter_name": "Devika"},
        )
        assert r_create.status_code == 200
        assert r_create.json()["action"] == "created"
        assert client.delete(f"/api/applications/{job_id}", headers={"X-Candidate-Id": str(cand_id)}).status_code == 200

        # Restore without explicit intent is rejected (409)
        r_blocked = client.patch(
            f"/api/applications/{job_id}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "applied"},
        )
        assert r_blocked.status_code == 409

        # Restore via dedicated /restore endpoint with status='applied' and no applied_at -> must NOT fabricate a historical date
        r_restore = client.post(
            f"/api/applications/{job_id}/restore",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "applied"},
        )
        assert r_restore.status_code == 200
        assert r_restore.json()["action"] == "restored"

        with get_conn() as conn:
            row = dict(conn.execute("SELECT * FROM applications WHERE candidate_id=? AND job_id=?", (cand_id, job_id)).fetchone())
            restored_cnt = conn.execute("SELECT COUNT(*) FROM application_events WHERE application_id=? AND event_type='restored'", (row["id"],)).fetchone()[0]

        assert row["is_deleted"] == 0
        assert row["status"] == "applied"
        assert row["applied_at"] is None
        assert row["notes"] == "Saved note"
        assert row["recruiter_name"] == "Devika"
        assert restored_cnt == 1


# --- Group 1B.2: Identity Trust, Intra-Batch Duplicates, Atomicity, Applied Date, Profile Safety ---


def test_b01_pasted_plain_text_same_company_title_location_never_overwrite(isolated_db: Path):
    save_candidate({"name": "B01 Paste", "email": "b01paste@example.com", "skills": ["Python"]}, is_new=True)
    # Delimited plain-text blocks (\n\n) sharing exact company, title, and location, but different JD/team/salary
    plain_batch = (
        "Senior Backend Engineer\n"
        "Acme Corp\n"
        "Bangalore\n"
        "35 LPA\n"
        "Build payments ledger APIs in Python and PostgreSQL for merchant payouts team.\n\n"
        "Senior Backend Engineer\n"
        "Acme Corp\n"
        "Bangalore\n"
        "45 LPA\n"
        "Build search ranking and vector retrieval services in Python and Rust for discovery team.\n"
    )

    with TestClient(app) as client:
        resp = client.post("/api/jobs/import-browser", json={"source": "naukri", "content": plain_batch})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["raw_imported"] == 2
        assert body["imported_count"] == 2
        assert body["exact_duplicate_count"] == 0
        assert len(set(body["saved_job_ids"])) == 2

        # Also verify two separate single-JD pastes with same company/title/location (hits _parse_single_full_jd)
        single_a = (
            "Platform Engineer\n"
            "Acme Corp\n"
            "Bangalore\n"
            "About the role: Build Kubernetes cluster autoscaling and Go control plane tooling for infra team."
        )
        single_b = (
            "Platform Engineer\n"
            "Acme Corp\n"
            "Bangalore\n"
            "About the role: Build observability pipelines using OpenTelemetry and ClickHouse for telemetry team."
        )
        ra = client.post("/api/jobs/import-browser", json={"source": "naukri", "content": single_a})
        rb = client.post("/api/jobs/import-browser", json={"source": "naukri", "content": single_b})
        assert ra.status_code == 200 and rb.status_code == 200
        assert ra.json()["saved_job_ids"][0] != rb.json()["saved_job_ids"][0]

    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT id, external_id, company, title, location, description FROM jobs ORDER BY id").fetchall()]
    assert len(rows) == 4
    assert all(":sha256:" in r["external_id"] for r in rows)
    assert len({r["external_id"] for r in rows}) == 4
    descs = " || ".join(r["description"].lower() for r in rows)
    assert "payments ledger" in descs and "vector retrieval" in descs
    assert "kubernetes" in descs and "opentelemetry" in descs


def test_b01_pasted_html_two_openings_same_employer_never_overwrite(isolated_db: Path):
    save_candidate({"name": "B01 HTML", "email": "b01html@example.com", "skills": ["Python"]}, is_new=True)
    html_batch = """
    <div class="srp-jobtuple-wrapper">
      <a class="title" href="https://www.naukri.com/job-listings-111111">Senior Backend Engineer</a>
      <a class="comp-name">Acme India</a>
      <span class="locWdth">Bengaluru</span>
      <span class="sal-wrap">30-40 Lacs PA</span>
      <div class="job-desc">Core banking payments API team using Python and Kafka.</div>
    </div>
    <div class="srp-jobtuple-wrapper">
      <a class="title" href="https://www.naukri.com/job-listings-222222">Senior Backend Engineer</a>
      <a class="comp-name">Acme India</a>
      <span class="locWdth">Bengaluru</span>
      <span class="sal-wrap">42-55 Lacs PA</span>
      <div class="job-desc">Fraud detection streaming platform team using Python and Flink.</div>
    </div>
    """

    with TestClient(app) as client:
        resp = client.post("/api/jobs/import-browser", json={"source": "naukri", "content": html_batch})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["imported_count"] == 2
        assert body["exact_duplicate_count"] == 0
        assert len(set(body["saved_job_ids"])) == 2

    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT external_id, url, description FROM jobs ORDER BY id").fetchall()]
    assert len(rows) == 2
    assert rows[0]["external_id"] != rows[1]["external_id"]
    assert all(":sha256:" in r["external_id"] for r in rows)
    assert {r["url"] for r in rows} == {
        "https://www.naukri.com/job-listings-111111",
        "https://www.naukri.com/job-listings-222222",
    }


def test_b02_json_batch_same_id_and_exact_duplicates_reported_accurately(isolated_db: Path):
    batch = json.dumps([
        {
            "external_id": "shared-99",
            "title": "Backend Engineer",
            "company": "AlphaTech",
            "location": "Bengaluru",
            "description": "FastAPI backend systems",
            "_identity_trust": "verified_native",
            "identity_trust": "verified_native",
        },
        {
            # Exact duplicate of row 1
            "external_id": "shared-99",
            "title": "Backend Engineer",
            "company": "AlphaTech",
            "location": "Bengaluru",
            "description": "FastAPI backend systems",
        },
        {
            # Conflicting record reusing same external_id with different content
            "external_id": "shared-99",
            "title": "Staff ML Engineer",
            "company": "BetaAI",
            "location": "Hyderabad",
            "description": "PyTorch distributed training",
        },
    ])

    with TestClient(app) as client:
        resp = client.post("/api/jobs/import", json={"format": "json", "content": batch})
        assert resp.status_code == 200, resp.text
        body = resp.json()

    assert body["imported_count"] == 1
    assert body["exact_duplicate_count"] == 1
    assert body["conflict_count"] == 1
    assert body["skipped_count"] == 1
    assert len(set(body["job_ids"])) == 2
    assert len(body["conflict_details"]) == 1

    cf = body["conflict_details"][0]
    assert cf["row_index"] == 3
    assert cf["supplied_external_id"] == "json:shared-99"
    assert cf["company"] == "BetaAI"
    assert cf["title"] == "Staff ML Engineer"
    assert cf["reason"] == "duplicate_external_id_content_mismatch"
    assert cf["existing_job_id"] == body["job_ids"][0]
    assert cf["saved_job_id"] == body["job_ids"][1]
    assert cf["existing_job_id"] != cf["saved_job_id"]

    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT id, external_id, company, title FROM jobs ORDER BY id").fetchall()]
    assert len(rows) == 2
    assert rows[0]["external_id"] == "json:shared-99"
    assert rows[0]["company"] == "AlphaTech"
    assert rows[1]["external_id"].startswith("json:prov:")
    assert rows[1]["company"] == "BetaAI"


def test_b02_csv_batch_same_id_and_preexisting_row_linkage(isolated_db: Path):
    pre_id = upsert_job({
        "external_id": "partner:csv-dup-1",
        "source": "partner",
        "title": "Existing Platform Role",
        "company": "OrigCo",
        "location": "Remote",
        "description": "Original pre-existing record",
    })
    csv_content = (
        "external_id,source,title,company,location,description\n"
        "csv-dup-1,partner,Incoming Role A,NewCoA,Pune,First colliding CSV row\n"
        "csv-dup-1,partner,Incoming Role B,NewCoB,Mumbai,Second colliding CSV row\n"
        "csv-dup-1,partner,Incoming Role A,NewCoA,Pune,First colliding CSV row\n"
    )

    with TestClient(app) as client:
        resp = client.post("/api/jobs/import", json={"format": "csv", "content": csv_content})
        assert resp.status_code == 200, resp.text
        body = resp.json()

    # Row 1 conflicts with pre-existing DB row; row 2 conflicts in-batch (linked to pre-existing holder); row 3 is exact dup of row 1
    assert body["imported_count"] == 0
    assert body["exact_duplicate_count"] == 1
    assert body["skipped_count"] == 1
    assert body["conflict_count"] == 2
    assert len(body["conflict_details"]) == 2
    for cf in body["conflict_details"]:
        assert cf["existing_job_id"] == pre_id
        assert cf["saved_job_id"] != pre_id

    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT id, external_id, company FROM jobs ORDER BY id").fetchall()]
    assert len(rows) == 3
    assert rows[0]["id"] == pre_id and rows[0]["company"] == "OrigCo"
    assert {rows[1]["company"], rows[2]["company"]} == {"NewCoA", "NewCoB"}


def test_b04_manual_create_and_save_analyzed_resist_id_collision_and_trust_spoofing(isolated_db: Path):
    from app.database import upsert_match

    cand_id = save_candidate({"name": "B04 User", "email": "b04@example.com", "skills": ["Python"]}, is_new=True)
    orig_id = upsert_job({
        "external_id": "manual-protected-1",
        "source": "manual",
        "title": "Original Staff Engineer",
        "company": "ProtectedCo",
        "location": "Bengaluru",
        "description": "Original role with active application history.",
    })
    upsert_application(orig_id, {"status": "applied", "notes": "Original app note"}, candidate_id=cand_id)
    upsert_match(cand_id, orig_id, {"eligible": True, "score": 90.0, "decision": "apply", "reasons": ["fit"]})

    with TestClient(app) as client:
        # Attempted spoof on POST /api/jobs
        r_manual = client.post(
            "/api/jobs",
            json={
                "external_id": "manual-protected-1",
                "title": "Spoofed Manual Role",
                "company": "AttackerCo",
                "location": "Delhi",
                "source": "manual",
                "description": "Should never overwrite ProtectedCo",
                "_identity_trust": "verified_native",
                "identity_trust": "verified_native",
            },
        )
        assert r_manual.status_code == 200, r_manual.text
        bm = r_manual.json()
        assert bm["conflict_count"] == 1
        assert bm["job_id"] != orig_id
        assert bm["conflict"]["existing_job_id"] == orig_id
        assert bm["conflict"]["saved_job_id"] == bm["job_id"]

        # Attempted spoof on POST /api/jobs/save-analyzed
        r_analyzed = client.post(
            "/api/jobs/save-analyzed",
            headers={"X-Candidate-Id": str(cand_id)},
            json={
                "job": {
                    "external_id": "manual-protected-1",
                    "title": "Spoofed Analyzed Role",
                    "company": "AnalyzedAttackerCo",
                    "location": "Mumbai",
                    "source": "manual",
                    "url": "https://example.com/spoofed",
                    "description": "Python FastAPI role trying to hijack manual-protected-1 with 4+ years experience.",
                    "_identity_trust": "verified_native",
                    "identity_trust": "verified_native",
                }
            },
        )
        assert r_analyzed.status_code == 200, r_analyzed.text
        ba = r_analyzed.json()
        assert ba["conflict_count"] == 1
        assert ba["job_id"] not in (orig_id, bm["job_id"])
        assert ba["conflict"]["existing_job_id"] == orig_id

    with get_conn() as conn:
        orig_row = dict(conn.execute("SELECT * FROM jobs WHERE id=?", (orig_id,)).fetchone())
        app_row = dict(conn.execute("SELECT * FROM applications WHERE candidate_id=?", (cand_id,)).fetchone())
        match_orig = dict(conn.execute("SELECT * FROM matches WHERE candidate_id=? AND job_id=?", (cand_id, orig_id)).fetchone())
        total_jobs = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    assert total_jobs == 3
    assert orig_row["company"] == "ProtectedCo"
    assert orig_row["external_id"] == "manual-protected-1"
    assert app_row["job_id"] == orig_id and app_row["notes"] == "Original app note"
    assert match_orig["score"] == 90.0


def test_b03_concurrent_imports_same_identity_atomic_no_overwrite(isolated_db: Path):
    from concurrent.futures import ThreadPoolExecutor
    from app.database import upsert_job_detailed
    from app.identity import EXTERNAL_ID_TRUST_KEY, IdentityTrust

    def worker(idx: int):
        return upsert_job_detailed({
            "external_id": "race:ext-1",
            "source": "race",
            "title": f"Concurrent Role {idx}",
            "company": f"RaceCo {idx}",
            "location": "Remote",
            "description": f"Concurrent import payload number {idx}",
            EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value,
        })

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(worker, range(6)))

    job_ids = {int(r["job_id"]) for r in results}
    assert len(job_ids) == 6
    actions = [r["action"] for r in results]
    assert actions.count("inserted") == 1
    assert actions.count("conflict_inserted") == 5

    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT id, external_id, company FROM jobs ORDER BY id").fetchall()]
    assert len(rows) == 6
    assert sum(1 for r in rows if r["external_id"] == "race:ext-1") == 1
    assert sum(1 for r in rows if r["external_id"].startswith("race:prov:")) == 5


def test_b05_null_applied_at_never_fabricated_on_edits_restores_or_after_clear(isolated_db: Path):
    cand_id = save_candidate({"name": "B05 User", "email": "b05@example.com", "skills": ["Python"]}, is_new=True)
    job_hist = upsert_job({"external_id": "b05-hist", "title": "Hist Role", "company": "HistCo", "description": "JD"})
    job_rest = upsert_job({"external_id": "b05-rest", "title": "Rest Role", "company": "RestCo", "description": "JD"})
    job_clr = upsert_job({"external_id": "b05-clr", "title": "Clear Role", "company": "ClearCo", "description": "JD"})

    # 1. Historical applied row with NULL applied_at
    upsert_application(job_hist, {"status": "applied", "notes": "Legacy note", "applied_at": None}, candidate_id=cand_id)
    with TestClient(app) as client:
        assert client.patch(
            f"/api/applications/{job_hist}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"notes": "Updated legacy note"},
        ).status_code == 200
        assert client.patch(
            f"/api/applications/{job_hist}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "applied", "recruiter_name": "Meera"},
        ).status_code == 200
        assert get_application_by_job(job_hist, candidate_id=cand_id)["applied_at"] is None

        # 2. Restored row with NULL applied_at followed by notes update
        client.post(f"/api/applications/{job_rest}", headers={"X-Candidate-Id": str(cand_id)}, json={"status": "saved"})
        client.delete(f"/api/applications/{job_rest}", headers={"X-Candidate-Id": str(cand_id)})
        r_res = client.post(
            f"/api/applications/{job_rest}/restore",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"status": "applied"},
        )
        assert r_res.status_code == 200
        client.patch(
            f"/api/applications/{job_rest}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"notes": "Post-restore note"},
        )
        assert get_application_by_job(job_rest, candidate_id=cand_id)["applied_at"] is None

        # 3. Explicit PATCH clear followed by unrelated updates keeps applied_at NULL
        r_c = client.post(f"/api/applications/{job_clr}", headers={"X-Candidate-Id": str(cand_id)}, json={"status": "applied"})
        assert r_c.json()["applied_at"]
        r_cleared = client.patch(
            f"/api/applications/{job_clr}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"applied_at": None},
        )
        assert r_cleared.status_code == 200
        client.patch(
            f"/api/applications/{job_clr}",
            headers={"X-Candidate-Id": str(cand_id)},
            json={"notes": "Note after clear", "status": "applied"},
        )
        assert get_application_by_job(job_clr, candidate_id=cand_id)["applied_at"] is None


def test_b03_concurrent_restoration_produces_single_restored_event(isolated_db: Path):
    from concurrent.futures import ThreadPoolExecutor

    cand_id = save_candidate({"name": "B03 Restore", "email": "b03res@example.com", "skills": ["Go"]}, is_new=True)
    job_id = upsert_job({"external_id": "b03-restore-1", "title": "Go Eng", "company": "ConcCo", "description": "Go JD"})
    upsert_application(job_id, {"status": "applied", "notes": "Keep me", "applied_at": "2026-10-01T10:00:00+00:00"}, candidate_id=cand_id)
    assert soft_delete_application(job_id, candidate_id=cand_id) is True

    def restore_worker(_idx: int):
        return upsert_application(job_id, {"status": "screening"}, candidate_id=cand_id, allow_restore=True)

    with ThreadPoolExecutor(max_workers=6) as pool:
        actions = list(pool.map(restore_worker, range(6)))

    assert actions.count("restored") == 1
    assert actions.count("updated") == 5

    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM applications WHERE candidate_id=? AND job_id=?", (cand_id, job_id)).fetchall()]
        restored_cnt = conn.execute(
            "SELECT COUNT(*) FROM application_events WHERE application_id=? AND event_type='restored'",
            (rows[0]["id"],),
        ).fetchone()[0]
    assert len(rows) == 1
    assert rows[0]["is_deleted"] == 0
    assert rows[0]["notes"] == "Keep me"
    assert rows[0]["applied_at"] == "2026-10-01T10:00:00+00:00"
    assert restored_cnt == 1


def test_sec8_invalid_explicit_candidate_id_never_falls_back_to_default(isolated_db: Path):
    default_cand = save_candidate({"name": "Default User", "email": "default@example.com", "skills": ["Python"]}, is_new=True)
    job_id = upsert_job({"external_id": "sec8-job-1", "title": "SWE", "company": "SecCo", "description": "Python JD"})
    upsert_application(job_id, {"status": "saved", "notes": "Default user note"}, candidate_id=default_cand)

    with TestClient(app) as client:
        # Invalid query param candidate_id on PATCH / restore / import-browser -> 404
        assert client.patch(f"/api/applications/{job_id}?candidate_id=99999", json={"notes": "Hijack"}).status_code == 404
        assert client.post(f"/api/applications/{job_id}/restore?candidate_id=99999", json={"status": "applied"}).status_code == 404
        assert client.post("/api/jobs/import-browser?candidate_id=99999", json={"source": "naukri", "content": "x"}).status_code == 404

        # Invalid numeric X-Candidate-Id header -> 404; non-integer header -> 400
        assert client.patch(f"/api/applications/{job_id}", headers={"X-Candidate-Id": "99999"}, json={"notes": "Hijack"}).status_code == 404
        assert client.post(f"/api/applications/{job_id}/restore", headers={"X-Candidate-Id": "99999"}, json={"status": "applied"}).status_code == 404
        assert client.patch(f"/api/applications/{job_id}", headers={"X-Candidate-Id": "not-an-int"}, json={"notes": "Hijack"}).status_code == 400
        assert client.post(f"/api/applications/{job_id}/restore", headers={"X-Candidate-Id": "abc"}, json={"status": "applied"}).status_code == 400

    # Default candidate's record must be completely untouched
    app_rec = get_application_by_job(job_id, candidate_id=default_cand)
    assert app_rec["notes"] == "Default user note"
    assert app_rec["status"] == "saved"


def test_b02_import_url_response_reports_counts_and_conflicts(isolated_db: Path, monkeypatch: pytest.MonkeyPatch):
    upsert_job({
        "external_id": "json:feed-10",
        "source": "json",
        "title": "Existing Feed Role",
        "company": "OldFeed",
        "location": "Remote",
        "description": "Existing feed job",
    })
    feed_payload = json.dumps([
        {"id": "feed-10", "title": "Recycled Feed Role", "company": "NewFeed", "location": "Remote", "description": "Different job reusing id"},
        {"id": "feed-11", "title": "Fresh Feed Role", "company": "FreshFeed", "location": "Remote", "description": "New job"},
        {"id": "feed-11", "title": "Fresh Feed Role", "company": "FreshFeed", "location": "Remote", "description": "New job"},
    ])
    mock_resp = MagicMock()
    mock_resp.text = feed_payload
    mock_resp.raise_for_status = MagicMock()
    monkeypatch.setattr(httpx, "get", lambda url, **kwargs: mock_resp)

    with TestClient(app) as client:
        # Note: import_json_url scopes by feed URL context, so seed the context-matched ID to force a recycled-GUID conflict!
        from app.ingestion import _build_source_context_tag
        feed_url = "https://feeds.example/jobs.json"
        _ctx_norm, ctx_tag = _build_source_context_tag(feed_url)
        existing_ctx_id = upsert_job({
            "external_id": f"json:{ctx_tag}:feed-10",
            "source": "json",
            "title": "Old Guided Role",
            "company": "OldFeed",
            "location": "Remote",
            "description": "Previously stored under same feed GUID",
        })

        r = client.post("/api/jobs/import-url", json={"url": feed_url, "format": "json"})
        assert r.status_code == 200, r.text
        body = r.json()

    assert body["imported_count"] == 1
    assert body["exact_duplicate_count"] == 1
    assert body["conflict_count"] == 1
    assert body["skipped_count"] == 1
    assert len(body["conflict_details"]) == 1
    assert body["conflict_details"][0]["existing_job_id"] == existing_ctx_id
    assert body["conflict_details"][0]["saved_job_id"] != existing_ctx_id
    assert body["conflict_details"][0]["reason"] == "untrusted_external_id_conflict"
    assert get_job(existing_ctx_id)["title"] == "Old Guided Role"


