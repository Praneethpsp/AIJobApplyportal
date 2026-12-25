from __future__ import annotations

import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

import app.link_analyzer as la
from app.database import init_db, list_jobs, list_matches
from app.main import app


def _sample_candidate() -> dict:
    return {
        "id": 1,
        "name": "Praneeth",
        "email": "praneeth@example.com",
        "total_experience": 4.5,
        "skills": ["java", "spring boot", "kafka", "redis", "sql"],
        "skill_experience": {"java": 4.5},
        "target_roles": ["Backend Engineer", "Java Developer"],
        "target_locations": ["Remote", "Bangalore", "Hyderabad"],
        "source_text": "Senior backend engineer with 4.5 years in Java 17 and Spring Boot 3.",
    }


def test_url_validation_blocks_internal_and_non_http():
    for bad in [
        "file:///etc/passwd",
        "http://localhost:8000/secret",
        "http://127.0.0.1/admin",
        "http://169.254.169.254/latest/meta-data/",
        "not-a-url",
    ]:
        ok, err = la._validate_public_http_url(bad)
        assert ok is False
        assert err


def test_greenhouse_api_extraction_and_eligibility(monkeypatch):
    def fake_get(url, **kwargs):
        assert "boards-api.greenhouse.io/v1/boards/razorpay/jobs/123456" in url
        return SimpleNamespace(
            status_code=200,
            url=url,
            headers={},
            text="",
            json=lambda: {
                "title": "Senior Backend Engineer (Java)",
                "location": {"name": "Bangalore, India"},
                "absolute_url": "https://boards.greenhouse.io/razorpay/jobs/123456",
                "first_published": "2026-12-20T10:00:00Z",
                "content": (
                    "<p>We need 3-5 years of experience building microservices with "
                    "Java, Spring Boot, Kafka, and Redis in Bangalore. Salary: 30-42 LPA.</p>"
                ),
            },
        )

    monkeypatch.setattr(la.httpx, "get", fake_get)
    monkeypatch.setattr(la, "_validate_public_http_url", lambda u: (True, ""))
    res = la.analyze_job_links(
        urls=["https://boards.greenhouse.io/razorpay/jobs/123456"],
        candidate=_sample_candidate(),
        config={"target_locations": ["Bangalore", "Remote"], "target_country": "India", "min_salary": 25.0},
    )
    item = res["results"][0]
    assert item["fetch_status"] == "ok"
    assert item["fetch_method"] == "greenhouse_api"
    assert item["match"]["eligible"] is True
    assert item["job"]["posted_at"] == "2026-12-20T10:00:00Z"
    assert "java" in item["match"]["matched_skills"]


def test_lever_api_and_json_ld_extraction(monkeypatch):
    def fake_get(url, **kwargs):
        if "api.lever.co" in url:
            return SimpleNamespace(
                status_code=200,
                url=url,
                headers={},
                text="",
                json=lambda: {
                    "text": "Java Platform Engineer",
                    "categories": {"location": "Hyderabad, India", "commitment": "Full-time"},
                    "descriptionPlain": "Build distributed systems with Java, Spring Boot, and Kafka. 3-6 years experience.",
                    "lists": [{"text": "Requirements", "content": "<li>Redis and SQL experience</li>"}],
                    "createdAt": 1798072811000,
                    "hostedUrl": "https://jobs.lever.co/acme/abcd-1234",
                },
            )
        ld_html = f"""
        <html><head><script type="application/ld+json">{json.dumps({
            "@context": "https://schema.org",
            "@graph": [{
                "@type": "JobPosting",
                "title": "Backend Engineer",
                "hiringOrganization": {"name": "ExampleCorp"},
                "jobLocationType": "TELECOMMUTE",
                "datePosted": "2026-12-22",
                "baseSalary": {"currency": "INR", "value": {"minValue": 2800000, "maxValue": 4000000, "unitText": "YEAR"}},
                "description": "<p>Seeking a backend engineer with 3-5 years experience in Java, Spring Boot, Kafka, and SQL.</p>",
            }]
        })}</script></head><body></body></html>
        """
        return SimpleNamespace(status_code=200, url=url, headers={}, text=ld_html)

    monkeypatch.setattr(la.httpx, "get", fake_get)
    monkeypatch.setattr(la, "_validate_public_http_url", lambda u: (True, ""))
    res = la.analyze_job_links(
        urls=[
            "https://jobs.lever.co/acme/abcd-1234",
            "https://careers.examplecorp.com/jobs/backend-1",
        ],
        candidate=_sample_candidate(),
        config={"target_locations": ["Remote", "Hyderabad", "Bangalore"], "target_country": "India"},
    )
    lv, ld = res["results"]
    assert lv["fetch_method"] == "lever_api"
    assert lv["match"]["eligible"] is True
    assert ld["fetch_method"] == "json_ld"
    assert ld["job"]["company"] == "ExampleCorp"
    assert ld["job"]["location"] == "Remote"
    assert ld["match"]["eligible"] is True


def test_blocked_page_returns_graceful_fallback(monkeypatch):
    def fake_get(url, **kwargs):
        return SimpleNamespace(
            status_code=403,
            url=url,
            headers={},
            text="<html><body>Verify you are human</body></html>",
        )

    monkeypatch.setattr(la.httpx, "get", fake_get)
    monkeypatch.setattr(la, "_validate_public_http_url", lambda u: (True, ""))
    res = la.analyze_job_links(
        urls=["https://www.naukri.com/job-listings-test"],
        candidate=_sample_candidate(),
        config={"target_locations": ["Bangalore"], "target_country": "India"},
    )
    item = res["results"][0]
    assert item["fetch_status"] == "blocked"
    assert item["match"] is None
    assert "paste" in item["error"].lower()


def test_api_analyze_preview_and_save(tmp_path, monkeypatch):
    monkeypatch.setenv("JOB_AGENT_DB", str(tmp_path / "test_links.db"))
    init_db()
    with TestClient(app) as client:
        c_res = client.post(
            "/api/candidates",
            json={
                "name": "Praneeth",
                "email": "p@example.com",
                "total_experience": 4.5,
                "skills": ["java", "spring boot", "kafka"],
                "target_roles": ["Backend Engineer"],
                "target_locations": ["Remote", "Bangalore"],
            },
        )
        cid = c_res.json()["candidate_id"]
        headers = {"X-Candidate-Id": str(cid)}

        # Preview with manual_jd does NOT insert into DB
        a_res = client.post(
            "/api/jobs/analyze-links",
            headers=headers,
            json={
                "urls": ["https://www.naukri.com/job-listings-java-123"],
                "title": "Senior Java Backend Engineer",
                "company": "Razorpay",
                "location": "Bangalore, India",
                "manual_jd": "Looking for 3-5 years experience in Java, Spring Boot, and Kafka. Package: 30-42 LPA.",
            },
        )
        assert a_res.status_code == 200
        item = a_res.json()["results"][0]
        assert item["fetch_status"] == "ok"
        assert item["fetch_method"] == "manual_jd"
        assert item["match"]["eligible"] is True
        assert list_jobs() == []

        # Saving persists job + match cleanly
        s_res = client.post("/api/jobs/save-analyzed", headers=headers, json={"job": item["job"]})
        assert s_res.status_code == 200
        assert s_res.json()["eligible"] is True
        assert len(list_jobs()) == 1
        assert len(list_matches(candidate_id=cid, eligible_only=True)) == 1


def test_optional_ai_enrichment_fills_missing_fields(monkeypatch):
    from app.llm import LLMResult

    monkeypatch.setattr(la, "is_llm_configured", lambda: True)
    monkeypatch.setattr(
        la,
        "generate_structured_llm",
        lambda prompt, **kwargs: LLMResult(
            provider="gemini_free",
            model="test-model",
            data={
                "title": "Staff Java Engineer",
                "company": "FinTechX",
                "location": "Bangalore, India",
                "work_mode": "hybrid",
                "experience_text": "3-5 years",
                "salary": "32-45 LPA",
                "summary": "Core payments team building Kafka-backed Spring Boot services.",
            },
        ),
    )
    res = la.analyze_job_links(
        urls=["https://example.com/job/99"],
        manual_jd="Build Kafka-backed Java and Spring Boot services. 3-5 years experience required.",
        candidate=_sample_candidate(),
        config={"target_locations": ["Bangalore"], "target_country": "India"},
    )
    item = res["results"][0]
    assert item["ai_used"] is True
    assert item["job"]["company"] == "FinTechX"
    assert item["job"]["title"] == "Staff Java Engineer"
    assert "payments" in item["ai_summary"]
    assert item["match"]["eligible"] is True
