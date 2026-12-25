from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Load .env without overriding explicitly exported shell/test environment variables.
load_dotenv(PROJECT_ROOT / ".env", override=False)


def _as_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _as_int(value: str | None, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(value)) if value is not None else default
    except (ValueError, TypeError):
        return default


def _as_float(value: str | None, default: float, minimum: float = 1.0) -> float:
    try:
        return max(minimum, float(value)) if value is not None else default
    except (ValueError, TypeError):
        return default


def resolve_db_path(raw_path: str | None = None) -> str:
    """Resolve DB path reliably relative to PROJECT_ROOT so cwd changes never create stray DBs."""
    configured = (raw_path if raw_path is not None else os.getenv("JOB_AGENT_DB", "data/job_agent.db")).strip()
    if not configured:
        configured = "data/job_agent.db"
    if configured == ":memory:" or configured.startswith("file:"):
        return configured
    path = Path(configured)
    if path.is_absolute():
        return str(path)
    return str((PROJECT_ROOT / path).resolve())


@dataclass
class Settings:
    @property
    def db_path(self) -> str:
        return resolve_db_path()

    max_upload_mb: int = int(os.getenv("JOB_AGENT_MAX_UPLOAD_MB", "10"))
    require_experience: bool = _as_bool(os.getenv("JOB_AGENT_REQUIRE_EXPERIENCE"), True)
    min_skill_match: int = int(os.getenv("JOB_AGENT_MIN_SKILL_MATCH", "1"))
    target_country: str = os.getenv("JOB_AGENT_TARGET_COUNTRY", "India")
    max_display_job_age_days: int = _as_int(os.getenv("MAX_DISPLAY_JOB_AGE_DAYS"), 60, minimum=0)

    # Scheduler
    search_interval_minutes: int = _as_int(os.getenv("SEARCH_INTERVAL_MINUTES"), 180, minimum=15)
    scheduler_startup_delay_seconds: int = _as_int(os.getenv("SCHEDULER_STARTUP_DELAY_SECONDS"), 60, minimum=5)

    # Zero-Paid-Cost LLM Integration (Gemini Free Tier + Local Ollama Fallback)
    # Supported providers: 'gemini_free', 'ollama', 'disabled'.
    # Legacy 'gemini' maps to 'gemini_free'. Paid OpenAI API is intentionally blocked.
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    llm_provider: str = os.getenv("LLM_PROVIDER", "disabled")
    gemini_model: str = os.getenv("GEMINI_MODEL", os.getenv("LLM_MODEL", "") or "gemini-helium")
    gemini_thinking_level: str = os.getenv("GEMINI_THINKING_LEVEL", "HIGH")
    gemini_extraction_thinking_level: str = os.getenv("GEMINI_EXTRACTION_THINKING_LEVEL", "LOW")
    gemini_timeout_seconds: float = _as_float(os.getenv("GEMINI_TIMEOUT_SECONDS"), 45.0)
    gemini_cooldown_seconds: int = _as_int(os.getenv("GEMINI_COOLDOWN_SECONDS"), 900, minimum=30)

    # Local Ollama (default target: MacBook Air M4 16 GB RAM)
    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "qwen3.5:9b-q4_K_M")
    ollama_fallback_enabled: bool = _as_bool(os.getenv("OLLAMA_FALLBACK_ENABLED"), True)
    ollama_num_ctx: int = _as_int(os.getenv("OLLAMA_NUM_CTX"), 12288, minimum=2048)
    ollama_concurrency: int = _as_int(os.getenv("OLLAMA_CONCURRENCY"), 1, minimum=1)
    ollama_timeout_seconds: float = _as_float(os.getenv("OLLAMA_TIMEOUT_SECONDS"), 90.0)

    llm_cache_enabled: bool = _as_bool(os.getenv("LLM_CACHE_ENABLED"), True)
    llm_salary_estimation_enabled: bool = _as_bool(os.getenv("LLM_SALARY_ESTIMATION_ENABLED"), True)

    # Browser Automation (Optional Playwright / Patchright)
    browser_automation_enabled: bool = _as_bool(os.getenv("BROWSER_AUTOMATION_ENABLED"), False)

    # Scraper Observability & Declarative Config
    debug_scraper: bool = _as_bool(os.getenv("DEBUG_SCRAPER"), False)
    portals_config_path: str = os.getenv("PORTALS_CONFIG_PATH", str(PROJECT_ROOT / "config" / "portals.config.json"))

    # Tier 3 Email-Alert Ingestion (Optional IMAP / Gmail OAuth)
    alert_email_imap_host: str = os.getenv("ALERT_EMAIL_IMAP_HOST", "")
    alert_email_imap_port: int = _as_int(os.getenv("ALERT_EMAIL_IMAP_PORT"), 993, minimum=1)
    alert_email_imap_user: str = os.getenv("ALERT_EMAIL_IMAP_USER", "")
    alert_email_imap_pass: str = os.getenv("ALERT_EMAIL_IMAP_PASS", "")
    alert_email_folder: str = os.getenv("ALERT_EMAIL_FOLDER", "INBOX")
    gmail_oauth_credentials_json: str = os.getenv("GMAIL_OAUTH_CREDENTIALS_JSON", "")
    gmail_oauth_token_json: str = os.getenv("GMAIL_OAUTH_TOKEN_JSON", "")

    # Optional Search & Aggregator API Keys (Phase 2)
    jooble_api_key: str = os.getenv("JOOBLE_API_KEY", "")
    adzuna_app_id: str = os.getenv("ADZUNA_APP_ID", "")
    adzuna_app_key: str = os.getenv("ADZUNA_APP_KEY", "")
    serper_api_key: str = os.getenv("SERPER_API_KEY", "")
    brave_search_api_key: str = os.getenv("BRAVE_SEARCH_API_KEY", "")
    google_cse_api_key: str = os.getenv("GOOGLE_CSE_API_KEY", "")
    google_cse_cx: str = os.getenv("GOOGLE_CSE_CX", "")
    searxng_base_url: str = os.getenv("SEARXNG_BASE_URL", "")

    # Sources Enabled
    source_naukri_enabled: bool = _as_bool(os.getenv("SOURCE_NAUKRI_ENABLED"), True)
    source_linkedin_enabled: bool = _as_bool(os.getenv("SOURCE_LINKEDIN_ENABLED"), True)
    source_indeed_enabled: bool = _as_bool(os.getenv("SOURCE_INDEED_ENABLED"), True)
    source_career_pages_enabled: bool = _as_bool(os.getenv("SOURCE_CAREER_PAGES_ENABLED"), True)
    source_feeds_enabled: bool = _as_bool(os.getenv("SOURCE_FEEDS_ENABLED"), True)

    # Notifications
    notifications_enabled: bool = _as_bool(os.getenv("NOTIFICATIONS_ENABLED"), False)


settings = Settings()
