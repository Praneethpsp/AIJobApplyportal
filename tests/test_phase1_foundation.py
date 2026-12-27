from __future__ import annotations

import json
import time
from pathlib import Path

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.crypto import decrypt_dict, encrypt_dict, mask_secret
from app.database import (
    cleanup_orphaned_scan_runs,
    clear_portal_cooldown,
    create_candidate,
    create_scan_run,
    get_conn,
    get_portal_cooldown,
    get_portal_run_history,
    get_search_config,
    get_source_health_summary,
    get_user_integration_credentials,
    init_db,
    save_search_config,
    save_user_integration_credentials,
    set_portal_cooldown,
    set_user_portal_enabled,
)
from app.ingestion_core.browser_worker import BrowserWorkerPool, MAX_CONCURRENT_BROWSER_JOBS
from app.ingestion_core.email_worker import check_email_ingestion_config, parse_alert_html_or_urls
from app.ingestion_core.http_client import Tier1HttpClient
from app.ingestion_core.pipeline import (
    CTCBucket,
    UserSearchProfile,
    compute_canonical_key,
    deduplicate_across_portals,
    from_normalized_job,
    normalize_salary,
    score_and_filter_jobs,
)
from app.ingestion_core.tiers import BasePortalConnector, ConnectorResult, PortalTier
from app.main import app
from app.portal_config import load_portals_config, resolve_integration_credentials
from app.sources.base import NormalizedJob
from app.sources.manager import SourceManager
from app.telemetry import (
    RunStatus,
    classify_http_failure,
    get_jsonl_log_path,
    sanitize_preview,
)


def _isolate_env(monkeypatch, tmp_path: Path) -> Path:
    db_path = tmp_path / "step_a_test.db"
    cfg_src = Path(__file__).resolve().parent.parent / "config" / "portals.config.json"
    cfg_copy = tmp_path / "portals.config.json"
    cfg_copy.write_text(cfg_src.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setenv("JOB_AGENT_DB", str(db_path))
    monkeypatch.setenv("PORTALS_CONFIG_PATH", str(cfg_copy))
    monkeypatch.setenv("APP_SECRET_KEY", Fernet.generate_key().decode("ascii"))
    load_portals_config(force_reload=True)
    init_db()
    return db_path


def test_portals_config_has_zero_persona_hardcodes(monkeypatch, tmp_path: Path):
    _isolate_env(monkeypatch, tmp_path)
    raw = json.loads((tmp_path / "portals.config.json").read_text(encoding="utf-8"))
    assert raw["schema_version"] == "2.0.0"
    assert "global_profile" not in raw
    for forbidden in ("min_ctc_lpa", "hard_reject_below_lpa", "usd_min_confirmed", "tier1_companies", "exclude_title_keywords"):
        assert forbidden not in raw
    for portal in raw["portals"]:
        assert "enabled" not in portal
        assert portal["use_remote_ctc_filter"] is False
    assert len(raw["portals"]) == 17
    ids = {p["id"] for p in raw["portals"]}
    assert {"talent500", "jooble", "company_careers", "cutshort", "wellfound", "search_discovery"}.issubset(ids)
    assert {i["id"] for i in raw["integrations"]} == {"jooble", "adzuna", "search_discovery", "email_alerts"}


def test_granular_status_classification_and_sanitization():
    assert classify_http_failure(429, "Too many requests")[0] == RunStatus.RATE_LIMITED_COOLDOWN
    assert classify_http_failure(406, "Akamai reference")[0] == RunStatus.WAF_CHALLENGE
    assert classify_http_failure(403, "Cloudflare Turnstile challenge")[0] == RunStatus.WAF_CHALLENGE
    assert classify_http_failure(401, "Unauthorized")[0] == RunStatus.AUTH_REQUIRED
    assert classify_http_failure(200, '<html><body><div id="root"></div></body></html>')[0] == RunStatus.CSR_EMPTY_SHELL
    assert classify_http_failure(200, "", "https://www.linkedin.com/authwall")[0] == RunStatus.AUTH_REQUIRED
    assert classify_http_failure(200, "", "", "JSONDecodeError: schema drift")[0] == RunStatus.PARSE_SCHEMA_DRIFT

    raw = "Authorization: Bearer supersecret123 api_key=abc987 " + ("x" * 700)
    cleaned = sanitize_preview(raw, 500)
    assert "supersecret123" not in cleaned
    assert "abc987" not in cleaned
    assert "[REDACTED]" in cleaned
    assert len(cleaned) <= 500


def test_user_driven_three_bucket_classifier_zero_hardcodes():
    # 0-0 INR -> undisclosed (null)
    lo, hi, curr, disc = normalize_salary("0-0 INR")
    assert lo is None and hi is None and curr is None and disc is False

    # Case 1: User sets NO min_salary and NO excluded_keywords -> zero salary/intern rejection!
    no_filter_profile = UserSearchProfile.from_search_config({"min_salary": None, "excluded_keywords": []})
    intern_job = NormalizedJob(
        title="Software Engineer Intern",
        company="TinyStartup",
        location="Pune",
        description="Internship",
        salary="6 - 8 LPA",
        source="freshersworld",
        external_id="fw-1",
    )
    kept, dropped, bd = score_and_filter_jobs([intern_job], no_filter_profile)
    assert len(kept) == 1 and len(dropped) == 0 and bd["dropped_count"] == 0

    # Case 2: User sets min_salary=33 INR (LPA) with 10% tolerance -> floor = 29.7 LPA
    prof_33 = UserSearchProfile.from_search_config({
        "target_roles": ["Backend Engineer"],
        "target_companies": ["Acme"],
        "min_salary": 33,
        "salary_currency": "INR",
        "salary_tolerance_pct": 10.0,
        "excluded_keywords": ["intern"],
        "work_modes": ["remote"],
    })
    assert prof_33.hard_reject_floor_inr() == 2970000.0
    jobs = [
        NormalizedJob(title="Backend Engineer", company="A", location="Remote", work_mode="remote", description="d", salary="35 - 45 LPA", source="s", external_id="1"),
        NormalizedJob(title="Backend Engineer", company="B", location="Remote", work_mode="remote", description="d", salary="31 LPA", source="s", external_id="2"),
        NormalizedJob(title="Backend Engineer", company="C", location="Remote", work_mode="remote", description="d", salary="25 LPA", source="s", external_id="3"),
        NormalizedJob(title="Frontend Dev", company="Acme", location="Remote", work_mode="remote", description="d", salary="0-0 INR", source="s", external_id="4"),
        NormalizedJob(title="Backend Intern", company="D", location="Remote", work_mode="remote", description="d", salary="40 LPA", source="s", external_id="5"),
        NormalizedJob(title="Backend Engineer", company="E", location="Pune", work_mode="onsite", description="d", salary="40 LPA", source="s", external_id="6"),
    ]
    kept2, dropped2, bd2 = score_and_filter_jobs(jobs, prof_33)
    assert bd2["kept_confirmed_ctc"] == 1  # #1
    assert bd2["kept_undisclosed_high_prob"] == 2  # #2 (within 10% tolerance) + #4 (Acme priority company)
    assert bd2["dropped_reasons"]["salary_too_low"] == 1  # #3
    assert bd2["dropped_reasons"]["excluded_keyword"] == 1  # #5
    assert bd2["dropped_reasons"]["work_mode_mismatch"] == 1  # #6

    # Case 3: Different user with min_salary=15 LPA and 20% tolerance keeps the 25 LPA job
    prof_15 = UserSearchProfile.from_search_config({"min_salary": 15, "salary_currency": "INR", "salary_tolerance_pct": 20.0})
    kept3, dropped3, _ = score_and_filter_jobs([jobs[2]], prof_15)
    assert len(kept3) == 1 and kept3[0].ctc_bucket == CTCBucket.CONFIRMED_MATCH.value


def test_cross_portal_deduplication_merges_sources():
    prof = UserSearchProfile.from_search_config({"min_salary": 30, "salary_currency": "INR"})
    j1 = from_normalized_job(
        NormalizedJob(
            title="Senior Backend Engineer - Remote",
            company="Atlassian",
            location="Remote",
            work_mode="remote",
            description="Full job description with Java and Kubernetes.",
            salary="",
            url="https://linkedin.com/jobs/1",
            source="linkedin",
            external_id="li-1",
        ),
        prof,
    )
    j2 = from_normalized_job(
        NormalizedJob(
            title="Sr. Backend Engineer",
            company="Atlassian",
            location="Remote",
            work_mode="remote",
            description="Full job description with Java and Kubernetes and Docker.",
            salary="45 - 60 LPA",
            url="https://boards.greenhouse.io/atlassian/jobs/99",
            source="company_careers",
            external_id="gh-99",
        ),
        prof,
    )
    assert j1.canonical_key == j2.canonical_key == compute_canonical_key("Atlassian", "Senior Backend Engineer", True)
    merged, dupes = deduplicate_across_portals([j1, j2])
    assert len(merged) == 1 and dupes == 1
    assert {s["portal"] for s in merged[0].sources} == {"linkedin", "company_careers"}
    assert merged[0].salary_disclosed is True


def test_per_user_toggles_and_orphaned_scan_guard(monkeypatch, tmp_path: Path):
    _isolate_env(monkeypatch, tmp_path)
    u1 = create_candidate({"name": "Alice"})
    u2 = create_candidate({"name": "Bob"})
    save_search_config({"target_roles": ["Data Engineer"], "enabled_sources": ["company_careers"]}, candidate_id=u1)
    save_search_config({"target_roles": ["Backend Engineer"], "enabled_sources": ["company_careers", "talent500"]}, candidate_id=u2)

    set_user_portal_enabled(u1, "jooble", True)
    assert "jooble" in get_search_config(u1)["enabled_sources"]
    assert "jooble" not in get_search_config(u2)["enabled_sources"]
    assert "talent500" in get_search_config(u2)["enabled_sources"]
    assert "talent500" not in get_search_config(u1)["enabled_sources"]

    # Global job_sources.enabled for jooble must remain untouched (0)
    with get_conn() as conn:
        row = conn.execute("SELECT enabled FROM job_sources WHERE name='jooble'").fetchone()
    assert row["enabled"] == 0

    # Orphaned running scan cleanup
    scan_id = create_scan_run(trigger_type="scheduler", source_filter="all")
    cleaned = cleanup_orphaned_scan_runs()
    assert cleaned >= 1
    with get_conn() as conn:
        srow = conn.execute("SELECT status, completed_at FROM scan_runs WHERE id=?", (scan_id,)).fetchone()
    assert srow["status"] == "interrupted" and srow["completed_at"] is not None


def test_encrypted_credentials_and_env_fallback(monkeypatch, tmp_path: Path):
    _isolate_env(monkeypatch, tmp_path)
    monkeypatch.delenv("JOOBLE_API_KEY", raising=False)
    u1 = create_candidate({"name": "Alice"})
    u2 = create_candidate({"name": "Bob"})

    # No creds anywhere
    r0 = resolve_integration_credentials(u1, "jooble")
    assert r0.configured is False and r0.source == "none"

    # Env fallback works when user hasn't saved DB creds
    monkeypatch.setenv("JOOBLE_API_KEY", "env-secret-9999")
    r_env = resolve_integration_credentials(u2, "jooble")
    assert r_env.configured is True and r_env.source == "env" and r_env.secrets["api_key"] == "env-secret-9999"

    # User DB encrypted creds override .env and are NOT stored in plaintext
    save_user_integration_credentials(u1, "jooble", {"region_domain": "uk.jooble.org"}, {"api_key": "db-user-secret-1234"})
    with get_conn() as conn:
        raw_row = conn.execute(
            "SELECT secrets_enc FROM user_portal_credentials WHERE candidate_id=? AND integration_id='jooble'",
            (u1,),
        ).fetchone()
    assert "db-user-secret-1234" not in raw_row["secrets_enc"]
    assert decrypt_dict(raw_row["secrets_enc"])["api_key"] == "db-user-secret-1234"

    # Blank secret update preserves existing encrypted secret
    save_user_integration_credentials(u1, "jooble", {"region_domain": "in.jooble.org"}, {"api_key": ""})
    r_db = resolve_integration_credentials(u1, "jooble")
    assert r_db.source == "user_db" and r_db.config["region_domain"] == "in.jooble.org"
    assert r_db.secrets["api_key"] == "db-user-secret-1234"
    assert mask_secret("db-user-secret-1234").endswith("1234")


def test_tier1_http_client_retry_and_cooldown_persistence(monkeypatch, tmp_path: Path):
    _isolate_env(monkeypatch, tmp_path)
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503, text="Temp unavailable")
        return httpx.Response(200, json={"jobs": [{"id": 1}]})

    sleeps: list[float] = []
    client = Tier1HttpClient(
        site_id="test_api",
        delay_min_ms=0,
        delay_max_ms=0,
        max_retries=2,
        transport=httpx.MockTransport(handler),
        sleep_fn=sleeps.append,
    )
    res = client.get("https://example.test/api/jobs", accept_json=True)
    assert res.ok is True and calls["n"] == 2 and len(sleeps) == 1

    def handler_429(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "120"}, text="Rate limited")

    client_429 = Tier1HttpClient(
        site_id="cd_portal",
        delay_min_ms=0,
        delay_max_ms=0,
        max_retries=0,
        transport=httpx.MockTransport(handler_429),
        sleep_fn=sleeps.append,
    )
    r429 = client_429.get("https://example.test/jobs")
    assert r429.status == RunStatus.RATE_LIMITED_COOLDOWN and r429.retry_after_seconds == 120
    assert get_portal_cooldown("cd_portal")["remaining_seconds"] > 0
    assert client_429.get("https://example.test/jobs").error_code == "COOLDOWN_ACTIVE"
    clear_portal_cooldown("cd_portal")


def test_tier2_and_tier3_basics(monkeypatch):
    assert MAX_CONCURRENT_BROWSER_JOBS == 1
    assert BrowserWorkerPool()._max_concurrency == 1
    for key in ("ALERT_EMAIL_IMAP_HOST", "ALERT_EMAIL_IMAP_USER", "ALERT_EMAIL_IMAP_PASS", "GMAIL_OAUTH_CREDENTIALS_JSON"):
        monkeypatch.delenv(key, raising=False)
    assert check_email_ingestion_config()[0] is False

    html_alert = """
    <div>
      <div><a href="https://wellfound.com/jobs/12345-senior-backend-engineer">Senior Backend Engineer</a> Remote $90,000</div>
      <div><a href="https://cutshort.io/job/98765-staff-engineer">Staff Engineer</a> Remote ₹45 - 65 LPA</div>
    </div>
    """
    parsed = parse_alert_html_or_urls(html_alert, portal_id="auto")
    assert {j.source for j in parsed} == {"wellfound", "cutshort"}


def test_step_a_api_endpoints_multi_user(monkeypatch, tmp_path: Path):
    _isolate_env(monkeypatch, tmp_path)
    monkeypatch.delenv("JOOBLE_API_KEY", raising=False)
    u1 = create_candidate({"name": "User One"})
    save_search_config({"target_roles": ["Engineer"], "min_salary": None, "enabled_sources": ["company_careers"]}, candidate_id=u1)

    client = TestClient(app)

    # Toggle strictly per-user
    r_tog = client.post(f"/api/portals/jooble/toggle?candidate_id={u1}", json={"enabled": True})
    assert r_tog.status_code == 200 and "jooble" in r_tog.json()["enabled_sources"]

    # Health lists all 17 portals with integration_id and CONFIG_MISSING
    r_health = client.get(f"/api/portals/health?candidate_id={u1}")
    assert r_health.status_code == 200
    portals = {p["source_name"]: p for p in r_health.json()["portals"]}
    assert len(portals) == 17
    assert portals["jooble"]["granular_status"] == "CONFIG_MISSING"
    assert portals["jooble"]["integration_id"] == "jooble"
    assert portals["talent500"]["enabled"] is False

    # Integrations UI schema endpoint never leaks secrets
    r_save = client.put(
        f"/api/integrations/jooble?candidate_id={u1}",
        json={"config": {"region_domain": "in.jooble.org"}, "secrets": {"api_key": "topsecret-7788"}},
    )
    assert r_save.status_code == 200 and r_save.json()["configured"] is True

    r_list = client.get(f"/api/integrations?candidate_id={u1}")
    assert r_list.status_code == 200
    jooble_item = next(i for i in r_list.json()["integrations"] if i["id"] == "jooble")
    assert jooble_item["configured"] is True
    assert jooble_item["secret_masks"]["api_key"].endswith("7788")
    assert "topsecret-7788" not in json.dumps(jooble_item)

    # Custom ATS boards CRUD
    r_ats = client.put(
        f"/api/integrations/ats-boards/custom?candidate_id={u1}",
        json={"boards": ["stripe", "linear"]},
    )
    assert r_ats.status_code == 200 and r_ats.json()["custom_ats_boards"] == ["stripe", "linear"]

    # Delete integration clears user credentials cleanly
    r_del = client.delete(f"/api/integrations/jooble?candidate_id={u1}")
    assert r_del.status_code == 200 and r_del.json()["deleted"] is True

    # SSE stream reports CONFIG_MISSING cleanly after deletion
    with client.stream("GET", f"/api/portals/jooble/test-stream?persist=true&candidate_id={u1}") as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
    assert "CONFIG_MISSING" in body
    assert get_portal_run_history("jooble", limit=5, candidate_id=u1)[0]["granular_status"] == "CONFIG_MISSING"
