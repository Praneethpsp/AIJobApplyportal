from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Iterator

from .config import settings
from .identity import (
    EXTERNAL_ID_TRUST_KEY,
    IdentityTrust,
    build_provisional_external_id,
    find_job_content_mismatches,
    is_trusted_identity,
    matches_untrusted_core_identity_and_url,
    normalize_identity_trust,
)

logger = logging.getLogger(__name__)

_SCHEMA_LOCK = threading.Lock()
_INITIALIZED_DBS: set[tuple[str, int]] = set()
_SQLITE_TIMEOUT_SECONDS = 30.0
_SQLITE_BUSY_TIMEOUT_MS = 30000


SCHEMA_V2 = """
-- Candidate core profile
CREATE TABLE IF NOT EXISTS candidate_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    linkedin_url TEXT NOT NULL DEFAULT '',
    github_url TEXT NOT NULL DEFAULT '',
    portfolio_url TEXT NOT NULL DEFAULT '',
    total_experience REAL NOT NULL DEFAULT 0,
    skills_json TEXT NOT NULL DEFAULT '[]',
    skill_categories_json TEXT NOT NULL DEFAULT '{}',
    skill_experience_json TEXT NOT NULL DEFAULT '{}',
    education_json TEXT NOT NULL DEFAULT '[]',
    projects_json TEXT NOT NULL DEFAULT '[]',
    target_roles_json TEXT NOT NULL DEFAULT '[]',
    target_locations_json TEXT NOT NULL DEFAULT '[]',
    preferences_json TEXT NOT NULL DEFAULT '{}',
    source_text TEXT NOT NULL DEFAULT '',
    is_deleted INTEGER NOT NULL DEFAULT 0,
    deleted_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Search Configurations
CREATE TABLE IF NOT EXISTS search_configs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id INTEGER,
    target_roles_json TEXT NOT NULL DEFAULT '[]',
    target_locations_json TEXT NOT NULL DEFAULT '[]',
    experience_min REAL,
    experience_max REAL,
    employment_types_json TEXT NOT NULL DEFAULT '["full-time"]',
    work_modes_json TEXT NOT NULL DEFAULT '["any"]',
    freshness TEXT NOT NULL DEFAULT 'any',
    target_companies_json TEXT NOT NULL DEFAULT '[]',
    excluded_companies_json TEXT NOT NULL DEFAULT '[]',
    min_salary REAL,
    hide_below_lpa REAL,
    strict_ctc_filter INTEGER NOT NULL DEFAULT 1,
    target_country TEXT NOT NULL DEFAULT 'India',
    enabled_sources_json TEXT NOT NULL DEFAULT '["naukri", "linkedin", "indeed", "company_careers", "feeds"]',
    require_experience INTEGER NOT NULL DEFAULT 1,
    min_skill_match INTEGER NOT NULL DEFAULT 1,
    scheduler_interval_minutes INTEGER,
    scheduler_enabled INTEGER,
    last_scheduled_scan_at TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Jobs table with enriched schema and deduplication keys
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    external_id TEXT UNIQUE,
    dedup_key TEXT,
    title TEXT NOT NULL,
    company TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    work_mode TEXT NOT NULL DEFAULT 'any',
    employment_type TEXT NOT NULL DEFAULT 'full-time',
    url TEXT NOT NULL DEFAULT '',
    application_url TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',
    posted_at TEXT,
    fetched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_checked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    experience_text TEXT NOT NULL DEFAULT '',
    jd_status TEXT NOT NULL DEFAULT 'SNIPPET_ONLY',
    description TEXT NOT NULL,
    salary TEXT NOT NULL DEFAULT '',
    skills_json TEXT NOT NULL DEFAULT '[]',
    raw_json TEXT NOT NULL DEFAULT '{}',
    availability_status TEXT NOT NULL DEFAULT 'open',
    closed_reason TEXT NOT NULL DEFAULT '',
    is_deleted INTEGER NOT NULL DEFAULT 0,
    deleted_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_jobs_dedup_key ON jobs(dedup_key);
CREATE INDEX IF NOT EXISTS idx_jobs_source ON jobs(source);
CREATE INDEX IF NOT EXISTS idx_jobs_created_at ON jobs(created_at);

-- Sources Status & Health
CREATE TABLE IF NOT EXISTS job_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    display_name TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'public_discovery',
    enabled INTEGER NOT NULL DEFAULT 1,
    last_scan_at TEXT,
    last_success_at TEXT,
    last_error TEXT,
    items_found INTEGER NOT NULL DEFAULT 0,
    config_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Source Execution Run History
CREATE TABLE IF NOT EXISTS scan_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger_type TEXT NOT NULL DEFAULT 'manual',
    source_filter TEXT NOT NULL DEFAULT 'all',
    candidate_id INTEGER,
    status TEXT NOT NULL DEFAULT 'running',
    target_roles_json TEXT NOT NULL DEFAULT '[]',
    target_locations_json TEXT NOT NULL DEFAULT '[]',
    disabled_sources_json TEXT NOT NULL DEFAULT '[]',
    sources_attempted INTEGER NOT NULL DEFAULT 0,
    sources_ok INTEGER NOT NULL DEFAULT 0,
    sources_empty INTEGER NOT NULL DEFAULT 0,
    sources_blocked INTEGER NOT NULL DEFAULT 0,
    sources_failed INTEGER NOT NULL DEFAULT 0,
    sources_disabled INTEGER NOT NULL DEFAULT 0,
    raw_found INTEGER NOT NULL DEFAULT 0,
    location_passed INTEGER NOT NULL DEFAULT 0,
    location_rejected INTEGER NOT NULL DEFAULT 0,
    deduplicated INTEGER NOT NULL DEFAULT 0,
    duplicates_skipped INTEGER NOT NULL DEFAULT 0,
    ctc_rejected INTEGER NOT NULL DEFAULT 0,
    skill_rejected INTEGER NOT NULL DEFAULT 0,
    experience_rejected INTEGER NOT NULL DEFAULT 0,
    insufficient_jd INTEGER NOT NULL DEFAULT 0,
    eligible INTEGER NOT NULL DEFAULT 0,
    strong_matches INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_scan_runs_started_at ON scan_runs(started_at);

CREATE TABLE IF NOT EXISTS source_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_run_id INTEGER,
    source_name TEXT NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    jobs_found INTEGER NOT NULL DEFAULT 0,
    raw_found INTEGER NOT NULL DEFAULT 0,
    jobs_saved INTEGER NOT NULL DEFAULT 0,
    jobs_failed INTEGER NOT NULL DEFAULT 0,
    location_rejected INTEGER NOT NULL DEFAULT 0,
    duplicates_skipped INTEGER NOT NULL DEFAULT 0,
    ctc_rejected INTEGER NOT NULL DEFAULT 0,
    skill_rejected INTEGER NOT NULL DEFAULT 0,
    experience_rejected INTEGER NOT NULL DEFAULT 0,
    insufficient_jd INTEGER NOT NULL DEFAULT 0,
    eligible INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    url TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT
);

-- Matches table (Strict evaluation + explainability)
CREATE TABLE IF NOT EXISTS matches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id INTEGER NOT NULL,
    job_id INTEGER NOT NULL,
    eligible INTEGER NOT NULL,
    score REAL NOT NULL DEFAULT 0,
    decision TEXT NOT NULL,
    reasons_json TEXT NOT NULL DEFAULT '[]',
    matched_skills_json TEXT NOT NULL DEFAULT '[]',
    missing_skills_json TEXT NOT NULL DEFAULT '[]',
    score_breakdown_json TEXT NOT NULL DEFAULT '{}',
    is_deleted INTEGER NOT NULL DEFAULT 0,
    deleted_at TEXT,
    evaluated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(candidate_id, job_id),
    FOREIGN KEY(candidate_id) REFERENCES candidate_profiles(id) ON DELETE CASCADE,
    FOREIGN KEY(job_id) REFERENCES jobs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_matches_eligible ON matches(eligible);
CREATE INDEX IF NOT EXISTS idx_matches_score ON matches(score);

-- Applications tracking
CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id INTEGER NOT NULL DEFAULT 1,
    job_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'saved',
    notes TEXT NOT NULL DEFAULT '',
    resume_variant TEXT NOT NULL DEFAULT '',
    outreach_message TEXT NOT NULL DEFAULT '',
    cover_letter TEXT NOT NULL DEFAULT '',
    screening_answers_json TEXT NOT NULL DEFAULT '{}',
    recruiter_name TEXT NOT NULL DEFAULT '',
    recruiter_contact TEXT NOT NULL DEFAULT '',
    referral TEXT NOT NULL DEFAULT '',
    resume_version TEXT NOT NULL DEFAULT 'v1',
    applied_at TEXT,
    next_followup_date TEXT,
    last_activity_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    is_deleted INTEGER NOT NULL DEFAULT 0,
    deleted_at TEXT,
    UNIQUE(candidate_id, job_id),
    FOREIGN KEY(job_id) REFERENCES jobs(id) ON DELETE CASCADE,
    FOREIGN KEY(candidate_id) REFERENCES candidate_profiles(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_applications_candidate_id ON applications(candidate_id);
CREATE INDEX IF NOT EXISTS idx_applications_status ON applications(status);
CREATE INDEX IF NOT EXISTS idx_applications_followup ON applications(next_followup_date);

-- Application Activity Events / Timeline
CREATE TABLE IF NOT EXISTS application_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(application_id) REFERENCES applications(id) ON DELETE CASCADE
);

-- Tailored Resumes Archive
CREATE TABLE IF NOT EXISTS tailored_resumes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL,
    candidate_id INTEGER NOT NULL,
    tailored_text TEXT NOT NULL,
    matched_skills_highlighted_json TEXT NOT NULL DEFAULT '[]',
    format TEXT NOT NULL DEFAULT 'markdown',
    is_deleted INTEGER NOT NULL DEFAULT 0,
    deleted_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(job_id) REFERENCES jobs(id) ON DELETE CASCADE,
    FOREIGN KEY(candidate_id) REFERENCES candidate_profiles(id) ON DELETE CASCADE
);

-- Notifications
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'info',
    job_id INTEGER,
    application_id INTEGER,
    candidate_id INTEGER,
    read INTEGER NOT NULL DEFAULT 0,
    is_deleted INTEGER NOT NULL DEFAULT 0,
    deleted_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Custom Skill Aliases Dictionary table
CREATE TABLE IF NOT EXISTS skill_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical TEXT NOT NULL,
    alias TEXT UNIQUE NOT NULL
);

-- Persistent cache for structured LLM extraction and semantic match analysis
CREATE TABLE IF NOT EXISTS llm_cache (
    cache_key TEXT PRIMARY KEY,
    task TEXT NOT NULL,
    jd_hash TEXT NOT NULL DEFAULT '',
    profile_hash TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_llm_cache_task ON llm_cache(task);

-- Company salary review benchmarks cache (unified in main schema)
CREATE TABLE IF NOT EXISTS company_salary_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company_key TEXT UNIQUE,
    company_name TEXT,
    role_category TEXT,
    reported_range_min REAL,
    reported_range_max REAL,
    probable_landing REAL,
    source_sites TEXT,
    sample_notes TEXT,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""


def ensure_db_dir() -> None:
    directory = os.path.dirname(settings.db_path)
    if directory:
        os.makedirs(directory, exist_ok=True)


def ensure_schema(conn: sqlite3.Connection) -> None:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='candidate_profiles'"
    ).fetchone()
    if not row:
        conn.executescript(SCHEMA_V2)
        migrate_schema(conn)
        _init_default_sources(conn)
        _init_default_search_config(conn)
    else:
        migrate_schema(conn)


def _db_identity(db_path: str) -> tuple[str, int] | None:
    try:
        return (os.path.abspath(db_path), os.stat(db_path).st_ino)
    except OSError:
        return None


def _configure_connection(conn: sqlite3.Connection) -> None:
    conn.execute(f"PRAGMA busy_timeout = {_SQLITE_BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA foreign_keys = ON")


def _ensure_wal_mode(conn: sqlite3.Connection) -> None:
    row = conn.execute("PRAGMA journal_mode").fetchone()
    current_mode = str(row[0]).lower() if row and row[0] else ""
    if current_mode != "wal":
        conn.execute("PRAGMA journal_mode = WAL")


def _ensure_db_initialized(conn: sqlite3.Connection, db_path: str, force: bool = False) -> None:
    db_id = _db_identity(db_path)
    if not force and db_id is not None and db_id in _INITIALIZED_DBS:
        return
    with _SCHEMA_LOCK:
        db_id = _db_identity(db_path)
        if not force and db_id is not None and db_id in _INITIALIZED_DBS:
            return
        _ensure_wal_mode(conn)
        ensure_schema(conn)
        conn.commit()
        db_id = _db_identity(db_path)
        if db_id is not None:
            _INITIALIZED_DBS.add(db_id)


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    ensure_db_dir()
    db_path = settings.db_path
    conn = sqlite3.connect(db_path, timeout=_SQLITE_TIMEOUT_SECONDS)
    conn.row_factory = sqlite3.Row
    try:
        _configure_connection(conn)
        _ensure_db_initialized(conn, db_path, force=False)
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()


@contextmanager
def get_write_conn() -> Iterator[sqlite3.Connection]:
    """Acquire an immediate SQLite write transaction (BEGIN IMMEDIATE) so checks and writes are atomic."""
    ensure_db_dir()
    db_path = settings.db_path
    db_id = _db_identity(db_path)
    if db_id is None or db_id not in _INITIALIZED_DBS:
        with get_conn():
            pass
    conn = sqlite3.connect(db_path, timeout=_SQLITE_TIMEOUT_SECONDS, isolation_level=None)
    conn.row_factory = sqlite3.Row
    in_tx = False
    try:
        _configure_connection(conn)
        conn.execute("BEGIN IMMEDIATE")
        in_tx = True
        yield conn
        conn.execute("COMMIT")
        in_tx = False
    except Exception:
        if in_tx:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
        raise
    finally:
        conn.close()


def migrate_schema(conn: sqlite3.Connection) -> None:
    """Migrate existing schema to latest by adding missing columns to existing tables."""
    # List of expected table columns
    candidate_columns = {
        "phone": "TEXT NOT NULL DEFAULT ''",
        "linkedin_url": "TEXT NOT NULL DEFAULT ''",
        "github_url": "TEXT NOT NULL DEFAULT ''",
        "portfolio_url": "TEXT NOT NULL DEFAULT ''",
        "skill_categories_json": "TEXT NOT NULL DEFAULT '{}'",
        "education_json": "TEXT NOT NULL DEFAULT '[]'",
        "projects_json": "TEXT NOT NULL DEFAULT '[]'",
        "target_roles_json": "TEXT NOT NULL DEFAULT '[]'",
        "target_locations_json": "TEXT NOT NULL DEFAULT '[]'",
        "preferences_json": "TEXT NOT NULL DEFAULT '{}'",
        "is_deleted": "INTEGER NOT NULL DEFAULT 0",
        "deleted_at": "TEXT",
    }
    
    job_columns = {
        "dedup_key": "TEXT",
        "work_mode": "TEXT NOT NULL DEFAULT 'any'",
        "employment_type": "TEXT NOT NULL DEFAULT 'full-time'",
        "application_url": "TEXT NOT NULL DEFAULT ''",
        "fetched_at": "TEXT NOT NULL DEFAULT ''",
        "last_checked_at": "TEXT NOT NULL DEFAULT ''",
        "salary": "TEXT NOT NULL DEFAULT ''",
        "skills_json": "TEXT NOT NULL DEFAULT '[]'",
        "jd_status": "TEXT NOT NULL DEFAULT 'SNIPPET_ONLY'",
        "availability_status": "TEXT NOT NULL DEFAULT 'open'",
        "closed_reason": "TEXT NOT NULL DEFAULT ''",
        "simhash": "TEXT NOT NULL DEFAULT ''",
        "ats_vendor": "TEXT NOT NULL DEFAULT ''",
        "via_channel": "TEXT NOT NULL DEFAULT ''",
        "employer_confirmed": "INTEGER NOT NULL DEFAULT 0",
        "repost_count": "INTEGER NOT NULL DEFAULT 0",
        "cross_listed_count": "INTEGER NOT NULL DEFAULT 0",
        "canonical_key": "TEXT NOT NULL DEFAULT ''",
        "ctc_bucket": "TEXT NOT NULL DEFAULT ''",
        "salary_min_inr": "REAL",
        "salary_max_inr": "REAL",
        "salary_currency": "TEXT",
        "salary_disclosed": "INTEGER",
        "sources_json": "TEXT NOT NULL DEFAULT '[]'",
        "is_deleted": "INTEGER NOT NULL DEFAULT 0",
        "deleted_at": "TEXT",
    }

    match_columns = {
        "score_breakdown_json": "TEXT NOT NULL DEFAULT '{}'",
        "intelligence_json": "TEXT NOT NULL DEFAULT '{}'",
        "is_deleted": "INTEGER NOT NULL DEFAULT 0",
        "deleted_at": "TEXT",
    }

    app_columns = {
        "candidate_id": "INTEGER NOT NULL DEFAULT 1",
        "cover_letter": "TEXT NOT NULL DEFAULT ''",
        "screening_answers_json": "TEXT NOT NULL DEFAULT '{}'",
        "recruiter_name": "TEXT NOT NULL DEFAULT ''",
        "recruiter_contact": "TEXT NOT NULL DEFAULT ''",
        "referral": "TEXT NOT NULL DEFAULT ''",
        "via": "TEXT NOT NULL DEFAULT ''",
        "blocker_reason": "TEXT NOT NULL DEFAULT ''",
        "score_at_apply": "REAL",
        "resume_version": "TEXT NOT NULL DEFAULT 'v1'",
        "next_followup_date": "TEXT",
        "last_activity_at": "TEXT NOT NULL DEFAULT ''",
        "created_at": "TEXT NOT NULL DEFAULT ''",
        "is_deleted": "INTEGER NOT NULL DEFAULT 0",
        "deleted_at": "TEXT",
    }

    tailored_resume_columns = {
        "is_deleted": "INTEGER NOT NULL DEFAULT 0",
        "deleted_at": "TEXT",
    }

    notification_columns = {
        "candidate_id": "INTEGER",
        "is_deleted": "INTEGER NOT NULL DEFAULT 0",
        "deleted_at": "TEXT",
    }

    search_config_columns = {
        "candidate_id": "INTEGER",
        "target_country": "TEXT NOT NULL DEFAULT 'India'",
        "min_salary": "REAL",
        "hide_below_lpa": "REAL",
        "strict_ctc_filter": "INTEGER NOT NULL DEFAULT 1",
        "excluded_keywords_json": "TEXT NOT NULL DEFAULT '[]'",
        "excluded_domains_json": "TEXT NOT NULL DEFAULT '[]'",
        "dealbreakers_json": "TEXT NOT NULL DEFAULT '[]'",
        "custom_portals_json": "TEXT NOT NULL DEFAULT '[]'",
        "salary_currency": "TEXT NOT NULL DEFAULT 'INR'",
        "salary_tolerance_pct": "REAL NOT NULL DEFAULT 10.0",
        "custom_ats_boards_json": "TEXT NOT NULL DEFAULT '[]'",
        "max_posting_age_days": "INTEGER",
        "min_apply_score": "REAL NOT NULL DEFAULT 80.0",
        "scheduler_interval_minutes": "INTEGER",
        "scheduler_enabled": "INTEGER",
        "last_scheduled_scan_at": "TEXT",
    }

    source_run_columns = {
        "scan_run_id": "INTEGER",
        "display_name": "TEXT NOT NULL DEFAULT ''",
        "mode": "TEXT NOT NULL DEFAULT ''",
        "raw_found": "INTEGER NOT NULL DEFAULT 0",
        "location_rejected": "INTEGER NOT NULL DEFAULT 0",
        "duplicates_skipped": "INTEGER NOT NULL DEFAULT 0",
        "ctc_rejected": "INTEGER NOT NULL DEFAULT 0",
        "skill_rejected": "INTEGER NOT NULL DEFAULT 0",
        "experience_rejected": "INTEGER NOT NULL DEFAULT 0",
        "insufficient_jd": "INTEGER NOT NULL DEFAULT 0",
        "eligible": "INTEGER NOT NULL DEFAULT 0",
        "url": "TEXT NOT NULL DEFAULT ''",
        "run_uuid": "TEXT NOT NULL DEFAULT ''",
        "tier": "TEXT NOT NULL DEFAULT ''",
        "http_status": "INTEGER",
        "pages_fetched": "INTEGER NOT NULL DEFAULT 0",
        "new_inserted": "INTEGER NOT NULL DEFAULT 0",
        "duplicates_merged": "INTEGER NOT NULL DEFAULT 0",
        "kept_confirmed_ctc": "INTEGER NOT NULL DEFAULT 0",
        "kept_undisclosed_high_prob": "INTEGER NOT NULL DEFAULT 0",
        "dropped_count": "INTEGER NOT NULL DEFAULT 0",
        "dropped_reasons_json": "TEXT NOT NULL DEFAULT '{}'",
        "error_code": "TEXT NOT NULL DEFAULT ''",
        "response_preview": "TEXT NOT NULL DEFAULT ''",
        "next_eligible_run_at": "TEXT",
        "remediation_hint": "TEXT NOT NULL DEFAULT ''",
    }
    
    def add_missing(table_name: str, cols: dict[str, str]) -> None:
        table_exists = conn.execute(f"SELECT 1 FROM sqlite_master WHERE type='table' AND name='{table_name}'").fetchone()
        if not table_exists:
            return
        cursor = conn.execute(f"PRAGMA table_info({table_name})")
        existing_cols = {row["name"] for row in cursor.fetchall()}
        if existing_cols:
            for col_name, col_def in cols.items():
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}")

    add_missing("candidate_profiles", candidate_columns)
    add_missing("jobs", job_columns)
    add_missing("matches", match_columns)
    add_missing("applications", app_columns)
    add_missing("tailored_resumes", tailored_resume_columns)
    add_missing("notifications", notification_columns)
    add_missing("search_configs", search_config_columns)
    add_missing("source_runs", source_run_columns)

    # Check if applications table exists and needs multi-user migration (unique candidate_id, job_id)
    app_exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='applications'").fetchone()
    if app_exists:
        cursor = conn.execute("PRAGMA table_info(applications)")
        app_cols = {row["name"] for row in cursor.fetchall()}
        if "candidate_id" not in app_cols:
            conn.execute("PRAGMA foreign_keys = OFF;")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS applications_v3 (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    candidate_id INTEGER NOT NULL DEFAULT 1,
                    job_id INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'saved',
                    notes TEXT NOT NULL DEFAULT '',
                    resume_variant TEXT NOT NULL DEFAULT '',
                    outreach_message TEXT NOT NULL DEFAULT '',
                    cover_letter TEXT NOT NULL DEFAULT '',
                    screening_answers_json TEXT NOT NULL DEFAULT '{}',
                    recruiter_name TEXT NOT NULL DEFAULT '',
                    recruiter_contact TEXT NOT NULL DEFAULT '',
                    referral TEXT NOT NULL DEFAULT '',
                    resume_version TEXT NOT NULL DEFAULT 'v1',
                    applied_at TEXT,
                    next_followup_date TEXT,
                    last_activity_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    is_deleted INTEGER NOT NULL DEFAULT 0,
                    deleted_at TEXT,
                    UNIQUE(candidate_id, job_id),
                    FOREIGN KEY(job_id) REFERENCES jobs(id) ON DELETE CASCADE,
                    FOREIGN KEY(candidate_id) REFERENCES candidate_profiles(id) ON DELETE CASCADE
                )
            """)
            common_cols = [
                "id", "job_id", "status", "notes", "resume_variant", "outreach_message",
                "cover_letter", "screening_answers_json", "recruiter_name", "recruiter_contact",
                "referral", "resume_version", "applied_at", "next_followup_date",
                "last_activity_at", "created_at", "updated_at"
            ]
            avail = [c for c in common_cols if c in app_cols]
            avail_str = ", ".join(avail)
            conn.execute(f"INSERT INTO applications_v3 (candidate_id, {avail_str}) SELECT 1, {avail_str} FROM applications")
            conn.execute("DROP TABLE applications;")
            conn.execute("ALTER TABLE applications_v3 RENAME TO applications;")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_applications_candidate_id ON applications(candidate_id);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_applications_status ON applications(status);")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_applications_followup ON applications(next_followup_date);")
            conn.execute("PRAGMA foreign_keys = ON;")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS llm_cache (
            cache_key TEXT PRIMARY KEY,
            task TEXT NOT NULL,
            jd_hash TEXT NOT NULL DEFAULT '',
            profile_hash TEXT NOT NULL DEFAULT '',
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            response_json TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_llm_cache_task ON llm_cache(task);")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS company_salary_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_key TEXT UNIQUE,
            company_name TEXT,
            role_category TEXT,
            reported_range_min REAL,
            reported_range_max REAL,
            probable_landing REAL,
            source_sites TEXT,
            sample_notes TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS scan_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trigger_type TEXT NOT NULL DEFAULT 'manual',
            source_filter TEXT NOT NULL DEFAULT 'all',
            candidate_id INTEGER,
            status TEXT NOT NULL DEFAULT 'running',
            target_roles_json TEXT NOT NULL DEFAULT '[]',
            target_locations_json TEXT NOT NULL DEFAULT '[]',
            disabled_sources_json TEXT NOT NULL DEFAULT '[]',
            sources_attempted INTEGER NOT NULL DEFAULT 0,
            sources_ok INTEGER NOT NULL DEFAULT 0,
            sources_empty INTEGER NOT NULL DEFAULT 0,
            sources_blocked INTEGER NOT NULL DEFAULT 0,
            sources_failed INTEGER NOT NULL DEFAULT 0,
            sources_disabled INTEGER NOT NULL DEFAULT 0,
            raw_found INTEGER NOT NULL DEFAULT 0,
            location_passed INTEGER NOT NULL DEFAULT 0,
            location_rejected INTEGER NOT NULL DEFAULT 0,
            deduplicated INTEGER NOT NULL DEFAULT 0,
            duplicates_skipped INTEGER NOT NULL DEFAULT 0,
            ctc_rejected INTEGER NOT NULL DEFAULT 0,
            skill_rejected INTEGER NOT NULL DEFAULT 0,
            experience_rejected INTEGER NOT NULL DEFAULT 0,
            insufficient_jd INTEGER NOT NULL DEFAULT 0,
            eligible INTEGER NOT NULL DEFAULT 0,
            strong_matches INTEGER NOT NULL DEFAULT 0,
            duration_ms INTEGER NOT NULL DEFAULT 0,
            error_message TEXT,
            started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            completed_at TEXT
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_scan_runs_started_at ON scan_runs(started_at);")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS portal_cooldowns (
            site_id TEXT PRIMARY KEY,
            cooldown_until_epoch REAL NOT NULL,
            retry_after_seconds INTEGER NOT NULL DEFAULT 0,
            http_status INTEGER,
            reason TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS user_portal_credentials (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            candidate_id INTEGER NOT NULL,
            integration_id TEXT NOT NULL,
            config_json TEXT NOT NULL DEFAULT '{}',
            secrets_enc TEXT NOT NULL DEFAULT '',
            last_tested_at TEXT,
            last_test_status TEXT,
            last_test_message TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(candidate_id, integration_id),
            FOREIGN KEY(candidate_id) REFERENCES candidate_profiles(id) ON DELETE CASCADE
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_user_portal_creds_cand ON user_portal_credentials(candidate_id);")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_runs'").fetchone():
        conn.execute("CREATE INDEX IF NOT EXISTS idx_source_runs_scan_run_id ON source_runs(scan_run_id);")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='matches'").fetchone():
        conn.execute("CREATE INDEX IF NOT EXISTS idx_matches_cand_elig ON matches(candidate_id, eligible, is_deleted);")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone():
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_availability ON jobs(availability_status);")


def cleanup_orphaned_scan_runs() -> int:
    """Mark any scan_runs rows left in status='running' after an unclean shutdown as 'interrupted'."""
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE scan_runs
            SET status='interrupted',
                completed_at=COALESCE(completed_at, CURRENT_TIMESTAMP),
                error_message=COALESCE(NULLIF(error_message, ''), 'Marked interrupted on backend startup (orphaned running scan).')
            WHERE status='running'
            """
        )
        return int(cur.rowcount or 0)


def init_db() -> None:
    ensure_db_dir()
    db_path = settings.db_path
    conn = sqlite3.connect(db_path, timeout=_SQLITE_TIMEOUT_SECONDS)
    conn.row_factory = sqlite3.Row
    try:
        _configure_connection(conn)
        with _SCHEMA_LOCK:
            _ensure_wal_mode(conn)
            conn.executescript(SCHEMA_V2)
            migrate_schema(conn)
            _init_default_sources(conn)
            _init_default_search_config(conn)
            conn.execute(
                """
                UPDATE scan_runs
                SET status='interrupted',
                    completed_at=COALESCE(completed_at, CURRENT_TIMESTAMP),
                    error_message=COALESCE(NULLIF(error_message, ''), 'Marked interrupted on backend startup (orphaned running scan).')
                WHERE status='running'
                """
            )
            conn.commit()
            db_id = _db_identity(db_path)
            if db_id is not None:
                _INITIALIZED_DBS.add(db_id)
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()


def _init_default_sources(conn: sqlite3.Connection) -> None:
    sources = [
        ("company_careers", "Company Career Sites (ATS)", "API", 1),
        ("instahyre", "Instahyre", "PUBLIC_WEB", 1),
        ("shine", "Shine", "PUBLIC_WEB", 1),
        ("linkedin", "LinkedIn", "PUBLIC_WEB", 1),
        ("naukri", "Naukri", "BROWSER_LOGIN_REQUIRED", 1),
        ("indeed", "Indeed", "BROWSER_LOGIN_REQUIRED", 1),
        ("cutshort", "Cutshort", "BROWSER_LOGIN_REQUIRED", 1),
        ("hirist", "Hirist", "BROWSER_LOGIN_REQUIRED", 1),
        ("foundit", "Foundit (Monster India)", "BROWSER_LOGIN_REQUIRED", 1),
        ("talent500", "Talent500", "BROWSER_LOGIN_REQUIRED", 1),
        ("wellfound", "Wellfound (AngelList)", "BROWSER_LOGIN_REQUIRED", 1),
        ("timesjobs", "TimesJobs", "PUBLIC_WEB", 1),
        ("freshersworld", "Freshersworld", "PUBLIC_WEB", 1),
        ("ambitionbox", "AmbitionBox", "PUBLIC_WEB", 1),
        ("jooble", "Jooble (Free API)", "API", 0),
        ("feeds", "Public Job Feeds (RSS/JSON)", "PUBLIC_WEB", 1),
        ("search_discovery", "Web Search Discovery", "BROWSER", 1),
    ]
    for name, display, mode, enabled in sources:
        conn.execute(
            """
            INSERT INTO job_sources (name, display_name, mode, enabled)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                display_name=excluded.display_name,
                mode=excluded.mode
            """,
            (name, display, mode, enabled),
        )


def _init_default_search_config(conn: sqlite3.Connection) -> None:
    row = conn.execute("SELECT id FROM search_configs LIMIT 1").fetchone()
    if not row:
        from .portal_config import get_all_portal_ids

        all_ids = get_all_portal_ids() or [
            "company_careers", "instahyre", "shine", "linkedin", "naukri",
            "indeed", "cutshort", "hirist", "foundit", "talent500",
            "wellfound", "timesjobs", "freshersworld", "ambitionbox",
            "jooble", "feeds", "search_discovery",
        ]
        conn.execute(
            """
            INSERT INTO search_configs (
                target_roles_json, target_locations_json, employment_types_json,
                work_modes_json, freshness, min_salary, strict_ctc_filter, target_country, enabled_sources_json, require_experience, min_skill_match
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                json.dumps(["Software Engineer"]),
                json.dumps([]),
                json.dumps(["full-time"]),
                json.dumps(["any"]),
                "any",
                None,
                1,
                settings.target_country,
                json.dumps(all_ids),
                1 if settings.require_experience else 0,
                settings.min_skill_match,
            ),
        )


def _decode_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if not row:
        return None
    result = dict(row)
    json_keys = [k for k in result.keys() if k.endswith("_json")]
    for key in json_keys:
        val = result.pop(key)
        target_name = key[:-5]
        if isinstance(val, str):
            try:
                result[target_name] = json.loads(val)
            except Exception:
                result[target_name] = [] if key.endswith("s_json") or key in ("skills_json", "education_json", "projects_json", "target_roles_json", "target_locations_json", "reasons_json", "matched_skills_json", "missing_skills_json", "enabled_sources_json", "target_companies_json", "excluded_companies_json", "excluded_keywords_json", "excluded_domains_json", "dealbreakers_json", "custom_portals_json", "employment_types_json", "work_modes_json") else {}
        else:
            result[target_name] = val
    return result


def check_db_health() -> dict[str, Any]:
    """Lightweight read-only connectivity check for /health readiness reporting."""
    try:
        with get_conn() as conn:
            row = conn.execute("SELECT 1").fetchone()
            return {"ok": bool(row and row[0] == 1), "db_path": settings.db_path}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "db_path": settings.db_path}


# --- Candidate Profiles ---

def list_candidates(include_deleted: bool = False) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if include_deleted:
            rows = conn.execute("SELECT * FROM candidate_profiles ORDER BY updated_at DESC, id ASC").fetchall()
        else:
            rows = conn.execute("SELECT * FROM candidate_profiles WHERE is_deleted=0 ORDER BY updated_at DESC, id ASC").fetchall()
    return [_decode_row(r) for r in rows if r is not None]  # type: ignore


def list_candidates_with_stats(include_deleted: bool = False) -> list[dict[str, Any]]:
    """Fetch candidates along with match & application counts in a single aggregated query (no N+1)."""
    where_clause = "" if include_deleted else "WHERE c.is_deleted=0"
    with get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT c.*,
                   COALESCE(ms.total, 0) AS matches_count,
                   COALESCE(ms.eligible, 0) AS eligible_count,
                   COALESCE(aps.total, 0) AS applications_count
            FROM candidate_profiles c
            LEFT JOIN (
                SELECT candidate_id,
                       COUNT(*) AS total,
                       SUM(CASE WHEN eligible=1 THEN 1 ELSE 0 END) AS eligible
                FROM matches
                WHERE is_deleted=0
                GROUP BY candidate_id
            ) ms ON ms.candidate_id = c.id
            LEFT JOIN (
                SELECT candidate_id, COUNT(*) AS total
                FROM applications
                WHERE is_deleted=0
                GROUP BY candidate_id
            ) aps ON aps.candidate_id = c.id
            {where_clause}
            ORDER BY c.updated_at DESC, c.id ASC
            """
        ).fetchall()
    return [_decode_row(r) for r in rows if r is not None]  # type: ignore


def get_candidate(candidate_id: int | None = None, include_deleted: bool = False) -> dict[str, Any] | None:
    with get_conn() as conn:
        if candidate_id is not None:
            if include_deleted:
                row = conn.execute("SELECT * FROM candidate_profiles WHERE id=?", (candidate_id,)).fetchone()
            else:
                row = conn.execute("SELECT * FROM candidate_profiles WHERE id=? AND is_deleted=0", (candidate_id,)).fetchone()
            return _decode_row(row)
        else:
            row = conn.execute("SELECT * FROM candidate_profiles WHERE is_deleted=0 ORDER BY updated_at DESC, id ASC LIMIT 1").fetchone()
            return _decode_row(row)


def create_candidate(profile: dict[str, Any]) -> int:
    with get_conn() as conn:
        cursor = conn.execute(
            """
            INSERT INTO candidate_profiles (
                name, email, phone, linkedin_url, github_url, portfolio_url,
                total_experience, skills_json, skill_categories_json, skill_experience_json,
                education_json, projects_json, target_roles_json, target_locations_json,
                preferences_json, source_text, is_deleted, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """,
            (
                profile.get("name", "New Candidate"),
                profile.get("email", ""),
                profile.get("phone", ""),
                profile.get("linkedin_url", ""),
                profile.get("github_url", ""),
                profile.get("portfolio_url", ""),
                float(profile.get("total_experience", 0)),
                json.dumps(profile.get("skills", [])),
                json.dumps(profile.get("skill_categories", {})),
                json.dumps(profile.get("skill_experience", {})),
                json.dumps(profile.get("education", [])),
                json.dumps(profile.get("projects", [])),
                json.dumps(profile.get("target_roles", [])),
                json.dumps(profile.get("target_locations", [])),
                json.dumps(profile.get("preferences", {})),
                profile.get("source_text", ""),
            ),
        )
        return int(cursor.lastrowid)


def update_candidate(profile: dict[str, Any], candidate_id: int | None = None) -> None:
    target_id = candidate_id
    if target_id is None:
        current = get_candidate()
        if not current:
            return
        target_id = int(current["id"])
    else:
        current = get_candidate(target_id)
        if not current:
            return

    merged = {**current, **profile}
    for k in ["name", "email", "phone", "linkedin_url", "github_url", "portfolio_url", "source_text"]:
        if not profile.get(k) and current.get(k):
            merged[k] = current[k]
    if "total_experience" not in profile and "total_experience" in current:
        merged["total_experience"] = current["total_experience"]
    elif profile.get("total_experience") is None and current.get("total_experience"):
        merged["total_experience"] = current["total_experience"]

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE candidate_profiles SET
                name=?, email=?, phone=?, linkedin_url=?, github_url=?, portfolio_url=?,
                total_experience=?, skills_json=?, skill_categories_json=?, skill_experience_json=?,
                education_json=?, projects_json=?, target_roles_json=?, target_locations_json=?,
                preferences_json=?, source_text=?, updated_at=CURRENT_TIMESTAMP
            WHERE id=?
            """,
            (
                merged.get("name", ""),
                merged.get("email", ""),
                merged.get("phone", ""),
                merged.get("linkedin_url", ""),
                merged.get("github_url", ""),
                merged.get("portfolio_url", ""),
                float(merged.get("total_experience", 0)),
                json.dumps(merged.get("skills", [])),
                json.dumps(merged.get("skill_categories", {})),
                json.dumps(merged.get("skill_experience", {})),
                json.dumps(merged.get("education", [])),
                json.dumps(merged.get("projects", [])),
                json.dumps(merged.get("target_roles", [])),
                json.dumps(merged.get("target_locations", [])),
                json.dumps(merged.get("preferences", {})),
                merged.get("source_text", ""),
                target_id,
            ),
        )


def save_candidate(profile: dict[str, Any], candidate_id: int | None = None, is_new: bool = False) -> int:
    if is_new:
        return create_candidate(profile)

    with get_conn() as conn:
        if candidate_id is not None:
            row = conn.execute("SELECT id FROM candidate_profiles WHERE id=?", (candidate_id,)).fetchone()
            if row:
                update_candidate(profile, candidate_id=candidate_id)
                return candidate_id
            return create_candidate(profile)

        # Check by email if non-deleted
        email = (profile.get("email") or "").strip()
        if email:
            row = conn.execute("SELECT id FROM candidate_profiles WHERE email=? AND is_deleted=0 LIMIT 1", (email,)).fetchone()
            if row:
                cand_id = int(row["id"])
                update_candidate(profile, candidate_id=cand_id)
                return cand_id

        # Check if an active candidate already exists
        row = conn.execute("SELECT id FROM candidate_profiles WHERE is_deleted=0 ORDER BY id ASC LIMIT 1").fetchone()
        if row:
            cand_id = int(row["id"])
            update_candidate(profile, candidate_id=cand_id)
            return cand_id
        else:
            return create_candidate(profile)


def soft_delete_candidate(candidate_id: int) -> bool:
    with get_conn() as conn:
        cursor = conn.execute("SELECT count(*) as cnt FROM candidate_profiles WHERE is_deleted=0")
        cnt = cursor.fetchone()["cnt"]
        if cnt <= 1:
            return False  # Prevent deleting last active candidate
        conn.execute(
            "UPDATE candidate_profiles SET is_deleted=1, deleted_at=CURRENT_TIMESTAMP WHERE id=?",
            (candidate_id,)
        )
        return True


def restore_candidate(candidate_id: int) -> bool:
    with get_conn() as conn:
        cursor = conn.execute(
            "UPDATE candidate_profiles SET is_deleted=0, deleted_at=NULL WHERE id=?",
            (candidate_id,)
        )
        return cursor.rowcount > 0


# --- Search Configuration ---

def get_search_config(candidate_id: int | None = None) -> dict[str, Any]:
    with get_conn() as conn:
        effective_cand_id = candidate_id
        if effective_cand_id is None:
            cand = conn.execute(
                "SELECT id FROM candidate_profiles WHERE is_deleted=0 ORDER BY updated_at DESC, id ASC LIMIT 1"
            ).fetchone()
            if cand:
                effective_cand_id = int(cand["id"])

        if effective_cand_id is not None:
            row = conn.execute(
                "SELECT * FROM search_configs WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
                (effective_cand_id,),
            ).fetchone()
            if not row:
                row = conn.execute(
                    "SELECT * FROM search_configs WHERE candidate_id IS NULL ORDER BY id ASC LIMIT 1"
                ).fetchone()
            if not row and candidate_id is not None:
                row = conn.execute("SELECT * FROM search_configs ORDER BY id ASC LIMIT 1").fetchone()
        else:
            row = conn.execute("SELECT * FROM search_configs ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            _init_default_search_config(conn)
            row = conn.execute("SELECT * FROM search_configs ORDER BY id DESC LIMIT 1").fetchone()
    res = _decode_row(row) or {}
    if candidate_id:
        cand = get_candidate(candidate_id)
        if cand:
            if cand.get("target_roles") and not res.get("target_roles"):
                res["target_roles"] = cand["target_roles"]
            if cand.get("target_locations") and not res.get("target_locations"):
                res["target_locations"] = cand["target_locations"]
    return res


def save_search_config(config: dict[str, Any], candidate_id: int | None = None, accumulate_roles: bool = False) -> None:
    min_sal = config.get("min_salary")
    try:
        min_sal_val = float(min_sal) if min_sal is not None and str(min_sal).strip() != "" and float(min_sal) > 0 else None
    except (ValueError, TypeError):
        min_sal_val = None

    strict_ctc = 1 if config.get("strict_ctc_filter", True) else 0
    has_hide_below = "hide_below_lpa" in config
    hide_below_raw = config.get("hide_below_lpa")
    try:
        hide_below_val = (
            float(hide_below_raw)
            if hide_below_raw is not None and str(hide_below_raw).strip() != "" and float(hide_below_raw) > 0
            else None
        )
    except (ValueError, TypeError):
        hide_below_val = None

    with get_conn() as conn:
        target_cand = candidate_id
        if target_cand is None:
            cand = get_candidate()
            target_cand = int(cand["id"]) if cand else None

        if target_cand is not None:
            row = conn.execute(
                "SELECT id, target_roles_json, target_locations_json, hide_below_lpa, scheduler_interval_minutes, scheduler_enabled, last_scheduled_scan_at "
                "FROM search_configs WHERE candidate_id=?",
                (target_cand,),
            ).fetchone()
            fallback_row = None
            if not row:
                fallback_row = conn.execute(
                    "SELECT id, target_roles_json, target_locations_json, hide_below_lpa, scheduler_interval_minutes, scheduler_enabled, last_scheduled_scan_at "
                    "FROM search_configs WHERE candidate_id IS NULL ORDER BY id ASC LIMIT 1"
                ).fetchone()
                if fallback_row:
                    # Only reuse the shared legacy unassigned row when accumulating into it is requested
                    # for the initial single-user config; if multiple candidates exist, give each its own row.
                    row = fallback_row
        else:
            row = conn.execute(
                "SELECT id, target_roles_json, target_locations_json, hide_below_lpa, scheduler_interval_minutes, scheduler_enabled, last_scheduled_scan_at "
                "FROM search_configs ORDER BY id DESC LIMIT 1"
            ).fetchone()

        # Gather existing roles and locations to accumulate across discovery runs
        existing_roles: list[str] = []
        existing_locs: list[str] = []
        existing_sched_interval = None
        existing_sched_enabled = None
        existing_last_scan_at = None
        if row:
            existing_sched_interval = row["scheduler_interval_minutes"]
            existing_sched_enabled = row["scheduler_enabled"]
            existing_last_scan_at = row["last_scheduled_scan_at"]
            try:
                existing_roles = json.loads(row["target_roles_json"]) if row["target_roles_json"] else []
            except Exception:
                existing_roles = []
            try:
                existing_locs = json.loads(row["target_locations_json"]) if row["target_locations_json"] else []
            except Exception:
                existing_locs = []

        if target_cand and accumulate_roles:
            c_row = conn.execute("SELECT target_roles_json, target_locations_json FROM candidate_profiles WHERE id=?", (target_cand,)).fetchone()
            if c_row:
                try:
                    c_roles = json.loads(c_row["target_roles_json"]) if c_row["target_roles_json"] else []
                    if c_roles:
                        existing_roles = list(dict.fromkeys(existing_roles + c_roles))
                except Exception:
                    pass
                try:
                    c_locs = json.loads(c_row["target_locations_json"]) if c_row["target_locations_json"] else []
                    if c_locs:
                        existing_locs = list(dict.fromkeys(existing_locs + c_locs))
                except Exception:
                    pass

        # Merge roles: new roles first, followed by accumulated previous roles
        new_roles = config.get("target_roles", [])
        merged_roles: list[str] = []
        seen_roles: set[str] = set()

        for r in (new_roles or []):
            r_str = str(r).strip()
            if r_str and r_str.lower() not in seen_roles:
                seen_roles.add(r_str.lower())
                merged_roles.append(r_str)

        if accumulate_roles:
            for r in (existing_roles or []):
                r_str = str(r).strip()
                if r_str and r_str.lower() not in seen_roles:
                    seen_roles.add(r_str.lower())
                    merged_roles.append(r_str)

        # Fallback to defaults if no roles provided
        if not merged_roles:
            merged_roles = ["Software Engineer"]

        # Merge locations: new locations first, followed by accumulated previous locations
        new_locs = config.get("target_locations", [])
        merged_locs: list[str] = []
        seen_locs: set[str] = set()

        for loc in (new_locs or []):
            loc_str = str(loc).strip()
            if loc_str and loc_str.lower() not in seen_locs:
                seen_locs.add(loc_str.lower())
                merged_locs.append(loc_str)

        if accumulate_roles:
            for loc in (existing_locs or []):
                loc_str = str(loc).strip()
                if loc_str and loc_str.lower() not in seen_locs:
                    seen_locs.add(loc_str.lower())
                    merged_locs.append(loc_str)

        if not merged_locs:
            merged_locs = ["Remote", "Bangalore"]

        # Preserve scheduler preferences unless explicitly provided
        sched_interval = config.get("scheduler_interval_minutes", existing_sched_interval)
        if sched_interval is not None:
            try:
                sched_interval = max(15, int(sched_interval))
            except (ValueError, TypeError):
                sched_interval = existing_sched_interval
        sched_enabled = config.get("scheduler_enabled", existing_sched_enabled)
        if sched_enabled is not None:
            sched_enabled = 1 if bool(sched_enabled) else 0
        last_scan_at = config.get("last_scheduled_scan_at", existing_last_scan_at)

        existing_hide_below = row["hide_below_lpa"] if row else None
        effective_hide_below = hide_below_val if has_hide_below else existing_hide_below
        # Keep candidate profile target_roles & target_locations in sync
        if target_cand and merged_roles:
            conn.execute(
                "UPDATE candidate_profiles SET target_roles_json=?, target_locations_json=? WHERE id=?",
                (json.dumps(merged_roles), json.dumps(merged_locs), target_cand),
            )

        if row:
            conn.execute(
                """
                UPDATE search_configs SET
                    candidate_id=COALESCE(candidate_id, ?),
                    target_roles_json=?,
                    target_locations_json=?,
                    experience_min=?,
                    experience_max=?,
                    employment_types_json=?,
                    work_modes_json=?,
                    freshness=?,
                    target_companies_json=?,
                    excluded_companies_json=?,
                    min_salary=?,
                    hide_below_lpa=?,
                    strict_ctc_filter=?,
                    target_country=?,
                    enabled_sources_json=?,
                    require_experience=?,
                    min_skill_match=?,
                    excluded_keywords_json=?,
                    excluded_domains_json=?,
                    dealbreakers_json=?,
                    custom_portals_json=?,
                    salary_currency=?,
                    salary_tolerance_pct=?,
                    custom_ats_boards_json=?,
                    max_posting_age_days=?,
                    min_apply_score=?,
                    scheduler_interval_minutes=?,
                    scheduler_enabled=?,
                    last_scheduled_scan_at=?,
                    updated_at=CURRENT_TIMESTAMP
                WHERE id=?
                """,
                (
                    target_cand,
                    json.dumps(merged_roles),
                    json.dumps(merged_locs),
                    config.get("experience_min"),
                    config.get("experience_max"),
                    json.dumps(config.get("employment_types", ["full-time"])),
                    json.dumps(config.get("work_modes", ["any"])),
                    config.get("freshness", "any"),
                    json.dumps(config.get("target_companies", [])),
                    json.dumps(config.get("excluded_companies", [])),
                    min_sal_val,
                    effective_hide_below,
                    strict_ctc,
                    config.get("target_country", settings.target_country),
                    json.dumps(config.get("enabled_sources", ["company_careers", "feeds", "linkedin", "instahyre"])),
                    1 if config.get("require_experience", True) else 0,
                    int(config.get("min_skill_match", 1)),
                    json.dumps(config.get("excluded_keywords", [])),
                    json.dumps(config.get("excluded_domains", [])),
                    json.dumps(config.get("dealbreakers", [])),
                    json.dumps(config.get("custom_portals", [])),
                    str(config.get("salary_currency") or "INR").strip().upper() or "INR",
                    float(config.get("salary_tolerance_pct") if config.get("salary_tolerance_pct") is not None else 10.0),
                    json.dumps(config.get("custom_ats_boards", [])),
                    config.get("max_posting_age_days"),
                    float(config.get("min_apply_score") or 80.0),
                    sched_interval,
                    sched_enabled,
                    last_scan_at,
                    int(row["id"]),
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO search_configs (
                    candidate_id, target_roles_json, target_locations_json, experience_min, experience_max,
                    employment_types_json, work_modes_json, freshness, target_companies_json,
                    excluded_companies_json, min_salary, hide_below_lpa, strict_ctc_filter, target_country,
                    enabled_sources_json, require_experience, min_skill_match,
                    excluded_keywords_json, excluded_domains_json, dealbreakers_json, custom_portals_json,
                    salary_currency, salary_tolerance_pct, custom_ats_boards_json,
                    max_posting_age_days, min_apply_score,
                    scheduler_interval_minutes, scheduler_enabled, last_scheduled_scan_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                """,
                (
                    target_cand,
                    json.dumps(merged_roles),
                    json.dumps(merged_locs),
                    config.get("experience_min"),
                    config.get("experience_max"),
                    json.dumps(config.get("employment_types", ["full-time"])),
                    json.dumps(config.get("work_modes", ["any"])),
                    config.get("freshness", "any"),
                    json.dumps(config.get("target_companies", [])),
                    json.dumps(config.get("excluded_companies", [])),
                    min_sal_val,
                    effective_hide_below,
                    strict_ctc,
                    config.get("target_country", settings.target_country),
                    json.dumps(config.get("enabled_sources", ["company_careers", "feeds", "linkedin", "instahyre"])),
                    1 if config.get("require_experience", True) else 0,
                    int(config.get("min_skill_match", 1)),
                    json.dumps(config.get("excluded_keywords", [])),
                    json.dumps(config.get("excluded_domains", [])),
                    json.dumps(config.get("dealbreakers", [])),
                    json.dumps(config.get("custom_portals", [])),
                    str(config.get("salary_currency") or "INR").strip().upper() or "INR",
                    float(config.get("salary_tolerance_pct") if config.get("salary_tolerance_pct") is not None else 10.0),
                    json.dumps(config.get("custom_ats_boards", [])),
                    config.get("max_posting_age_days"),
                    float(config.get("min_apply_score") or 80.0),
                    sched_interval,
                    sched_enabled,
                    last_scan_at,
                ),
            )


# --- Jobs ---

def _coerce_job_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _is_empty_metadata_val(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, str):
        return val.strip() == ""
    if isinstance(val, (list, dict, tuple, set)):
        return len(val) == 0
    return False


def _merge_nested_dicts(stored: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged = dict(stored)
    for k, v in incoming.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _merge_nested_dicts(merged[k], v)
        elif not _is_empty_metadata_val(v) or k not in merged:
            merged[k] = v
    return merged


def _merge_job_raw_json(stored_raw_json: Any, incoming_raw: dict[str, Any]) -> dict[str, Any]:
    stored_raw: dict[str, Any] = {}
    if isinstance(stored_raw_json, str) and stored_raw_json.strip():
        try:
            parsed = json.loads(stored_raw_json)
            if isinstance(parsed, dict):
                stored_raw = parsed
        except Exception:
            stored_raw = {}
    elif isinstance(stored_raw_json, dict):
        stored_raw = dict(stored_raw_json)

    return _merge_nested_dicts(stored_raw, incoming_raw)


def _merge_job_sources(*source_lists: Any) -> list[Any]:
    merged: list[Any] = []
    seen: set[str] = set()
    for src_list in source_lists:
        if isinstance(src_list, str):
            try:
                parsed = json.loads(src_list)
                items = parsed if isinstance(parsed, list) else []
            except Exception:
                items = []
        elif isinstance(src_list, list):
            items = src_list
        else:
            continue
        for item in items:
            if item is None:
                continue
            if isinstance(item, str):
                cleaned = item.strip()
                if not cleaned:
                    continue
                key = f"str:{cleaned.lower()}"
                val: Any = cleaned
            elif isinstance(item, dict):
                if not item:
                    continue
                key = f"dict:{json.dumps(item, sort_keys=True, ensure_ascii=True, separators=(',', ':'))}"
                val = item
            else:
                key = f"other:{json.dumps(item, sort_keys=True, default=str, ensure_ascii=True)}"
                val = item
            if key not in seen:
                seen.add(key)
                merged.append(val)
    return merged


def _parse_json_list(raw_val: Any) -> list[Any]:
    if isinstance(raw_val, list):
        return list(raw_val)
    if isinstance(raw_val, str) and raw_val.strip():
        try:
            parsed = json.loads(raw_val)
            if isinstance(parsed, list):
                return parsed
        except Exception:
            return []
    return []


def upsert_job_detailed(job: dict[str, Any]) -> dict[str, Any]:
    """
    Persist a job atomically under BEGIN IMMEDIATE with fail-closed identity trust (default: UNTRUSTED).

    Returns:
        {
            "job_id": int,
            "external_id": str | None,
            "action": "inserted" | "updated" | "duplicate" | "conflict_inserted" | "conflict_duplicate",
            "identity_trust": str,
            "conflict": dict | None,
        }
    """
    from .availability import detect_unavailable_from_job
    from .deduplication import canonicalize_url, compute_simhash
    from .employer_confirm import detect_ats_vendor, detect_via_channel
    from .identity import normalize_namespace

    incoming_avail_raw = _coerce_job_str(job.get("availability_status")).strip().lower()
    incoming_closed_reason = _coerce_job_str(job.get("closed_reason")).strip()
    is_closed, detected_reason = detect_unavailable_from_job(job)

    title_present = "title" in job
    title_raw = _coerce_job_str(job.get("title"))
    insert_title = title_raw if title_present else "Untitled role"
    company_val = _coerce_job_str(job.get("company"))
    location_val = _coerce_job_str(job.get("location"))
    description_val = _coerce_job_str(job.get("description"))
    url_val = _coerce_job_str(job.get("url"))
    application_url_val = _coerce_job_str(job.get("application_url"))
    raw_work_mode = _coerce_job_str(job.get("work_mode")).strip()
    insert_work_mode = raw_work_mode or "any"
    raw_emp_type = _coerce_job_str(job.get("employment_type")).strip()
    insert_emp_type = raw_emp_type or "full-time"
    raw_source = _coerce_job_str(job.get("source")).strip()
    insert_source = raw_source or "manual"
    experience_text_val = _coerce_job_str(job.get("experience_text"))
    raw_jd_status = _coerce_job_str(job.get("jd_status")).strip()
    insert_jd_status = raw_jd_status or "SNIPPET_ONLY"
    salary_val = _coerce_job_str(job.get("salary"))
    posted_at_raw = job.get("posted_at")
    posted_at_val = (str(posted_at_raw).strip() or None) if posted_at_raw is not None else None
    dedup_key_val = job.get("dedup_key")
    if dedup_key_val is not None:
        dedup_key_val = str(dedup_key_val).strip() or None
    skills_list = job.get("skills") if isinstance(job.get("skills"), list) else []

    raw_obj = (
        job.get("raw")
        if isinstance(job.get("raw"), dict)
        else (job.get("raw_data") if isinstance(job.get("raw_data"), dict) else {})
    )
    explicit_ats_vendor = _coerce_job_str(job.get("ats_vendor") or raw_obj.get("ats_vendor")).strip()
    explicit_via_channel = _coerce_job_str(job.get("via_channel") or raw_obj.get("via_channel")).strip()
    has_url_or_source = bool((application_url_val or url_val).strip())
    detected_ats_vendor = detect_ats_vendor(application_url_val or url_val, insert_source)
    detected_via_channel = detect_via_channel({
        **job,
        "url": url_val,
        "application_url": application_url_val,
        "source": insert_source,
        "company": company_val,
        "description": description_val,
    })
    ats_vendor = explicit_ats_vendor or detected_ats_vendor
    via_channel = explicit_via_channel or detected_via_channel
    employer_confirmed = 1 if (job.get("employer_confirmed") or via_channel == "Direct Employer ATS") else 0
    repost_count = int(job.get("repost_count") or raw_obj.get("repost_count") or 0)
    cross_listed_count = int(job.get("cross_listed_count") or raw_obj.get("cross_listed_count") or 0)
    canonical_key = _coerce_job_str(job.get("canonical_key"))
    ctc_bucket = _coerce_job_str(job.get("ctc_bucket"))
    salary_min_inr = job.get("salary_min_inr")
    salary_max_inr = job.get("salary_max_inr")
    salary_currency = job.get("salary_currency")
    salary_disclosed = (
        (1 if job.get("salary_disclosed") else 0)
        if job.get("salary_disclosed") is not None
        else None
    )
    sources_list = _merge_job_sources(job.get("sources"), job.get("all_sources"))
    raw_ext_id = job.get("external_id")
    external_id = (str(raw_ext_id).strip() or None) if raw_ext_id is not None else None

    # Fail-closed default: absent or unrecognized classification is UNTRUSTED.
    trust = normalize_identity_trust(job.get(EXTERNAL_ID_TRUST_KEY))
    id_context_trusted = is_trusted_identity(trust)
    conflict_info: dict[str, Any] | None = None
    action = "inserted"

    def _execute_trusted_update(
        conn: sqlite3.Connection,
        target_row: sqlite3.Row,
        *,
        effective_external_id: str,
        extra_raw: dict[str, Any] | None = None,
    ) -> int:
        stored_title = _coerce_job_str(target_row["title"])
        stored_company = _coerce_job_str(target_row["company"])
        stored_location = _coerce_job_str(target_row["location"])
        stored_wm = _coerce_job_str(target_row["work_mode"]).strip()
        stored_emp = _coerce_job_str(target_row["employment_type"]).strip()
        stored_url = _coerce_job_str(target_row["url"])
        stored_app_url = _coerce_job_str(target_row["application_url"])
        stored_source = _coerce_job_str(target_row["source"])
        stored_posted = target_row["posted_at"]
        stored_exp = _coerce_job_str(target_row["experience_text"])
        stored_jd_status = _coerce_job_str(target_row["jd_status"]) or "SNIPPET_ONLY"
        stored_desc = _coerce_job_str(target_row["description"])
        stored_salary = _coerce_job_str(target_row["salary"])
        stored_skills = _parse_json_list(target_row["skills_json"])
        stored_avail = _coerce_job_str(target_row["availability_status"]).strip().lower()
        stored_closed_reason = _coerce_job_str(target_row["closed_reason"]).strip()
        stored_ats_vendor = _coerce_job_str(target_row["ats_vendor"]).strip()
        stored_via_channel = _coerce_job_str(target_row["via_channel"]).strip()
        stored_canonical = _coerce_job_str(target_row["canonical_key"])
        stored_ctc_bucket = _coerce_job_str(target_row["ctc_bucket"])
        stored_dedup_key = target_row["dedup_key"]

        final_title = title_raw if title_raw.strip() else stored_title
        final_company = company_val if company_val.strip() else stored_company
        final_location = location_val if location_val.strip() else stored_location
        if stored_wm and stored_wm.lower() != "any" and (not raw_work_mode or raw_work_mode.lower() == "any"):
            final_work_mode = stored_wm
        else:
            final_work_mode = raw_work_mode or stored_wm or "any"
        final_emp_type = raw_emp_type or stored_emp or "full-time"
        final_url = url_val if url_val.strip() else stored_url
        final_app_url = application_url_val if application_url_val.strip() else stored_app_url
        final_source = raw_source or stored_source or "manual"
        final_posted_at = posted_at_val if posted_at_val is not None else stored_posted
        final_exp = experience_text_val if experience_text_val.strip() else stored_exp

        if insert_jd_status == "FULL_JD_AVAILABLE" or stored_jd_status == "FULL_JD_AVAILABLE":
            final_jd_status = "FULL_JD_AVAILABLE"
        else:
            final_jd_status = raw_jd_status or stored_jd_status

        if stored_jd_status == "FULL_JD_AVAILABLE" and raw_jd_status != "FULL_JD_AVAILABLE":
            final_desc = stored_desc
        elif len(description_val) >= len(stored_desc):
            final_desc = description_val
        else:
            final_desc = stored_desc

        # Compute simhash strictly from the retained description.
        final_simhash = compute_simhash(final_desc)

        final_salary = salary_val if salary_val.strip() else stored_salary
        final_skills = skills_list if skills_list else stored_skills
        merged_incoming_raw = dict(raw_obj)
        if extra_raw:
            merged_incoming_raw = _merge_nested_dicts(merged_incoming_raw, extra_raw)
        final_raw = _merge_job_raw_json(target_row["raw_json"], merged_incoming_raw)

        if is_closed:
            final_avail = "closed"
            final_closed_reason = incoming_closed_reason or detected_reason or stored_closed_reason
        elif incoming_avail_raw == "open":
            final_avail = "open"
            final_closed_reason = ""
        elif incoming_avail_raw:
            final_avail = incoming_avail_raw
            final_closed_reason = incoming_closed_reason or stored_closed_reason
        else:
            final_avail = stored_avail or "open"
            final_closed_reason = stored_closed_reason

        if explicit_ats_vendor:
            final_ats_vendor = explicit_ats_vendor
        elif has_url_or_source and detected_ats_vendor and not stored_ats_vendor:
            final_ats_vendor = detected_ats_vendor
        else:
            final_ats_vendor = stored_ats_vendor or detected_ats_vendor

        if explicit_via_channel:
            final_via_channel = explicit_via_channel
        elif has_url_or_source and detected_via_channel and not stored_via_channel:
            final_via_channel = detected_via_channel
        else:
            final_via_channel = stored_via_channel or detected_via_channel

        final_employer_confirmed = max(
            1 if (job.get("employer_confirmed") or final_via_channel == "Direct Employer ATS") else 0,
            int(target_row["employer_confirmed"] or 0),
        )
        final_repost_count = max(repost_count, int(target_row["repost_count"] or 0))
        final_cross_listed = max(cross_listed_count, int(target_row["cross_listed_count"] or 0))
        final_dedup_key = dedup_key_val if dedup_key_val is not None else stored_dedup_key
        final_canonical = canonical_key if canonical_key.strip() else stored_canonical
        final_ctc_bucket = ctc_bucket if ctc_bucket.strip() else stored_ctc_bucket
        final_sal_min = salary_min_inr if salary_min_inr is not None else target_row["salary_min_inr"]
        final_sal_max = salary_max_inr if salary_max_inr is not None else target_row["salary_max_inr"]
        final_sal_curr = (
            salary_currency
            if salary_currency is not None and str(salary_currency).strip()
            else target_row["salary_currency"]
        )
        final_sal_disc = salary_disclosed if salary_disclosed is not None else target_row["salary_disclosed"]
        final_sources = _merge_job_sources(target_row["sources_json"], job.get("sources"), job.get("all_sources"))

        saved_id = int(target_row["id"])
        conn.execute(
            """
            UPDATE jobs SET
                dedup_key=?,
                title=?,
                company=?,
                location=?,
                work_mode=?,
                employment_type=?,
                url=?,
                application_url=?,
                source=?,
                posted_at=?,
                experience_text=?,
                jd_status=?,
                description=?,
                salary=?,
                skills_json=?,
                raw_json=?,
                availability_status=?,
                closed_reason=?,
                simhash=?,
                ats_vendor=?,
                via_channel=?,
                employer_confirmed=?,
                repost_count=?,
                cross_listed_count=?,
                canonical_key=?,
                ctc_bucket=?,
                salary_min_inr=?,
                salary_max_inr=?,
                salary_currency=?,
                salary_disclosed=?,
                sources_json=?,
                last_checked_at=CURRENT_TIMESTAMP
            WHERE id=?
            """,
            (
                final_dedup_key,
                final_title,
                final_company,
                final_location,
                final_work_mode,
                final_emp_type,
                final_url,
                final_app_url,
                final_source,
                final_posted_at,
                final_exp,
                final_jd_status,
                final_desc,
                final_salary,
                json.dumps(final_skills),
                json.dumps(final_raw),
                final_avail,
                final_closed_reason,
                final_simhash,
                final_ats_vendor,
                final_via_channel,
                final_employer_confirmed,
                final_repost_count,
                final_cross_listed,
                final_canonical,
                final_ctc_bucket,
                final_sal_min,
                final_sal_max,
                final_sal_curr,
                final_sal_disc,
                json.dumps(final_sources),
                saved_id,
            ),
        )
        return saved_id

    def _find_matching_source_rows(conn: sqlite3.Connection, target_source: str) -> list[str]:
        target_norm = target_source.strip().lower()
        if not target_norm:
            return []
        distinct_rows = conn.execute(
            "SELECT DISTINCT source FROM jobs WHERE source IS NOT NULL"
        ).fetchall()
        return [
            str(r["source"])
            for r in distinct_rows
            if str(r["source"] or "").strip().lower() == target_norm
        ]

    with get_write_conn() as conn:
        existing_row = None
        if external_id:
            existing_row = conn.execute(
                "SELECT * FROM jobs WHERE external_id=?",
                (external_id,),
            ).fetchone()
            if existing_row is not None:
                stored_source_norm = _coerce_job_str(existing_row["source"]).strip().lower()
                incoming_source_norm = raw_source.lower()
                cross_source_trusted_conflict = bool(
                    id_context_trusted
                    and stored_source_norm
                    and incoming_source_norm
                    and stored_source_norm != incoming_source_norm
                )
                if not id_context_trusted or cross_source_trusted_conflict:
                    mismatched_fields = find_job_content_mismatches(existing_row, job)
                    if not id_context_trusted and (
                        not mismatched_fields or matches_untrusted_core_identity_and_url(existing_row, job)
                    ):
                        return {
                            "job_id": int(existing_row["id"]),
                            "external_id": external_id,
                            "action": "duplicate",
                            "identity_trust": trust.value,
                            "conflict": None,
                        }
                    conflict_reason = (
                        "trusted_external_id_source_conflict"
                        if cross_source_trusted_conflict
                        else "untrusted_external_id_conflict"
                    )
                    base_external_id = external_id

                    # F-25: For repeated trusted rescans hitting an F-03 cross-source conflict,
                    # reuse and sparse-update the existing provisional row created for this same
                    # (source, base_external_id) instead of inserting duplicate :prov: rows.
                    if cross_source_trusted_conflict:
                        ns = normalize_namespace(insert_source, "import")
                        matched_src_labels = _find_matching_source_rows(conn, insert_source)
                        if matched_src_labels:
                            placeholders = ",".join("?" for _ in matched_src_labels)
                            prov_rows = conn.execute(
                                f"SELECT * FROM jobs WHERE source IN ({placeholders}) AND external_id LIKE ? ORDER BY id ASC",
                                (*matched_src_labels, f"{ns}:prov:%"),
                            ).fetchall()
                            for prov_row in prov_rows:
                                raw_parsed: dict[str, Any] = {}
                                try:
                                    loaded = json.loads(prov_row["raw_json"] or "{}")
                                    if isinstance(loaded, dict):
                                        raw_parsed = loaded
                                except Exception:
                                    raw_parsed = {}
                                origin = raw_parsed.get("conflict_origin")
                                if (
                                    isinstance(origin, dict)
                                    and str(origin.get("requested_external_id") or "") == base_external_id
                                    and str(origin.get("source") or "").strip().lower() == incoming_source_norm
                                ):
                                    prov_ext_id = str(prov_row["external_id"])
                                    saved_id = _execute_trusted_update(
                                        conn,
                                        prov_row,
                                        effective_external_id=prov_ext_id,
                                        extra_raw={
                                            "conflict_origin": {
                                                "requested_external_id": base_external_id,
                                                "source": incoming_source_norm,
                                            }
                                        },
                                    )
                                    conflict_info = {
                                        "supplied_external_id": base_external_id,
                                        "requested_external_id": base_external_id,
                                        "provisional_external_id": prov_ext_id,
                                        "existing_job_id": int(existing_row["id"]),
                                        "saved_job_id": saved_id,
                                        "company": company_val,
                                        "title": title_raw or "Untitled role",
                                        "reason": conflict_reason,
                                        "source": insert_source,
                                        "mismatched_fields": mismatched_fields,
                                    }
                                    return {
                                        "job_id": saved_id,
                                        "external_id": prov_ext_id,
                                        "action": "updated",
                                        "identity_trust": trust.value,
                                        "conflict": conflict_info,
                                    }

                    provisional_ext_id = build_provisional_external_id(base_external_id, job)
                    conflict_info = {
                        "supplied_external_id": base_external_id,
                        "requested_external_id": base_external_id,
                        "provisional_external_id": provisional_ext_id,
                        "existing_job_id": int(existing_row["id"]),
                        "company": company_val,
                        "title": title_raw or "Untitled role",
                        "reason": conflict_reason,
                        "source": insert_source,
                        "mismatched_fields": mismatched_fields,
                    }
                    logger.warning(
                        "Import identity conflict for external_id=%r (trust=%s, reason=%s, existing job_id=%s, mismatched=%s); "
                        "saving incoming record under provisional external_id=%r",
                        base_external_id,
                        trust.value,
                        conflict_reason,
                        existing_row["id"],
                        mismatched_fields,
                        provisional_ext_id,
                    )
                    if cross_source_trusted_conflict:
                        raw_obj = _merge_nested_dicts(
                            raw_obj,
                            {
                                "conflict_origin": {
                                    "requested_external_id": base_external_id,
                                    "source": incoming_source_norm,
                                }
                            },
                        )
                    external_id = provisional_ext_id
                    existing_prov = conn.execute(
                        "SELECT id FROM jobs WHERE external_id=?",
                        (external_id,),
                    ).fetchone()
                    if existing_prov is not None:
                        conflict_info["saved_job_id"] = int(existing_prov["id"])
                        return {
                            "job_id": int(existing_prov["id"]),
                            "external_id": external_id,
                            "action": "conflict_duplicate",
                            "identity_trust": trust.value,
                            "conflict": conflict_info,
                        }
                    action = "conflict_inserted"
                else:
                    saved_id = _execute_trusted_update(
                        conn,
                        existing_row,
                        effective_external_id=external_id,
                    )
                    return {
                        "job_id": saved_id,
                        "external_id": external_id,
                        "action": "updated",
                        "identity_trust": trust.value,
                        "conflict": None,
                    }

        # F-09 / F-24: Secondary lookup for untrusted imports whose ID format differs from a scanned row.
        # Match stored source labels case-insensitively/trimmed via covering index idx_jobs_source, then
        # query only the matched exact source strings with deterministic ORDER BY id ASC.
        if not id_context_trusted and existing_row is None:
            incoming_canon_url = canonicalize_url(url_val or application_url_val)
            if incoming_canon_url and raw_source:
                matched_sources = _find_matching_source_rows(conn, raw_source)
                if matched_sources:
                    placeholders = ",".join("?" for _ in matched_sources)
                    url_candidates = conn.execute(
                        f"SELECT id, external_id, source, company, title, location, url, application_url "
                        f"FROM jobs WHERE source IN ({placeholders}) AND (url != '' OR application_url != '') "
                        f"ORDER BY id ASC",
                        tuple(matched_sources),
                    ).fetchall()
                    for cand_row in url_candidates:
                        if matches_untrusted_core_identity_and_url(cand_row, job):
                            return {
                                "job_id": int(cand_row["id"]),
                                "external_id": cand_row["external_id"],
                                "action": "duplicate",
                                "identity_trust": trust.value,
                                "conflict": None,
                            }

        # New insert path: default unset availability_status to "open"
        if is_closed:
            insert_avail = "closed"
            insert_closed_reason = incoming_closed_reason or detected_reason
        elif incoming_avail_raw:
            insert_avail = incoming_avail_raw
            insert_closed_reason = "" if incoming_avail_raw == "open" else incoming_closed_reason
        else:
            insert_avail = "open"
            insert_closed_reason = incoming_closed_reason

        insert_simhash = compute_simhash(description_val) or _coerce_job_str(job.get("simhash"))

        cursor = conn.execute(
            """
            INSERT INTO jobs (
                external_id, dedup_key, title, company, location, work_mode, employment_type,
                url, application_url, source, posted_at, experience_text, jd_status, description, salary,
                skills_json, raw_json, availability_status, closed_reason,
                simhash, ats_vendor, via_channel, employer_confirmed, repost_count, cross_listed_count,
                canonical_key, ctc_bucket, salary_min_inr, salary_max_inr, salary_currency, salary_disclosed, sources_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                external_id,
                dedup_key_val,
                insert_title,
                company_val,
                location_val,
                insert_work_mode,
                insert_emp_type,
                url_val,
                application_url_val,
                insert_source,
                posted_at_val,
                experience_text_val,
                insert_jd_status,
                description_val,
                salary_val,
                json.dumps(skills_list),
                json.dumps(raw_obj),
                insert_avail,
                insert_closed_reason,
                insert_simhash,
                ats_vendor,
                via_channel,
                employer_confirmed,
                repost_count,
                cross_listed_count,
                canonical_key,
                ctc_bucket,
                salary_min_inr,
                salary_max_inr,
                salary_currency,
                salary_disclosed,
                json.dumps(sources_list),
            ),
        )
        saved_id = int(cursor.lastrowid)
        if conflict_info is not None:
            conflict_info["saved_job_id"] = saved_id
        return {
            "job_id": saved_id,
            "external_id": external_id,
            "action": action,
            "identity_trust": trust.value,
            "conflict": conflict_info,
        }


def upsert_job_with_status(job: dict[str, Any]) -> tuple[int, dict[str, Any] | None]:
    """Persist a job and detect collisions when external_id is untrusted."""
    res = upsert_job_detailed(job)
    return int(res["job_id"]), res["conflict"]


def upsert_job(job: dict[str, Any]) -> int:
    res = upsert_job_detailed(job)
    return int(res["job_id"])


def update_job_employer_confirmation(
    job_id: int,
    employer_url: str,
    ats_vendor: str,
    via_channel: str,
    confirmed: bool = True,
) -> None:
    """Update a job's direct employer ATS application URL and attribution after confirmation."""
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE jobs
            SET application_url=COALESCE(NULLIF(?, ''), application_url),
                ats_vendor=COALESCE(NULLIF(?, ''), ats_vendor),
                via_channel=COALESCE(NULLIF(?, ''), via_channel),
                employer_confirmed=?,
                last_checked_at=CURRENT_TIMESTAMP
            WHERE id=?
            """,
            (employer_url, ats_vendor, via_channel, 1 if confirmed else 0, job_id),
        )


def update_job_availability(job_id: int, availability_status: str, closed_reason: str = "") -> None:
    """Persist availability status and check timestamp for an existing job, and demote closed matches."""
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE jobs
            SET availability_status=?,
                closed_reason=?,
                last_checked_at=CURRENT_TIMESTAMP
            WHERE id=?
            """,
            (availability_status, closed_reason, job_id),
        )
        if availability_status == "closed":
            reason_msg = f"Availability Gate Failed: {closed_reason or 'Job is no longer accepting applications.'}"
            conn.execute(
                """
                UPDATE matches
                SET eligible=0,
                    score=0.0,
                    decision='ignore',
                    reasons_json=?,
                    evaluated_at=CURRENT_TIMESTAMP
                WHERE job_id=? AND decision!='not_relevant' AND is_deleted=0
                """,
                (json.dumps([reason_msg]), job_id),
            )


def list_jobs(
    limit: int | None = 500,
    include_description: bool = True,
    max_age_days: int | None = None,
) -> list[dict[str, Any]]:
    cols = "*" if include_description else (
        "id, external_id, dedup_key, title, company, location, work_mode, employment_type, "
        "url, application_url, source, posted_at, fetched_at, last_checked_at, experience_text, "
        "jd_status, salary, skills_json, availability_status, closed_reason, "
        "ats_vendor, via_channel, employer_confirmed, repost_count, cross_listed_count, "
        "is_deleted, deleted_at, created_at"
    )
    apply_age_filter = max_age_days is not None and max_age_days > 0
    with get_conn() as conn:
        if limit is None or apply_age_filter:
            rows = conn.execute(
                f"SELECT {cols} FROM jobs ORDER BY COALESCE(posted_at, created_at) DESC"
            ).fetchall()
        else:
            rows = conn.execute(
                f"SELECT {cols} FROM jobs ORDER BY COALESCE(posted_at, created_at) DESC LIMIT ?",
                (limit,),
            ).fetchall()
    items = [_decode_row(r) for r in rows if r is not None]  # type: ignore
    if apply_age_filter:
        from datetime import datetime, timezone
        from .job_intelligence import is_within_max_job_age

        now = datetime.now(timezone.utc)
        items = [j for j in items if is_within_max_job_age(j, max_age_days, now=now)]
        if limit is not None:
            items = items[:limit]
    return items


def count_jobs() -> int:
    with get_conn() as conn:
        row = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()
    return int(row[0]) if row else 0


def get_job(job_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    return _decode_row(row)


def find_job_by_dedup_key(dedup_key: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE dedup_key=? LIMIT 1", (dedup_key,)).fetchone()
    return _decode_row(row)


# --- Sources ---

def list_sources() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM job_sources ORDER BY id ASC").fetchall()
    return [_decode_row(r) for r in rows if r is not None]  # type: ignore


def set_source_enabled(name: str, enabled: bool) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE job_sources SET enabled=?, updated_at=CURRENT_TIMESTAMP WHERE name=?", (1 if enabled else 0, name))


def set_user_portal_enabled(candidate_id: int | None, portal_id: str, enabled: bool) -> list[str]:
    """Toggle a portal strictly inside the user's `search_configs.enabled_sources_json` (never mutates global job_sources)."""
    scfg = get_search_config(candidate_id=candidate_id)
    cur_list = [str(s) for s in (scfg.get("enabled_sources") or []) if s]
    if enabled:
        if portal_id not in cur_list:
            cur_list.append(portal_id)
    else:
        cur_list = [s for s in cur_list if s != portal_id]
    with get_conn() as conn:
        target_cand = candidate_id
        if target_cand is None:
            cand = conn.execute(
                "SELECT id FROM candidate_profiles WHERE is_deleted=0 ORDER BY updated_at DESC, id ASC LIMIT 1"
            ).fetchone()
            target_cand = int(cand["id"]) if cand else None
        if target_cand is not None:
            row = conn.execute(
                "SELECT id FROM search_configs WHERE candidate_id=? ORDER BY id DESC LIMIT 1",
                (target_cand,),
            ).fetchone()
        else:
            row = conn.execute("SELECT id FROM search_configs ORDER BY id DESC LIMIT 1").fetchone()
        if row:
            conn.execute(
                "UPDATE search_configs SET enabled_sources_json=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (json.dumps(cur_list), int(row["id"])),
            )
        else:
            scfg["enabled_sources"] = cur_list
            save_search_config(scfg, candidate_id=target_cand)
    return cur_list


def save_user_integration_credentials(
    candidate_id: int,
    integration_id: str,
    config_values: dict[str, Any],
    secret_values: dict[str, str],
) -> None:
    """Encrypt secrets via Fernet and persist per-user integration credentials in SQLite."""
    from .crypto import decrypt_dict, encrypt_dict

    with get_conn() as conn:
        existing = conn.execute(
            "SELECT secrets_enc, config_json FROM user_portal_credentials WHERE candidate_id=? AND integration_id=?",
            (int(candidate_id), integration_id),
        ).fetchone()
        merged_secrets: dict[str, str] = {}
        if existing and existing["secrets_enc"]:
            try:
                merged_secrets = {str(k): str(v) for k, v in decrypt_dict(existing["secrets_enc"]).items()}
            except Exception:
                merged_secrets = {}
        for k, v in (secret_values or {}).items():
            # Empty string preserves existing secret so UI edits to non-secret fields don't wipe keys
            if v is not None and str(v).strip() != "":
                merged_secrets[str(k)] = str(v).strip()

        enc_blob = encrypt_dict(merged_secrets)
        conn.execute(
            """
            INSERT INTO user_portal_credentials (candidate_id, integration_id, config_json, secrets_enc, updated_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(candidate_id, integration_id) DO UPDATE SET
                config_json=excluded.config_json,
                secrets_enc=excluded.secrets_enc,
                updated_at=CURRENT_TIMESTAMP
            """,
            (int(candidate_id), integration_id, json.dumps(config_values or {}), enc_blob),
        )


def get_user_integration_credentials(
    candidate_id: int,
    integration_id: str,
    *,
    decrypt_secrets: bool = True,
) -> dict[str, Any] | None:
    from .crypto import CredentialDecryptionError, decrypt_dict

    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM user_portal_credentials WHERE candidate_id=? AND integration_id=?",
            (int(candidate_id), integration_id),
        ).fetchone()
    if not row:
        return None
    cfg: dict[str, Any] = {}
    try:
        cfg = json.loads(row["config_json"]) if row["config_json"] else {}
    except Exception:
        cfg = {}
    secrets: dict[str, str] = {}
    decrypt_error = ""
    if decrypt_secrets and row["secrets_enc"]:
        try:
            secrets = {str(k): str(v) for k, v in decrypt_dict(row["secrets_enc"]).items()}
        except CredentialDecryptionError as exc:
            decrypt_error = str(exc)
    return {
        "candidate_id": int(row["candidate_id"]),
        "integration_id": row["integration_id"],
        "config": cfg,
        "secrets": secrets,
        "has_encrypted_secrets": bool(row["secrets_enc"]),
        "decrypt_error": decrypt_error,
        "last_tested_at": row["last_tested_at"],
        "last_test_status": row["last_test_status"],
        "last_test_message": row["last_test_message"],
        "updated_at": row["updated_at"],
    }


def delete_user_integration_credentials(candidate_id: int, integration_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM user_portal_credentials WHERE candidate_id=? AND integration_id=?",
            (int(candidate_id), integration_id),
        )
        return bool(cur.rowcount)


def update_user_integration_test_result(
    candidate_id: int,
    integration_id: str,
    *,
    status: str,
    message: str,
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE user_portal_credentials
            SET last_tested_at=CURRENT_TIMESTAMP,
                last_test_status=?,
                last_test_message=?,
                updated_at=CURRENT_TIMESTAMP
            WHERE candidate_id=? AND integration_id=?
            """,
            (status, message, int(candidate_id), integration_id),
        )


def update_source_status(name: str, success: bool, error: str | None = None, items_found: int = 0) -> None:
    with get_conn() as conn:
        if success:
            conn.execute(
                """
                UPDATE job_sources SET
                    last_scan_at=CURRENT_TIMESTAMP,
                    last_success_at=CURRENT_TIMESTAMP,
                    last_error=NULL,
                    items_found=items_found + ?,
                    updated_at=CURRENT_TIMESTAMP
                WHERE name=?
                """,
                (items_found, name),
            )
        else:
            conn.execute(
                """
                UPDATE job_sources SET
                    last_scan_at=CURRENT_TIMESTAMP,
                    last_error=?,
                    updated_at=CURRENT_TIMESTAMP
                WHERE name=?
                """,
                (error or "Unknown error", name),
            )


def create_scan_run(
    trigger_type: str = "manual",
    source_filter: str = "all",
    candidate_id: int | None = None,
    target_roles: list[str] | None = None,
    target_locations: list[str] | None = None,
) -> int:
    with get_conn() as conn:
        cursor = conn.execute(
            """
            INSERT INTO scan_runs (
                trigger_type, source_filter, candidate_id, status,
                target_roles_json, target_locations_json, started_at
            ) VALUES (?, ?, ?, 'running', ?, ?, CURRENT_TIMESTAMP)
            """,
            (
                trigger_type or "manual",
                source_filter or "all",
                candidate_id,
                json.dumps(list(target_roles or [])),
                json.dumps(list(target_locations or [])),
            ),
        )
        return int(cursor.lastrowid)


def finalize_scan_run(scan_run_id: int, stats: dict[str, Any]) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE scan_runs SET
                status=?,
                disabled_sources_json=?,
                sources_attempted=?,
                sources_ok=?,
                sources_empty=?,
                sources_blocked=?,
                sources_failed=?,
                sources_disabled=?,
                raw_found=?,
                location_passed=?,
                location_rejected=?,
                deduplicated=?,
                duplicates_skipped=?,
                ctc_rejected=?,
                skill_rejected=?,
                experience_rejected=?,
                insufficient_jd=?,
                eligible=?,
                strong_matches=?,
                duration_ms=?,
                error_message=?,
                completed_at=CURRENT_TIMESTAMP
            WHERE id=?
            """,
            (
                str(stats.get("status") or "completed"),
                json.dumps(list(stats.get("disabled_sources") or [])),
                int(stats.get("sources_attempted") or 0),
                int(stats.get("sources_ok") or 0),
                int(stats.get("sources_empty") or 0),
                int(stats.get("sources_blocked") or 0),
                int(stats.get("sources_failed") or 0),
                int(stats.get("sources_disabled") or 0),
                int(stats.get("raw_found") or 0),
                int(stats.get("location_passed") or 0),
                int(stats.get("location_rejected") or 0),
                int(stats.get("deduplicated") or 0),
                int(stats.get("duplicates_skipped") or 0),
                int(stats.get("ctc_rejected") or 0),
                int(stats.get("skill_rejected") or 0),
                int(stats.get("experience_rejected") or 0),
                int(stats.get("insufficient_jd") or 0),
                int(stats.get("eligible") or 0),
                int(stats.get("strong_matches") or 0),
                int(stats.get("duration_ms") or 0),
                stats.get("error_message"),
                int(scan_run_id),
            ),
        )


def set_portal_cooldown(
    site_id: str,
    *,
    cooldown_until_epoch: float,
    retry_after_seconds: int = 0,
    http_status: int | None = None,
    reason: str = "",
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO portal_cooldowns (site_id, cooldown_until_epoch, retry_after_seconds, http_status, reason, updated_at)
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(site_id) DO UPDATE SET
                cooldown_until_epoch=excluded.cooldown_until_epoch,
                retry_after_seconds=excluded.retry_after_seconds,
                http_status=excluded.http_status,
                reason=excluded.reason,
                updated_at=CURRENT_TIMESTAMP
            """,
            (site_id, float(cooldown_until_epoch), int(retry_after_seconds), http_status, reason or ""),
        )


def get_portal_cooldown(site_id: str) -> dict[str, Any] | None:
    import time as _time

    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM portal_cooldowns WHERE site_id=?",
            (site_id,),
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    rem = max(0, int(float(d.get("cooldown_until_epoch") or 0) - _time.time()))
    d["remaining_seconds"] = rem
    return d


def clear_portal_cooldown(site_id: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM portal_cooldowns WHERE site_id=?", (site_id,))


def record_source_run(
    source_name: str,
    status: str,
    found: int,
    saved: int,
    failed: int,
    duration_ms: int,
    error: str | None = None,
    *,
    scan_run_id: int | None = None,
    display_name: str = "",
    mode: str = "",
    raw_found: int | None = None,
    url: str = "",
    run_uuid: str = "",
    tier: str = "",
    http_status: int | None = None,
    pages_fetched: int = 0,
    new_inserted: int = 0,
    duplicates_merged: int = 0,
    kept_confirmed_ctc: int = 0,
    kept_undisclosed_high_prob: int = 0,
    dropped_count: int = 0,
    dropped_reasons: dict[str, int] | None = None,
    error_code: str = "",
    response_preview: str = "",
    next_eligible_run_at: str | None = None,
    remediation_hint: str = "",
) -> int:
    effective_raw = int(found if raw_found is None else raw_found)
    with get_conn() as conn:
        cursor = conn.execute(
            """
            INSERT INTO source_runs (
                scan_run_id, source_name, display_name, mode, status,
                jobs_found, raw_found, jobs_saved, jobs_failed,
                duration_ms, error_message, url,
                run_uuid, tier, http_status, pages_fetched, new_inserted, duplicates_merged,
                kept_confirmed_ctc, kept_undisclosed_high_prob, dropped_count, dropped_reasons_json,
                error_code, response_preview, next_eligible_run_at, remediation_hint,
                completed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """,
            (
                scan_run_id,
                source_name,
                display_name or "",
                mode or "",
                status,
                found,
                effective_raw,
                saved,
                failed,
                duration_ms,
                error,
                url or "",
                run_uuid or "",
                tier or "",
                http_status,
                int(pages_fetched or 0),
                int(new_inserted or 0),
                int(duplicates_merged or 0),
                int(kept_confirmed_ctc or 0),
                int(kept_undisclosed_high_prob or 0),
                int(dropped_count or 0),
                json.dumps(dropped_reasons or {}),
                error_code or "",
                response_preview or "",
                next_eligible_run_at,
                remediation_hint or "",
            ),
        )
        return int(cursor.lastrowid)


def get_portal_run_history(
    site_id: str,
    limit: int = 10,
    candidate_id: int | None = None,
) -> list[dict[str, Any]]:
    from .portal_config import build_remediation_hint, get_portal_config, resolve_portal_credentials
    from .telemetry import classify_legacy_status_to_granular

    safe_limit = max(1, min(int(limit or 10), 50))
    pcfg = get_portal_config(site_id)
    resolved = resolve_portal_credentials(candidate_id, site_id)
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM source_runs WHERE source_name=? ORDER BY id DESC LIMIT ?",
            (site_id, safe_limit),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = _decode_row(r) or {}
        raw_found = int(d.get("raw_found") or d.get("jobs_found") or 0)
        kept_conf = int(d.get("kept_confirmed_ctc") or 0)
        kept_hp = int(d.get("kept_undisclosed_high_prob") or 0)
        dropped_cnt = int(d.get("dropped_count") or 0)
        has_pipeline_counts = (kept_conf + kept_hp + dropped_cnt) > 0
        kept_total = (kept_conf + kept_hp) if has_pipeline_counts else int(d.get("eligible") or d.get("jobs_saved") or 0)
        granular = classify_legacy_status_to_granular(
            d.get("status"),
            raw_found=raw_found,
            kept_count=kept_total if has_pipeline_counts else None,
            error_message=d.get("error_message"),
            http_status=d.get("http_status"),
            source_name=site_id,
        )
        dropped_reasons = d.get("dropped_reasons") if isinstance(d.get("dropped_reasons"), dict) else {}
        hint = d.get("remediation_hint") or build_remediation_hint(
            site_id,
            granular.value,
            missing_fields=resolved.missing_fields,
            tier=(d.get("tier") or (pcfg.tier if pcfg else "tier1_api")),
            integration_id=pcfg.integration_id if pcfg else None,
        )
        out.append({
            **d,
            "tier": d.get("tier") or (pcfg.tier if pcfg else "tier1_api"),
            "granular_status": granular.value,
            "raw_found": raw_found,
            "post_filter_kept": kept_total,
            "kept_confirmed_ctc": kept_conf,
            "kept_undisclosed_high_prob": kept_hp,
            "dropped_count": dropped_cnt,
            "dropped_reasons": dropped_reasons,
            "remediation_hint": hint,
            "integration_id": pcfg.integration_id if pcfg else None,
        })
    return out


def update_source_run_metrics(
    run_id: int,
    *,
    status: str | None = None,
    jobs_saved: int | None = None,
    jobs_failed: int | None = None,
    raw_found: int | None = None,
    location_rejected: int = 0,
    duplicates_skipped: int = 0,
    ctc_rejected: int = 0,
    skill_rejected: int = 0,
    experience_rejected: int = 0,
    insufficient_jd: int = 0,
    eligible: int = 0,
    url: str = "",
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE source_runs SET
                status=COALESCE(?, status),
                jobs_saved=COALESCE(?, jobs_saved),
                jobs_failed=COALESCE(?, jobs_failed),
                raw_found=COALESCE(?, raw_found),
                location_rejected=?,
                duplicates_skipped=?,
                ctc_rejected=?,
                skill_rejected=?,
                experience_rejected=?,
                insufficient_jd=?,
                eligible=?,
                url=CASE WHEN ? != '' THEN ? ELSE url END
            WHERE id=?
            """,
            (
                status,
                jobs_saved,
                jobs_failed,
                raw_found,
                int(location_rejected),
                int(duplicates_skipped),
                int(ctc_rejected),
                int(skill_rejected),
                int(experience_rejected),
                int(insufficient_jd),
                int(eligible),
                url or "",
                url or "",
                int(run_id),
            ),
        )


def list_source_runs(limit: int = 50) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM source_runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def _parse_sqlite_ts(ts: str | None):
    from datetime import datetime

    if not ts:
        return None
    raw = str(ts).strip().replace("T", " ")[:19]
    try:
        return datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _enrich_source_run_row(row: dict[str, Any], source_meta: dict[str, dict[str, Any]]) -> dict[str, Any]:
    from .scan_logger import classify_source_outcome, extract_url_from_message

    s_name = str(row.get("source_name") or "")
    meta = source_meta.get(s_name, {})
    raw_val = int(row.get("raw_found") or 0)
    jobs_found = int(row.get("jobs_found") or 0)
    effective_raw = raw_val if raw_val > 0 else jobs_found
    outcome = classify_source_outcome(row.get("status"), effective_raw)
    err_msg = row.get("error_message")
    url = row.get("url") or extract_url_from_message(err_msg)
    return {
        **row,
        "display_name": row.get("display_name") or meta.get("display_name") or s_name.replace("_", " ").title(),
        "mode": row.get("mode") or meta.get("mode") or "",
        "raw_found": effective_raw,
        "outcome": outcome,
        "url": url,
    }


def list_scan_runs(limit: int = 30, include_legacy: bool = True) -> list[dict[str, Any]]:
    from .scan_logger import compute_scan_status, summarize_source_rows

    safe_limit = max(1, min(int(limit or 30), 200))
    with get_conn() as conn:
        src_meta_rows = conn.execute("SELECT name, display_name, mode, enabled FROM job_sources").fetchall()
        source_meta = {r["name"]: dict(r) for r in src_meta_rows}

        scan_rows = conn.execute(
            "SELECT * FROM scan_runs ORDER BY id DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()
        decoded_scans: list[dict[str, Any]] = [_decode_row(r) for r in scan_rows if r is not None]  # type: ignore

        sources_by_scan: dict[int, list[dict[str, Any]]] = {}
        if decoded_scans:
            ids = [int(s["id"]) for s in decoded_scans]
            placeholders = ",".join("?" for _ in ids)
            child_rows = conn.execute(
                f"SELECT * FROM source_runs WHERE scan_run_id IN ({placeholders}) ORDER BY id ASC",
                ids,
            ).fetchall()
            for cr in child_rows:
                item = _enrich_source_run_row(dict(cr), source_meta)
                sources_by_scan.setdefault(int(item["scan_run_id"]), []).append(item)

        legacy_rows: list[dict[str, Any]] = []
        if include_legacy and len(decoded_scans) < safe_limit:
            raw_legacy = conn.execute(
                "SELECT * FROM source_runs WHERE scan_run_id IS NULL ORDER BY id DESC LIMIT 1500"
            ).fetchall()
            legacy_rows = [_enrich_source_run_row(dict(r), source_meta) for r in raw_legacy]

    results: list[dict[str, Any]] = []
    for scan in decoded_scans:
        scan_id = int(scan["id"])
        src_items = sources_by_scan.get(scan_id, [])
        disabled_list = scan.get("disabled_sources") if isinstance(scan.get("disabled_sources"), list) else []
        results.append({
            **scan,
            "is_legacy": False,
            "legacy_key": None,
            "disabled_sources": disabled_list,
            "sources": src_items,
        })

    if legacy_rows and len(results) < safe_limit:
        # Group pre-upgrade source_runs chronologically (new group when gap > 120s or source repeats)
        ordered = list(reversed(legacy_rows))
        groups: list[dict[str, Any]] = []
        for item in ordered:
            ts = _parse_sqlite_ts(item.get("started_at"))
            s_name = item.get("source_name")
            if not groups:
                new_group = True
            else:
                prev = groups[-1]
                prev_ts = prev["_last_dt"]
                gap = abs((ts - prev_ts).total_seconds()) if (ts and prev_ts) else 9999
                new_group = gap > 120 or s_name in prev["_seen_sources"]
            if new_group:
                groups.append({
                    "_first_id": item["id"],
                    "_last_id": item["id"],
                    "_last_dt": ts,
                    "_seen_sources": {s_name},
                    "started_at": item.get("started_at"),
                    "completed_at": item.get("completed_at") or item.get("started_at"),
                    "sources": [item],
                })
            else:
                grp = groups[-1]
                grp["_last_id"] = item["id"]
                if ts:
                    grp["_last_dt"] = ts
                grp["_seen_sources"].add(s_name)
                grp["completed_at"] = item.get("completed_at") or item.get("started_at")
                grp["sources"].append(item)

        remaining = safe_limit - len(results)
        for grp in reversed(groups):
            if remaining <= 0:
                break
            src_items = grp["sources"]
            counts = summarize_source_rows(src_items, [])
            raw_total = sum(int(i.get("raw_found") or 0) for i in src_items)
            saved_total = sum(int(i.get("jobs_saved") or 0) for i in src_items)
            dur_total = sum(int(i.get("duration_ms") or 0) for i in src_items)
            status = compute_scan_status(
                counts["sources_attempted"],
                counts["sources_ok"],
                counts["sources_empty"],
                counts["sources_blocked"],
                counts["sources_failed"],
            )
            results.append({
                "id": None,
                "legacy_key": f"legacy-{grp['_first_id']}-{grp['_last_id']}",
                "is_legacy": True,
                "trigger_type": "legacy",
                "source_filter": src_items[0]["source_name"] if len(src_items) == 1 else "all",
                "candidate_id": None,
                "status": status,
                "target_roles": [],
                "target_locations": [],
                "disabled_sources": [],
                **counts,
                "raw_found": raw_total,
                "location_passed": None,
                "location_rejected": None,
                "deduplicated": saved_total,
                "duplicates_skipped": None,
                "ctc_rejected": None,
                "skill_rejected": None,
                "experience_rejected": None,
                "insufficient_jd": None,
                "eligible": None,
                "strong_matches": None,
                "duration_ms": dur_total,
                "error_message": None,
                "started_at": grp["started_at"],
                "completed_at": grp["completed_at"],
                "sources": src_items,
            })
            remaining -= 1

    # Sort combined list chronologically newest-first
    results.sort(key=lambda r: str(r.get("started_at") or ""), reverse=True)
    return results[:safe_limit]


def get_source_health_summary(
    lookback_rows: int = 2000,
    candidate_id: int | None = None,
) -> list[dict[str, Any]]:
    import time as _time
    from datetime import datetime as _dt, timezone as _tz
    from .portal_config import (
        build_remediation_hint,
        load_portals_config,
        resolve_portal_credentials,
        tier_display_label,
    )
    from .scan_logger import classify_source_outcome, extract_url_from_message
    from .telemetry import RunStatus, classify_legacy_status_to_granular

    portals_cfg_map = load_portals_config().portal_map()
    eff_cand_id = candidate_id
    if eff_cand_id is None:
        cand = get_candidate()
        eff_cand_id = int(cand["id"]) if cand else None
    scfg = get_search_config(candidate_id=eff_cand_id)
    user_enabled_set = set(str(s) for s in (scfg.get("enabled_sources") or []))

    with get_conn() as conn:
        src_rows = conn.execute("SELECT name, display_name, mode, enabled FROM job_sources ORDER BY id ASC").fetchall()
        sources = {r["name"]: dict(r) for r in src_rows}
        run_rows = conn.execute(
            "SELECT * FROM source_runs ORDER BY id DESC LIMIT ?",
            (max(100, min(int(lookback_rows or 2000), 10000)),),
        ).fetchall()
        cooldown_rows = conn.execute("SELECT * FROM portal_cooldowns").fetchall()
        cooldowns = {r["site_id"]: dict(r) for r in cooldown_rows}

    # Ensure every portal from infra portals.config.json is represented (including talent500/jooble)
    for pid, pcfg in portals_cfg_map.items():
        if pid not in sources:
            sources[pid] = {"name": pid, "display_name": pcfg.name, "mode": pcfg.tier, "enabled": 1}

    now_epoch = _time.time()
    agg: dict[str, dict[str, Any]] = {}
    for name, meta in sources.items():
        pcfg = portals_cfg_map.get(name)
        resolved = resolve_portal_credentials(eff_cand_id, name)
        tier = pcfg.tier if pcfg else ("tier2_browser" if "BROWSER" in str(meta.get("mode") or "") else "tier1_api")
        cd = cooldowns.get(name)
        cd_rem = max(0, int(float(cd["cooldown_until_epoch"]) - now_epoch)) if cd else 0
        cd_next_at = (
            _dt.fromtimestamp(float(cd["cooldown_until_epoch"]), tz=_tz.utc).isoformat()
            if cd and cd_rem > 0
            else None
        )
        # Strictly per-user toggle from search_configs.enabled_sources_json
        enabled = name in user_enabled_set
        init_status = (
            RunStatus.RATE_LIMITED_COOLDOWN.value
            if cd_rem > 0
            else (
                RunStatus.CONFIG_MISSING.value
                if (enabled and not resolved.configured)
                else (RunStatus.DISABLED.value if not enabled else None)
            )
        )
        agg[name] = {
            "source_name": name,
            "display_name": meta.get("display_name") or (pcfg.name if pcfg else name.replace("_", " ").title()),
            "mode": meta.get("mode") or "",
            "tier": tier,
            "tier_label": tier_display_label(tier),
            "use_remote_ctc_filter": bool(pcfg.use_remote_ctc_filter) if pcfg else False,
            "enabled": enabled,
            "integration_id": pcfg.integration_id if pcfg else None,
            "credential_source": resolved.source,
            "missing_fields": resolved.missing_fields,
            "missing_env_vars": resolved.missing_fields,
        "email_alert_guide": (
            pcfg.email_alert_guide.model_dump() if (pcfg and pcfg.email_alert_guide) else None
        ),
        "last_email_synced_at": None,
            "manual_url": pcfg.base_url if pcfg else "",
            "notes": pcfg.notes if pcfg else "",
            "total_runs": 0,
            "ok_runs": 0,
            "empty_runs": 0,
            "blocked_runs": 0,
            "failed_runs": 0,
            "total_jobs_found": 0,
            "total_duration_ms": 0,
            "last_jobs_found": None,
            "last_raw_found": None,
            "last_kept_count": None,
            "last_dupes_merged": 0,
            "last_filtered_count": 0,
            "last_kept_confirmed_ctc": 0,
            "last_kept_undisclosed_high_prob": 0,
            "last_dropped_reasons": {},
            "last_http_status": None,
            "last_error_code": "",
            "last_response_preview": "",
            "last_status": init_status,
            "granular_status": init_status or "OK_EMPTY_SOURCE",
            "last_outcome": "disabled" if not enabled else ("blocked" if (cd_rem > 0 or not resolved.configured) else "no_runs"),
            "last_error": None,
            "last_url": pcfg.base_url if pcfg else "",
            "last_run_at": None,
            "last_duration_ms": None,
            "cooldown_remaining_seconds": cd_rem,
            "next_eligible_run_at": cd_next_at,
            "remediation_hint": "",
            "has_runs": False,
        }

    for r in run_rows:
        item = _decode_row(r) or {}
        name = str(item.get("source_name") or "unknown")
        if name not in agg:
            continue
        entry = agg[name]
        found = int(item.get("raw_found") or item.get("jobs_found") or 0)
        outcome = classify_source_outcome(item.get("status"), found)
        if outcome == "disabled":
            continue
        entry["total_runs"] += 1
        entry["total_jobs_found"] += found
        entry["total_duration_ms"] += int(item.get("duration_ms") or 0)
        if outcome == "ok":
            entry["ok_runs"] += 1
        elif outcome == "empty":
            entry["empty_runs"] += 1
        elif outcome == "blocked":
            entry["blocked_runs"] += 1
        elif outcome == "failed":
            entry["failed_runs"] += 1

        if entry["last_run_at"] is None:
            entry["has_runs"] = True
            kept_conf = int(item.get("kept_confirmed_ctc") or 0)
            kept_hp = int(item.get("kept_undisclosed_high_prob") or 0)
            dropped_cnt = int(item.get("dropped_count") or 0)
            has_pipe = (kept_conf + kept_hp + dropped_cnt) > 0
            dupes = int(item.get("duplicates_merged") or item.get("duplicates_skipped") or 0)
            kept_total = (kept_conf + kept_hp) if has_pipe else int(item.get("eligible") or item.get("jobs_saved") or 0)
            filtered_total = dropped_cnt if has_pipe else max(0, found - kept_total - dupes)
            granular = classify_legacy_status_to_granular(
                item.get("status"),
                raw_found=found,
                kept_count=kept_total if has_pipe else None,
                error_message=item.get("error_message"),
                http_status=item.get("http_status"),
                source_name=name,
            )
            if entry["cooldown_remaining_seconds"] > 0:
                granular = RunStatus.RATE_LIMITED_COOLDOWN
            elif not entry["enabled"]:
                granular = RunStatus.DISABLED
            elif entry["missing_fields"]:
                granular = RunStatus.CONFIG_MISSING

            entry["last_jobs_found"] = found
            entry["last_raw_found"] = found
            entry["last_kept_count"] = kept_total
            entry["last_dupes_merged"] = dupes
            entry["last_filtered_count"] = filtered_total
            entry["last_kept_confirmed_ctc"] = kept_conf
            entry["last_kept_undisclosed_high_prob"] = kept_hp
            entry["last_dropped_reasons"] = item.get("dropped_reasons") if isinstance(item.get("dropped_reasons"), dict) else {}
            entry["last_http_status"] = item.get("http_status")
            entry["last_error_code"] = item.get("error_code") or ""
            entry["last_response_preview"] = item.get("response_preview") or ""
            entry["last_status"] = str(item.get("status") or "").upper()
            entry["granular_status"] = granular.value
            entry["last_outcome"] = outcome
            entry["last_error"] = item.get("error_message")
            entry["last_url"] = item.get("url") or extract_url_from_message(item.get("error_message")) or entry["manual_url"]
            entry["last_run_at"] = item.get("started_at")
            entry["last_duration_ms"] = int(item.get("duration_ms") or 0)
            entry["next_eligible_run_at"] = entry["next_eligible_run_at"] or item.get("next_eligible_run_at")
            if entry["tier"] == "tier3_email" and granular.value in {
                RunStatus.HEALTHY.value,
                RunStatus.OK_EMPTY_SOURCE.value,
                RunStatus.OK_ALL_FILTERED.value,
            }:
                entry["last_email_synced_at"] = item.get("started_at")
            entry["remediation_hint"] = item.get("remediation_hint") or build_remediation_hint(
                name,
                granular.value,
                missing_fields=entry["missing_fields"],
                retry_after_seconds=entry["cooldown_remaining_seconds"] or None,
                tier=entry["tier"],
                integration_id=entry["integration_id"],
            )

    severity = {
        RunStatus.ERROR.value: 0,
        RunStatus.PARSE_SCHEMA_DRIFT.value: 1,
        RunStatus.WAF_CHALLENGE.value: 2,
        RunStatus.AUTH_REQUIRED.value: 3,
        RunStatus.CSR_EMPTY_SHELL.value: 4,
        RunStatus.RATE_LIMITED_COOLDOWN.value: 5,
        RunStatus.CONFIG_MISSING.value: 6,
        RunStatus.OK_ALL_FILTERED.value: 7,
        RunStatus.OK_EMPTY_SOURCE.value: 8,
        RunStatus.HEALTHY.value: 9,
        RunStatus.DISABLED.value: 10,
    }
    from .portal_config import build_dynamic_email_alert_guide

    user_scfg_for_guide = get_search_config(candidate_id=eff_cand_id)
    out: list[dict[str, Any]] = []
    for entry in agg.values():
        if entry["tier"] == "tier3_email":
            email_resolved = resolve_portal_credentials(eff_cand_id, entry["source_name"])
            imap_folder = str((email_resolved.config or {}).get("imap_folder") or "")
            base_steps = (
                entry["email_alert_guide"].get("steps", [])
                if isinstance(entry.get("email_alert_guide"), dict)
                else []
            )
            entry["email_alert_guide"] = build_dynamic_email_alert_guide(
                entry["source_name"],
                user_scfg_for_guide,
                imap_folder=imap_folder,
                configured=email_resolved.configured,
                last_email_synced_at=entry.get("last_email_synced_at"),
                base_steps=base_steps,
            )
        total = entry["total_runs"]
        avg_found = round(entry["total_jobs_found"] / total, 1) if total > 0 else 0.0
        avg_dur = int(entry["total_duration_ms"] / total) if total > 0 else 0
        if not entry["has_runs"]:
            if not entry["enabled"]:
                entry["granular_status"] = RunStatus.DISABLED.value
            elif entry["cooldown_remaining_seconds"] > 0:
                entry["granular_status"] = RunStatus.RATE_LIMITED_COOLDOWN.value
            elif entry["missing_fields"]:
                entry["granular_status"] = RunStatus.CONFIG_MISSING.value
            else:
                entry["granular_status"] = "NEVER_RUN"
            entry["remediation_hint"] = build_remediation_hint(
                entry["source_name"],
                entry["granular_status"],
                missing_fields=entry["missing_fields"],
                retry_after_seconds=entry["cooldown_remaining_seconds"] or None,
                tier=entry["tier"],
                integration_id=entry["integration_id"],
            )
        needs_attention = entry["enabled"] and entry["granular_status"] not in {
            RunStatus.HEALTHY.value,
            RunStatus.DISABLED.value,
            "NEVER_RUN",
        }
        out.append({
            **{k: v for k, v in entry.items() if k != "total_duration_ms"},
            "avg_jobs_found": avg_found,
            "avg_duration_ms": avg_dur,
            "needs_attention": needs_attention,
        })

    out.sort(key=lambda e: (severity.get(e["granular_status"], 9), e["display_name"].lower()))
    return out


# --- Matches ---

def get_match_state(candidate_id: int, job_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT eligible, score, decision, is_deleted FROM matches WHERE candidate_id=? AND job_id=?",
            (candidate_id, job_id),
        ).fetchone()
    return dict(row) if row else None


def upsert_match(candidate_id: int, job_id: int, result: dict[str, Any]) -> None:
    with get_conn() as conn:
        # If user explicitly marked this match as excluded/not_relevant or deleted, preserve exclusion
        existing = conn.execute("SELECT decision, is_deleted FROM matches WHERE candidate_id=? AND job_id=?", (candidate_id, job_id)).fetchone()
        if existing and (existing[0] == "not_relevant" or existing[1] == 1):
            return

        conn.execute(
            """
            INSERT INTO matches
            (candidate_id, job_id, eligible, score, decision, reasons_json, matched_skills_json, missing_skills_json, score_breakdown_json, intelligence_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(candidate_id, job_id) DO UPDATE SET
              eligible=excluded.eligible,
              score=excluded.score,
              decision=excluded.decision,
              reasons_json=excluded.reasons_json,
              matched_skills_json=excluded.matched_skills_json,
              missing_skills_json=excluded.missing_skills_json,
              score_breakdown_json=excluded.score_breakdown_json,
              intelligence_json=excluded.intelligence_json,
              evaluated_at=CURRENT_TIMESTAMP
            """,
            (
                candidate_id,
                job_id,
                1 if result["eligible"] else 0,
                result["score"],
                result["decision"],
                json.dumps(result.get("reasons", [])),
                json.dumps(result.get("matched_skills", [])),
                json.dumps(result.get("missing_skills", [])),
                json.dumps(result.get("score_breakdown", {})),
                json.dumps(result.get("intelligence", {})),
            ),
        )


def exclude_match(candidate_id: int, job_id: int, reason: str = "No longer exists / Not relevant") -> None:
    """Exclude a match so it is omitted from eligible matches for this candidate."""
    with get_conn() as conn:
        row = conn.execute("SELECT id, reasons_json FROM matches WHERE candidate_id=? AND job_id=?", (candidate_id, job_id)).fetchone()
        reasons = [reason]
        if row:
            try:
                existing = json.loads(row[1]) if row[1] else []
                if isinstance(existing, list):
                    reasons = [r for r in existing if r != reason] + [reason]
            except Exception:
                pass
            conn.execute(
                """
                UPDATE matches
                SET eligible=0,
                    decision='not_relevant',
                    reasons_json=?,
                    is_deleted=1,
                    evaluated_at=CURRENT_TIMESTAMP
                WHERE candidate_id=? AND job_id=?
                """,
                (json.dumps(reasons), candidate_id, job_id),
            )
        else:
            conn.execute(
                """
                INSERT INTO matches (candidate_id, job_id, eligible, score, decision, reasons_json, is_deleted)
                VALUES (?, ?, 0, 0, 'not_relevant', ?, 1)
                """,
                (candidate_id, job_id, json.dumps(reasons)),
            )
        # Also update any unsubmitted applications
        conn.execute(
            """
            UPDATE applications
            SET status='closed',
                notes=CASE WHEN notes IS NULL OR notes='' THEN 'Excluded: No longer exists / Not relevant' ELSE notes || ' | Excluded: No longer exists / Not relevant' END,
                last_activity_at=CURRENT_TIMESTAMP
            WHERE candidate_id=? AND job_id=? AND is_deleted=0 AND status IN ('saved', 'discovered', 'eligible')
            """,
            (candidate_id, job_id),
        )


def restore_match(candidate_id: int, job_id: int) -> dict[str, Any]:
    """Restore a previously excluded match and re-evaluate eligibility."""
    cand = get_candidate(candidate_id)
    job = get_job(job_id)
    if not cand or not job:
        with get_conn() as conn:
            conn.execute("UPDATE matches SET is_deleted=0, eligible=1, decision='eligible' WHERE candidate_id=? AND job_id=?", (candidate_id, job_id))
        return {}

    from .matching import evaluate_match

    config = get_search_config(candidate_id=candidate_id)
    cand_dict = dict(cand)
    min_sal = config.get("min_salary")
    cand_dict["min_salary"] = float(min_sal) if min_sal is not None and str(min_sal).strip() != "" and float(min_sal) > 0 else None
    cand_dict["strict_ctc_filter"] = bool(config.get("strict_ctc_filter", True))

    result = evaluate_match(
        cand_dict,
        dict(job),
        require_experience=config.get("require_experience", False),
        min_skill_match=int(config.get("min_skill_match", 1)),
        min_salary=cand_dict["min_salary"],
        strict_ctc=cand_dict["strict_ctc_filter"],
        search_config=config,
    )
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE matches
            SET eligible=?,
                score=?,
                decision=?,
                reasons_json=?,
                matched_skills_json=?,
                missing_skills_json=?,
                score_breakdown_json=?,
                is_deleted=0,
                evaluated_at=CURRENT_TIMESTAMP
            WHERE candidate_id=? AND job_id=?
            """,
            (
                1 if result["eligible"] else 0,
                result["score"],
                result["decision"],
                json.dumps(result.get("reasons", [])),
                json.dumps(result.get("matched_skills", [])),
                json.dumps(result.get("missing_skills", [])),
                json.dumps(result.get("score_breakdown", {})),
                candidate_id,
                job_id,
            ),
        )
    return result


def list_excluded_matches(
    candidate_id: int | None = None,
    max_age_days: int | None = None,
) -> list[dict[str, Any]]:
    """List matches that have been excluded or marked not relevant."""
    cand_id = candidate_id
    if cand_id is None:
        cand = get_candidate()
        cand_id = int(cand["id"]) if cand else 1

    with get_conn() as conn:
        query = """
            SELECT m.*, j.title, j.company, j.location, j.work_mode, j.employment_type,
                   j.url, j.application_url, j.source, j.posted_at,
                   j.created_at as job_created_at, j.fetched_at as job_fetched_at, j.last_checked_at as job_last_checked_at,
                   j.experience_text, j.jd_status, j.description, j.salary,
                   j.availability_status, j.closed_reason,
                   a.status as application_status, a.applied_at, a.notes, a.next_followup_date
            FROM matches m
            JOIN jobs j ON j.id=m.job_id
            LEFT JOIN applications a ON a.job_id=j.id AND (a.candidate_id=m.candidate_id OR a.candidate_id IS NULL) AND a.is_deleted=0
            WHERE m.candidate_id=? AND (m.decision='not_relevant' OR m.is_deleted=1)
            ORDER BY m.evaluated_at DESC
        """
        rows = conn.execute(query, (cand_id,)).fetchall()
    items = [_decode_row(r) for r in rows if r is not None]  # type: ignore
    if max_age_days is not None and max_age_days > 0:
        from datetime import datetime, timezone
        from .job_intelligence import is_within_max_job_age

        now = datetime.now(timezone.utc)
        items = [m for m in items if is_within_max_job_age(m, max_age_days, now=now)]
    return items


def list_matches(
    candidate_id: int | None = None,
    eligible_only: bool | None = None,
    include_description: bool = True,
    max_age_days: int | None = None,
) -> list[dict[str, Any]]:
    cand_id = candidate_id
    if cand_id is None:
        cand = get_candidate()
        cand_id = int(cand["id"]) if cand else 1

    desc_col = "j.description," if include_description else "SUBSTR(j.description, 1, 320) AS description_snippet,"
    with get_conn() as conn:
        query = f"""
            SELECT m.*, j.title, j.company, j.location, j.work_mode, j.employment_type,
                   j.url, j.application_url, j.source, j.posted_at,
                   j.created_at as job_created_at, j.fetched_at as job_fetched_at, j.last_checked_at as job_last_checked_at,
                   j.experience_text, j.jd_status, {desc_col} j.salary,
                   j.availability_status, j.closed_reason,
                   j.simhash, j.ats_vendor, j.via_channel, j.employer_confirmed, j.repost_count, j.cross_listed_count,
                   CASE
                       WHEN json_valid(j.raw_json) AND (
                           COALESCE(json_extract(j.raw_json, '$.browser_import'), 0) = 1
                           OR COALESCE(json_extract(j.raw_json, '$.text_import'), 0) = 1
                           OR COALESCE(json_extract(j.raw_json, '$.manual_paste'), 0) = 1
                       ) THEN 1 ELSE 0
                   END AS is_imported_job,
                   a.status as application_status, a.applied_at, a.notes, a.next_followup_date, a.via, a.blocker_reason
            FROM matches m
            JOIN jobs j ON j.id=m.job_id
            LEFT JOIN applications a ON a.job_id=j.id AND (a.candidate_id=m.candidate_id OR a.candidate_id IS NULL) AND a.is_deleted=0
            WHERE m.is_deleted=0 AND m.candidate_id=?
        """
        params: list[Any] = [cand_id]
        if eligible_only is True:
            query += " AND m.eligible=1 AND COALESCE(j.availability_status, 'open') != 'closed'"
        elif eligible_only is False:
            query += " AND m.eligible=0"
        query += " ORDER BY m.eligible DESC, m.score DESC, COALESCE(j.posted_at, j.created_at) DESC"
        rows = conn.execute(query, params).fetchall()
    items = [_decode_row(r) for r in rows if r is not None]  # type: ignore
    if max_age_days is not None and max_age_days > 0:
        from datetime import datetime, timezone
        from .job_intelligence import is_within_max_job_age

        now = datetime.now(timezone.utc)
        items = [m for m in items if is_within_max_job_age(m, max_age_days, now=now)]
    return items


# --- Applications ---

def _resolve_active_candidate_id(candidate_id: int | None) -> int:
    if candidate_id is not None:
        return int(candidate_id)
    cand = get_candidate()
    return int(cand["id"]) if cand else 1


def _normalize_nullable_date(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


_APP_TEXT_FIELDS = (
    "notes",
    "resume_variant",
    "outreach_message",
    "cover_letter",
    "recruiter_name",
    "recruiter_contact",
    "referral",
    "via",
    "blocker_reason",
    "resume_version",
)
_APP_NULLABLE_DATE_FIELDS = ("applied_at", "next_followup_date")
_STALE_SWEEP_NOTE_PREFIX = "[System: Stale Sweep]"


def _apply_application_partial_update(
    conn: sqlite3.Connection,
    old_dict: dict[str, Any],
    data: dict[str, Any],
    now_iso: str,
    *,
    is_restore: bool = False,
) -> None:
    app_id = int(old_dict["id"])
    updates: list[str] = []
    params: list[Any] = []

    effective_status = (old_dict.get("status") or "saved").strip().lower() or "saved"
    if "status" in data:
        raw_status = data["status"]
        if raw_status is None or not str(raw_status).strip():
            raise ValueError("Application status cannot be null or empty.")
        effective_status = str(raw_status).strip().lower()
        updates.append("status=?")
        params.append(effective_status)

    effective_notes = old_dict.get("notes") or ""
    for field in _APP_TEXT_FIELDS:
        if field in data:
            raw_val = data[field]
            val = "" if raw_val is None else str(raw_val)
            updates.append(f"{field}=?")
            params.append(val)
            if field == "notes":
                effective_notes = val

    if "screening_answers" in data:
        raw_sa = data["screening_answers"]
        sa_val = {} if raw_sa is None else raw_sa
        updates.append("screening_answers_json=?")
        params.append(json.dumps(sa_val))

    if "score_at_apply" in data:
        updates.append("score_at_apply=?")
        params.append(data["score_at_apply"])

    effective_followup = old_dict.get("next_followup_date")
    if "next_followup_date" in data:
        effective_followup = _normalize_nullable_date(data["next_followup_date"])
        updates.append("next_followup_date=?")
        params.append(effective_followup)

    old_status_norm = (old_dict.get("status") or "saved").strip().lower() or "saved"
    transitioned_to_applied = ("status" in data) and (old_status_norm != "applied") and (effective_status == "applied")

    if "applied_at" in data:
        new_applied_at = _normalize_nullable_date(data["applied_at"])
        updates.append("applied_at=?")
        params.append(new_applied_at)
    elif not is_restore and transitioned_to_applied and not old_dict.get("applied_at"):
        # Auto-set applied_at only on a genuine transition into 'applied' (never on same-status edits or restores).
        updates.append("applied_at=?")
        params.append(now_iso)

    if is_restore:
        updates.append("is_deleted=0")
        updates.append("deleted_at=NULL")

    if updates:
        updates.append("last_activity_at=CURRENT_TIMESTAMP")
        updates.append("updated_at=CURRENT_TIMESTAMP")
        params.append(app_id)
        conn.execute(
            f"UPDATE applications SET {', '.join(updates)} WHERE id=?",
            params,
        )

    if is_restore:
        conn.execute(
            "INSERT INTO application_events (application_id, event_type, description) VALUES (?, ?, ?)",
            (app_id, "restored", f"Application restored with status '{effective_status}'"),
        )
    if "status" in data and old_dict.get("status") != effective_status:
        conn.execute(
            "INSERT INTO application_events (application_id, event_type, description) VALUES (?, ?, ?)",
            (app_id, "status_change", f"Status changed from {old_dict.get('status')} to {effective_status}"),
        )
    if "next_followup_date" in data and old_dict.get("next_followup_date") != effective_followup:
        if effective_followup:
            conn.execute(
                "INSERT INTO application_events (application_id, event_type, description) VALUES (?, ?, ?)",
                (app_id, "followup_scheduled", f"Follow-up set to {effective_followup}"),
            )
        elif old_dict.get("next_followup_date"):
            conn.execute(
                "INSERT INTO application_events (application_id, event_type, description) VALUES (?, ?, ?)",
                (app_id, "followup_cleared", "Follow-up date cleared"),
            )
    if "notes" in data and (old_dict.get("notes") or "") != effective_notes:
        conn.execute(
            "INSERT INTO application_events (application_id, event_type, description) VALUES (?, ?, ?)",
            (app_id, "note_updated", "Application notes updated"),
        )


def upsert_application(
    job_id: int,
    data: dict[str, Any],
    candidate_id: int | None = None,
    *,
    allow_restore: bool = False,
) -> str:
    """Create a new application, partially update an active one, or explicitly restore a soft-deleted one."""
    from datetime import datetime, timezone

    cand_id = _resolve_active_candidate_id(candidate_id)
    now_iso = datetime.now(timezone.utc).isoformat()

    with get_write_conn() as conn:
        old_active = conn.execute(
            "SELECT * FROM applications WHERE candidate_id=? AND job_id=? AND is_deleted=0",
            (cand_id, job_id),
        ).fetchone()

        if old_active:
            _apply_application_partial_update(conn, dict(old_active), data, now_iso, is_restore=False)
            return "updated"

        existing_deleted = conn.execute(
            "SELECT * FROM applications WHERE candidate_id=? AND job_id=? AND is_deleted=1",
            (cand_id, job_id),
        ).fetchone()
        if existing_deleted:
            if not allow_restore:
                logger.info(
                    "Skipping automatic revival of soft-deleted application id=%s (candidate_id=%s, job_id=%s)",
                    existing_deleted["id"],
                    cand_id,
                    job_id,
                )
                return "skipped_deleted"
            _apply_application_partial_update(conn, dict(existing_deleted), data, now_iso, is_restore=True)
            return "restored"

        # Genuinely new application creation path
        raw_create_status = data.get("status")
        status = (
            str(raw_create_status).strip().lower()
            if raw_create_status is not None and str(raw_create_status).strip()
            else "saved"
        )
        if "applied_at" in data:
            applied_at = _normalize_nullable_date(data["applied_at"])
        elif status == "applied":
            applied_at = now_iso
        else:
            applied_at = None

        next_followup_date = _normalize_nullable_date(data.get("next_followup_date")) if "next_followup_date" in data else None
        score_at_apply = data.get("score_at_apply")
        if score_at_apply is None and "score_at_apply" not in data:
            m_row = conn.execute(
                "SELECT score FROM matches WHERE candidate_id=? AND job_id=? AND is_deleted=0",
                (cand_id, job_id),
            ).fetchone()
            if m_row:
                score_at_apply = float(m_row["score"])

        notes = "" if data.get("notes") is None else str(data.get("notes", ""))
        resume_variant = "" if data.get("resume_variant") is None else str(data.get("resume_variant", ""))
        outreach_message = "" if data.get("outreach_message") is None else str(data.get("outreach_message", ""))
        cover_letter = "" if data.get("cover_letter") is None else str(data.get("cover_letter", ""))
        screening_answers = {} if data.get("screening_answers") is None else data.get("screening_answers", {})
        recruiter_name = "" if data.get("recruiter_name") is None else str(data.get("recruiter_name", ""))
        recruiter_contact = "" if data.get("recruiter_contact") is None else str(data.get("recruiter_contact", ""))
        referral = "" if data.get("referral") is None else str(data.get("referral", ""))
        via = "" if data.get("via") is None else str(data.get("via", ""))
        blocker_reason = "" if data.get("blocker_reason") is None else str(data.get("blocker_reason", ""))
        resume_version = "v1" if "resume_version" not in data else ("" if data["resume_version"] is None else str(data["resume_version"]))

        cursor = conn.execute(
            """
            INSERT INTO applications (
                candidate_id, job_id, status, notes, resume_variant, outreach_message, cover_letter,
                screening_answers_json, recruiter_name, recruiter_contact, referral,
                via, blocker_reason, score_at_apply,
                resume_version, applied_at, next_followup_date, last_activity_at, is_deleted
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, 0)
            """,
            (
                cand_id, job_id, status, notes, resume_variant, outreach_message, cover_letter,
                json.dumps(screening_answers), recruiter_name, recruiter_contact, referral,
                via, blocker_reason, score_at_apply, resume_version, applied_at, next_followup_date,
            ),
        )
        app_id = int(cursor.lastrowid)

        conn.execute(
            "INSERT INTO application_events (application_id, event_type, description) VALUES (?, ?, ?)",
            (app_id, "created", f"Application created with status '{status}'"),
        )
        if next_followup_date:
            conn.execute(
                "INSERT INTO application_events (application_id, event_type, description) VALUES (?, ?, ?)",
                (app_id, "followup_scheduled", f"Follow-up set to {next_followup_date}"),
            )
        return "created"


def mark_application_stale(job_id: int, days_quiet: int, candidate_id: int | None = None) -> bool:
    """Atomically mark an open application as no_response without overwriting user notes or tracker fields."""
    cand_id = _resolve_active_candidate_id(candidate_id)
    stale_line = f"{_STALE_SWEEP_NOTE_PREFIX} Batch resolved as quiet for {days_quiet} days"

    with get_write_conn() as conn:
        row = conn.execute(
            "SELECT id, status, notes FROM applications WHERE candidate_id=? AND job_id=? AND is_deleted=0",
            (cand_id, job_id),
        ).fetchone()
        if not row:
            return False
        current_status = (row["status"] or "").lower()
        if current_status == "no_response":
            return False

        app_id = int(row["id"])
        existing_notes = row["notes"] or ""
        already_annotated = (
            _STALE_SWEEP_NOTE_PREFIX in existing_notes
            or "Batch resolved as quiet for" in existing_notes
        )
        if already_annotated:
            new_notes = existing_notes
        elif existing_notes.strip():
            new_notes = f"{existing_notes}\n{stale_line}"
        else:
            new_notes = stale_line

        conn.execute(
            """
            UPDATE applications
            SET status='no_response',
                notes=?,
                last_activity_at=CURRENT_TIMESTAMP,
                updated_at=CURRENT_TIMESTAMP
            WHERE id=?
            """,
            (new_notes, app_id),
        )
        conn.execute(
            "INSERT INTO application_events (application_id, event_type, description) VALUES (?, ?, ?)",
            (app_id, "status_change", f"Status changed from {row['status']} to no_response"),
        )
        return True


def list_applications(candidate_id: int | None = None) -> list[dict[str, Any]]:
    cand_id = _resolve_active_candidate_id(candidate_id)
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT a.*, j.title, j.company, j.location, j.url, j.application_url, j.source, j.posted_at,
                   j.salary, j.experience_text,
                   j.created_at as job_created_at, j.fetched_at as job_fetched_at, j.last_checked_at as job_last_checked_at,
                   m.score as match_score
            FROM applications a
            JOIN jobs j ON j.id=a.job_id
            LEFT JOIN matches m ON m.job_id=j.id AND (m.candidate_id=a.candidate_id OR m.candidate_id=?) AND m.is_deleted=0
            WHERE a.is_deleted=0 AND (a.candidate_id=? OR a.candidate_id IS NULL)
            ORDER BY a.last_activity_at DESC
            """,
            (cand_id, cand_id),
        ).fetchall()
    return [_decode_row(r) for r in rows if r is not None]  # type: ignore


def soft_delete_application(job_id: int, candidate_id: int | None = None) -> bool:
    """Soft-delete an application strictly by (candidate_id, job_id)."""
    cand_id = _resolve_active_candidate_id(candidate_id)
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE applications
            SET is_deleted=1, deleted_at=CURRENT_TIMESTAMP
            WHERE job_id=? AND candidate_id=? AND is_deleted=0
            """,
            (job_id, cand_id),
        )
        return bool(cur.rowcount)


def soft_delete_application_by_id(application_id: int, candidate_id: int | None = None) -> bool:
    """Soft-delete an application strictly by (candidate_id, application.id)."""
    cand_id = _resolve_active_candidate_id(candidate_id)
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE applications
            SET is_deleted=1, deleted_at=CURRENT_TIMESTAMP
            WHERE id=? AND candidate_id=? AND is_deleted=0
            """,
            (application_id, cand_id),
        )
        return bool(cur.rowcount)


def get_application_by_id(application_id: int, candidate_id: int | None = None) -> dict[str, Any] | None:
    """Fetch an active application strictly by (candidate_id, application.id)."""
    cand_id = _resolve_active_candidate_id(candidate_id)
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT a.*, j.title, j.company, j.location, j.url, j.application_url, j.source, j.posted_at,
                   j.created_at as job_created_at, j.fetched_at as job_fetched_at, j.last_checked_at as job_last_checked_at,
                   j.description, m.score as match_score, m.matched_skills_json, m.missing_skills_json
            FROM applications a
            JOIN jobs j ON j.id=a.job_id
            LEFT JOIN matches m ON m.job_id=a.job_id AND m.candidate_id=a.candidate_id AND m.is_deleted=0
            WHERE a.id=? AND a.candidate_id=? AND a.is_deleted=0
            """,
            (application_id, cand_id),
        ).fetchone()
    return _decode_row(row) if row else None


def get_application_by_job(job_id: int, candidate_id: int | None = None) -> dict[str, Any] | None:
    """Fetch an active application strictly by (candidate_id, job_id)."""
    cand_id = _resolve_active_candidate_id(candidate_id)
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT a.*, j.title, j.company, j.location, j.url, j.application_url, j.source, j.posted_at,
                   j.created_at as job_created_at, j.fetched_at as job_fetched_at, j.last_checked_at as job_last_checked_at,
                   j.description, m.score as match_score, m.matched_skills_json, m.missing_skills_json
            FROM applications a
            JOIN jobs j ON j.id=a.job_id
            LEFT JOIN matches m ON m.job_id=a.job_id AND m.candidate_id=a.candidate_id AND m.is_deleted=0
            WHERE a.job_id=? AND a.candidate_id=? AND a.is_deleted=0
            """,
            (job_id, cand_id),
        ).fetchone()
    return _decode_row(row) if row else None


def get_application(application_id: int, candidate_id: int | None = None) -> dict[str, Any] | None:
    """Fetch an active application strictly by application ID for the active candidate."""
    return get_application_by_id(application_id, candidate_id=candidate_id)


def get_application_events(application_id: int, candidate_id: int | None = None) -> list[dict[str, Any]]:
    """Fetch event history strictly by (candidate_id, application_id) for non-deleted applications."""
    cand_id = _resolve_active_candidate_id(candidate_id)
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT e.*, a.job_id, j.title, j.company
            FROM application_events e
            JOIN applications a ON a.id = e.application_id
            JOIN jobs j ON j.id = a.job_id
            WHERE e.application_id=? AND a.candidate_id=? AND a.is_deleted=0
            ORDER BY e.created_at ASC, e.id ASC
            """,
            (application_id, cand_id),
        ).fetchall()
    return [_decode_row(r) for r in rows if r is not None]  # type: ignore


def get_application_events_by_job(job_id: int, candidate_id: int | None = None) -> list[dict[str, Any]]:
    """Fetch event history strictly by (candidate_id, job_id) for non-deleted applications."""
    cand_id = _resolve_active_candidate_id(candidate_id)
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT e.*, a.job_id, j.title, j.company
            FROM application_events e
            JOIN applications a ON a.id = e.application_id
            JOIN jobs j ON j.id = a.job_id
            WHERE a.job_id=? AND a.candidate_id=? AND a.is_deleted=0
            ORDER BY e.created_at ASC, e.id ASC
            """,
            (job_id, cand_id),
        ).fetchall()
    return [_decode_row(r) for r in rows if r is not None]  # type: ignore


def list_recent_application_events(limit: int = 20, *, candidate_id: int) -> list[dict[str, Any]]:
    """Fetch recent events strictly scoped to candidate_id and non-deleted applications."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT e.*, a.job_id, a.status as current_status, j.title, j.company
            FROM application_events e
            JOIN applications a ON a.id = e.application_id
            JOIN jobs j ON j.id = a.job_id
            WHERE a.is_deleted=0 AND a.candidate_id=?
            ORDER BY e.created_at DESC, e.id DESC
            LIMIT ?
            """,
            (int(candidate_id), limit),
        ).fetchall()
    return [_decode_row(r) for r in rows if r is not None]  # type: ignore


# --- Notifications ---

def add_notification(title: str, message: str, type_: str = "info", job_id: int | None = None, app_id: int | None = None, candidate_id: int | None = None) -> int:
    with get_conn() as conn:
        cursor = conn.execute(
            "INSERT INTO notifications (title, message, type, job_id, application_id, candidate_id, is_deleted) VALUES (?, ?, ?, ?, ?, ?, 0)",
            (title, message, type_, job_id, app_id, candidate_id),
        )
        return int(cursor.lastrowid)


def list_notifications(unread_only: bool = False, limit: int = 50, candidate_id: int | None = None) -> list[dict[str, Any]]:
    with get_conn() as conn:
        query = "SELECT * FROM notifications WHERE is_deleted=0"
        params: list[Any] = []
        if candidate_id:
            query += " AND (candidate_id=? OR candidate_id IS NULL)"
            params.append(candidate_id)
        if unread_only:
            query += " AND read=0"
        query += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def mark_notification_read(notification_id: int) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE notifications SET read=1 WHERE id=?", (notification_id,))


def mark_all_notifications_read(candidate_id: int | None = None) -> None:
    with get_conn() as conn:
        if candidate_id:
            conn.execute("UPDATE notifications SET read=1 WHERE is_deleted=0 AND (candidate_id=? OR candidate_id IS NULL)", (candidate_id,))
        else:
            conn.execute("UPDATE notifications SET read=1 WHERE is_deleted=0")


def delete_notification(notification_id: int) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM notifications WHERE id=?", (notification_id,))


def clear_all_notifications(candidate_id: int | None = None) -> None:
    with get_conn() as conn:
        if candidate_id:
            conn.execute(
                "DELETE FROM notifications WHERE candidate_id=? OR candidate_id IS NULL",
                (candidate_id,),
            )
        else:
            conn.execute("DELETE FROM notifications")


# --- Tailored Resumes ---

def save_tailored_resume(job_id: int, candidate_id: int, text: str, matched_skills: list[str]) -> int:
    with get_conn() as conn:
        conn.execute("UPDATE tailored_resumes SET is_deleted=1, deleted_at=CURRENT_TIMESTAMP WHERE job_id=? AND candidate_id=?", (job_id, candidate_id))
        cursor = conn.execute(
            """
            INSERT INTO tailored_resumes (job_id, candidate_id, tailored_text, matched_skills_highlighted_json, is_deleted)
            VALUES (?, ?, ?, ?, 0)
            """,
            (job_id, candidate_id, text, json.dumps(matched_skills)),
        )
        return int(cursor.lastrowid)


def get_tailored_resume(job_id: int, candidate_id: int | None = None) -> dict[str, Any] | None:
    cand_id = candidate_id
    if cand_id is None:
        cand = get_candidate()
        cand_id = int(cand["id"]) if cand else 1
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM tailored_resumes WHERE job_id=? AND candidate_id=? AND is_deleted=0 ORDER BY id DESC LIMIT 1",
            (job_id, cand_id),
        ).fetchone()
        if not row and candidate_id is None:
            row = conn.execute(
                "SELECT * FROM tailored_resumes WHERE job_id=? AND is_deleted=0 ORDER BY id DESC LIMIT 1",
                (job_id,),
            ).fetchone()
    return _decode_row(row)


# --- LLM Cache ---

def get_llm_cache(cache_key: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT cache_key, task, jd_hash, profile_hash, provider, model, response_json, created_at "
            "FROM llm_cache WHERE cache_key=?",
            (cache_key,),
        ).fetchone()
    if not row:
        return None
    try:
        data = json.loads(row["response_json"])
    except Exception:
        return None
    return {
        "cache_key": row["cache_key"],
        "task": row["task"],
        "jd_hash": row["jd_hash"],
        "profile_hash": row["profile_hash"],
        "provider": row["provider"],
        "model": row["model"],
        "data": data,
        "created_at": row["created_at"],
    }


def set_llm_cache(
    cache_key: str,
    task: str,
    jd_hash: str,
    profile_hash: str,
    provider: str,
    model: str,
    response_data: Any,
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO llm_cache (
                cache_key, task, jd_hash, profile_hash, provider, model, response_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """,
            (cache_key, task, jd_hash, profile_hash, provider, model, json.dumps(response_data)),
        )


def count_llm_cache() -> int:
    with get_conn() as conn:
        row = conn.execute("SELECT COUNT(*) FROM llm_cache").fetchone()
    return int(row[0]) if row else 0

