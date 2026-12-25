from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.database import (
    create_scan_run,
    get_conn,
    get_source_health_summary,
    init_db,
    list_scan_runs,
    migrate_schema,
    record_source_run,
    save_candidate,
)
from app.main import app
from app.scan_logger import (
    classify_source_outcome,
    extract_url_from_message,
    finalize_and_log_scan,
    get_scan_log_path,
    read_scan_log_tail,
)
from app.sources.base import JobSource, NormalizedJob, SourceBlockedException, SourceMode
from app.sources.manager import SourceManager, active_scan_run


class _StubSource(JobSource):
    def __init__(self, name: str, display: str, behavior: str):
        self._name = name
        self._display = display
        self._behavior = behavior

    def source_name(self) -> str:
        return self._name

    def display_name(self) -> str:
        return self._display

    def mode(self) -> str:
        return SourceMode.API

    def is_enabled(self) -> bool:
        return True

    def search(self, search_config):
        if self._behavior == "ok":
            return [
                NormalizedJob(
                    title="Backend Engineer",
                    company="Acme",
                    location="Bangalore",
                    description="Python FastAPI SQL role requiring 3-5 years experience.",
                    source=self._name,
                    external_id=f"{self._name}-1",
                    url="https://example.com/jobs/1",
                ),
                NormalizedJob(
                    title="Remote Engineer",
                    company="Beta",
                    location="San Francisco, USA",
                    description="Python FastAPI SQL role requiring 3-5 years experience.",
                    source=self._name,
                    external_id=f"{self._name}-2",
                    url="https://example.com/jobs/2",
                ),
            ]
        if self._behavior == "empty":
            return []
        if self._behavior == "blocked":
            raise SourceBlockedException(
                "Cloudflare active",
                mode=SourceMode.BROWSER_LOGIN_REQUIRED,
                url="https://blocked.example.com/jobs",
            )
        if self._behavior == "error":
            raise RuntimeError("Upstream 500 timeout")
        return []

    def fetch_job(self, external_id_or_url: str):
        return None

    def health_check(self):
        return True, "ok"


def _isolate_db(monkeypatch, tmp_path: Path) -> Path:
    db_path = tmp_path / "scan_history_test.db"
    monkeypatch.setenv("JOB_AGENT_DB", str(db_path))
    init_db()
    return db_path


def test_classify_and_extract_url():
    assert classify_source_outcome("SUCCESS", 5) == "ok"
    assert classify_source_outcome("SUCCESS", 0) == "empty"
    assert classify_source_outcome("NO_RESULTS", 0) == "empty"
    assert classify_source_outcome("BROWSER_LOGIN_REQUIRED", 0) == "blocked"
    assert classify_source_outcome("BROWSER", 0) == "blocked"
    assert classify_source_outcome("ERROR", 0) == "failed"
    assert classify_source_outcome("DISABLED", 0) == "disabled"
    assert (
        extract_url_from_message("Requires manual login: https://example.com/search?q=dev.")
        == "https://example.com/search?q=dev"
    )


def test_migrate_legacy_source_runs_table(tmp_path: Path):
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE source_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_name TEXT NOT NULL,
            status TEXT NOT NULL,
            jobs_found INTEGER NOT NULL DEFAULT 0,
            jobs_saved INTEGER NOT NULL DEFAULT 0,
            jobs_failed INTEGER NOT NULL DEFAULT 0,
            duration_ms INTEGER NOT NULL DEFAULT 0,
            error_message TEXT,
            started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            completed_at TEXT
        )
        """
    )
    conn.execute(
        "INSERT INTO source_runs (source_name, status, jobs_found, jobs_saved, duration_ms) VALUES ('feeds', 'SUCCESS', 12, 12, 300)"
    )
    conn.commit()
    conn.close()

    # Exercise full init_db() startup path (executes SCHEMA_V2 before migrate_schema)
    import app.config as cfg_mod
    orig_env = cfg_mod.os.environ.get("JOB_AGENT_DB")
    cfg_mod.os.environ["JOB_AGENT_DB"] = str(db_path)
    try:
        init_db()
    finally:
        if orig_env is None:
            cfg_mod.os.environ.pop("JOB_AGENT_DB", None)
        else:
            cfg_mod.os.environ["JOB_AGENT_DB"] = orig_env

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(source_runs)").fetchall()}
    assert {"scan_run_id", "raw_found", "eligible", "location_rejected", "url"}.issubset(cols)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert "scan_runs" in tables
    row = conn.execute("SELECT source_name, jobs_found FROM source_runs").fetchone()
    assert row["source_name"] == "feeds" and row["jobs_found"] == 12
    conn.close()


def test_source_manager_scan_grouping_and_log_file(monkeypatch, tmp_path: Path):
    _isolate_db(monkeypatch, tmp_path)
    mgr = SourceManager()
    mgr._sources = {
        "alpha": _StubSource("alpha", "Alpha ATS", "ok"),
        "beta": _StubSource("beta", "Beta Empty", "empty"),
        "gamma": _StubSource("gamma", "Gamma Login", "blocked"),
        "delta": _StubSource("delta", "Delta Broken", "error"),
        "off": _StubSource("off", "Off Source", "ok"),
    }

    cfg = {
        "target_roles": ["Backend Engineer"],
        "target_locations": ["Bangalore"],
        "enabled_sources": ["alpha", "beta", "gamma", "delta"],
    }
    scan_id = create_scan_run(
        trigger_type="scheduler",
        source_filter="all",
        target_roles=cfg["target_roles"],
        target_locations=cfg["target_locations"],
    )
    started = time.monotonic()
    with active_scan_run(scan_id):
        jobs, stats = mgr.run_discovery(cfg)

    assert len(jobs) == 2
    assert stats["alpha"]["run_status"] == "SUCCESS"
    assert stats["beta"]["run_status"] == "NO_RESULTS"
    assert stats["gamma"]["run_status"] == "BROWSER_LOGIN_REQUIRED"
    assert stats["delta"]["run_status"] == "ERROR"
    assert stats["off"]["run_status"] == "DISABLED"

    breakdown = {
        "alpha": {
            "display_name": "Alpha ATS",
            "mode": "API",
            "raw_found": 2,
            "location_rejected": 1,
            "duplicates_skipped": 0,
            "eligible": 1,
            "duration_ms": stats["alpha"]["duration_ms"],
        }
    }
    record = finalize_and_log_scan(
        scan_id,
        trigger_type="scheduler",
        source_filter="all",
        started_monotonic=started,
        search_config=cfg,
        stats=stats,
        per_source_breakdown=breakdown,
        raw_found=2,
        location_passed=1,
        location_rejected=1,
        deduplicated=1,
        eligible=1,
        strong_matches=1,
    )
    assert record["status"] == "partial"
    assert record["sources_attempted"] == 4
    assert record["sources_ok"] == 1
    assert record["sources_empty"] == 1
    assert record["sources_blocked"] == 1
    assert record["sources_failed"] == 1
    assert record["sources_disabled"] == 1

    runs = list_scan_runs(limit=10, include_legacy=True)
    assert len(runs) == 1
    run = runs[0]
    assert run["id"] == scan_id
    assert run["is_legacy"] is False
    assert run["disabled_sources"] == ["off"]
    by_name = {s["source_name"]: s for s in run["sources"]}
    assert by_name["alpha"]["jobs_saved"] == 1
    assert by_name["alpha"]["eligible"] == 1
    assert by_name["gamma"]["url"] == "https://blocked.example.com/jobs"
    assert by_name["delta"]["outcome"] == "failed"

    log_path = get_scan_log_path()
    assert log_path is not None and log_path.exists()
    content = log_path.read_text(encoding="utf-8")
    assert f"SCAN #{scan_id}" in content
    assert "Alpha ATS" in content
    assert "Gamma Login" in content
    assert "Delta Broken" in content
    assert "Upstream 500 timeout" in content
    assert "DISABLED" in content

    tail = read_scan_log_tail(max_lines=100)
    assert tail["exists"] is True
    assert "SCAN #" in tail["content"]


def test_legacy_grouping_and_health_summary(monkeypatch, tmp_path: Path):
    _isolate_db(monkeypatch, tmp_path)
    # Two legacy scans separated by 10 minutes
    r1 = record_source_run("feeds", "SUCCESS", 10, 10, 0, 500)
    r2 = record_source_run("naukri", "BROWSER_LOGIN_REQUIRED", 0, 0, 0, 200, "Manual URL: https://www.naukri.com/jobs")
    r3 = record_source_run("feeds", "NO_RESULTS", 0, 0, 0, 400)
    r4 = record_source_run("shine", "ERROR", 0, 0, 1, 900, "Connection reset")

    with get_conn() as conn:
        conn.execute("UPDATE source_runs SET started_at='2026-12-20 10:00:00', completed_at='2026-12-20 10:00:02' WHERE id=?", (r1,))
        conn.execute("UPDATE source_runs SET started_at='2026-12-20 10:00:15', completed_at='2026-12-20 10:00:16' WHERE id=?", (r2,))
        conn.execute("UPDATE source_runs SET started_at='2026-12-20 10:15:00', completed_at='2026-12-20 10:15:01' WHERE id=?", (r3,))
        conn.execute("UPDATE source_runs SET started_at='2026-12-20 10:15:20', completed_at='2026-12-20 10:15:21' WHERE id=?", (r4,))

    runs = list_scan_runs(limit=10, include_legacy=True)
    assert len(runs) == 2
    assert runs[0]["is_legacy"] is True
    assert runs[0]["sources_failed"] == 1
    assert runs[0]["sources_empty"] == 1
    assert runs[1]["sources_ok"] == 1
    assert runs[1]["sources_blocked"] == 1

    summary = {s["source_name"]: s for s in get_source_health_summary()}
    assert summary["shine"]["last_outcome"] == "failed"
    assert summary["shine"]["needs_attention"] is True
    assert summary["naukri"]["last_url"] == "https://www.naukri.com/jobs"
    assert summary["feeds"]["ok_runs"] == 1
    assert summary["feeds"]["empty_runs"] == 1


def test_scan_history_api_endpoints(monkeypatch, tmp_path: Path):
    _isolate_db(monkeypatch, tmp_path)
    save_candidate({
        "name": "API Tester",
        "total_experience": 4.0,
        "skills": ["Python", "FastAPI", "SQL"],
        "target_roles": ["Backend Engineer"],
        "target_locations": ["Bangalore"],
    })

    import app.main as main_mod

    fake_job = NormalizedJob(
        title="Backend Engineer",
        company="Acme",
        location="Bangalore, India",
        description="Looking for Python FastAPI SQL developer with 3-5 years experience.",
        source="feeds",
        external_id="api-scan-1",
        url="https://example.com/job/api-scan-1",
        skills=["Python", "FastAPI", "SQL"],
    )
    def _fake_discovery(cfg, source_filter=None, scan_run_id=None):
        run_id = record_source_run(
            "feeds",
            "SUCCESS",
            1,
            1,
            0,
            120,
            scan_run_id=scan_run_id,
            display_name="Feeds",
            mode="PUBLIC_WEB",
            raw_found=1,
        )
        return (
            [fake_job],
            {
                "feeds": {
                    "run_id": run_id,
                    "source": "feeds",
                    "display_name": "Feeds",
                    "mode": "PUBLIC_WEB",
                    "status": "ok",
                    "run_status": "SUCCESS",
                    "found": 1,
                    "raw_found": 1,
                    "duration_ms": 120,
                    "message": "Discovered 1 jobs",
                }
            },
        )

    monkeypatch.setattr(main_mod.source_manager, "run_discovery", _fake_discovery)
    monkeypatch.setattr(
        main_mod,
        "fetch_full_job_description",
        lambda jd, timeout=6.0, **kw: {**jd, "jd_status": "FULL_JD_AVAILABLE"},
    )

    with TestClient(app) as client:
        r_scan = client.post("/api/search/run", json={})
        assert r_scan.status_code == 200
        body = r_scan.json()
        assert body["scan_run_id"] is not None

        r_hist = client.get("/api/scans/history?limit=10")
        assert r_hist.status_code == 200
        hist = r_hist.json()
        assert hist["runs"][0]["id"] == body["scan_run_id"]
        assert hist["runs"][0]["trigger_type"] == "manual"
        assert hist["runs"][0]["sources"][0]["source_name"] == "feeds"
        assert len(hist["source_summary"]) >= 1

        r_log = client.get("/api/scans/log-file?lines=100")
        assert r_log.status_code == 200
        log_data = r_log.json()
        assert log_data["exists"] is True
        assert f"SCAN #{body['scan_run_id']}" in log_data["content"]

        r_sys = client.get("/api/history?limit=10")
        assert r_sys.status_code == 200
        assert "scan_runs" in r_sys.json()
