import pytest
from app.database import get_candidate, get_search_config, init_db, save_candidate, save_search_config, upsert_job
from app.deduplication import canonicalize_url, deduplicate_jobs, generate_dedup_key
from app.location import location_matches
from app.matching import evaluate_match
from app.sources.career_pages import CompanyCareerSource
from app.sources.indeed import IndeedSource
from app.sources.linkedin import LinkedInSource
from app.sources.manager import SourceManager
from app.sources.naukri import NaukriSource
from app.sources.rss_json import RSSJSONFeedSource
from app.sources.search_discovery import SearchDiscoverySource


def test_search_configuration_propagation():
    mgr = SourceManager()
    cfg = {
        "target_roles": ["Software Engineer", "Backend Developer"],
        "target_locations": ["Remote", "Bangalore"],
        "work_modes": ["remote"],
        "freshness": "any",
        "target_country": "India",
        "enabled_sources": ["company_careers", "feeds"],
    }
    jobs, stats = mgr.run_discovery(cfg)
    assert len(jobs) > 0
    for src in cfg["enabled_sources"]:
        assert src in stats
        assert stats[src]["status"] == "ok"


def test_normalization_fields_completeness():
    src = RSSJSONFeedSource()
    results = src.search({"target_roles": ["Developer"]})
    assert len(results) > 0
    for job in results:
        assert job.title
        assert job.company
        assert job.url
        assert job.source == "feeds"
        assert isinstance(job.skills, list)
        assert isinstance(job.raw_data, dict)


def test_deduplication_multi_tier():
    url_a = "https://example.com/jobs/101?source=newsletter&utm_campaign=winter"
    url_b = "https://example.com/jobs/101"
    assert canonicalize_url(url_a) == canonicalize_url(url_b)

    job_1 = {
        "title": "Staff Backend Engineer",
        "company": "Stripe, Inc.",
        "location": "Remote - India",
        "url": url_a,
        "description": "Distributed systems in Go and Ruby",
    }
    job_2 = {
        "title": "Staff Backend Engineer",
        "company": "Stripe",
        "location": "Remote",
        "url": url_b,
        "description": "Distributed systems in Go and Ruby",
    }
    unique, dups = deduplicate_jobs([job_1, job_2])
    assert len(unique) == 1
    assert dups == 1


def test_strict_location_filter_before_matching():
    configured_locations = ["Remote", "Bangalore", "Hyderabad", "Pune"]
    country = "India"

    raw_jobs = [
        {"title": "Backend Dev", "company": "Co A", "location": "Bangalore, India", "description": "Python, FastAPI 3 years"},
        {"title": "Backend Dev", "company": "Co B", "location": "Hyderabad, Telangana", "description": "Python, FastAPI 3 years"},
        {"title": "Backend Dev", "company": "Co C", "location": "Pune, India", "description": "Python, FastAPI 3 years"},
        {"title": "Backend Dev", "company": "Co D", "location": "Remote - India", "description": "Python, FastAPI 3 years"},
        {"title": "Backend Dev", "company": "Co E", "location": "Noida, India", "description": "Python, FastAPI 3 years"},
        {"title": "Backend Dev", "company": "Co F", "location": "Mumbai, India", "description": "Python, FastAPI 3 years"},
        {"title": "Backend Dev", "company": "Co G", "location": "Toronto, Canada", "description": "Python, FastAPI 3 years"},
        {"title": "Backend Dev", "company": "Co H", "location": "New York, USA", "description": "Python, FastAPI 3 years"},
        {"title": "Backend Dev", "company": "Co I", "location": "San Francisco, USA", "description": "Python, FastAPI 3 years"},
    ]

    filtered = [j for j in raw_jobs if location_matches(j["location"], configured_locations, country)]
    
    assert len(filtered) == 4
    allowed_comps = {j["company"] for j in filtered}
    assert allowed_comps == {"Co A", "Co B", "Co C", "Co D"}
    assert "Co E" not in allowed_comps  # Noida rejected
    assert "Co F" not in allowed_comps  # Mumbai rejected
    assert "Co G" not in allowed_comps  # Toronto rejected
    assert "Co H" not in allowed_comps  # New York rejected
    assert "Co I" not in allowed_comps  # San Francisco rejected


def test_discovered_jobs_to_strict_matching_pipeline():
    init_db()
    candidate = {
        "id": 1,
        "full_name": "Dev",
        "total_experience_years": 5.0,
        "skills": ["python", "fastapi", "postgresql", "docker"],
        "skill_experience": {"python": 5.0, "fastapi": 3.0},
    }

    # Job A: Pass skill gate & exp gate
    job_a = {
        "title": "Senior Python Backend Engineer",
        "company": "Tech Corp",
        "location": "Bangalore, India",
        "description": "Looking for 3-5 years experience with Python and FastAPI.",
        "skills": ["python", "fastapi"],
    }

    # Job B: Fail skill gate (No overlapping skills)
    job_b = {
        "title": "iOS Swift Engineer",
        "company": "Mobile Corp",
        "location": "Hyderabad, India",
        "description": "Looking for 3-5 years experience with Swift and SwiftUI.",
        "skills": ["swift", "swiftui"],
    }

    # Job C: Fail exp gate (Requires 8+ years)
    job_c = {
        "title": "Principal Architect",
        "company": "Tech Corp",
        "location": "Pune, India",
        "description": "Looking for 8-12 years experience with Python and distributed systems.",
        "skills": ["python"],
    }

    eval_a = evaluate_match(candidate, job_a, require_experience=True, min_skill_match=1)
    eval_b = evaluate_match(candidate, job_b, require_experience=True, min_skill_match=1)
    eval_c = evaluate_match(candidate, job_c, require_experience=True, min_skill_match=1)

    assert eval_a["eligible"] is True
    assert 50.0 <= eval_a["score"] <= 100.0
    assert "python" in eval_a["matched_skills"]

    assert eval_b["eligible"] is False
    assert any("Skill Gate Failed" in r for r in eval_b["reasons"])

    assert eval_c["eligible"] is False
    assert any("below the required minimum" in r or "Experience Gate Failed" in r for r in eval_c["reasons"])
