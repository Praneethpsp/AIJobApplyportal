from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.database import (
    _INITIALIZED_DBS,
    get_application_by_job,
    get_conn,
    get_job,
    init_db,
    save_candidate,
    upsert_application,
    upsert_job_detailed,
    upsert_match,
)
from app.fetcher import fetch_full_job_description
from app.identity import (
    EXTERNAL_ID_TRUST_KEY,
    IdentityTrust,
    build_provisional_external_id,
    find_job_content_mismatches,
    normalize_identity_location,
)
from app.ingestion_core.http_client import HttpFetchResult
from app.sources.ambitionbox import parse_ambitionbox_jobs
from app.sources.foundit import FounditSource
from app.sources.freshersworld import parse_freshersworld_html
from app.sources.hirist import parse_hirist_jobs
from app.sources.instahyre import InstahyreSource
from app.sources.jooble import JoobleSource
from app.sources.shine import parse_shine_html
from app.sources.talent500 import parse_talent500_jobs
from app.sources.timesjobs import parse_timesjobs_payload
from app.telemetry import RunStatus


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "identity_trust_test.db"
    monkeypatch.setenv("JOB_AGENT_DB", str(db_file))
    _INITIALIZED_DBS.clear()
    init_db()
    return db_file


def test_normalize_identity_location_handles_spacing_and_order_only():
    assert normalize_identity_location("Bangalore,Work From Home") == normalize_identity_location(
        "Bangalore, Work From Home"
    )
    assert normalize_identity_location("Pune, Bangalore, Chennai") == normalize_identity_location(
        "Chennai, Pune, Bangalore"
    )
    assert normalize_identity_location("Bangalore") != normalize_identity_location("Hyderabad")
    assert normalize_identity_location("Bangalore") != normalize_identity_location("Bangalore, Remote")

    base = {
        "source": "instahyre",
        "company": "Example Corp",
        "title": "Backend Engineer",
        "location": "Bangalore,Work From Home",
        "url": "https://example.com/jobs/1",
        "application_url": "https://example.com/jobs/1",
        "description": "Build Python APIs.",
        "posted_at": None,
        "salary": "",
    }
    same_reordered = {**base, "location": "Work From Home, Bangalore"}
    different_city = {**base, "location": "Hyderabad, Work From Home"}
    assert find_job_content_mismatches(base, same_reordered) == []
    assert find_job_content_mismatches(base, different_city) == ["location"]
    assert build_provisional_external_id("instahyre-1", base) == build_provisional_external_id(
        "instahyre-1", same_reordered
    )
    assert build_provisional_external_id("instahyre-1", base) != build_provisional_external_id(
        "instahyre-1", different_city
    )


def test_instahyre_verified_native_only_for_numeric_ids(monkeypatch: pytest.MonkeyPatch):
    def fake_get(self, url, **kwargs):
        return HttpFetchResult(
            ok=True,
            status=RunStatus.HEALTHY,
            url=url,
            http_status=200,
            json_data={
                "meta": {"total_count": 2, "next": None},
                "objects": [
                    {
                        "id": 999001,
                        "title": "Backend Engineer",
                        "employer": {"company_name": "SynthOne"},
                        "locations": "Bangalore,Work From Home",
                        "keywords": ["Python", "FastAPI"],
                        "public_url": "https://www.instahyre.com/job-999001-backend-engineer-at-synthone/",
                    },
                    {
                        "id": "non-numeric-slug",
                        "title": "Frontend Engineer",
                        "employer": {"company_name": "SynthTwo"},
                        "locations": "Hyderabad",
                        "keywords": ["React"],
                        "public_url": "https://www.instahyre.com/job-custom/",
                    },
                ],
            },
        )

    monkeypatch.setattr("app.sources.instahyre.Tier1HttpClient.get", fake_get)
    jobs = InstahyreSource().search({"target_roles": ["Backend Engineer"], "target_locations": ["Bangalore"]})
    by_ext = {j.external_id: j for j in jobs}
    assert by_ext["instahyre-999001"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    assert by_ext["instahyre-999001"].location == "Bangalore, Work From Home"
    assert by_ext["instahyre-999001"].to_dict()[EXTERNAL_ID_TRUST_KEY] == IdentityTrust.VERIFIED_NATIVE.value
    assert by_ext["instahyre-non-numeric-slug"].identity_trust == IdentityTrust.UNTRUSTED.value


def test_shine_verified_native_only_for_numeric_url_id():
    html_text = """
    <html><body>
      <article class="result-card">
        <h2 class="result-card_role"><a href="/jobs/python-dev/synthco/12345678">Python Dev</a></h2>
        <span class="result-card_company">SynthCo</span>
        <span class="result-card_meta-text">Bangalore</span>
      </article>
      <article class="result-card">
        <h2 class="result-card_role"><a href="/jobs/go-dev/synthco/not-a-numeric-id">Go Dev</a></h2>
        <span class="result-card_company">SynthCo</span>
        <span class="result-card_meta-text">Pune</span>
      </article>
      <article class="result-card">
        <h2 class="result-card_role">Rust Dev</h2>
        <span class="result-card_company">SynthCo</span>
        <span class="result-card_meta-text">Hyderabad</span>
      </article>
    </body></html>
    """
    jobs = parse_shine_html(html_text)
    by_title = {j.title: j for j in jobs}
    assert by_title["Python Dev"].external_id == "shine-12345678"
    assert by_title["Python Dev"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    assert by_title["Go Dev"].identity_trust == IdentityTrust.UNTRUSTED.value
    assert by_title["Rust Dev"].identity_trust == IdentityTrust.UNTRUSTED.value


def test_other_native_id_connectors_distinguish_native_from_fallback(monkeypatch: pytest.MonkeyPatch):
    # Foundit
    def fake_foundit_get(self, url, **kwargs):
        return HttpFetchResult(
            ok=True,
            status=RunStatus.HEALTHY,
            url=url,
            http_status=200,
            json_data={
                "jobSearchResponse": {
                    "meta": {"paging": {"total": 2}},
                    "data": [
                        {"jobId": 70001, "title": "API Engineer", "companyName": "FoundCo", "locations": "Bangalore"},
                        {"jobId": "slug-id", "title": "ML Engineer", "companyName": "FoundCo", "locations": "Pune"},
                    ],
                }
            },
        )

    monkeypatch.setattr("app.sources.foundit.Tier1HttpClient.get", fake_foundit_get)
    foundit_jobs = {j.title: j for j in FounditSource().search({"target_roles": ["Engineer"], "target_locations": ["Bangalore"]})}
    assert foundit_jobs["API Engineer"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    assert foundit_jobs["ML Engineer"].identity_trust == IdentityTrust.UNTRUSTED.value

    # Freshersworld
    fw_html = """
    <div class="job-container" job_id="290001" job_display_url="/jobs/290001">
      <span class="wrap-title">Junior Python Dev</span>
      <h3 class="company-name">FwCo</h3>
    </div>
    <div class="job-container" job_display_url="/jobs/fallback">
      <span class="wrap-title">Junior Go Dev</span>
      <h3 class="company-name">FwCo</h3>
    </div>
    """
    fw_jobs = {j.title: j for j in parse_freshersworld_html(fw_html)}
    assert fw_jobs["Junior Python Dev"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    assert fw_jobs["Junior Go Dev"].identity_trust == IdentityTrust.UNTRUSTED.value

    # Hirist
    hirist_jobs = {
        j.title: j
        for j in parse_hirist_jobs(
            {
                "data": [
                    {"id": 160001, "title": "Backend Engineer", "companyData": {"companyName": "HirCo"}},
                    {"title": "Hash Fallback Engineer", "companyData": {"companyName": "HirCo"}},
                ]
            }
        )
    }
    assert hirist_jobs["Backend Engineer"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    assert hirist_jobs["Hash Fallback Engineer"].identity_trust == IdentityTrust.UNTRUSTED.value

    # Jooble (signed numeric IDs are native; missing/non-numeric stay UNTRUSTED)
    def jooble_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "totalCount": 2,
                "jobs": [
                    {"id": -9001122, "title": "Signed ID Role", "company": "JoobCo", "link": "https://example.com/j/1"},
                    {"title": "No ID Role", "company": "JoobCo", "link": "https://example.com/j/2"},
                ],
            },
        )

    jooble_jobs = {
        j.title: j
        for j in JoobleSource(transport=httpx.MockTransport(jooble_handler)).search(
            {
                "target_roles": ["Engineer"],
                "target_locations": ["Bangalore"],
                "resolved_credentials": {"region_domain": "in.jooble.org", "api_key": "DUMMY_TEST_KEY"},
            }
        )
    }
    assert jooble_jobs["Signed ID Role"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    assert jooble_jobs["No ID Role"].identity_trust == IdentityTrust.UNTRUSTED.value

    # Talent500 (UUIDs are native; fallback hashes stay UNTRUSTED)
    t500_jobs = {
        j.title: j
        for j in parse_talent500_jobs(
            {
                "data": [
                    {
                        "id": "162c078f-ca07-4405-a93c-7a5dc72ab3c0",
                        "title": "UUID Role",
                        "company": {"name": "T5Co"},
                    },
                    {"title": "No ID Role", "company": {"name": "T5Co"}},
                    {"id": "arbitrary-text", "title": "Non-UUID Role", "company": {"name": "T5Co"}},
                ]
            }
        )
    }
    assert t500_jobs["UUID Role"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    assert t500_jobs["No ID Role"].identity_trust == IdentityTrust.UNTRUSTED.value
    assert t500_jobs["Non-UUID Role"].identity_trust == IdentityTrust.UNTRUSTED.value

    # TimesJobs
    tj_jobs = {
        j.title: j
        for j in parse_timesjobs_payload(
            {
                "jobs": [
                    {"jobId": "551234", "title": "TJ Native", "company": "TjCo", "jobDetailUrl": "https://example.com/tj/1"},
                    {"title": "TJ Fallback", "company": "TjCo", "jobDetailUrl": "https://example.com/tj/2"},
                ]
            }
        )
    }
    assert tj_jobs["TJ Native"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    assert tj_jobs["TJ Fallback"].identity_trust == IdentityTrust.UNTRUSTED.value

    # AmbitionBox
    ab_jobs = {
        j.title: j
        for j in parse_ambitionbox_jobs(
            [
                {"jobId": "889900", "title": "AB Native", "companyName": "AbCo", "url": "/jobs/889900"},
                {"title": "AB Fallback", "companyName": "AbCo", "url": "/jobs/fallback"},
            ]
        )
    }
    assert ab_jobs["AB Native"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    assert ab_jobs["AB Fallback"].identity_trust == IdentityTrust.UNTRUSTED.value


def test_verified_instahyre_update_preserves_full_jd_and_protects_untrusted_collision(isolated_db: Path):
    cand_id = save_candidate({"name": "Synth Candidate", "email": "synth@example.com", "skills": ["Python"]}, is_new=True)
    long_full_jd = "Experience required: 4-8 Years. " + ("Build reliable Python backend services and APIs. " * 25)
    assert len(long_full_jd) > 1000

    first = upsert_job_detailed(
        {
            "external_id": "instahyre-999001",
            "source": "instahyre",
            "title": "Senior Python Engineer",
            "company": "SynthCorp",
            "location": "Bangalore,Work From Home",
            "url": "https://www.instahyre.com/job-999001-senior-python-engineer-at-synthcorp/",
            "application_url": "https://www.instahyre.com/job-999001-senior-python-engineer-at-synthcorp/",
            "description": long_full_jd,
            "jd_status": "FULL_JD_AVAILABLE",
            "posted_at": None,
            "raw_data": {"id": 999001, "instahyre": True, "needs_full_jd": True},
            EXTERNAL_ID_TRUST_KEY: IdentityTrust.VERIFIED_NATIVE.value,
        }
    )
    job_id = first["job_id"]
    upsert_application(job_id, {"status": "applied", "notes": "Keep application"}, candidate_id=cand_id)
    upsert_match(cand_id, job_id, {"score": 88.0, "eligible": True, "decision": "apply"})

    # Re-ingest shorter card snippet from trusted Instahyre connector: updates in place, keeps full JD
    card_snippet = (
        "Senior Python Engineer at SynthCorp in Bangalore, Work From Home. "
        "Skills: FastAPI, PostgreSQL, Python, Redis. SynthCorp builds developer infrastructure tools for cloud teams."
    )
    second = upsert_job_detailed(
        {
            "external_id": "instahyre-999001",
            "source": "instahyre",
            "title": "Senior Python Engineer",
            "company": "SynthCorp",
            "location": "Bangalore, Work From Home",
            "url": "https://www.instahyre.com/job-999001-senior-python-engineer-at-synthcorp/",
            "application_url": "https://www.instahyre.com/job-999001-senior-python-engineer-at-synthcorp/",
            "description": card_snippet,
            "jd_status": "FULL_JD_AVAILABLE",
            "posted_at": "2026-11-20",
            "raw_data": {"id": 999001, "instahyre": True, "needs_full_jd": True},
            EXTERNAL_ID_TRUST_KEY: IdentityTrust.VERIFIED_NATIVE.value,
        }
    )
    assert second["action"] == "updated"
    assert second["job_id"] == job_id
    assert second["conflict"] is None

    stored = get_job(job_id)
    assert stored["description"] == long_full_jd
    assert stored["location"] == "Bangalore, Work From Home"
    assert stored["posted_at"] == "2026-11-20"
    assert stored["raw"]["id"] == 999001
    assert get_application_by_job(job_id, candidate_id=cand_id)["notes"] == "Keep application"

    # Untrusted payload colliding on the same external_id with different content MUST still branch to :prov:
    conflict = upsert_job_detailed(
        {
            "external_id": "instahyre-999001",
            "source": "manual",
            "title": "Completely Different Role",
            "company": "OtherCorp",
            "location": "Mumbai",
            "url": "https://example.org/other",
            "description": "Unrelated job description from untrusted import.",
            EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value,
        }
    )
    assert conflict["action"] == "conflict_inserted"
    assert conflict["external_id"].startswith("manual:prov:")
    assert conflict["job_id"] != job_id
    with get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE external_id LIKE '%:prov:%'").fetchone()[0] == 1


def test_fetcher_reads_needs_full_jd_from_raw_data(monkeypatch: pytest.MonkeyPatch):
    fetched_urls: list[str] = []

    class DummyResp:
        status_code = 200
        url = "https://example.com/job/42"
        text = "<html><body><main>" + ("Detailed backend engineering responsibilities. " * 25) + "</main></body></html>"

    def fake_get(url, **kwargs):
        fetched_urls.append(url)
        return DummyResp()

    monkeypatch.setattr("app.fetcher.httpx.get", fake_get)
    monkeypatch.setattr("app.fetcher.is_test_or_dummy_url", lambda _u: False)
    snippet_over_300 = "Senior Backend Engineer at Example Corp. " + ("Skills: Python, FastAPI, SQL. " * 11)
    assert len(snippet_over_300) >= 300

    res = fetch_full_job_description(
        {
            "title": "Senior Backend Engineer",
            "url": "https://example.com/job/42",
            "source": "instahyre",
            "description": snippet_over_300,
            "jd_status": "FULL_JD_AVAILABLE",
            "raw_data": {"needs_full_jd": True},
        },
        check_availability=False,
    )
    assert fetched_urls == ["https://example.com/job/42"]
    assert "Detailed backend engineering responsibilities." in res["description"]


def test_main_and_cli_preserve_identity_trust_key():
    main_src = (Path(__file__).resolve().parent.parent / "app" / "main.py").read_text(encoding="utf-8")
    cli_src = (Path(__file__).resolve().parent.parent / "app" / "cli.py").read_text(encoding="utf-8")
    assert "EXTERNAL_ID_TRUST_KEY: j.identity_trust" in main_src
    assert "EXTERNAL_ID_TRUST_KEY: j.identity_trust" in cli_src


def test_trusted_in_batch_dedup_wwr_merges_deterministically_and_preserves_richer_jd():
    from app.deduplication import deduplicate_jobs_detailed

    rich_desc = (
        "Intermediate Backend Engineer at ExampleLabs. "
        + ("Build resilient distributed APIs, background workers, and observability pipelines. " * 90)
    )
    short_desc = (
        "Intermediate Backend Engineer at ExampleLabs. "
        + ("Build resilient distributed APIs, background workers, and observability pipelines. " * 80)
    )
    assert len(rich_desc) > len(short_desc) > 6500

    rec_rich = {
        "external_id": "wwr-synthetic-guid-1234",
        "source": "feeds",
        "title": "Intermediate Backend Engineer",
        "company": "ExampleLabs",
        "location": "Remote - Anywhere in the World",
        "work_mode": "any",
        "url": "https://example.com/remote-jobs/examplelabs-intermediate-backend-engineer?utm_source=rss",
        "application_url": "https://example.com/remote-jobs/examplelabs-intermediate-backend-engineer?utm_source=rss",
        "posted_at": "Sat, 12 Dec 2026 18:32:08 +0000",
        "experience_text": "",
        "salary": "",
        "skills": ["Python", "PostgreSQL"],
        "description": rich_desc,
        "jd_status": "FULL_JD_AVAILABLE",
        "raw_data": {"category": "Back-End Programming", "region": ""},
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.TRUSTED_SCOPED.value,
    }
    rec_short = {
        **rec_rich,
        "work_mode": "remote",
        "experience_text": "3-5 years",
        "salary": "$90k - $120k",
        "salary_disclosed": True,
        "skills": ["python", "Redis"],
        "description": short_desc,
        "raw_data": {"region": "Anywhere in the World", "feed_name": "Synthetic WWR Backend"},
    }

    # Identical deterministic result regardless of input order.
    for batch in ([rec_rich, rec_short], [rec_short, rec_rich]):
        unique, stats = deduplicate_jobs_detailed(batch, strict_imports=False)
        assert len(unique) == 1
        assert stats["conflict_count"] == 0
        assert stats["conflict_details"] == []
        assert stats["exact_duplicate_count"] == 1
        merged = unique[0]
        assert merged["external_id"] == "wwr-synthetic-guid-1234"
        assert ":prov:" not in merged["external_id"]
        assert merged["description"] == rich_desc.strip()
        assert merged["work_mode"] == "remote"
        assert merged["experience_text"] == "3-5 years"
        assert merged["salary"] == "$90k - $120k"
        assert merged["salary_disclosed"] is True
        assert merged["skills"] == ["Python", "PostgreSQL", "Redis"]
        assert merged["raw_data"]["category"] == "Back-End Programming"
        assert merged["raw_data"]["region"] == "Anywhere in the World"
        assert merged["raw_data"]["feed_name"] == "Synthetic WWR Backend"
        assert merged[EXTERNAL_ID_TRUST_KEY] == IdentityTrust.TRUSTED_SCOPED.value


def test_trusted_in_batch_dedup_verified_native_merges_and_preserves_closed_status():
    from app.deduplication import deduplicate_jobs_detailed

    snippet = "Senior Python Engineer at SynthOne in Bangalore, Work From Home. Skills: FastAPI, Python."
    full_jd = "Experience required: 4-8 Years. " + ("Design scalable APIs and event pipelines. " * 25)
    r1 = {
        "external_id": "instahyre-999002",
        "source": "instahyre",
        "title": "Senior Python Engineer",
        "company": "SynthOne",
        "location": "Bangalore,Work From Home",
        "url": "https://www.instahyre.com/job-999002-senior-python-engineer-at-synthone/",
        "posted_at": None,
        "availability_status": "closed",
        "closed_reason": "Listing inactive.",
        "description": snippet,
        "jd_status": "SNIPPET_ONLY",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.VERIFIED_NATIVE.value,
    }
    r2 = {
        "external_id": "instahyre-999002",
        "source": "instahyre",
        "title": "Senior Python Engineer",
        "company": "SynthOne",
        "location": "Bangalore, Work From Home",
        "url": "https://www.instahyre.com/job-999002-senior-python-engineer-at-synthone/",
        "posted_at": "2026-11-20",
        "availability_status": "open",
        "description": full_jd,
        "jd_status": "FULL_JD_AVAILABLE",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.VERIFIED_NATIVE.value,
    }

    unique, stats = deduplicate_jobs_detailed([r1, r2])
    assert len(unique) == 1
    assert stats["conflict_count"] == 0
    assert unique[0]["external_id"] == "instahyre-999002"
    assert unique[0]["description"] == full_jd.strip()
    assert unique[0]["posted_at"] == "2026-11-20"
    assert unique[0]["availability_status"] == "closed"
    assert unique[0]["closed_reason"] == "Listing inactive."
    assert unique[0][EXTERNAL_ID_TRUST_KEY] == IdentityTrust.VERIFIED_NATIVE.value


def test_in_batch_dedup_keeps_protection_for_untrusted_cross_source_and_unrelated_jobs():
    from app.deduplication import deduplicate_jobs_detailed

    base = {
        "external_id": "shared-1001",
        "source": "instahyre",
        "title": "Backend Engineer",
        "company": "AlphaCo",
        "location": "Bangalore",
        "url": "https://example.com/jobs/1001",
        "description": "Build APIs in Python.",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.VERIFIED_NATIVE.value,
    }

    # 1. Both UNTRUSTED with different descriptions -> MUST create provisional conflict
    u1 = {**base, "source": "manual", EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value}
    u2 = {**u1, "description": "Completely different untrusted description."}
    uniq, st = deduplicate_jobs_detailed([u1, u2])
    assert len(uniq) == 2 and st["conflict_count"] == 1
    assert uniq[1]["external_id"].startswith("manual:prov:")

    # 2. Trusted + UNTRUSTED with same external_id & different description -> MUST conflict
    spoof = {**base, "description": "Injected untrusted payload.", EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value}
    uniq, st = deduplicate_jobs_detailed([base, spoof])
    assert len(uniq) == 2 and st["conflict_count"] == 1
    assert uniq[1]["external_id"].startswith("instahyre:prov:")

    # 3. Different sources sharing external_id even if BOTH VERIFIED_NATIVE -> MUST NEVER merge
    other_src = {**base, "source": "shine", "description": "Different source same ID."}
    uniq, st = deduplicate_jobs_detailed([base, other_src])
    assert len(uniq) == 2 and st["conflict_count"] == 1
    assert uniq[0]["source"] == "instahyre"
    assert uniq[1]["external_id"].startswith("shine:prov:")

    # 4. Same TRUSTED_SCOPED source but unrelated company/title/url -> MUST conflict
    s1 = {**base, "source": "feeds", EXTERNAL_ID_TRUST_KEY: IdentityTrust.TRUSTED_SCOPED.value}
    s2 = {
        **s1,
        "company": "BetaCo",
        "title": "Marketing Manager",
        "url": "https://example.com/jobs/9999",
        "description": "Plan marketing campaigns.",
    }
    uniq, st = deduplicate_jobs_detailed([s1, s2])
    assert len(uniq) == 2 and st["conflict_count"] == 1
    assert uniq[1]["external_id"].startswith("feeds:prov:")

    # 5. Same VERIFIED_NATIVE source but unrelated company+title+url -> MUST conflict
    v2 = {
        **base,
        "company": "GammaCo",
        "title": "Product Designer",
        "url": "https://example.com/jobs/8888",
        "description": "Design mobile UI flows.",
    }
    uniq, st = deduplicate_jobs_detailed([base, v2])
    assert len(uniq) == 2 and st["conflict_count"] == 1
    assert uniq[1]["external_id"].startswith("instahyre:prov:")


def test_strict_ascii_numeric_id_validation_rejects_unicode_digits(monkeypatch: pytest.MonkeyPatch):
    from app.identity import is_ascii_digits, is_ascii_signed_int

    assert is_ascii_digits("123456") is True
    assert is_ascii_signed_int("-9001122") is True
    assert is_ascii_signed_int("9001122") is True
    for bad in ("", "²", "१२३", "123\n", "-5", "abc", "12a3", None, 123):
        assert is_ascii_digits(bad) is False
    for bad_signed in ("", "²", "१२३", "-१२३", "123\n", "--5", "abc", None, -42):
        assert is_ascii_signed_int(bad_signed) is False

    # Instahyre rejects Unicode superscript & Devanagari digits, accepts ASCII digits only
    def fake_ih(self, url, **kwargs):
        return HttpFetchResult(
            ok=True,
            status=RunStatus.HEALTHY,
            url=url,
            http_status=200,
            json_data={
                "meta": {"total_count": 5, "next": None},
                "objects": [
                    {"id": 12345, "title": "AsciiNum", "employer": {"company_name": "C"}, "locations": "Bangalore"},
                    {"id": "²", "title": "Superscript", "employer": {"company_name": "C"}, "locations": "Bangalore"},
                    {"id": "१२३", "title": "Devanagari", "employer": {"company_name": "C"}, "locations": "Bangalore"},
                    {"id": "-12", "title": "Negative", "employer": {"company_name": "C"}, "locations": "Bangalore"},
                    {"id": "bad-slug", "title": "Alpha", "employer": {"company_name": "C"}, "locations": "Bangalore"},
                ],
            },
        )

    monkeypatch.setattr("app.sources.instahyre.Tier1HttpClient.get", fake_ih)
    ih_jobs = {j.title: j for j in InstahyreSource().search({"target_roles": ["Backend"], "target_locations": ["Bangalore"]})}
    assert ih_jobs["AsciiNum"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    for key in ("Superscript", "Devanagari", "Negative", "Alpha"):
        assert ih_jobs[key].identity_trust == IdentityTrust.UNTRUSTED.value

    # Shine rejects Unicode digits & fallback hashes
    sh_jobs = {
        j.title: j
        for j in parse_shine_html(
            """
            <article class="result-card"><h2 class="result-card_role"><a href="/jobs/a/b/123456">AsciiNum</a></h2></article>
            <article class="result-card"><h2 class="result-card_role"><a href="/jobs/a/b/१२३४५६">Devanagari</a></h2></article>
            <article class="result-card"><h2 class="result-card_role"><a href="/jobs/a/b/notnum">Slug</a></h2></article>
            <article class="result-card"><h2 class="result-card_role">Fallback</h2></article>
            """
        )
    }
    assert sh_jobs["AsciiNum"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    for key in ("Devanagari", "Slug", "Fallback"):
        assert sh_jobs[key].identity_trust == IdentityTrust.UNTRUSTED.value

    # Foundit, Freshersworld, Hirist, TimesJobs, AmbitionBox reject Unicode digits
    def fake_foundit(self, url, **kwargs):
        return HttpFetchResult(
            ok=True,
            status=RunStatus.HEALTHY,
            url=url,
            http_status=200,
            json_data={
                "jobSearchResponse": {
                    "meta": {"paging": {"total": 2}},
                    "data": [
                        {"jobId": "70001", "title": "AsciiNum", "companyName": "C"},
                        {"jobId": "१२३४५", "title": "Devanagari", "companyName": "C"},
                    ],
                }
            },
        )

    monkeypatch.setattr("app.sources.foundit.Tier1HttpClient.get", fake_foundit)
    fd_jobs = {j.title: j for j in FounditSource().search({"target_roles": ["Eng"], "target_locations": ["Bangalore"]})}
    assert fd_jobs["AsciiNum"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    assert fd_jobs["Devanagari"].identity_trust == IdentityTrust.UNTRUSTED.value

    fw_jobs = {
        j.title: j
        for j in parse_freshersworld_html(
            '<div class="job-container" job_id="1234" job_display_url="/jobs/1234"><span class="wrap-title">AsciiNum</span></div>'
            '<div class="job-container" job_id="१२३४" job_display_url="/jobs/2"><span class="wrap-title">Devanagari</span></div>'
        )
    }
    assert fw_jobs["AsciiNum"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    assert fw_jobs["Devanagari"].identity_trust == IdentityTrust.UNTRUSTED.value

    hr_jobs = {j.title: j for j in parse_hirist_jobs({"data": [{"id": 99, "title": "AsciiNum"}, {"id": "९९", "title": "Devanagari"}]})}
    assert hr_jobs["AsciiNum"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    assert hr_jobs["Devanagari"].identity_trust == IdentityTrust.UNTRUSTED.value

    tj_jobs = {
        j.title: j
        for j in parse_timesjobs_payload(
            {"jobs": [{"jobId": "551234", "title": "AsciiNum"}, {"jobId": "५५१२३४", "title": "Devanagari"}]}
        )
    }
    assert tj_jobs["AsciiNum"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    assert tj_jobs["Devanagari"].identity_trust == IdentityTrust.UNTRUSTED.value

    ab_jobs = {
        j.title: j
        for j in parse_ambitionbox_jobs([{"jobId": "889900", "title": "AsciiNum"}, {"jobId": "८८९९००", "title": "Devanagari"}])
    }
    assert ab_jobs["AsciiNum"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    assert ab_jobs["Devanagari"].identity_trust == IdentityTrust.UNTRUSTED.value

    # Talent500 rejects Unicode digits, extra-suffix UUIDs & fallback hashes; regex rejects trailing newline
    from app.sources.talent500 import _TALENT500_UUID_RE

    assert _TALENT500_UUID_RE.fullmatch("162c078f-ca07-4405-a93c-7a5dc72ab3c0\n") is None
    t5_jobs = {
        j.title: j
        for j in parse_talent500_jobs(
            {
                "data": [
                    {"id": "162c078f-ca07-4405-a93c-7a5dc72ab3c0", "title": "UUID"},
                    {"id": "12345", "title": "AsciiNum"},
                    {"id": "१२३४५", "title": "Devanagari"},
                    {"id": "162c078f-ca07-4405-a93c-7a5dc72ab3c0-extra", "title": "BadSuffix"},
                ]
            }
        )
    }
    assert t5_jobs["UUID"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    assert t5_jobs["AsciiNum"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    assert t5_jobs["Devanagari"].identity_trust == IdentityTrust.UNTRUSTED.value
    assert t5_jobs["BadSuffix"].identity_trust == IdentityTrust.UNTRUSTED.value

    # Jooble preserves signed ASCII numeric IDs, rejects Unicode signed digits & fallbacks
    jb_tx = httpx.MockTransport(
        lambda req: httpx.Response(
            200,
            json={
                "totalCount": 5,
                "jobs": [
                    {"id": -9001122, "title": "SignedNeg", "link": "https://example.com/1"},
                    {"id": 9001123, "title": "SignedPos", "link": "https://example.com/2"},
                    {"id": "-१२३४५", "title": "UnicodeSigned", "link": "https://example.com/3"},
                    {"id": "abc", "title": "Alpha", "link": "https://example.com/4"},
                    {"title": "Fallback", "link": "https://example.com/5"},
                ],
            },
        )
    )
    jb_jobs = {
        j.title: j
        for j in JoobleSource(transport=jb_tx).search(
            {
                "target_roles": ["Eng"],
                "target_locations": ["Bangalore"],
                "resolved_credentials": {"region_domain": "in.jooble.org", "api_key": "DUMMY_KEY"},
            }
        )
    }
    assert jb_jobs["SignedNeg"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    assert jb_jobs["SignedPos"].identity_trust == IdentityTrust.VERIFIED_NATIVE.value
    for key in ("UnicodeSigned", "Alpha", "Fallback"):
        assert jb_jobs[key].identity_trust == IdentityTrust.UNTRUSTED.value

    # LinkedIn URL regex uses [0-9]{7,} (rejects Devanagari digits)
    import re
    from pathlib import Path as _Path

    linkedin_src = (_Path(__file__).resolve().parent.parent / "app" / "sources" / "linkedin.py").read_text(encoding="utf-8")
    assert 're.search(r"([0-9]{7,})", job_url)' in linkedin_src
    assert re.search(r"([0-9]{7,})", "https://www.linkedin.com/jobs/view/१२३४५६७") is None
    assert re.search(r"([0-9]{7,})", "https://www.linkedin.com/jobs/view/12345678").group(1) == "12345678"

