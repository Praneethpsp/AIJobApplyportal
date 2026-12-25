from __future__ import annotations

from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.availability import (
    detect_unavailable_from_http,
    detect_unavailable_from_job,
    detect_unavailable_from_text,
    verify_job_availability,
)
from app.database import create_candidate, get_conn, list_matches, upsert_job
from app.fetcher import fetch_full_job_description
from app.main import app
from app.matching import evaluate_match


def _sample_candidate():
    return {
        "id": 1,
        "name": "Test Engineer",
        "total_experience": 4.0,
        "skills": ["java", "spring boot", "kafka"],
        "skill_experience": {"java": 4.0, "spring boot": 3.0, "kafka": 2.0},
        "target_locations": ["Bangalore", "Hyderabad", "Remote"],
        "target_country": "India",
    }


def test_detect_unavailable_text_and_eeo_guard():
    assert detect_unavailable_from_text("No longer accepting applications")[0] is True
    assert detect_unavailable_from_text("This job is no longer accepting applications")[0] is True
    assert detect_unavailable_from_text("Applications are closed for this role.")[0] is True
    assert detect_unavailable_from_text("This position has been filled.")[0] is True
    assert detect_unavailable_from_text("This job has expired.")[0] is True

    # EEO boilerplate / conditional wording must NOT false-positive
    eeo = "Applications accepted on an ongoing basis until position is closed and filled."
    assert detect_unavailable_from_text(eeo)[0] is False
    active_jd = "Looking for a Senior Java Developer with 3-5 years experience in Spring Boot and Kafka."
    assert detect_unavailable_from_text(active_jd)[0] is False


def test_detect_unavailable_from_job_flags_and_raw():
    assert detect_unavailable_from_job({"availability_status": "closed"})[0] is True
    assert detect_unavailable_from_job({"is_active": False})[0] is True
    assert detect_unavailable_from_job({"raw": {"is_active": False}})[0] is True
    assert detect_unavailable_from_job({"raw": {"isListed": False}})[0] is True
    assert detect_unavailable_from_job({"availability_status": "open", "description": "Java 3-5 years"})[0] is False


def test_detect_unavailable_from_http_portals():
    # 404 and 410 are closed; 429 and 403 are inconclusive (not closed)
    assert detect_unavailable_from_http("https://www.shine.com/jobs/x/1", "shine", 404, "Not found")[0] is True
    assert detect_unavailable_from_http("https://boards.greenhouse.io/a/jobs/1", "company_careers", 410, "")[0] is True
    assert detect_unavailable_from_http("https://in.linkedin.com/jobs/view/123", "linkedin", 429, "Rate limit")[0] is False
    assert detect_unavailable_from_http("https://www.naukri.com/job-1", "naukri", 403, "Forbidden")[0] is False

    # Instahyre active vs inactive (script with 'expired-callback' must not trigger false positive!)
    instahyre_active = """
    <html><body>
      <script>var recaptcha = {'expired-callback': function(){}}; var job = {"id": 1, "is_active": true};</script>
      <div>Senior Java Developer at Acme Bangalore 3-6 Years</div>
    </body></html>
    """
    assert detect_unavailable_from_http(
        "https://www.instahyre.com/job-1/", "instahyre", 200, instahyre_active
    )[0] is False

    instahyre_closed_json = """
    <html><body>
      <script>var job = {"id": 2, "is_active": false};</script>
      <div>Senior Java Developer</div>
    </body></html>
    """
    assert detect_unavailable_from_http(
        "https://www.instahyre.com/job-2/", "instahyre", 200, instahyre_closed_json
    )[0] is True

    instahyre_closed_banner = """
    <html><body>
      <div class="alert"><span class="application-alert">This job is no longer accepting applications</span></div>
    </body></html>
    """
    assert detect_unavailable_from_http(
        "https://www.instahyre.com/job-3/", "instahyre", 200, instahyre_closed_banner
    )[0] is True

    # LinkedIn guest API closed banner vs open
    linkedin_closed = """
    <section>
      <figure class="closed-job closed-job__flavor">
        <figcaption class="closed-job__flavor--closed">No longer accepting applications</figcaption>
      </figure>
    </section>
    """
    assert detect_unavailable_from_http(
        "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/12345678",
        "linkedin",
        200,
        linkedin_closed,
    )[0] is True

    linkedin_open = """
    <section>
      <div class="show-more-less-html__markup">We need Java and Spring Boot developers with 3-5 years experience.</div>
    </section>
    """
    assert detect_unavailable_from_http(
        "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/12345678",
        "linkedin",
        200,
        linkedin_open,
    )[0] is False


def test_evaluate_match_ignores_closed_jobs():
    cand = _sample_candidate()
    open_job = {
        "title": "Java Backend Developer",
        "company": "Acme",
        "location": "Bangalore",
        "experience_text": "3-5 years",
        "description": "Looking for a Java and Spring Boot engineer with 3-5 years experience.",
        "availability_status": "open",
    }
    closed_job = {
        **open_job,
        "availability_status": "closed",
        "closed_reason": "Instahyre: This job is no longer accepting applications.",
    }
    closed_text_job = {
        **open_job,
        "availability_status": "",
        "description": "No longer accepting applications. " + open_job["description"],
    }

    res_open = evaluate_match(cand, open_job)
    res_closed = evaluate_match(cand, closed_job)
    res_closed_text = evaluate_match(cand, closed_text_job)

    assert res_open["eligible"] is True
    assert res_open["decision"] == "apply"

    assert res_closed["eligible"] is False
    assert res_closed["decision"] == "ignore"
    assert res_closed["score"] == 0.0
    assert any("Availability Gate Failed" in r for r in res_closed["reasons"])

    assert res_closed_text["eligible"] is False
    assert res_closed_text["decision"] == "ignore"
    assert any("Availability Gate Failed" in r for r in res_closed_text["reasons"])


def test_fetch_full_jd_and_linkedin_fallback_detects_closed():
    # LinkedIn guest returns 429, fallback to main URL returns 404 -> closed!
    resp_429 = MagicMock(status_code=429, text="Rate limit", url="https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/99887766")
    resp_404 = MagicMock(status_code=404, text="Page not found", url="https://in.linkedin.com/jobs/view/java-dev-99887766")

    with patch("app.fetcher.httpx.get", return_value=resp_429), patch("app.availability.httpx.get", return_value=resp_404):
        enriched = fetch_full_job_description(
            {
                "title": "Java Dev",
                "company": "Aspire",
                "source": "linkedin",
                "url": "https://in.linkedin.com/jobs/view/java-dev-99887766",
                "description": "Discovered via LinkedIn search for Java Dev",
            },
            check_availability=True,
        )
        assert enriched["availability_status"] == "closed"
        assert "404" in enriched["closed_reason"]

    # Instahyre job with >= 300 char description still verifies live page and catches is_active:false
    long_desc = "Senior Java Developer working on microservices with Spring Boot and Kafka. " * 6
    resp_instahyre = MagicMock(
        status_code=200,
        text='<html><body><script>var x={"is_active": false};</script><span class="application-alert">This job is no longer accepting applications</span></body></html>',
        url="https://www.instahyre.com/job-448323-sde/",
    )
    with patch("app.availability.httpx.get", return_value=resp_instahyre):
        enriched_ih = fetch_full_job_description(
            {
                "title": "Senior SDE",
                "company": "Razorpay",
                "source": "instahyre",
                "url": "https://www.instahyre.com/job-448323-sde/",
                "description": long_desc,
                "jd_status": "FULL_JD_AVAILABLE",
            },
            check_availability=True,
        )
        assert enriched_ih["availability_status"] == "closed"


def test_api_match_run_demotes_closed_jobs_to_ignored():
    cand_id = create_candidate({
        "name": "API Availability Cand",
        "email": "avail@example.com",
        "total_experience": 4.0,
        "skills": ["Java", "Spring Boot"],
        "target_locations": ["Bangalore", "Remote"],
    })

    open_id = upsert_job({
        "external_id": "avail-open-1",
        "title": "Java Backend Engineer",
        "company": "OpenCorp",
        "location": "Bangalore",
        "experience_text": "3-5 years",
        "description": "Java and Spring Boot role requiring 3-5 years experience.",
        "jd_status": "FULL_JD_AVAILABLE",
        "source": "instahyre",
        "url": "https://www.instahyre.com/job-111111-open/",
    })
    closed_id = upsert_job({
        "external_id": "avail-closed-1",
        "title": "Java Lead Engineer",
        "company": "ClosedCorp",
        "location": "Bangalore",
        "experience_text": "3-5 years",
        "description": "Java and Spring Boot role requiring 3-5 years experience.",
        "jd_status": "FULL_JD_AVAILABLE",
        "source": "shine",
        "url": "https://www.shine.com/jobs/closed-role/222222",
    })

    def fake_verify_batch(jobs, max_workers=10, timeout=4.0):
        out = []
        for j in jobs:
            if "222222" in (j.get("url") or ""):
                out.append({**j, "availability_status": "closed", "closed_reason": "Job posting is no longer available (HTTP 404)."})
            else:
                out.append({**j, "availability_status": "open", "closed_reason": ""})
        return out

    with TestClient(app) as client, patch("app.main.verify_jobs_availability_batch", side_effect=fake_verify_batch):
        res = client.post(f"/api/match/run?candidate_id={cand_id}")
        assert res.status_code == 200
        data = res.json()
        assert data["eligible"] == 1
        assert data["closed_rejected"] == 1

        eligible_list = client.get(f"/api/matches?eligible_only=true&candidate_id={cand_id}").json()
        eligible_ids = [m["job_id"] for m in eligible_list]
        assert open_id in eligible_ids
        assert closed_id not in eligible_ids

        ignored_list = client.get(f"/api/matches/ignored?candidate_id={cand_id}").json()
        closed_match = next(m for m in ignored_list if m["job_id"] == closed_id)
        assert closed_match["decision"] == "ignore"
        assert any("Availability Gate Failed" in r for r in closed_match["reasons"])
