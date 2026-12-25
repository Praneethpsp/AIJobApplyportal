from __future__ import annotations

import httpx
import pytest

from app.ingestion_core.pipeline import UserSearchProfile, score_and_filter_jobs
from app.portal_config import get_portal_config
from app.sources.base import SourceBlockedException
from app.sources.talent500 import (
    Talent500Source,
    build_talent500_requests,
    map_experience_range,
    map_locations_for_talent500,
    map_roles_to_subcategories,
    parse_talent500_jobs,
)
from app.telemetry import RunStatus, classify_http_failure


def test_talent500_promoted_to_tier1():
    pcfg = get_portal_config("talent500")
    assert pcfg is not None
    assert pcfg.tier == "tier1_api"
    assert pcfg.use_remote_ctc_filter is False


def test_talent500_dynamic_query_builder_zero_hardcodes():
    assert map_roles_to_subcategories(["DevOps Engineer"]) == ["DevOps / Cloud Platform Engineer", "DevOps / Cloud"]
    assert map_roles_to_subcategories(["Product Manager"]) == []
    assert map_locations_for_talent500(["Bangalore", "Remote", "Hyderabad"]) == ["Bangalore", "Bengaluru", "Hyderabad"]
    assert map_experience_range(4, 8) == "3-6"
    assert map_experience_range(7, 12) == "6-10"
    assert map_experience_range(None, None) == ""

    reqs = build_talent500_requests(
        {
            "target_roles": ["Backend Engineer", "Full Stack"],
            "target_locations": ["Remote", "Bangalore", "Hyderabad", "Chennai"],
            "work_modes": ["any"],
            "experience_min": 5,
            "min_salary": 33,
        },
        max_pages=3,
        page_size=40,
    )
    assert len(reqs) == 3
    # Page 1 reserved for is_remote=true when both Remote and cities are configured
    assert reqs[0]["is_remote"] == "true"
    assert "location" not in reqs[0]
    assert reqs[0]["experience_range"] == "3-6"
    assert reqs[1]["location"] == "Bangalore,Bengaluru,Hyderabad,Chennai"
    assert reqs[1]["job_sub_category"] == "Backend Development"
    assert reqs[2]["job_sub_category"] == "Full-stack Development"
    for r in reqs:
        assert "salary" not in r and "ctc" not in r

    # Strict remote-only mode never attaches city locations
    rem = build_talent500_requests(
        {"target_roles": ["Backend Engineer"], "target_locations": ["Bangalore"], "work_modes": ["remote"]},
        max_pages=2,
        page_size=40,
    )
    assert all(r.get("is_remote") == "true" and "location" not in r for r in rem)


def test_parse_talent500_jobs_fixture_and_scoring():
    payload = {
        "total": 2,
        "data": [
            {
                "id": "uuid-1",
                "title": "Senior Backend Engineer",
                "slug": "senior-backend-engineer-zscaler-T500-99",
                "company": {"name": "Zscaler Inc", "slug": "zscaler"},
                "location": "Bengaluru",
                "country": {"name": "India"},
                "is_remote": True,
                "min_experience_years": 5,
                "max_experience_years": 9,
                "employment_type": "Full-Time",
                "primary_skills": ["Go", "Python", "Kubernetes"],
                "secondary_skills": ["AWS"],
                "created_at": "2026-12-20T10:00:00+05:30",
                "is_active": True,
                "status": "open",
                "job_category": "Product Engineering & IT",
                "job_sub_category": "Backend Development",
                "external_apply_url": "https://job-boards.greenhouse.io/zscaler/jobs/123",
                "ats_provider": "greenhouse",
            },
            {
                "id": "uuid-2",
                "title": "Staff Software Engineer",
                "slug": "staff-software-engineer-atlassian-T500-100",
                "company": {"name": "Atlassian", "slug": "atlassian"},
                "location": "Hyderabad",
                "country": {"name": "India"},
                "is_remote": False,
                "min_experience_years": 8,
                "max_experience_years": 12,
                "employment_type": "Full-Time",
                "primary_skills": ["Java", "Distributed Systems"],
                "secondary_skills": [],
                "created_at": "2026-12-22T09:00:00+05:30",
                "is_active": True,
                "status": "open",
                "job_category": "Product Engineering & IT",
                "job_sub_category": "Backend Development",
                "external_apply_url": None,
                "ats_provider": None,
            },
        ],
    }

    jobs = parse_talent500_jobs(payload)
    assert len(jobs) == 2
    assert jobs[0].work_mode == "remote"
    assert jobs[0].location == "Remote - Bengaluru"
    assert jobs[0].url == "https://talent500.com/jobs/zscaler/senior-backend-engineer-zscaler-T500-99/"
    assert jobs[0].application_url == "https://job-boards.greenhouse.io/zscaler/jobs/123"
    assert jobs[0].salary == ""
    assert jobs[1].application_url == "https://talent500.com/jobs/atlassian/staff-software-engineer-atlassian-T500-100/"

    prof = UserSearchProfile.from_search_config({
        "target_roles": ["Backend Engineer", "Software Engineer"],
        "target_locations": ["Remote", "Bangalore", "Hyderabad"],
        "target_country": "India",
        "work_modes": ["any"],
        "min_salary": 33,
    })
    kept, dropped, _ = score_and_filter_jobs(jobs, prof)
    assert len(kept) == 2 and len(dropped) == 0
    assert all(j.salary_disclosed is False and j.ctc_bucket == "HIGH_PROBABILITY_UNDISCLOSED" for j in kept)


def test_talent500_waf_and_schema_drift():
    def waf_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="Attention Required | Cloudflare")

    waf_src = Talent500Source(transport=httpx.MockTransport(waf_handler))
    with pytest.raises(SourceBlockedException) as exc_info:
        waf_src.search({"target_roles": ["Backend Engineer"], "ignore_cooldown": True})
    status, _ = classify_http_failure(403, "", exc_info.value.url or "", str(exc_info.value))
    assert status == RunStatus.WAF_CHALLENGE

    def bad_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": True})

    bad_src = Talent500Source(transport=httpx.MockTransport(bad_handler))
    with pytest.raises(RuntimeError, match="schema drift"):
        bad_src.search({"target_roles": ["Backend Engineer"], "ignore_cooldown": True})
