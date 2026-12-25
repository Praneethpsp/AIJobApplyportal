from __future__ import annotations

import httpx
import pytest

from app.ingestion_core.pipeline import UserSearchProfile, score_and_filter_jobs
from app.portal_config import build_remediation_hint, get_portal_config
from app.sources.base import SourceBlockedException
from app.sources.hirist import HiristSource, build_hirist_requests, parse_hirist_jobs
from app.telemetry import RunStatus, classify_http_failure


def test_hirist_promoted_to_tier1_and_waf_hint():
    pcfg = get_portal_config("hirist")
    assert pcfg is not None
    assert pcfg.tier == "tier1_api"
    assert pcfg.use_remote_ctc_filter is False

    hint = build_remediation_hint("naukri", "WAF_CHALLENGE", tier="tier2_browser")
    assert "BROWSER_HEADLESS=false" in hint


def test_build_hirist_requests_dynamic_and_zero_ctc():
    reqs = build_hirist_requests(
        {
            "target_roles": ["Backend Engineer", "Java Developer", "Full Stack"],
            "target_locations": ["Remote", "Bangalore"],
            "freshness": "7d",
            "experience_min": 4,
            "experience_max": 10,
            "min_salary": 33,
            "strict_ctc_filter": True,
        },
        max_pages=3,
        page_size=30,
    )
    assert len(reqs) == 3
    assert [r["query"] for r in reqs] == ["Backend Engineer", "Java Developer", "Full Stack"]
    for r in reqs:
        assert r["posting"] == "7"
        assert r["minexp"] == "4"
        assert r["maxexp"] == "10"
        assert "ctc" not in r and "minSal" not in r and "loc" not in r and "location" not in r

    # Single role paginates page 0, 1, 2
    single = build_hirist_requests({"target_roles": ["AI Engineer"]}, max_pages=3, page_size=20)
    assert [r["page"] for r in single] == ["0", "1", "2"]


def test_parse_hirist_jobs_fixture_and_scoring():
    payload = {
        "totalJobs": 158,
        "data": [
            {
                "id": 1690737,
                "title": "Hapag-Lloyd - Principal Engineer - Java/Microservices",
                "min": 8,
                "max": 14,
                "workFromHome": 1,
                "status": 1,
                "applyStatus": 1,
                "createdTimeMs": 1797566328796,
                "jobDetailUrl": "https://www.hirist.com/j/hapag-lloyd-principal-engineer-1690737",
                "applyUrl": "",
                "minSal": 30,
                "maxSal": 45,
                "hideSal": 0,
                "locations": [{"id": 3, "name": "Bangalore"}],
                "tags": [{"id": 5, "name": "Java"}, {"id": 9, "name": "Microservices"}],
                "companyData": {
                    "companyName": "Hapag-Lloyd",
                    "ambitionBoxInfo": {"aboutCompany": "<p>Global shipping &amp; logistics tech.</p>"},
                },
            },
            {
                "id": 1690410,
                "title": "Arista Networks - Software Engineer - Backend",
                "min": 3,
                "max": 6,
                "workFromHome": 0,
                "status": 1,
                "applyStatus": 1,
                "createdTimeMs": 1797566328796,
                "jobDetailUrl": "https://www.hirist.com/j/arista-networks-software-engineer-1690410",
                "minSal": 0,
                "maxSal": 0,
                "hideSal": 1,
                "locations": [{"id": 3, "name": "Bangalore"}],
                "tags": [{"id": 9, "name": "Python"}, {"id": 1756, "name": "Golang"}],
                "companyData": {"companyName": "Arista Networks"},
            },
        ],
    }

    jobs = parse_hirist_jobs(payload)
    assert len(jobs) == 2
    assert jobs[0].title == "Principal Engineer - Java/Microservices"
    assert jobs[0].company == "Hapag-Lloyd"
    assert jobs[0].work_mode == "remote"
    assert "Work From Home" in jobs[0].location
    assert jobs[0].salary == "30 - 45 LPA"
    assert "<p>" not in jobs[0].description
    assert jobs[1].salary == ""  # hideSal=1 normalized to undisclosed

    prof = UserSearchProfile.from_search_config({
        "target_roles": ["Java", "Software Engineer"],
        "target_locations": ["Remote", "Bangalore"],
        "target_country": "India",
        "work_modes": ["any"],
        "min_salary": 33,
        "salary_currency": "INR",
        "salary_tolerance_pct": 10,
        "strict_ctc_filter": True,
    })
    kept, dropped, _ = score_and_filter_jobs(jobs, prof)
    assert len(kept) == 2 and len(dropped) == 0
    assert kept[0].salary_disclosed is True and kept[0].ctc_bucket == "CONFIRMED_MATCH"
    assert kept[1].salary_disclosed is False and kept[1].ctc_bucket == "HIGH_PROBABILITY_UNDISCLOSED"


def test_hirist_waf_and_schema_drift_errors():
    def waf_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="Attention Required | Cloudflare")

    waf_src = HiristSource(transport=httpx.MockTransport(waf_handler))
    with pytest.raises(SourceBlockedException) as exc_info:
        waf_src.search({"target_roles": ["Backend Engineer"], "ignore_cooldown": True})
    status, _ = classify_http_failure(403, "", exc_info.value.url or "", str(exc_info.value))
    assert status == RunStatus.WAF_CHALLENGE

    def bad_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": True})

    bad_src = HiristSource(transport=httpx.MockTransport(bad_handler))
    with pytest.raises(RuntimeError, match="schema drift"):
        bad_src.search({"target_roles": ["Backend Engineer"], "ignore_cooldown": True})
