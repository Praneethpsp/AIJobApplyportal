from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest

from app.ingestion_core.browser_worker import BrowserCaptureResult, CapturedResponse
from app.ingestion_core.pipeline import UserSearchProfile, score_and_filter_jobs
from app.sources.base import SourceBlockedException
from app.sources.naukri import NaukriSource, build_naukri_search_urls, parse_naukri_job_details
from app.telemetry import RunStatus, classify_http_failure


class _FakeWorkerPool:
    def __init__(self, result: BrowserCaptureResult) -> None:
        self._result = result
        self.calls: list[dict] = []

    def capture_json_sequence(self, urls, **kwargs) -> BrowserCaptureResult:
        self.calls.append({"urls": list(urls), **kwargs})
        return self._result


def test_build_naukri_search_urls_dynamic_and_zero_ctc():
    urls = build_naukri_search_urls(
        {
            "target_roles": ["Backend Engineer", "Software Engineer"],
            "target_locations": ["Remote", "Bangalore", "Hyderabad", "Chennai"],
            "work_modes": ["any"],
            "experience_min": 5,
            "freshness": "7d",
            "min_salary": 33,
            "strict_ctc_filter": True,
        },
        max_pages=4,
        use_remote_ctc_filter=False,
    )
    assert len(urls) == 4
    # Page 1: Remote rotation -> wfhType=2, no city path, no l=
    qs0 = parse_qs(urlparse(urls[0]).query)
    assert urls[0].startswith("https://www.naukri.com/backend-engineer-jobs?")
    assert qs0["k"] == ["Backend Engineer, Software Engineer"]
    assert qs0["wfhType"] == ["2"]
    assert "l" not in qs0
    assert qs0["experience"] == ["5"]
    assert qs0["jobAge"] == ["7"]
    assert "ctcFilter" not in qs0
    assert "33" not in urls[0]

    # Pages 2-4: individual city rotations -> NO wfhType, single l= city
    for idx, city in enumerate(("Bangalore", "Hyderabad", "Chennai"), start=1):
        qs = parse_qs(urlparse(urls[idx]).query)
        assert urls[idx].startswith(f"https://www.naukri.com/backend-engineer-jobs-in-{city.lower()}?")
        assert qs["l"] == [city]
        assert "wfhType" not in qs
        assert "ctcFilter" not in qs

    # Strict remote-only mode paginates page 1 and page 2 with wfhType=2
    remote_urls = build_naukri_search_urls(
        {
            "target_roles": ["Java Developer"],
            "target_locations": ["Bangalore"],
            "work_modes": ["remote"],
            "freshness": "3d",
        },
        max_pages=2,
    )
    assert remote_urls[0].startswith("https://www.naukri.com/java-developer-jobs?")
    assert remote_urls[1].startswith("https://www.naukri.com/java-developer-jobs-2?")
    qs_r = parse_qs(urlparse(remote_urls[0]).query)
    assert qs_r["wfhType"] == ["2"]
    assert "l" not in qs_r
    assert qs_r["jobAge"] == ["3"]
    assert parse_qs(urlparse(remote_urls[1]).query)["pageNo"] == ["2"]


def test_parse_naukri_job_details_fixture_and_salary_scoring():
    payload = {
        "noOfJobs": 482,
        "jobDetails": [
            {
                "jobId": "251226000111",
                "title": "Senior Backend Engineer - Java/Go",
                "companyName": "Acme Payments",
                "placeholders": [
                    {"type": "experience", "label": "5-9 Yrs"},
                    {"type": "salary", "label": "35-50 Lacs PA"},
                    {"type": "location", "label": "Remote, Bengaluru"},
                ],
                "tagsAndSkills": "Java,Golang,Kafka,Microservices",
                "createdDate": 1766534400000,
                "footerPlaceholderLabel": "2 Days Ago",
                "jdURL": "/job-listings-senior-backend-engineer-acme-payments-251226000111",
                "jobDescription": "<p>Design <b>distributed</b> payment APIs.</p>",
            },
            {
                "jobId": "251226000222",
                "title": "Staff Software Engineer",
                "companyName": "CloudScale",
                "placeholders": [
                    {"type": "experience", "label": "7-12 Yrs"},
                    {"type": "salary", "label": "Not disclosed"},
                    {"type": "location", "label": "Hyderabad"},
                ],
                "tagsAndSkills": "Python,Kubernetes,AWS",
                "footerPlaceholderLabel": "1 Day Ago",
                "jdURL": "/job-listings-staff-software-engineer-cloudscale-251226000222",
                "jobDescription": "Lead core platform systems.",
            },
        ],
    }

    jobs = parse_naukri_job_details(payload)
    assert len(jobs) == 2
    assert jobs[0].url == "https://www.naukri.com/job-listings-senior-backend-engineer-acme-payments-251226000111"
    assert jobs[0].work_mode == "remote"
    assert jobs[0].salary == "35 - 50 LPA"
    assert "<b>" not in jobs[0].description
    assert "kafka" in jobs[0].skills
    assert jobs[1].salary == ""  # "Not disclosed" normalized to undisclosed

    prof = UserSearchProfile.from_search_config({
        "target_roles": ["Backend Engineer", "Software Engineer"],
        "target_locations": ["Remote", "Bangalore", "Hyderabad"],
        "target_country": "India",
        "work_modes": ["any"],
        "min_salary": 33,
        "salary_currency": "INR",
        "salary_tolerance_pct": 10,
        "strict_ctc_filter": True,
    })
    kept, dropped, tel = score_and_filter_jobs(jobs, prof)
    assert len(kept) == 2 and len(dropped) == 0
    assert kept[0].salary_disclosed is True and kept[0].ctc_bucket == "CONFIRMED_MATCH"
    assert kept[0].salary_min_inr == 3500000.0 and kept[0].salary_max_inr == 5000000.0
    assert kept[1].salary_disclosed is False and kept[1].ctc_bucket == "HIGH_PROBABILITY_UNDISCLOSED"


def test_naukri_source_waf_challenge_classification():
    blocked_res = BrowserCaptureResult(
        ok=False,
        engine="patchright",
        target_url="https://www.naukri.com/software-developer-jobs",
        final_url="https://www.naukri.com/software-developer-jobs",
        http_status=406,
        pages_visited=1,
        channel_used="chrome",
        headless=True,
        status=RunStatus.WAF_CHALLENGE,
        error_code="WAF_406",
        error_message="Akamai blocked request",
    )
    pool = _FakeWorkerPool(blocked_res)
    src = NaukriSource(worker_pool=pool)
    with pytest.raises(SourceBlockedException) as exc_info:
        src.search({"target_roles": ["Software Developer"], "target_locations": ["Bangalore"], "browser_headless": True})
    msg = str(exc_info.value)
    assert "Akamai" in msg and "WAF_CHALLENGE" in msg
    status, _ = classify_http_failure(406, "", exc_info.value.url or "", msg)
    assert status == RunStatus.WAF_CHALLENGE
    assert src.last_fetch_metadata["channel_used"] == "chrome"
    assert src.last_fetch_metadata["headless"] is True


def test_naukri_source_success_via_intercepted_json():
    ok_res = BrowserCaptureResult(
        ok=True,
        engine="patchright",
        target_url="https://www.naukri.com/backend-engineer-jobs",
        final_url="https://www.naukri.com/backend-engineer-jobs",
        http_status=200,
        pages_visited=2,
        channel_used="chrome",
        headless=False,
        status=RunStatus.HEALTHY,
        captured=[
            CapturedResponse(
                url="https://www.naukri.com/jobapi/v3/search?pageNo=1",
                status=200,
                content_type="application/json",
                json_payload={
                    "noOfJobs": 100,
                    "jobDetails": [
                        {
                            "jobId": "111",
                            "title": "Backend Engineer",
                            "companyName": "FinTechX",
                            "placeholders": [
                                {"type": "experience", "label": "4-7 Yrs"},
                                {"type": "salary", "label": "Not disclosed"},
                                {"type": "location", "label": "Bangalore"},
                            ],
                            "tagsAndSkills": "Python,FastAPI",
                            "jdURL": "/job-listings-111",
                            "jobDescription": "Build APIs.",
                        }
                    ],
                },
            )
        ],
    )
    pool = _FakeWorkerPool(ok_res)
    src = NaukriSource(worker_pool=pool)
    jobs = src.search({"target_roles": ["Backend Engineer"], "target_locations": ["Bangalore"], "browser_headless": False})
    assert len(jobs) == 1
    assert src.last_fetch_metadata["engine"] == "patchright"
    assert src.last_fetch_metadata["channel_used"] == "chrome"
    assert src.last_fetch_metadata["headless"] is False
    assert src.last_fetch_metadata["total_reported"] == 100
    assert pool.calls[0]["capture_url_pattern"] == r"jobapi/v3/search"
    assert pool.calls[0]["headless"] is False
