from __future__ import annotations

import httpx
import pytest

from app.ingestion_core.browser_worker import BrowserCaptureResult, CapturedResponse
from app.ingestion_core.pipeline import UserSearchProfile, score_and_filter_jobs
from app.portal_config import get_portal_config
from app.sources.ambitionbox import AmbitionBoxSource, build_ambitionbox_urls, parse_ambitionbox_jobs
from app.sources.base import SourceBlockedException
from app.sources.freshersworld import FreshersworldSource, build_freshersworld_urls, parse_freshersworld_html
from app.sources.shine import ShineSource, build_shine_urls, parse_shine_html
from app.sources.timesjobs import TimesJobsSource, build_timesjobs_requests, parse_timesjobs_payload
from app.telemetry import RunStatus, classify_http_failure


class _FakePool:
    def __init__(self, res: BrowserCaptureResult) -> None:
        self._res = res

    def capture_json_sequence(self, urls, **kwargs) -> BrowserCaptureResult:
        return self._res


def test_batch4_tier_assignments_and_no_global_disable():
    assert get_portal_config("timesjobs").tier == "tier1_api"
    assert get_portal_config("ambitionbox").tier == "tier2_browser"
    assert get_portal_config("freshersworld").tier == "tier1_api"
    assert get_portal_config("shine").tier == "tier1_api"
    for pid in ("ambitionbox", "timesjobs", "freshersworld", "shine"):
        assert get_portal_config(pid).use_remote_ctc_filter is False


def test_ambitionbox_dynamic_urls_fixture_and_waf_verify():
    urls = build_ambitionbox_urls(
        {"target_roles": ["Backend Engineer"], "target_locations": ["Remote", "Bangalore"], "work_modes": ["any"], "min_salary": 33},
        max_pages=2,
    )
    assert urls == [
        "https://www.ambitionbox.com/jobs/backend-engineer-jobs-in-remote",
        "https://www.ambitionbox.com/jobs/backend-engineer-jobs-in-bangalore",
    ]
    assert "33" not in urls[0]

    parsed = parse_ambitionbox_jobs({"jobs": [{"jobId": "1", "title": "Senior Backend Engineer", "companyName": "Acme", "location": "Remote", "salary": "Not disclosed", "jdURL": "/jobs/1"}]})
    assert len(parsed) == 1 and parsed[0].salary == "" and parsed[0].work_mode == "remote"

    verify_res = BrowserCaptureResult(
        ok=False, engine="patchright", target_url=urls[0],
        final_url="https://www.ambitionbox.com/verify?redirect_url=x",
        http_status=200, pages_visited=1, channel_used="chrome", headless=False,
        status=RunStatus.WAF_CHALLENGE, error_code="WAF_200",
    )
    with pytest.raises(SourceBlockedException) as exc:
        AmbitionBoxSource(worker_pool=_FakePool(verify_res)).search({"target_roles": ["Backend Engineer"]})
    st, _ = classify_http_failure(200, "", exc.value.url or "", str(exc.value))
    assert st == RunStatus.WAF_CHALLENGE


def test_timesjobs_dynamic_requests_fixture_and_schema_drift():
    reqs = build_timesjobs_requests(
        {"target_roles": ["Java Developer"], "target_locations": ["Remote", "Hyderabad", "Chennai"], "work_modes": ["any"], "experience_min": 5, "min_salary": 33},
        max_pages=3, page_size=20,
    )
    assert [r["location"] for r in reqs] == ["Remote", "Hyderabad", "Chennai"]
    assert all(r["experience"] == "5" and "salary" not in r for r in reqs)

    jobs = parse_timesjobs_payload({
        "total": 2,
        "jobs": [
            {
                "jobId": "81495587", "title": "Staff Software Engineer", "company": "GE Healthcare",
                "location": "Bengaluru", "jobType": "On-site", "experienceFrom": 8, "experienceTo": 11,
                "lowSalary": -1, "highSalary": -1, "currency": "INR", "postDate": "2026-12-23",
                "skills": "Java, REST API", "description": "Build <b>cloud</b> systems.",
                "jobDetailUrl": "https://www.timesjobs.com/job-detail/81495587",
            },
            {
                "jobId": "81495588", "title": "Senior Backend Engineer", "company": "Acme",
                "location": "Remote", "jobType": "On-site", "experienceFrom": 5, "experienceTo": 8,
                "lowSalary": 3500000, "highSalary": 4800000, "currency": "INR", "postDate": "2026-12-24",
                "skills": "Python, Go", "description": "Remote backend role.",
                "jobDetailUrl": "https://www.timesjobs.com/job-detail/81495588",
            },
        ],
    })
    assert len(jobs) == 2
    assert jobs[0].salary == "" and "<b>" not in jobs[0].description
    assert jobs[1].work_mode == "remote" and jobs[1].salary == "35 - 48 LPA"

    prof = UserSearchProfile.from_search_config({"target_roles": ["Software Engineer", "Backend Engineer"], "target_locations": ["Remote", "Bangalore"], "target_country": "India", "work_modes": ["any"], "min_salary": 33})
    kept, dropped, _ = score_and_filter_jobs(jobs, prof)
    assert len(kept) == 2 and kept[1].ctc_bucket == "CONFIRMED_MATCH"

    bad_src = TimesJobsSource(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"bad": 1})))
    with pytest.raises(RuntimeError, match="schema drift"):
        bad_src.search({"target_roles": ["Java Developer"], "ignore_cooldown": True})


def test_freshersworld_and_shine_zero_hardcodes_and_waf_classification():
    fw_urls = build_freshersworld_urls({"target_roles": ["Python Developer"], "target_locations": ["Pune"]}, max_pages=2)
    assert fw_urls == ["https://www.freshersworld.com/jobs/jobsearch/python-developer-jobs-in-pune"]
    sh_urls = build_shine_urls({"target_roles": ["Golang Engineer"], "target_locations": ["Remote", "Chennai"]}, max_pages=2)
    assert sh_urls == [
        "https://www.shine.com/job-search/golang-engineer-jobs-in-remote",
        "https://www.shine.com/job-search/golang-engineer-jobs-in-chennai",
    ]

    waf_t = httpx.MockTransport(lambda req: httpx.Response(403, text="Attention Required | Cloudflare"))
    with pytest.raises(SourceBlockedException):
        FreshersworldSource(transport=waf_t).search({"target_roles": ["Python Developer"], "target_locations": ["Pune"], "ignore_cooldown": True})
    with pytest.raises(SourceBlockedException):
        ShineSource(transport=waf_t).search({"target_roles": ["Python Developer"], "target_locations": ["Pune"], "ignore_cooldown": True})
