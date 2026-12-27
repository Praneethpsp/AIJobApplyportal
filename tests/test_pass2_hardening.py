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


def test_f18_same_external_id_untrusted_then_trusted_lets_trusted_win():
    untrusted_first = {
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
    trusted_second = {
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

    unique, stats = deduplicate_jobs_detailed([untrusted_first, trusted_second], strict_imports=False)
    assert len(unique) == 1
    assert stats["conflict_count"] == 0
    kept = unique[0]
    assert kept["external_id"] == "instahyre-900100"
    assert ":prov:" not in kept["external_id"]
    assert kept["source"] == "instahyre"
    assert kept["title"] == "Senior Python Engineer"
    assert kept["company"] == "SynthCorp"
    assert kept["url"] == trusted_second["url"]
    assert kept["description"] == trusted_second["description"]
    assert kept["availability_status"] == "open"
    assert kept["closed_reason"] == ""
    assert kept[EXTERNAL_ID_TRUST_KEY] == IdentityTrust.VERIFIED_NATIVE.value
    assert kept["all_sources"] == ["instahyre", "manual"]

    # Also verify exact-content match [untrusted, trusted] promotes trust tier without provisional demotion
    same_content_untrusted = {**trusted_second, EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value}
    uniq_eq, st_eq = deduplicate_jobs_detailed([same_content_untrusted, trusted_second], strict_imports=False)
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
