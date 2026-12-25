import os
from fastapi.testclient import TestClient

from app.database import init_db
from app.main import app


def setup_module():
    test_db = os.getenv("JOB_AGENT_DB", "/tmp/job_agent_test.db")
    try:
        os.remove(test_db)
    except FileNotFoundError:
        pass
    init_db()


def test_health():
    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"


def test_full_discovery_matching_and_tracking_api():
    with TestClient(app) as client:
        # 1. Upload candidate resume
        resume = b"Alex Developer\nTotal experience: 4 years\nJava 4 years\nSpring Boot 3 years\nAWS 2 years\nalex@example.com"
        r_cand = client.post("/api/candidate/resume", files={"file": ("resume.txt", resume, "text/plain")})
        assert r_cand.status_code == 200
        candidate_id = r_cand.json()["candidate_id"]
        assert candidate_id > 0

        # 2. Add sample jobs
        job1 = {"title": "Java Backend Engineer", "company": "Acme", "description": "3-5 years experience with Java and Spring Boot."}
        job2 = {"title": "Python Developer", "company": "PyCorp", "description": "3-5 years experience with Python."}
        r_j1 = client.post("/api/jobs", json=job1)
        r_j2 = client.post("/api/jobs", json=job2)
        assert r_j1.status_code == 200
        assert r_j2.status_code == 200
        j1_id = r_j1.json()["job_id"]

        # 3. Run Matching
        r_match = client.post("/api/match/run")
        assert r_match.status_code == 200
        assert r_match.json()["eligible"] >= 1

        # 4. Check Matches
        matches = client.get("/api/matches?eligible_only=true").json()
        assert len(matches) >= 1
        assert matches[0]["eligible"] == 1

        # 5. Tailor Resume Pack
        r_tailor = client.get(f"/api/tailor/{j1_id}")
        assert r_tailor.status_code == 200
        assert "resume_variant" in r_tailor.json()
        assert "cover_letter" in r_tailor.json()

        # 6. Apply & Track
        r_app = client.post(f"/api/applications/{j1_id}", json={"status": "applied", "notes": "Applied via company site"})
        assert r_app.status_code == 200

        # Check application_status filtering on /api/matches
        unapplied_matches = client.get("/api/matches?eligible_only=true&application_status=unapplied").json()
        assert all(m["job_id"] != j1_id for m in unapplied_matches)

        applied_matches = client.get("/api/matches?eligible_only=true&application_status=applied").json()
        assert any(m["job_id"] == j1_id for m in applied_matches)

        # 7. Dashboard KPI & Funnel
        r_dash = client.get("/api/dashboard")
        assert r_dash.status_code == 200
        dash_data = r_dash.json()
        assert dash_data["eligible_count"] >= 1
        assert dash_data["applications_count"] >= 1
