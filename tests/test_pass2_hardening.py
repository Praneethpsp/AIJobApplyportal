from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.database import (
    _INITIALIZED_DBS,
    count_jobs,
    get_conn,
    get_job,
    init_db,
    list_source_runs,
    save_candidate,
    save_search_config,
    upsert_job_detailed,
)
from app.deduplication import canonicalize_url, deduplicate_jobs_detailed
from app.identity import EXTERNAL_ID_TRUST_KEY, IdentityTrust
from app.sources.base import NormalizedJob
from app.sources.manager import SourceManager
from app.sources.naukri import parse_naukri_job_details


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "pass2_hardening_test.db"
    monkeypatch.setenv("JOB_AGENT_DB", str(db_file))
    _INITIALIZED_DBS.clear()
    init_db()
    yield db_file
    _INITIALIZED_DBS.clear()


# --- Group A: F-18, F-19, F-21 ---


def test_f18_and_f26_same_external_id_symmetric_trust_and_conflict_handling():
    # 1. F-26: Different postings sharing external_id keep BOTH in both arrival orders,
    #    with trusted holding the native ID and untrusted preserved as provisional.
    untrusted_diff = {
        "external_id": "instahyre-900100",
        "source": "manual",
        "title": "Poisoned Title",
        "company": "OtherCo",
        "location": "Mumbai",
        "url": "https://untrusted.example.org/jobs/900100",
        "availability_status": "closed",
        "closed_reason": "Untrusted fake closure",
        "description": "Untrusted payload trying to squat on external_id with longer text padding." * 3,
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value,
    }
    trusted_rec = {
        "external_id": "instahyre-900100",
        "source": "instahyre",
        "title": "Senior Python Engineer",
        "company": "SynthCorp",
        "location": "Bengaluru",
        "url": "https://www.instahyre.com/job-900100-senior-python-engineer/",
        "availability_status": "open",
        "closed_reason": "",
        "description": "Verified connector JD for Python and FastAPI.",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.VERIFIED_NATIVE.value,
    }

    for order_label, batch in (
        ("untrusted_first", [untrusted_diff, trusted_rec]),
        ("trusted_first", [trusted_rec, untrusted_diff]),
    ):
        unique, stats = deduplicate_jobs_detailed(batch, strict_imports=False)
        assert len(unique) == 2, f"{order_label}: expected 2 kept jobs"
        assert stats["conflict_count"] == 1, f"{order_label}: expected 1 conflict"
        primary, prov = unique[0], unique[1]
        assert primary["external_id"] == "instahyre-900100"
        assert primary["source"] == "instahyre"
        assert primary["title"] == "Senior Python Engineer"
        assert primary["company"] == "SynthCorp"
        assert primary["url"] == trusted_rec["url"]
        assert primary["description"] == trusted_rec["description"]
        assert primary["availability_status"] == "open"
        assert primary["closed_reason"] == ""
        assert primary[EXTERNAL_ID_TRUST_KEY] == IdentityTrust.VERIFIED_NATIVE.value

        assert prov["external_id"].startswith("manual:prov:")
        assert prov["title"] == "Poisoned Title"
        assert prov["company"] == "OtherCo"
        assert prov[EXTERNAL_ID_TRUST_KEY] == IdentityTrust.UNTRUSTED.value

    # 2. F-18: Same posting (matching core identity/content) collapses to 1 trusted record
    same_posting_untrusted = {
        **trusted_rec,
        "description": "Shorter snippet from untrusted import.",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value,
    }
    uniq_same, st_same = deduplicate_jobs_detailed([same_posting_untrusted, trusted_rec], strict_imports=False)
    assert len(uniq_same) == 1 and st_same["conflict_count"] == 0
    assert uniq_same[0]["external_id"] == "instahyre-900100"
    assert uniq_same[0]["description"] == trusted_rec["description"]
    assert uniq_same[0][EXTERNAL_ID_TRUST_KEY] == IdentityTrust.VERIFIED_NATIVE.value

    # Exact content match [untrusted, trusted] also promotes trust tier without provisional demotion
    same_content_untrusted = {**trusted_rec, EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value}
    uniq_eq, st_eq = deduplicate_jobs_detailed([same_content_untrusted, trusted_rec], strict_imports=False)
    assert len(uniq_eq) == 1 and st_eq["conflict_count"] == 0
    assert uniq_eq[0][EXTERNAL_ID_TRUST_KEY] == IdentityTrust.VERIFIED_NATIVE.value


def test_f21_linkedin_refid_stripped_while_non_linkedin_refid_preserved(isolated_db: Path):
    li_a = "https://www.linkedin.com/jobs/view/12345678?refId=AAA111"
    li_b = "https://in.linkedin.com/jobs/view/12345678?REFID=BBB222"
    li_plain = "https://www.linkedin.com/jobs/view/12345678"
    assert canonicalize_url("https://www.linkedin.com/jobs/view/12345678?refId=AAA111") == li_plain
    assert canonicalize_url("https://www.linkedin.com/jobs/view/12345678?REFID=BBB222") == li_plain
    assert canonicalize_url("https://linkedin.com/jobs/view/12345678?refId=CCC333") == "https://linkedin.com/jobs/view/12345678"

    # Non-LinkedIn URLs (and lookalike hosts) MUST preserve refId (F-15)
    assert canonicalize_url("https://jobs.example.org/posting?refId=100") != canonicalize_url("https://jobs.example.org/posting?refId=101")
    assert canonicalize_url("https://notlinkedin.com/jobs/view/123?refId=100") != canonicalize_url("https://notlinkedin.com/jobs/view/123?refId=101")

    # End-to-end DB dedup: two untrusted LinkedIn imports differing only by refId collapse to 1 row
    r1 = upsert_job_detailed({
        "external_id": "linkedin:imp-1",
        "source": "linkedin",
        "title": "Backend Engineer",
        "company": "SynthLI",
        "location": "Bengaluru",
        "url": li_a,
        "description": "Python APIs",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value,
    })
    r2 = upsert_job_detailed({
        "external_id": "linkedin:imp-2",
        "source": "linkedin",
        "title": "Backend Engineer",
        "company": "SynthLI",
        "location": "Bengaluru",
        "url": "https://www.linkedin.com/jobs/view/12345678?refId=ZZZ999",
        "description": "Python APIs shorter",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value,
    })
    assert r1["action"] == "inserted"
    assert r2["action"] == "duplicate"
    assert r2["job_id"] == r1["job_id"]
    assert li_b != li_a  # sanity check test inputs differed before canonicalization
    assert count_jobs() == 1


# --- Group B: F-03, F-16, F-17 ---


def test_f03_cross_source_trusted_external_id_creates_conflict_and_preserves_original(isolated_db: Path):
    orig = upsert_job_detailed({
        "external_id": "shared-native-777",
        "source": "naukri",
        "title": "Original Naukri Role",
        "company": "NaukriCo",
        "location": "Pune",
        "url": "https://www.naukri.com/job-777",
        "description": "Original verified Naukri role.",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.VERIFIED_NATIVE.value,
    })
    orig_id = orig["job_id"]

    # Same external_id from a DIFFERENT trusted source MUST route to provisional conflict path
    cross = upsert_job_detailed({
        "external_id": "shared-native-777",
        "source": "shine",
        "title": "Different Shine Role",
        "company": "ShineCo",
        "location": "Mumbai",
        "url": "https://www.shine.com/jobs/different/777",
        "description": "Completely different verified Shine role.",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.VERIFIED_NATIVE.value,
    })
    assert cross["action"] == "conflict_inserted"
    assert cross["job_id"] != orig_id
    assert cross["external_id"].startswith("shine:prov:")
    assert cross["conflict"]["reason"] == "trusted_external_id_source_conflict"
    assert get_job(orig_id)["company"] == "NaukriCo"
    assert get_job(orig_id)["source"] == "naukri"

    # Same-source trusted update still updates in place
    upd = upsert_job_detailed({
        "external_id": "shared-native-777",
        "source": "naukri",
        "title": "Original Naukri Role",
        "company": "NaukriCo",
        "location": "Pune",
        "salary": "35 LPA",
        "description": "Original verified Naukri role with updated salary details.",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.VERIFIED_NATIVE.value,
    })
    assert upd["action"] == "updated"
    assert upd["job_id"] == orig_id
    assert get_job(orig_id)["salary"] == "35 LPA"


def test_f16_secondary_url_lookup_uses_source_index_and_deterministic_order(isolated_db: Path):
    # Verify SQLite uses idx_jobs_source (no full table SCAN)
    source_variants = ["naukri", "Naukri", "NAUKRI"]
    placeholders = ",".join("?" for _ in source_variants)
    with get_conn() as conn:
        plan_rows = conn.execute(
            f"EXPLAIN QUERY PLAN SELECT id, external_id, source, company, title, location, url, application_url "
            f"FROM jobs WHERE source IN ({placeholders}) AND (url != '' OR application_url != '') ORDER BY id ASC",
            tuple(source_variants),
        ).fetchall()
    plan_text = " | ".join(str(r[3]) for r in plan_rows)
    assert "idx_jobs_source" in plan_text
    assert "SCAN jobs" not in plan_text

    # Deterministic lowest-id match when two matching rows exist (e.g. legacy data)
    first = upsert_job_detailed({
        "external_id": "naukri-first-1",
        "source": "naukri",
        "title": "Backend Dev",
        "company": "OrderLabs",
        "location": "Hyderabad",
        "url": "https://www.naukri.com/job-listings-order-1",
        "description": "First row.",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.VERIFIED_NATIVE.value,
    })
    upsert_job_detailed({
        "external_id": "naukri-second-2",
        "source": "Naukri",
        "title": "Backend Dev",
        "company": "OrderLabs",
        "location": "Hyderabad",
        "url": "https://www.naukri.com/job-listings-order-1",
        "description": "Second row.",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.VERIFIED_NATIVE.value,
    })

    res = upsert_job_detailed({
        "external_id": "naukri:imp-order",
        "source": "naukri",
        "title": "Backend Dev",
        "company": "OrderLabs",
        "location": "Hyderabad",
        "url": "https://www.naukri.com/job-listings-order-1?utm_source=email",
        "description": "Re-import snippet.",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value,
    })
    assert res["action"] == "duplicate"
    assert res["job_id"] == first["job_id"]


def test_f17_recursive_raw_json_merge_preserves_nested_keys(isolated_db: Path):
    created = upsert_job_detailed({
        "external_id": "raw-nested-1",
        "source": "company_careers",
        "title": "Staff Engineer",
        "company": "NestedCo",
        "description": "Nested raw_json test.",
        "raw": {
            "meta": {"recruiter": "Alice", "stage": "active", "inner": {"a": 1, "b": "keep"}},
            "team": "Platform",
        },
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.VERIFIED_NATIVE.value,
    })
    upsert_job_detailed({
        "external_id": "raw-nested-1",
        "source": "company_careers",
        "title": "Staff Engineer",
        "company": "NestedCo",
        "description": "Nested raw_json test.",
        "raw": {
            "meta": {"recruiter": "", "owner": "Bob", "inner": {"a": None, "c": 3}},
        },
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.VERIFIED_NATIVE.value,
    })

    stored = get_job(created["job_id"])
    assert stored["raw"] == {
        "meta": {
            "recruiter": "Alice",
            "stage": "active",
            "owner": "Bob",
            "inner": {"a": 1, "b": "keep", "c": 3},
        },
        "team": "Platform",
    }


# --- Group C: F-11, F-12, F-13 ---


def test_f11_and_f12_per_job_failure_isolation_partial_status_and_real_saved_count(isolated_db: Path):
    from app.database import upsert_job as real_upsert_job
    from app.scheduler import BackgroundScheduler

    cand_id = save_candidate({
        "name": "Synth Cand",
        "email": "cand@example.com",
        "total_experience": 5.0,
        "skills": ["Python", "SQL"],
        "target_locations": ["Bengaluru", "Remote"],
    })
    save_search_config({
        "target_roles": ["Backend Engineer"],
        "target_locations": ["Bengaluru", "Remote"],
        "target_country": "India",
        "enabled_sources": ["company_careers"],
        "require_experience": False,
        "min_skill_match": 1,
    }, candidate_id=cand_id)

    # 1. F-12: SourceManager.run_discovery records saved=0 before persistence finishes
    class DummySource:
        def source_name(self): return "company_careers"
        def display_name(self): return "Company Careers"
        def mode(self): return "DIRECT_API"
        def is_enabled(self): return True
        def enabled_by_default(self): return True
        def search(self, _cfg):
            return [
                NormalizedJob(
                    title="Backend Engineer", company="Co1", location="Bengaluru",
                    url="https://boards.greenhouse.io/co1/jobs/1", source="company_careers",
                    external_id="gh-1", identity_trust=IdentityTrust.VERIFIED_NATIVE.value,
                    description="Python and SQL backend APIs.",
                ),
                NormalizedJob(
                    title="Backend Engineer", company="Co2", location="Bengaluru",
                    url="https://boards.greenhouse.io/co2/jobs/2", source="company_careers",
                    external_id="gh-2", identity_trust=IdentityTrust.VERIFIED_NATIVE.value,
                    description="Python and SQL data APIs.",
                ),
                NormalizedJob(
                    title="Backend Engineer", company="Co3", location="Bengaluru",
                    url="https://boards.greenhouse.io/co3/jobs/3", source="company_careers",
                    external_id="gh-3", identity_trust=IdentityTrust.VERIFIED_NATIVE.value,
                    description="Python and SQL platform APIs.",
                ),
            ]

    mgr = SourceManager()
    mgr.register_source(DummySource())
    found, stats = mgr.run_discovery({
        "target_roles": ["Backend Engineer"],
        "target_locations": ["Bengaluru"],
        "enabled_sources": ["company_careers"],
    })
    assert len(found) == 3
    runs_before_persist = list_source_runs(limit=10)
    assert runs_before_persist[0]["jobs_found"] == 3
    assert runs_before_persist[0]["jobs_saved"] == 0

    # 2. F-11: Scheduler isolates failure on job 2 of 3 -> saves jobs 1 & 3, status="partial", jobs_saved=2, jobs_failed=1
    def flaky_upsert(job_dict):
        if job_dict.get("external_id") == "gh-2":
            raise RuntimeError("simulated database lock timeout")
        return real_upsert_job(job_dict)

    sched = BackgroundScheduler()
    with (
        patch("app.scheduler.source_manager", mgr),
        patch("app.scheduler.fetch_full_job_description", side_effect=lambda j, **_kw: j),
        patch("app.scheduler.upsert_job", side_effect=flaky_upsert),
    ):
        res = sched.run_scheduled_scan()

    assert res["status"] == "partial"
    assert res["stats"]["saved"] == 2
    assert res["stats"]["failed"] == 1
    assert count_jobs() == 2

    latest_run = list_source_runs(limit=1)[0]
    assert latest_run["jobs_saved"] == 2
    assert latest_run["jobs_failed"] == 1

    with get_conn() as conn:
        match_cnt = conn.execute("SELECT COUNT(*) FROM matches WHERE candidate_id=?", (cand_id,)).fetchone()[0]
    assert match_cnt == 2

    # 3. F-11: _persist_import_batch in app/main.py also isolates per-job failure and returns status="partial"
    from app.main import _persist_import_batch

    real_detailed = upsert_job_detailed

    def flaky_detailed(job_dict):
        if job_dict.get("external_id") == "imp-2":
            raise RuntimeError("simulated import error")
        return real_detailed(job_dict)

    with patch("app.main.upsert_job_detailed", side_effect=flaky_detailed):
        summary = _persist_import_batch(
            [
                {"external_id": "imp-1", "source": "manual", "title": "Role 1", "company": "C1", "description": "D1"},
                {"external_id": "imp-2", "source": "manual", "title": "Role 2", "company": "C2", "description": "D2"},
                {"external_id": "imp-3", "source": "manual", "title": "Role 3", "company": "C3", "description": "D3"},
            ],
            {"exact_duplicate_count": 0},
        )
    assert summary["status"] == "partial"
    assert summary["imported_count"] == 2
    assert summary["failed_count"] == 1
    assert len(summary["saved_ids"]) == 2


def test_f13_naukri_fallback_id_distinguishes_city_and_url_without_jobid():
    payload = {
        "jobDetails": [
            {
                "title": "Backend Engineer",
                "companyName": "SynthCorp",
                "placeholders": [{"type": "location", "label": "Bengaluru"}],
                "jdURL": "/job-listings-backend-blr?utm_source=search",
                "jobDescription": "Python microservices role in Bengaluru.",
            },
            {
                "title": "Backend Engineer",
                "companyName": "SynthCorp",
                "placeholders": [{"type": "location", "label": "Hyderabad"}],
                "jdURL": "/job-listings-backend-hyd?utm_source=search",
                "jobDescription": "Python microservices role in Hyderabad.",
            },
            {
                "title": "Backend Engineer",
                "companyName": "SynthCorp",
                "placeholders": [{"type": "location", "label": "Bengaluru"}],
                "jdURL": "/job-listings-backend-blr-team2",
                "jobDescription": "Second Bengaluru opening.",
            },
        ]
    }
    parsed = parse_naukri_job_details(payload)
    assert len(parsed) == 3
    ext_ids = {j.external_id for j in parsed}
    assert len(ext_ids) == 3
    assert all(eid.startswith("naukri-sha256-") for eid in ext_ids)
    assert all(j.identity_trust == IdentityTrust.UNTRUSTED.value for j in parsed)

    # Identical title/company/location/canonical URL (ignoring utm_*) still dedupes within page
    dup_payload = {
        "jobDetails": [
            payload["jobDetails"][0],
            {**payload["jobDetails"][0], "jdURL": "/job-listings-backend-blr?utm_medium=email"},
        ]
    }
    assert len(parse_naukri_job_details(dup_payload)) == 1


# --- Quality-First Corrective Pass: F-22, F-23, F-11/F-12, F-24, F-25 ---


def test_f22_and_f23_import_endpoints_pairing_partial_and_total_failure(isolated_db: Path):
    from fastapi.testclient import TestClient
    from app.database import list_matches
    from app.main import app

    cand_id = save_candidate({
        "name": "Pair Cand",
        "email": "pair@example.com",
        "total_experience": 5.0,
        "skills": ["Python", "SQL", "Docker"],
        "target_locations": ["Bengaluru", "Remote"],
    })
    save_search_config({
        "target_roles": ["Backend Engineer"],
        "target_locations": ["Bengaluru", "Remote"],
        "target_country": "India",
        "require_experience": False,
        "min_skill_match": 1,
    }, candidate_id=cand_id)

    three_jobs = [
        {"external_id": "pair-a", "title": "Alpha Engineer", "company": "AlphaCo", "location": "Bengaluru", "description": "Python SQL Docker backend role Alpha."},
        {"external_id": "pair-b", "title": "Bravo Engineer", "company": "BravoCo", "location": "Bengaluru", "description": "Python SQL Docker backend role Bravo."},
        {"external_id": "pair-c", "title": "Charlie Engineer", "company": "CharlieCo", "location": "Bengaluru", "description": "Python SQL Docker backend role Charlie."},
    ]
    real_detailed = upsert_job_detailed

    # F-22: fail job 1 (first), job 2 (middle), and job 3 (last) via /api/jobs/import-browser
    for fail_title in ("Alpha Engineer", "Bravo Engineer", "Charlie Engineer"):
        with get_conn() as conn:
            conn.execute("DELETE FROM matches")
            conn.execute("DELETE FROM jobs")

        def fail_one(job_dict, _target=fail_title):
            if job_dict.get("title") == _target:
                raise RuntimeError("simulated upsert failure")
            return real_detailed(job_dict)

        with TestClient(app) as client, patch("app.main.upsert_job_detailed", side_effect=fail_one), patch("app.main.fetch_full_job_description", side_effect=lambda j, **_kw: j):
            resp = client.post(
                f"/api/jobs/import-browser?candidate_id={cand_id}",
                json={"source": "naukri", "content": json.dumps(three_jobs)},
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "partial"
        assert body["failed_count"] == 1
        assert body["imported_count"] == 2
        assert len(body["saved_job_ids"]) == 2
        assert len(body["parsed_jobs"]) == 2

        parsed_titles = {pj["title"] for pj in body["parsed_jobs"]}
        expected_titles = {"Alpha Engineer", "Bravo Engineer", "Charlie Engineer"} - {fail_title}
        assert parsed_titles == expected_titles

        # Every saved match evaluation MUST point to the exact saved_id of its own job title
        matches = list_matches(cand_id)
        assert len(matches) == 2
        for pj in body["parsed_jobs"]:
            stored_job = get_job(pj["job_id"])
            assert stored_job is not None
            assert stored_job["title"] == pj["title"]
            assert any(m["job_id"] == pj["job_id"] and m["title"] == pj["title"] for m in matches)

    # F-23: partial (HTTP 200 status="partial", failed_count=1) and total failure (HTTP 500)
    # across /api/jobs/import, /api/jobs/import-url, and /api/jobs/import-browser
    two_jobs_json = json.dumps(three_jobs[:2])

    def fail_bravo(job_dict):
        if job_dict.get("title") == "Bravo Engineer":
            raise RuntimeError("partial db error")
        return real_detailed(job_dict)

    def fail_all(_job_dict):
        raise RuntimeError("total db outage")

    mock_feed = MagicMock(text=two_jobs_json)
    mock_feed.raise_for_status = MagicMock()

    with TestClient(app) as client, patch("app.ingestion.httpx.get", return_value=mock_feed), patch("app.main.fetch_full_job_description", side_effect=lambda j, **_kw: j):
        # Partial across all 3 endpoints (clear DB before each so Alpha counts as newly imported)
        with patch("app.main.upsert_job_detailed", side_effect=fail_bravo):
            for call_fn in (
                lambda: client.post("/api/jobs/import", json={"format": "json", "content": two_jobs_json}),
                lambda: client.post("/api/jobs/import-url", json={"url": "https://feeds.example.org/jobs.json", "format": "json"}),
                lambda: client.post(f"/api/jobs/import-browser?candidate_id={cand_id}", json={"source": "naukri", "content": two_jobs_json}),
            ):
                with get_conn() as conn:
                    conn.execute("DELETE FROM matches")
                    conn.execute("DELETE FROM jobs")
                r = call_fn()
                assert r.status_code == 200
                data = r.json()
                assert data["status"] == "partial"
                assert data["failed_count"] == 1
                assert data["imported_count"] == 1

        # Total failure across all 3 endpoints -> HTTP 500 structured detail
        with patch("app.main.upsert_job_detailed", side_effect=fail_all):
            r_imp_f = client.post("/api/jobs/import", json={"format": "json", "content": two_jobs_json})
            r_url_f = client.post("/api/jobs/import-url", json={"url": "https://feeds.example.org/jobs.json", "format": "json"})
            r_brw_f = client.post(f"/api/jobs/import-browser?candidate_id={cand_id}", json={"source": "naukri", "content": two_jobs_json})
        for r in (r_imp_f, r_url_f, r_brw_f):
            assert r.status_code == 500
            detail = r.json()["detail"]
            assert detail["status"] == "failed"
            assert detail["imported_count"] == 0
            assert detail["failed_count"] == 2


def test_f11_f12_persisted_partial_status_in_source_runs_scan_runs_and_assisted_scan(isolated_db: Path):
    from fastapi.testclient import TestClient
    from app.database import list_scan_runs, upsert_job as real_upsert_job
    from app.main import app
    from app.scheduler import BackgroundScheduler
    from app.sources.base import NormalizedJob
    from app.sources.manager import SourceManager

    cand_id = save_candidate({
        "name": "Status Cand",
        "email": "status@example.com",
        "total_experience": 4.0,
        "skills": ["Python"],
        "target_locations": ["Bengaluru", "Remote"],
    })
    save_search_config({
        "target_roles": ["Backend Engineer"],
        "target_locations": ["Bengaluru", "Remote"],
        "target_country": "India",
        "enabled_sources": ["company_careers"],
        "require_experience": False,
        "min_skill_match": 1,
    }, candidate_id=cand_id)

    class ThreeJobSource:
        def source_name(self): return "company_careers"
        def display_name(self): return "Company Careers"
        def mode(self): return "DIRECT_API"
        def is_enabled(self): return True
        def enabled_by_default(self): return True
        def search(self, _cfg):
            return [
                NormalizedJob(title="Backend Engineer", company="A", location="Bengaluru", url="https://boards.greenhouse.io/a/jobs/1", source="company_careers", external_id="s-1", identity_trust=IdentityTrust.VERIFIED_NATIVE.value, description="Python role A."),
                NormalizedJob(title="Backend Engineer", company="B", location="Bengaluru", url="https://boards.greenhouse.io/b/jobs/2", source="company_careers", external_id="s-2", identity_trust=IdentityTrust.VERIFIED_NATIVE.value, description="Python role B."),
                NormalizedJob(title="Backend Engineer", company="C", location="Bengaluru", url="https://boards.greenhouse.io/c/jobs/3", source="company_careers", external_id="s-3", identity_trust=IdentityTrust.VERIFIED_NATIVE.value, description="Python role C."),
            ]

    mgr = SourceManager()
    mgr.register_source(ThreeJobSource())

    def fail_second(job_dict):
        if job_dict.get("external_id") == "s-2":
            raise RuntimeError("lock timeout")
        return real_upsert_job(job_dict)

    # 1. Scheduler persists PARTIAL / partial
    sched = BackgroundScheduler()
    with patch("app.scheduler.source_manager", mgr), patch("app.scheduler.fetch_full_job_description", side_effect=lambda j, **_kw: j), patch("app.scheduler.upsert_job", side_effect=fail_second):
        sched_res = sched.run_scheduled_scan()
    assert sched_res["status"] == "partial"
    assert list_source_runs(limit=1)[0]["status"] == "PARTIAL"
    assert list_source_runs(limit=1)[0]["jobs_saved"] == 2
    assert list_source_runs(limit=1)[0]["jobs_failed"] == 1
    assert list_scan_runs(limit=1)[0]["status"] == "partial"

    # 2. Manual search scan persists PARTIAL / partial
    with TestClient(app) as client, patch("app.main.source_manager", mgr), patch("app.main.fetch_full_job_description", side_effect=lambda j, **_kw: j), patch("app.main.upsert_job", side_effect=fail_second):
        scan_res = client.post(f"/api/search/run?candidate_id={cand_id}")
    assert scan_res.status_code == 200
    assert scan_res.json()["status"] == "partial"
    assert scan_res.json()["saved"] == 2
    assert scan_res.json()["failed"] == 1
    assert list_source_runs(limit=1)[0]["status"] == "PARTIAL"
    assert list_source_runs(limit=1)[0]["jobs_saved"] == 2
    assert list_source_runs(limit=1)[0]["jobs_failed"] == 1
    assert list_scan_runs(limit=1)[0]["status"] == "partial"

    # 3. CLI scan persists PARTIAL / partial
    import argparse
    from app import cli as cli_mod

    args = argparse.Namespace(source="all", no_enrich=True, json=True, candidate_id=cand_id)
    with patch("app.cli.source_manager", mgr), patch("app.cli.upsert_job", side_effect=fail_second):
        cli_mod.run_scan_command(args)
    assert list_source_runs(limit=1)[0]["status"] == "PARTIAL"
    assert list_source_runs(limit=1)[0]["jobs_saved"] == 2
    assert list_source_runs(limit=1)[0]["jobs_failed"] == 1
    assert list_scan_runs(limit=1)[0]["status"] == "partial"

    # 4. Assisted scan persists jobs_saved=2, jobs_failed=1, PARTIAL / partial (never 3 / SUCCESS / completed)
    assisted_scan_output = {
        "status": "success",
        "jobs": [
            {"external_id": "naukri:a-1", "source": "naukri", "title": "Backend Engineer", "company": "A1", "location": "Bengaluru", "description": "Python A1", "url": "https://www.naukri.com/a-1"},
            {"external_id": "naukri:a-2", "source": "naukri", "title": "Backend Engineer", "company": "A2", "location": "Bengaluru", "description": "Python A2", "url": "https://www.naukri.com/a-2"},
            {"external_id": "naukri:a-3", "source": "naukri", "title": "Backend Engineer", "company": "A3", "location": "Bengaluru", "description": "Python A3", "url": "https://www.naukri.com/a-3"},
        ],
    }

    def fail_a2(job_dict):
        if job_dict.get("external_id") == "naukri:a-2":
            raise RuntimeError("assisted upsert error")
        return real_upsert_job(job_dict)

    with (
        TestClient(app) as client,
        patch("app.main.browser_discovery.run_browser_scan", return_value=assisted_scan_output),
        patch("app.main.fetch_full_job_description", side_effect=lambda j, **_kw: j),
        patch("app.main.upsert_job", side_effect=fail_a2),
    ):
        r_ast = client.post(
            f"/api/browser/assisted-scan?candidate_id={cand_id}",
            json={"url": "https://www.naukri.com/jobs", "source": "naukri"},
        )
    assert r_ast.status_code == 200
    assert r_ast.json()["status"] == "partial"
    assert r_ast.json()["saved"] == 2
    assert r_ast.json()["failed"] == 1
    ast_source_run = list_source_runs(limit=1)[0]
    assert ast_source_run["status"] == "PARTIAL"
    assert ast_source_run["jobs_saved"] == 2
    assert ast_source_run["jobs_failed"] == 1
    assert list_scan_runs(limit=1)[0]["status"] == "partial"


def test_f24_case_insensitive_indexed_source_lookup(isolated_db: Path):
    # Verify both queries use idx_jobs_source (covering index + indexed IN filter)
    with get_conn() as conn:
        plan_distinct = conn.execute("EXPLAIN QUERY PLAN SELECT DISTINCT source FROM jobs WHERE source IS NOT NULL").fetchall()
        plan_lookup = conn.execute(
            "EXPLAIN QUERY PLAN SELECT id, external_id, source, company, title, location, url, application_url "
            "FROM jobs WHERE source IN (?, ?) AND (url != '' OR application_url != '') ORDER BY id ASC",
            ("LinkedIn", "TimesJobs"),
        ).fetchall()
    assert "idx_jobs_source" in " | ".join(str(r[3]) for r in plan_distinct)
    assert "idx_jobs_source" in " | ".join(str(r[3]) for r in plan_lookup)
    assert "SCAN jobs" not in " | ".join(str(r[3]) for r in plan_lookup)

    li = upsert_job_detailed({
        "external_id": "linkedin-case-1",
        "source": "LinkedIn",
        "title": "Platform Engineer",
        "company": "CaseCo",
        "location": "Bengaluru",
        "url": "https://www.linkedin.com/jobs/view/55566677",
        "description": "Original LinkedIn row.",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.VERIFIED_NATIVE.value,
    })
    tj = upsert_job_detailed({
        "external_id": "timesjobs-case-2",
        "source": "TimesJobs",
        "title": "Java Engineer",
        "company": "TimeCo",
        "location": "Pune",
        "url": "https://www.timesjobs.com/job-detail/889900",
        "description": "Original TimesJobs row.",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.VERIFIED_NATIVE.value,
    })

    li_imp = upsert_job_detailed({
        "external_id": "linkedin:55566677",
        "source": "linkedin",
        "title": "Platform Engineer",
        "company": "CaseCo",
        "location": "Bengaluru",
        "url": "https://www.linkedin.com/jobs/view/55566677?refId=TRACK123",
        "description": "Imported snippet.",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value,
    })
    tj_imp = upsert_job_detailed({
        "external_id": "timesjobs:889900",
        "source": "timesjobs",
        "title": "Java Engineer",
        "company": "TimeCo",
        "location": "Pune",
        "url": "https://www.timesjobs.com/job-detail/889900?utm_source=email",
        "description": "Imported snippet.",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value,
    })
    assert li_imp["action"] == "duplicate" and li_imp["job_id"] == li["job_id"]
    assert tj_imp["action"] == "duplicate" and tj_imp["job_id"] == tj["job_id"]
    assert count_jobs() == 2


def test_f25_repeated_trusted_rescans_reuse_single_provisional_row(isolated_db: Path):
    manual_orig = upsert_job_detailed({
        "external_id": "naukri-555123",
        "source": "manual",
        "title": "Manual Role",
        "company": "ManualCo",
        "location": "Delhi",
        "url": "https://manual.example.org/555123",
        "description": "Manual row holding native ID.",
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value,
    })
    manual_id = manual_orig["job_id"]

    # First trusted rescan inserts exactly 1 provisional row
    scan1 = upsert_job_detailed({
        "external_id": "naukri-555123",
        "source": "naukri",
        "title": "Connector Backend Role",
        "company": "NaukriCo",
        "location": "Bengaluru",
        "url": "https://www.naukri.com/job-listings-555123",
        "description": "Initial trusted Naukri scan description with Python and FastAPI.",
        "salary": "35 LPA",
        "raw": {"meta": {"recruiter": "Alice"}},
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.VERIFIED_NATIVE.value,
    })
    assert scan1["action"] == "conflict_inserted"
    assert scan1["external_id"].startswith("naukri:prov:")
    prov_id = scan1["job_id"]
    assert prov_id != manual_id
    assert count_jobs() == 2

    # Second trusted rescan with updated content MUST update the SAME provisional row (count stays 2!)
    scan2 = upsert_job_detailed({
        "external_id": "naukri-555123",
        "source": "naukri",
        "title": "Connector Backend Role",
        "company": "NaukriCo",
        "location": "Bengaluru",
        "url": "https://www.naukri.com/job-listings-555123",
        "description": "Updated trusted Naukri scan description with Python, FastAPI, PostgreSQL, and Kafka.",
        "salary": "",
        "raw": {"meta": {"recruiter": "", "round": "live"}},
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.VERIFIED_NATIVE.value,
    })
    assert scan2["action"] == "updated"
    assert scan2["job_id"] == prov_id
    assert scan2["external_id"] == scan1["external_id"]
    assert count_jobs() == 2

    # Original manual row is completely untouched; provisional row got sparse-safe trusted update
    assert get_job(manual_id)["company"] == "ManualCo"
    assert get_job(manual_id)["description"] == "Manual row holding native ID."
    prov_row = get_job(prov_id)
    assert "PostgreSQL, and Kafka" in prov_row["description"]
    assert prov_row["salary"] == "35 LPA"
    assert prov_row["raw"]["meta"] == {"recruiter": "Alice", "round": "live"}
    assert prov_row["raw"]["conflict_origin"] == {"requested_external_id": "naukri-555123", "source": "naukri"}
