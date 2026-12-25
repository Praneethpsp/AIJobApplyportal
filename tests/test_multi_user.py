import os
import pytest
from fastapi.testclient import TestClient

from app.database import (
    init_db,
    get_conn,
    create_candidate,
    list_candidates,
    get_candidate,
    soft_delete_candidate,
    restore_candidate,
    upsert_application,
    list_applications,
    soft_delete_application,
    upsert_match,
    list_matches,
    add_notification,
    list_notifications,
    delete_notification,
    clear_all_notifications,
)
from app.main import app


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_multi_user.db")
    monkeypatch.setenv("JOB_AGENT_DB", test_db)
    init_db()


def test_multi_user_creation_and_listing():
    with TestClient(app) as client:
        # Initial state: 1 default candidate created by init_db or 0
        initial_cands = client.get("/api/candidates").json()
        
        # 1. Create User A
        user_a = {
            "name": "Alice Backend",
            "email": "alice@company.com",
            "phone": "+91 9876543210",
            "total_experience": 4.0,
            "skills": ["Java", "Spring Boot", "Kafka"],
            "target_roles": ["Java Developer", "Backend Engineer"],
            "target_locations": ["Bangalore", "Remote"],
        }
        res_a = client.post("/api/candidates", json=user_a)
        assert res_a.status_code == 200
        a_id = res_a.json()["candidate_id"]
        assert a_id > 0
        assert res_a.json()["profile"]["name"] == "Alice Backend"

        # 2. Create User B
        user_b = {
            "name": "Bob Frontend",
            "email": "bob@company.com",
            "phone": "+91 9123456780",
            "total_experience": 2.5,
            "skills": ["React", "TypeScript", "TailwindCSS"],
            "target_roles": ["Frontend Engineer", "UI Developer"],
            "target_locations": ["Hyderabad", "Remote"],
        }
        res_b = client.post("/api/candidates", json=user_b)
        assert res_b.status_code == 200
        b_id = res_b.json()["candidate_id"]
        assert b_id > 0
        assert b_id != a_id

        # 3. List candidates
        cands = client.get("/api/candidates").json()
        ids = [c["id"] for c in cands]
        assert a_id in ids
        assert b_id in ids


def test_user_switching_and_isolation():
    with TestClient(app) as client:
        # Create User A & B
        res_a = client.post("/api/candidates", json={"name": "Alice A", "email": "a@test.com", "skills": ["Python"]})
        res_b = client.post("/api/candidates", json={"name": "Bob B", "email": "b@test.com", "skills": ["Go"]})
        a_id = res_a.json()["candidate_id"]
        b_id = res_b.json()["candidate_id"]

        # Fetch profile with X-Candidate-Id header
        prof_a = client.get("/api/candidate", headers={"X-Candidate-Id": str(a_id)}).json()
        prof_b = client.get("/api/candidate", headers={"X-Candidate-Id": str(b_id)}).json()
        assert prof_a["name"] == "Alice A"
        assert prof_b["name"] == "Bob B"

        # Add sample job
        job_res = client.post("/api/jobs", json={"title": "Platform Lead", "company": "Tech Corp", "description": "Platform role"})
        job_id = job_res.json()["job_id"]

        # User A saves application
        client.post(f"/api/applications/{job_id}", json={"status": "applied", "notes": "Alice applied"}, headers={"X-Candidate-Id": str(a_id)})

        # User B saves application with different status
        client.post(f"/api/applications/{job_id}", json={"status": "screening", "notes": "Bob screening"}, headers={"X-Candidate-Id": str(b_id)})

        # Verify application isolation
        apps_a = client.get("/api/applications", headers={"X-Candidate-Id": str(a_id)}).json()
        apps_b = client.get("/api/applications", headers={"X-Candidate-Id": str(b_id)}).json()

        assert len(apps_a) == 1
        assert apps_a[0]["status"] == "applied"
        assert apps_a[0]["notes"] == "Alice applied"

        assert len(apps_b) == 1
        assert apps_b[0]["status"] == "screening"
        assert apps_b[0]["notes"] == "Bob screening"


def test_soft_delete_and_restore():
    with TestClient(app) as client:
        res_a = client.post("/api/candidates", json={"name": "User One", "email": "one@test.com"})
        res_b = client.post("/api/candidates", json={"name": "User Two", "email": "two@test.com"})
        a_id = res_a.json()["candidate_id"]
        b_id = res_b.json()["candidate_id"]

        # Soft delete User Two
        del_res = client.delete(f"/api/candidates/{b_id}")
        assert del_res.status_code == 200
        assert del_res.json()["status"] == "deleted"

        # Check that User Two is NOT returned in active candidates
        active_cands = client.get("/api/candidates").json()
        active_ids = [c["id"] for c in active_cands]
        assert b_id not in active_ids

        # Check that User Two IS returned when include_deleted=true
        all_cands = client.get("/api/candidates?include_deleted=true").json()
        all_ids = [c["id"] for c in all_cands]
        assert b_id in all_ids

        # Verify database record still exists (soft-delete guarantee)
        with get_conn() as conn:
            row = conn.execute("SELECT * FROM candidate_profiles WHERE id=?", (b_id,)).fetchone()
            assert row is not None
            assert row["is_deleted"] == 1
            assert row["deleted_at"] is not None

        # Restore User Two
        restore_res = client.post(f"/api/candidates/{b_id}/restore")
        assert restore_res.status_code == 200
        assert restore_res.json()["status"] == "restored"

        # Verify User Two is active again
        active_cands_after = client.get("/api/candidates").json()
        assert b_id in [c["id"] for c in active_cands_after]


def test_cannot_delete_last_candidate():
    with TestClient(app) as client:
        # Create 2 candidates
        res1 = client.post("/api/candidates", json={"name": "Sole User 1", "email": "sole1@test.com"})
        res2 = client.post("/api/candidates", json={"name": "Sole User 2", "email": "sole2@test.com"})
        c1_id = res1.json()["candidate_id"]
        c2_id = res2.json()["candidate_id"]

        # Delete user 2
        del2 = client.delete(f"/api/candidates/{c2_id}")
        assert del2.status_code == 200

        # Try to delete the only remaining user (should fail)
        del_fail = client.delete(f"/api/candidates/{c1_id}")
        assert del_fail.status_code == 400
        assert "at least one active user profile must remain" in del_fail.json()["detail"].lower()


def test_resume_upload_new_user_vs_update():
    with TestClient(app) as client:
        # Upload resume with is_new_user=true
        resume_text = b"Charlie Cloud\nTotal experience: 5 years\nAWS 5 years\nKubernetes 4 years\ncharlie@cloud.com"
        res_new = client.post(
            "/api/candidate/resume?is_new_user=true",
            files={"file": ("resume.txt", resume_text, "text/plain")}
        )
        assert res_new.status_code == 200
        new_id = res_new.json()["candidate_id"]
        assert res_new.json()["profile"]["name"] == "Charlie Cloud"

        # Verify candidate exists in candidates list
        cands = client.get("/api/candidates").json()
        assert new_id in [c["id"] for c in cands]

        # Upload updated resume for existing candidate
        updated_resume = b"Charlie Cloud Senior\nTotal experience: 6 years\nAWS 6 years\nKubernetes 5 years\ncharlie@cloud.com"
        res_update = client.post(
            f"/api/candidate/resume?candidate_id={new_id}",
            files={"file": ("resume.txt", updated_resume, "text/plain")}
        )
        assert res_update.status_code == 200
        assert res_update.json()["candidate_id"] == new_id
        assert res_update.json()["profile"]["name"] == "Charlie Cloud Senior"


def test_roles_accumulation_and_matches_persistence():
    with TestClient(app) as client:
        # 1. Create a user with initial role
        res_cand = client.post("/api/candidates", json={
            "name": "Dev Dave",
            "email": "dave@example.com",
            "total_experience": 5.0,
            "skills": ["Python", "Django", "PostgreSQL", "React", "TypeScript"],
            "target_roles": ["Backend Developer"],
            "target_locations": ["Bangalore", "Remote"],
        })
        cand_id = res_cand.json()["candidate_id"]
        headers = {"X-Candidate-Id": str(cand_id)}

        # 2. Add Job 1 (Backend role)
        j1 = client.post("/api/jobs", json={
            "title": "Senior Backend Developer",
            "company": "DataCorp",
            "location": "Bangalore",
            "description": "Looking for Senior Backend Developer with Python and Django. 5 years experience.",
            "skills": ["Python", "Django"],
            "experience_text": "5+ years",
        }).json()
        j1_id = j1["job_id"]

        # Run matching
        m1_res = client.post("/api/match/run", headers=headers).json()
        assert m1_res["eligible"] >= 1

        matches_run1 = client.get("/api/matches?eligible_only=true", headers=headers).json()
        m1_ids = [m["job_id"] for m in matches_run1]
        assert j1_id in m1_ids

        # 3. User now updates search config adding a new role "Frontend Engineer"
        cfg_res = client.post("/api/search/config", json={
            "target_roles": ["Frontend Engineer"],
            "target_locations": ["Remote", "Bangalore"],
            "experience_years": 5.0,
            "min_salary": None,
            "strict_ctc_filter": False,
        }, headers=headers)
        assert cfg_res.status_code == 200

        # Verify roles ACCUMULATED (both Frontend Engineer and Backend Developer are present)
        saved_cfg = client.get("/api/search/config", headers=headers).json()
        assert "Frontend Engineer" in saved_cfg["target_roles"]
        assert any("backend" in r.lower() for r in saved_cfg["target_roles"])

        # 4. Add Job 2 (Frontend role)
        j2 = client.post("/api/jobs", json={
            "title": "Lead Frontend Engineer",
            "company": "WebCorp",
            "location": "Bangalore",
            "description": "Lead Frontend Engineer with React and TypeScript. 4+ years required.",
            "skills": ["React", "TypeScript"],
            "experience_text": "4+ years",
        }).json()
        j2_id = j2["job_id"]

        # 5. Run matching or discovery run
        m2_res = client.post("/api/match/run", headers=headers).json()
        assert m2_res["eligible"] >= 2

        # 6. Verify BOTH Job 1 and Job 2 are now matched (accumulated, not cleared)
        matches_run2 = client.get("/api/matches?eligible_only=true", headers=headers).json()
        m2_ids = [m["job_id"] for m in matches_run2]
        assert j1_id in m2_ids, "Previous Backend match should not be cleared!"
        assert j2_id in m2_ids, "New Frontend match should be added up!"

