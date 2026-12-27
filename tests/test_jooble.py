from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest

from app.database import get_portal_cooldown, init_db
from app.ingestion_core.pipeline import (
    UserSearchProfile,
    deduplicate_across_portals,
    from_normalized_job,
    score_and_filter_jobs,
)
from app.ingestion_core.tiers import LegacyJobSourceAdapter
from app.sources.base import NormalizedJob, SourceBlockedException
from app.sources.jooble import JoobleSource, build_jooble_requests, seconds_until_next_midnight_utc
from app.telemetry import RunStatus, _HttpxSecretRedactFilter, classify_http_failure, redact_url_secrets, sanitize_preview


# ---------------------------------------------------------------------------
# 1. API-key URL redaction across telemetry & httpx logs
# ---------------------------------------------------------------------------

def test_jooble_api_key_redaction_everywhere():
    secret = "DUMMY_PLACEHOLDER_KEY"
    raw_url = f"https://in.jooble.org/api/{secret}"
    assert redact_url_secrets(raw_url) == "https://in.jooble.org/api/***"
    assert secret not in sanitize_preview(f"POST {raw_url} failed with status 403")
    assert "https://in.jooble.org/api/***" in sanitize_preview(f"POST {raw_url} failed")

    # httpx logger filter
    filt = _HttpxSecretRedactFilter()
    rec = logging.LogRecord(
        name="httpx",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg='HTTP Request: %s %s "%s %d %s"',
        args=("POST", raw_url, "HTTP/1.1", 200, "OK"),
        exc_info=None,
    )
    assert filt.filter(rec) is True
    formatted = rec.getMessage()
    assert secret not in formatted
    assert "https://in.jooble.org/api/***" in formatted


# ---------------------------------------------------------------------------
# 2. Quota-safe dynamic query construction (zero salary/CTC leakage)
# ---------------------------------------------------------------------------

def test_build_jooble_requests_quota_safe_and_zero_ctc():
    payloads = build_jooble_requests(
        {
            "target_roles": ["Software Engineer", "Backend Engineer", "Full Stack"],
            "target_locations": ["Remote", "Bangalore", "Hyderabad"],
            "target_country": "India",
            "work_modes": ["any"],
            "min_salary": 33,
            "strict_ctc_filter": True,
        },
        max_requests=2,
        results_per_page=50,
    )
    assert len(payloads) == 2
    assert payloads[0] == {"keywords": "Software Engineer", "page": "1", "ResultOnPage": "50", "location": "India"}
    assert payloads[1] == {"keywords": "Backend Engineer", "page": "1", "ResultOnPage": "50", "location": "India"}
    for body in payloads:
        assert "salary" not in body
        for forbidden in ("33", "lpa", "lakhs", "ctc"):
            assert forbidden not in body["keywords"].lower()

    # Single role uses page 2; strict remote adds 'remote'
    single = build_jooble_requests(
        {
            "target_roles": ["Backend Engineer"],
            "target_locations": ["Remote"],
            "target_country": "Germany",
            "work_modes": ["remote"],
        },
        max_requests=2,
        results_per_page=50,
    )
    assert len(single) == 2
    assert single[0]["keywords"] == "Backend Engineer remote"
    assert single[0]["location"] == "Germany"
    assert single[0]["page"] == "1" and single[1]["page"] == "2"


# ---------------------------------------------------------------------------
# 3. Fixture parsing, HTML stripping, salary normalization & key masking
# ---------------------------------------------------------------------------

def test_jooble_fixture_parsing_and_key_masking(monkeypatch):
    monkeypatch.delenv("JOOBLE_API_KEY", raising=False)
    secret = "super-secret-jooble-token"
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "totalCount": 142,
                "jobs": [
                    {
                        "id": 9001122,
                        "title": "<b>Senior Backend Engineer</b>",
                        "location": "Remote, India",
                        "snippet": "Build <b>Java</b> &amp; Spring Boot APIs.&nbsp;5+ years exp&hellip;",
                        "salary": "35 - 50 LPA",
                        "source": "company.careers",
                        "type": "Full-time",
                        "link": "https://jooble.org/desc/9001122",
                        "company": "Acme &amp; Co",
                        "updated": "2026-12-24T12:00:00Z",
                    },
                    {
                        "id": 9001123,
                        "title": "Software Engineer - Distributed Systems",
                        "location": "Bangalore",
                        "snippet": "<b>Go</b> &amp; Kubernetes services.&nbsp;Not disclosed CTC.",
                        "salary": "",
                        "source": "indeed.co.in",
                        "type": "Full-time",
                        "link": "https://jooble.org/desc/9001123",
                        "company": "ScaleStack",
                        "updated": "2026-12-23T08:30:00Z",
                    },
                ],
            },
        )

    src = JoobleSource(transport=httpx.MockTransport(handler))
    assert src.is_enabled() is True
    jobs = src.search({
        "target_roles": ["Backend Engineer"],
        "target_locations": ["Remote", "Bangalore"],
        "target_country": "India",
        "work_modes": ["any"],
        "min_salary": 33,
        "resolved_credentials": {"region_domain": "in.jooble.org", "api_key": secret},
    })

    # Request sent to real URL with clean JSON body (no salary key)
    assert str(captured[0].url) == f"https://in.jooble.org/api/{secret}"
    body = json.loads(captured[0].content.decode())
    assert "salary" not in body
    assert body["ResultOnPage"] == "50"
    assert len(jobs) == 2

    # Metadata masks raw API key
    meta_str = json.dumps(src.last_fetch_metadata)
    assert secret not in meta_str
    assert src.last_fetch_metadata["target_endpoint_or_url"] == "https://in.jooble.org/api/***"
    assert src.last_fetch_metadata["total_reported"] == 142

    # HTML entities & tags stripped cleanly
    assert jobs[0].title == "Senior Backend Engineer"
    assert jobs[0].company == "Acme & Co"
    assert "<b>" not in jobs[0].description and "&nbsp;" not in jobs[0].description
    assert "Acme & Co" in jobs[0].description
    assert jobs[0].raw_data["jooble_source"] == "company.careers"

    # Pipeline salary scoring
    prof = UserSearchProfile.from_search_config({
        "target_roles": ["Backend Engineer", "Software Engineer"],
        "target_locations": ["Remote", "Bangalore"],
        "target_country": "India",
        "work_modes": ["any"],
        "min_salary": 33,
        "salary_currency": "INR",
        "salary_tolerance_pct": 10,
        "strict_ctc_filter": True,
    })
    kept, dropped, tel = score_and_filter_jobs(jobs, prof)
    assert len(kept) == 2 and len(dropped) == 0
    assert kept[0].salary_disclosed is True
    assert kept[0].ctc_bucket == "CONFIRMED_MATCH"
    assert kept[0].salary_max_inr == 5000000.0
    assert kept[1].salary_disclosed is False
    assert kept[1].ctc_bucket == "HIGH_PROBABILITY_UNDISCLOSED"


# ---------------------------------------------------------------------------
# 4. HTTP 403 -> AUTH_REQUIRED (never leaks API key)
# ---------------------------------------------------------------------------

def test_jooble_403_maps_to_auth_required_and_masks_key():
    secret = "INVALID_DUMMY_KEY"
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(403, text="Forbidden: Invalid API key")

    src = JoobleSource(transport=httpx.MockTransport(handler))
    with pytest.raises(SourceBlockedException) as exc_info:
        src.search({
            "target_roles": ["Software Engineer"],
            "target_country": "India",
            "ignore_cooldown": True,
            "resolved_credentials": {"region_domain": "in.jooble.org", "api_key": secret},
        })
    assert calls == 1  # zero wasted quota retries
    msg = str(exc_info.value)
    assert secret not in msg
    assert exc_info.value.url == "https://in.jooble.org/api/***"
    status, _ = classify_http_failure(403, "", exc_info.value.url or "", msg)
    assert status == RunStatus.AUTH_REQUIRED


# ---------------------------------------------------------------------------
# 5. HTTP 429 -> RATE_LIMITED_COOLDOWN persisted until next midnight UTC
# ---------------------------------------------------------------------------

def test_jooble_429_persists_midnight_utc_cooldown():
    init_db()
    secret = "RATE_LIMIT_DUMMY_KEY"
    fixed_now = datetime(2026, 12, 25, 19, 30, 0, tzinfo=timezone.utc)
    expected_secs, expected_iso = seconds_until_next_midnight_utc(fixed_now)
    assert expected_secs == 16200  # 4h 30m until 2026-12-26T00:00:00Z
    assert expected_iso == "2026-12-26T00:00:00+00:00"

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429, text="Daily limit exceeded")

    src = JoobleSource(transport=httpx.MockTransport(handler), now_fn=lambda: fixed_now)
    with pytest.raises(SourceBlockedException) as exc_info:
        src.search({
            "target_roles": ["Software Engineer"],
            "target_country": "India",
            "ignore_cooldown": True,
            "resolved_credentials": {"region_domain": "uk.jooble.org", "api_key": secret},
        })
    assert calls == 1  # zero wasted quota retries
    assert secret not in str(exc_info.value)
    assert "midnight UTC" in str(exc_info.value)
    assert exc_info.value.url == "https://uk.jooble.org/api/***"

    cd = get_portal_cooldown("jooble")
    assert cd is not None
    assert cd["http_status"] == 429
    assert abs(float(cd["cooldown_until_epoch"]) - (fixed_now.timestamp() + expected_secs)) < 2.0


# ---------------------------------------------------------------------------
# 6. Cross-portal deduplication (Jooble + Greenhouse merge)
# ---------------------------------------------------------------------------

def test_jooble_cross_portal_deduplication():
    prof = UserSearchProfile.from_search_config({
        "target_roles": ["Senior Backend Engineer"],
        "target_locations": ["Remote"],
        "target_country": "India",
        "work_modes": ["any"],
        "min_salary": 33,
    })
    gh = from_normalized_job(
        NormalizedJob(
            title="Senior Backend Engineer",
            company="Acme Corp",
            location="Remote - India",
            work_mode="remote",
            url="https://boards.greenhouse.io/acme/jobs/1",
            application_url="https://boards.greenhouse.io/acme/jobs/1",
            source="company_careers",
            external_id="gh-1",
            description="Build distributed Python backend APIs and PostgreSQL services for Acme Corp.",
            salary="",
        ),
        prof,
    )
    jb = from_normalized_job(
        NormalizedJob(
            title="Senior Backend Engineer",
            company="Acme Corp",
            location="Remote - India",
            work_mode="remote",
            url="https://jooble.org/desc/999",
            application_url="https://jooble.org/desc/999",
            source="jooble",
            external_id="jooble-999",
            description="Build distributed Python backend APIs and PostgreSQL services for Acme Corp with salary disclosed.",
            salary="40 - 55 LPA",
        ),
        prof,
    )
    merged, dupes = deduplicate_across_portals([gh, jb])
    assert len(merged) == 1
    assert dupes == 1
    assert {s["portal"] for s in merged[0].sources} == {"company_careers", "jooble"}
    assert merged[0].salary_disclosed is True
    assert merged[0].ctc_bucket == "CONFIRMED_MATCH"


# ---------------------------------------------------------------------------
# 7. Missing credentials -> CONFIG_MISSING
# ---------------------------------------------------------------------------

def test_jooble_missing_credentials_raises_config_missing(monkeypatch):
    monkeypatch.setattr(
        "app.sources.jooble.resolve_portal_credentials",
        lambda *_a, **_kw: type(
            "RC",
            (),
            {"configured": False, "missing_fields": ["API Key"], "all_values": lambda self: {}},
        )(),
    )
    src = JoobleSource()
    with pytest.raises(SourceBlockedException, match="CONFIG_MISSING"):
        src.search({"target_roles": ["Software Engineer"], "candidate_id": 999})
