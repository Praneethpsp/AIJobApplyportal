from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.availability import verify_job_availability
from app.fetcher import fetch_full_job_description
from app.linkedin_guard import (
    MAX_COOLDOWN_SECONDS,
    cooldown_remaining_seconds,
    is_linkedin_in_cooldown,
    is_linkedin_rate_limited,
    record_linkedin_rate_limit,
)
from app.sources.base import SourceBlockedException, SourceMode
from app.sources.linkedin import LinkedInSource
from app.sources.manager import SourceManager


def test_linkedin_source_raises_immediately_on_429_and_engages_cooldown():
    calls = 0

    def fake_get(*args, **kwargs):
        nonlocal calls
        calls += 1
        return MagicMock(status_code=429, headers={"Retry-After": "1200"}, text="Too Many Requests", url=args[0])

    with patch("app.sources.linkedin.httpx.get", side_effect=fake_get):
        with pytest.raises(SourceBlockedException) as exc_info:
            LinkedInSource().search({
                "target_roles": ["Software Engineer", "Backend Engineer", "Java Developer"],
                "target_locations": ["Bangalore", "Hyderabad", "Remote"],
                "target_country": "India",
            })

    # Must abort on 1st 429 rather than hammering all role x location permutations
    assert calls == 1
    assert exc_info.value.mode == SourceMode.BROWSER_LOGIN_REQUIRED
    assert "linkedin.com/jobs/search" in (exc_info.value.url or "")
    assert is_linkedin_in_cooldown() is True
    assert 1150 <= cooldown_remaining_seconds() <= 1200

    # Health check accurately reports active cooldown
    healthy, msg = LinkedInSource().health_check()
    assert healthy is False
    assert "cooling down" in msg

    # Second call during cooldown makes ZERO HTTP requests
    with patch("app.sources.linkedin.httpx.get", side_effect=AssertionError("Should not call HTTP during cooldown")):
        with pytest.raises(SourceBlockedException):
            LinkedInSource().search({"target_roles": ["Software Engineer"], "target_locations": ["Remote"]})


def test_linkedin_preserves_partial_cards_and_halts_remaining_queries_on_429():
    html_page = """
    <ul><li>
      <h3 class="base-search-card__title">Senior Python Engineer</h3>
      <h4 class="base-search-card__subtitle">Acme India</h4>
      <span class="job-search-card__location">Bangalore, India</span>
      <a class="base-card__full-link" href="https://in.linkedin.com/jobs/view/senior-python-12345678?trk=x">View</a>
      <time datetime="2026-12-01"></time>
    </li></ul>
    """
    responses = [
        MagicMock(status_code=200, text=html_page, url="https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"),
        MagicMock(status_code=429, headers={}, text="Rate limited", url="https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"),
    ]
    call_count = 0

    def fake_get(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        return responses[call_count - 1]

    with patch("app.sources.linkedin.httpx.get", side_effect=fake_get), patch("app.sources.linkedin.time.sleep"):
        jobs = LinkedInSource().search({
            "target_roles": ["Python Engineer", "Backend Engineer"],
            "target_locations": ["Bangalore", "Remote"],
        })

    assert len(jobs) == 1
    assert jobs[0].title == "Senior Python Engineer"
    assert call_count == 2  # Stopped right on query #2's 429 instead of continuing queries #3 and #4
    assert is_linkedin_in_cooldown() is True


def test_linkedin_fetcher_and_availability_short_circuit_during_cooldown():
    # Job 1 hits 429 on both guest API and main URL fallback -> trips cooldown
    resp_429 = MagicMock(status_code=429, headers={}, text="Rate limit", url="https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/11223344")
    job1 = {
        "title": "Backend Engineer",
        "company": "TestCo",
        "source": "linkedin",
        "url": "https://in.linkedin.com/jobs/view/backend-engineer-11223344",
        "description": "Discovered via LinkedIn search for Backend Engineer",
    }
    job2 = {
        "title": "Platform Engineer",
        "company": "TestCo",
        "source": "linkedin",
        "url": "https://in.linkedin.com/jobs/view/platform-engineer-22334455",
        "description": "Discovered via LinkedIn search for Platform Engineer",
    }

    with patch("httpx.get", return_value=resp_429) as m_get:
        res1 = fetch_full_job_description(job1, check_availability=True)
        # Job 1 calls guest API once in fetcher, then falls back ONCE to main URL (skip_guest_api=True)
        assert m_get.call_count == 2
        assert res1["availability_status"] == "open"
        assert is_linkedin_in_cooldown() is True

        # Job 2 must make ZERO requests to LinkedIn during active cooldown
        res2 = fetch_full_job_description(job2, check_availability=True)
        avail2 = verify_job_availability(job2)
        assert m_get.call_count == 2
        assert res2["availability_status"] == "open"
        assert avail2["availability_status"] == "open"


def test_rate_limit_detection_retry_after_cap_and_source_manager_isolation():
    assert is_linkedin_rate_limited(999, "https://www.linkedin.com/jobs/view/1") is True
    assert is_linkedin_rate_limited(200, "https://www.linkedin.com/authwall?trk=foo") is True
    assert is_linkedin_rate_limited(200, "https://www.linkedin.com/jobs/view/1") is False

    dur = record_linkedin_rate_limit(429, {"Retry-After": "999999"}, context="test")
    assert dur == MAX_COOLDOWN_SECONDS

    mgr = SourceManager()
    with patch("app.sources.linkedin.httpx.get", side_effect=AssertionError("Should bypass HTTP in cooldown")):
        jobs, stats = mgr.run_discovery({
            "target_roles": ["Software Engineer"],
            "target_locations": ["Remote"],
            "enabled_sources": ["linkedin", "feeds"],
        })
    assert isinstance(jobs, list)
    assert stats["linkedin"]["mode"] == SourceMode.BROWSER_LOGIN_REQUIRED
    assert stats["linkedin"]["status"] == "error"
