from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.ingestion_core.pipeline import _title_matches_user_roles
from app.portal_config import get_integration_schema
from app.sources.base import SourceBlockedException
from app.sources.search_discovery import (
    SearchDiscoverySource,
    build_ats_discovery_queries,
    extract_ats_slug,
    merge_discovered_ats_slugs,
    resolve_country_codes,
)


# ---------------------------------------------------------------------------
# 1. Pipeline role-matching normalization
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "title,roles,expected",
    [
        ("Senior Fullstack Engineer (React / Go)", ["Full Stack"], True),
        ("Senior Full-Stack Engineer - Mobile & Backend", ["Full Stack"], True),
        ("Full Stack Developer", ["fullstack"], True),
        ("Front-End Engineer", ["Frontend Engineer"], True),
        ("Frontend Engineer", ["Front-End Engineer"], True),
        ("Back-End Engineer", ["Backend Engineer"], True),
        ("Senior Backend Developer", ["back end developer"], True),
        ("AI / ML Engineer", ["Ai engineer"], True),
        ("AI/ML Engineer", ["ML Engineer"], True),
        ("Software Engineer - SDE-2", ["sde"], True),
        ("SDE2 Platform", ["sde"], True),
        ("Email Engineer", ["Ai engineer"], False),
        ("QA Automation Engineer", ["Backend Engineer"], False),
        ("Sales Executive", ["Software Engineer"], False),
        ("DevOps Engineer", ["dev ops engineer"], True),
        ("Principal GenAI Architect", ["Gen AI Architect"], True),
        ("Product Manager", [], True),
    ],
)
def test_pipeline_role_normalization(title: str, roles: list[str], expected: bool):
    assert _title_matches_user_roles(title, roles) is expected


# ---------------------------------------------------------------------------
# 2. Config schema: Google CSE marked Legacy / Sunsetting and deprioritized
# ---------------------------------------------------------------------------

def test_search_discovery_provider_ordering_and_legacy_label():
    schema = get_integration_schema("search_discovery")
    assert schema is not None
    prov_field = next(f for f in schema.fields if f.key == "provider")
    values = [opt.value for opt in prov_field.options]
    assert values == ["serper", "brave", "searxng", "google_cse"]
    cse_opt = prov_field.options[-1]
    assert "legacy" in cse_opt.label.lower()
    assert "sunsetting" in cse_opt.label.lower()


# ---------------------------------------------------------------------------
# 3. Dynamic query construction (zero CTC leakage, zero hardcoded country)
# ---------------------------------------------------------------------------

def test_resolve_country_codes():
    assert resolve_country_codes("India") == ("in", "IN")
    assert resolve_country_codes("United States") == ("us", "US")
    assert resolve_country_codes("Germany") == ("de", "DE")
    assert resolve_country_codes("nl") == ("nl", "NL")
    assert resolve_country_codes("") == (None, None)


def test_build_ats_discovery_queries_zero_ctc_and_dynamic_region():
    queries_in = build_ats_discovery_queries(
        {
            "target_roles": ["Software Engineer", "Backend Engineer", "Full Stack", "AI Engineer"],
            "target_locations": ["Remote", "Bangalore", "Hyderabad"],
            "target_country": "India",
            "work_modes": ["any"],
            "min_salary": 33,
            "strict_ctc_filter": True,
        },
        max_queries=3,
    )
    assert len(queries_in) == 3
    for q in queries_in:
        assert "site:boards.greenhouse.io OR site:jobs.lever.co OR site:jobs.ashbyhq.com" in q
        for forbidden in ("33", "lpa", "lakhs", "ctc"):
            assert forbidden not in q.lower()
    assert '"Remote"' in queries_in[0] and '"India"' in queries_in[0] and '"APAC"' in queries_in[0]
    assert '"Bangalore" OR "Hyderabad"' in queries_in[1]

    # Non-APAC country must NOT inject India or APAC
    queries_de = build_ats_discovery_queries(
        {
            "target_roles": ["Backend Engineer"],
            "target_locations": ["Remote"],
            "target_country": "Germany",
            "work_modes": ["remote"],
            "min_salary": 95000,
        },
        max_queries=2,
    )
    assert len(queries_de) == 1
    assert '"Germany"' in queries_de[0]
    assert "India" not in queries_de[0]
    assert "APAC" not in queries_de[0]
    assert "95000" not in queries_de[0]


# ---------------------------------------------------------------------------
# 4. ATS slug extraction and safe non-duplicating merge
# ---------------------------------------------------------------------------

def test_extract_ats_slug_variants_and_rejects_reserved():
    assert extract_ats_slug("https://boards.greenhouse.io/stripe/jobs/5123456") == ("greenhouse", "stripe")
    assert extract_ats_slug("https://job-boards.greenhouse.io/acme-cloud/jobs/999") == ("greenhouse", "acme-cloud")
    assert extract_ats_slug("https://boards.eu.greenhouse.io/celonis/jobs/42") == ("greenhouse", "celonis")
    assert extract_ats_slug("https://jobs.lever.co/netlify/abc-123-def") == ("lever", "netlify")
    assert extract_ats_slug("https://jobs.eu.lever.co/klarna/xyz-999") == ("lever", "klarna")
    assert extract_ats_slug("https://jobs.ashbyhq.com/linear/6c0f-1111") == ("ashby", "linear")
    assert extract_ats_slug("https://boards.greenhouse.io/embed/job_app?for=x") is None
    assert extract_ats_slug("https://www.linkedin.com/jobs/view/123456789") is None


def test_merge_discovered_ats_slugs_preserves_existing_without_dupes(tmp_path: Path):
    ats_file = tmp_path / "ats_companies.json"
    ats_file.write_text(
        json.dumps({"schema_version": "1.0.0", "greenhouse": ["stripe"], "ashby": ["linear"], "lever": []}),
        encoding="utf-8",
    )
    added_dry = merge_discovered_ats_slugs(
        {"greenhouse": ["stripe", "newco"], "lever": ["coolco"]},
        ats_path=ats_file,
        write_file=False,
    )
    assert added_dry == {"greenhouse": ["newco"], "lever": ["coolco"]}
    assert json.loads(ats_file.read_text())["greenhouse"] == ["stripe"]

    added_live = merge_discovered_ats_slugs(
        {"greenhouse": ["stripe", "newco"], "lever": ["coolco"]},
        ats_path=ats_file,
        write_file=True,
    )
    assert added_live == {"greenhouse": ["newco"], "lever": ["coolco"]}
    saved = json.loads(ats_file.read_text())
    assert saved["greenhouse"] == ["stripe", "newco"]
    assert saved["ashby"] == ["linear"]
    assert saved["lever"] == ["coolco"]


# ---------------------------------------------------------------------------
# 5. Provider fixture tests (Serper, Brave, SearXNG, schema drift, missing creds)
# ---------------------------------------------------------------------------

def test_serper_adapter_fixture_and_self_growing_slug_merge(tmp_path: Path):
    ats_file = tmp_path / "ats_companies.json"
    ats_file.write_text(json.dumps({"schema_version": "1.0.0", "greenhouse": ["stripe"], "ashby": [], "lever": []}))
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "searchParameters": {"q": "mock", "gl": "in", "hl": "en"},
                "organic": [
                    {
                        "title": "Job Application for Senior Backend Engineer at Razorpay",
                        "link": "https://boards.greenhouse.io/razorpay/jobs/7654321",
                        "snippet": "Remote - India. 5+ years experience with Java, Go, distributed systems.",
                        "date": "2 days ago",
                    },
                    {
                        "title": "Staff Software Engineer at Stripe",
                        "link": "https://boards.greenhouse.io/stripe/jobs/1111111",
                        "snippet": "Remote - India / APAC. Build scalable payment APIs.",
                    },
                ],
            },
        )

    src = SearchDiscoverySource(transport=httpx.MockTransport(handler), ats_seed_path=ats_file)
    jobs = src.search({
        "target_roles": ["Backend Engineer"],
        "target_locations": ["Remote"],
        "target_country": "India",
        "work_modes": ["remote"],
        "min_salary": 33,
        "dry_run": False,
        "resolved_credentials": {"provider": "serper", "serper_api_key": "test-serper-key"},
    })
    assert captured[0].method == "POST"
    assert str(captured[0].url) == "https://google.serper.dev/search"
    assert captured[0].headers["X-API-KEY"] == "test-serper-key"
    req_json = json.loads(captured[0].content.decode())
    assert req_json["gl"] == "in"
    assert req_json["hl"] == "en"
    assert "33" not in req_json["q"]

    assert len(jobs) == 2
    assert jobs[0].title == "Senior Backend Engineer"
    assert jobs[0].company == "Razorpay"
    assert jobs[0].work_mode == "remote"
    assert jobs[0].raw_data["ats_provider"] == "greenhouse"
    assert jobs[0].raw_data["ats_slug"] == "razorpay"

    meta = src.last_fetch_metadata
    assert meta["provider"] == "serper"
    assert meta["discovered_ats_slugs"] == {"greenhouse": ["razorpay", "stripe"]}
    assert meta["new_ats_slugs_added"] == {"greenhouse": ["razorpay"]}
    assert meta["ats_file_updated"] is True
    assert json.loads(ats_file.read_text())["greenhouse"] == ["stripe", "razorpay"]


def test_brave_adapter_fixture_country_mapping(tmp_path: Path):
    ats_file = tmp_path / "ats_companies.json"
    ats_file.write_text(json.dumps({"schema_version": "1.0.0", "greenhouse": [], "ashby": [], "lever": []}))
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "query": {"original": "mock"},
                "web": {
                    "results": [
                        {
                            "title": "Backend Engineer - N26 | Lever",
                            "url": "https://jobs.eu.lever.co/n26/abc-def-123",
                            "description": "Berlin or Remote - Germany. 4-7 years Python, Kotlin, AWS.",
                            "page_age": "2026-12-20T10:00:00Z",
                        }
                    ]
                },
            },
        )

    src = SearchDiscoverySource(transport=httpx.MockTransport(handler), ats_seed_path=ats_file)
    jobs = src.search({
        "target_roles": ["Backend Engineer"],
        "target_locations": ["Remote"],
        "target_country": "Germany",
        "work_modes": ["remote"],
        "dry_run": True,
        "resolved_credentials": {"provider": "brave", "brave_search_api_key": "test-brave-key"},
    })
    assert captured[0].method == "GET"
    assert captured[0].headers["X-Subscription-Token"] == "test-brave-key"
    qs = parse_qs(urlparse(str(captured[0].url)).query)
    assert qs["country"] == ["DE"]
    assert qs["text_decorations"] == ["false"]

    assert len(jobs) == 1
    assert jobs[0].company == "N26"
    assert jobs[0].title == "Backend Engineer"
    assert jobs[0].location == "Remote - Germany"
    assert jobs[0].raw_data["ats_provider"] == "lever"
    assert jobs[0].raw_data["ats_slug"] == "n26"
    assert src.last_fetch_metadata["new_ats_slugs_added"] == {"lever": ["n26"]}
    assert src.last_fetch_metadata["ats_file_updated"] is False
    # Dry-run must NOT mutate seed file
    assert json.loads(ats_file.read_text())["lever"] == []


def test_searxng_adapter_fixture_and_schema_drift(tmp_path: Path):
    ats_file = tmp_path / "ats_companies.json"
    ats_file.write_text(json.dumps({"schema_version": "1.0.0", "greenhouse": [], "ashby": [], "lever": []}))
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Senior AI Engineer at Linear",
                        "url": "https://jobs.ashbyhq.com/linear/999-aaa",
                        "content": "Remote - Worldwide. Build LLM workflows and Python services.",
                        "publishedDate": "2026-12-22T00:00:00Z",
                    }
                ]
            },
        )

    src = SearchDiscoverySource(transport=httpx.MockTransport(handler), ats_seed_path=ats_file)
    jobs = src.search({
        "target_roles": ["AI Engineer"],
        "target_locations": ["Remote"],
        "target_country": "",
        "work_modes": ["remote"],
        "dry_run": True,
        "resolved_credentials": {"provider": "searxng", "searxng_base_url": "https://searx.local/"},
    })
    assert str(captured[0].url).startswith("https://searx.local/search?")
    qs = parse_qs(urlparse(str(captured[0].url)).query)
    assert qs["format"] == ["json"]
    assert len(jobs) == 1
    assert jobs[0].company == "Linear"
    assert jobs[0].raw_data["ats_provider"] == "ashby"
    assert jobs[0].raw_data["ats_slug"] == "linear"

    # Malformed payload raises honest schema drift error
    def bad_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": "shape"})

    bad_src = SearchDiscoverySource(transport=httpx.MockTransport(bad_handler), ats_seed_path=ats_file)
    with pytest.raises(RuntimeError, match="schema drift"):
        bad_src.search({
            "target_roles": ["Software Engineer"],
            "resolved_credentials": {"provider": "searxng", "searxng_base_url": "https://searx.local"},
        })


def test_missing_credentials_raises_config_missing(monkeypatch):
    monkeypatch.setattr(
        "app.sources.search_discovery.resolve_portal_credentials",
        lambda *_a, **_kw: type(
            "RC",
            (),
            {"configured": False, "missing_fields": ["Serper API Key"], "all_values": lambda self: {}},
        )(),
    )
    src = SearchDiscoverySource()
    with pytest.raises(SourceBlockedException, match="CONFIG_MISSING"):
        src.search({"target_roles": ["Software Engineer"], "candidate_id": 999})
