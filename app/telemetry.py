from __future__ import annotations

import json
import logging
import os
import re
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from .config import settings
from .portal_config import build_remediation_hint

logger = logging.getLogger("portal_telemetry")

_JSONL_LOCK = threading.Lock()
_JSONL_HANDLERS: dict[str, RotatingFileHandler] = {}

_SECRET_PATTERNS = [
    re.compile(r"(?i)(authorization|cookie|set-cookie|x-api-key|x-subscription-token)\s*[:=]\s*(?:bearer\s+|basic\s+)?[^\s;,&]+"),
    re.compile(r"(?i)(api[_-]?key|token|password|secret|key)=([^&\s\"']+)"),
]
_JOOBLE_KEY_URL_RE = re.compile(r"(?i)(https?://(?:[a-z0-9-]+\.)?jooble\.org/api/)([^/?#\s\"']+)")
_HTTPX_FILTER_INSTALLED = False


def redact_url_secrets(text: str | None) -> str:
    """Mask path-embedded API keys (e.g. Jooble `https://in.jooble.org/api/<key>` -> `.../api/***`)."""
    if not text:
        return ""
    return _JOOBLE_KEY_URL_RE.sub(r"\1***", str(text))


class _HttpxSecretRedactFilter(logging.Filter):
    """Prevents httpx INFO logs from printing path-embedded API keys like Jooble's `/api/<key>`."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.msg, str) and "jooble.org/api/" in record.msg.lower():
                record.msg = redact_url_secrets(record.msg)
            if record.args:
                if isinstance(record.args, tuple):
                    record.args = tuple(redact_url_secrets(str(a)) if "jooble.org/api/" in str(a).lower() else a for a in record.args)
                elif isinstance(record.args, dict):
                    record.args = {
                        k: redact_url_secrets(str(v)) if "jooble.org/api/" in str(v).lower() else v
                        for k, v in record.args.items()
                    }
        except Exception:
            pass
        return True


def ensure_httpx_secret_filter() -> None:
    global _HTTPX_FILTER_INSTALLED
    if _HTTPX_FILTER_INSTALLED:
        return
    logging.getLogger("httpx").addFilter(_HttpxSecretRedactFilter())
    _HTTPX_FILTER_INSTALLED = True

_ANSI = {
    "reset": "\033[0m",
    "green": "\033[32m",
    "yellow": "\033[33m",
    "orange": "\033[38;5;208m",
    "red": "\033[31m",
    "cyan": "\033[36m",
    "dim": "\033[90m",
    "bold": "\033[1m",
}


class RunStatus(str, Enum):
    HEALTHY = "HEALTHY"
    OK_ALL_FILTERED = "OK_ALL_FILTERED"
    OK_EMPTY_SOURCE = "OK_EMPTY_SOURCE"
    RATE_LIMITED_COOLDOWN = "RATE_LIMITED_COOLDOWN"
    WAF_CHALLENGE = "WAF_CHALLENGE"
    CSR_EMPTY_SHELL = "CSR_EMPTY_SHELL"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    PARSE_SCHEMA_DRIFT = "PARSE_SCHEMA_DRIFT"
    CONFIG_MISSING = "CONFIG_MISSING"
    DISABLED = "DISABLED"
    ERROR = "ERROR"


GRANULAR_STATUS_VALUES = frozenset(s.value for s in RunStatus)


def is_debug_scraper_enabled() -> bool:
    return os.getenv("DEBUG_SCRAPER", "").strip().lower() in {"1", "true", "yes", "on"}


def sanitize_preview(raw_text: str | None, limit: int = 500) -> str:
    """Strip credentials/secrets and collapse excessive whitespace, capped at `limit` chars."""
    if not raw_text:
        return ""
    cleaned = redact_url_secrets(str(raw_text))
    for pat in _SECRET_PATTERNS:
        cleaned = pat.sub(r"\1=[REDACTED]", cleaned)
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > limit:
        return cleaned[: limit - 3] + "..."
    return cleaned


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def classify_http_failure(
    http_status: int | None,
    body_text: str = "",
    final_url: str = "",
    error_message: str = "",
) -> tuple[RunStatus, str]:
    """
    Classify HTTP/message failures transparently into granular RunStatus + short error_code.
    Never lumps WAF, Cloudflare, CSR shells, auth walls, and 429 cooldowns together.
    """
    body_l = (body_text or "").lower()
    url_l = (final_url or "").lower()
    msg_l = (error_message or "").lower()
    combined = f"{msg_l} {body_l}"

    if http_status in (429, 999) or "cooldown active" in msg_l or "rate limit" in msg_l:
        return RunStatus.RATE_LIMITED_COOLDOWN, f"HTTP_{http_status}" if http_status else "RATE_LIMITED"

    if (
        "cloudflare" in combined
        or "turnstile" in combined
        or "akamai" in combined
        or "attention required" in body_l
        or "just a moment" in body_l
        or "bot protection" in msg_l
        or "verification/anti-bot" in msg_l
        or "/verify" in url_l
        or "verify - ambitionbox" in body_l
        or http_status == 406
    ):
        return RunStatus.WAF_CHALLENGE, f"WAF_{http_status}" if http_status else "WAF_CHALLENGE"

    if (
        http_status == 401
        or "/authwall" in url_l
        or "/uas/login" in url_l
        or "/checkpoint/" in url_l
        or "sign in to" in body_l
        or "requires user session" in msg_l
        or "requires candidate browser session" in msg_l
        or "login wall" in msg_l
        or "expired session" in msg_l
        or "client-side data requires user session" in msg_l
        or "auth_required" in msg_l
        or "invalid api key" in msg_l
    ):
        return RunStatus.AUTH_REQUIRED, f"AUTH_{http_status}" if http_status else "AUTH_REQUIRED"

    if http_status == 403:
        return RunStatus.WAF_CHALLENGE, "HTTP_403_FORBIDDEN"

    if (
        "client-side javascript" in msg_l
        or "client-side js" in msg_l
        or "client rendering" in msg_l
        or "browser session/js rendering" in msg_l
        or "cand - job search platform" in body_l
        or "__next_f" in body_l
        or ('id="root"' in body_l and len(re.sub(r"<[^>]+>", "", body_text or "").strip()) < 250)
        or ('id="__next"' in body_l and len(re.sub(r"<[^>]+>", "", body_text or "").strip()) < 250)
    ):
        return RunStatus.CSR_EMPTY_SHELL, f"CSR_SHELL_{http_status or 200}"

    if "schema drift" in msg_l or "expected fields missing" in msg_l or "jsondecodeerror" in msg_l:
        return RunStatus.PARSE_SCHEMA_DRIFT, "SCHEMA_DRIFT"

    if "config_missing" in msg_l or "api key not configured" in msg_l or "requires browser visit" in msg_l:
        if "requires browser visit" in msg_l and "search query prepared" in msg_l:
            return RunStatus.CONFIG_MISSING, "SEARCH_API_NOT_CONFIGURED"
        return RunStatus.CONFIG_MISSING, "CONFIG_MISSING"

    if "authentication active" in msg_l:
        return RunStatus.CSR_EMPTY_SHELL, "CSR_OR_AUTH"

    if http_status and http_status >= 500:
        return RunStatus.ERROR, f"HTTP_{http_status}"

    return RunStatus.ERROR, "FETCH_ERROR"


def classify_legacy_status_to_granular(
    status_str: str | None,
    *,
    raw_found: int = 0,
    kept_count: int | None = None,
    error_message: str | None = None,
    http_status: int | None = None,
    source_name: str = "",
) -> RunStatus:
    """Upgrade legacy status strings (`SUCCESS`, `NO_RESULTS`, `BROWSER_LOGIN_REQUIRED`, etc.) into RunStatus."""
    norm = str(status_str or "").strip().upper()
    if norm in GRANULAR_STATUS_VALUES:
        return RunStatus(norm)
    if norm == "DISABLED":
        return RunStatus.DISABLED
    if norm in {"SUCCESS", "OK"}:
        if raw_found <= 0:
            return RunStatus.OK_EMPTY_SOURCE
        if kept_count is not None and kept_count <= 0:
            return RunStatus.OK_ALL_FILTERED
        return RunStatus.HEALTHY
    if norm == "NO_RESULTS":
        return RunStatus.OK_EMPTY_SOURCE
    if norm in {"BROWSER_LOGIN_REQUIRED", "BROWSER", "BLOCKED", "LOGIN_REQUIRED"}:
        msg = error_message or ""
        # Extract HTTP status from legacy message like "(HTTP 403)"
        extracted_http = http_status
        if extracted_http is None:
            m = re.search(r"HTTP\s+(\d{3})", msg, re.IGNORECASE)
            if m:
                extracted_http = int(m.group(1))
        # Special clarity for search_discovery without API keys
        if source_name == "search_discovery" and "search query prepared" in msg.lower():
            return RunStatus.CONFIG_MISSING
        st, _ = classify_http_failure(extracted_http, "", "", msg)
        return st if st != RunStatus.ERROR else RunStatus.WAF_CHALLENGE
    if norm == "ERROR":
        return RunStatus.ERROR
    return RunStatus.OK_EMPTY_SOURCE if raw_found == 0 else RunStatus.HEALTHY


def map_granular_to_legacy_outcome(status: RunStatus | str) -> str:
    """Map RunStatus back to the 5 legacy buckets for backward compatibility with scan_logger/tests."""
    val = status.value if isinstance(status, RunStatus) else str(status or "").upper()
    if val == RunStatus.HEALTHY.value:
        return "ok"
    if val in {RunStatus.OK_EMPTY_SOURCE.value, RunStatus.OK_ALL_FILTERED.value}:
        return "empty"
    if val == RunStatus.DISABLED.value:
        return "disabled"
    if val in {
        RunStatus.WAF_CHALLENGE.value,
        RunStatus.CSR_EMPTY_SHELL.value,
        RunStatus.AUTH_REQUIRED.value,
        RunStatus.RATE_LIMITED_COOLDOWN.value,
        RunStatus.CONFIG_MISSING.value,
    }:
        return "blocked"
    if val in {RunStatus.ERROR.value, RunStatus.PARSE_SCHEMA_DRIFT.value}:
        return "failed"
    return "empty"


@dataclass
class PortalRunTelemetry:
    site_id: str
    tier: str
    status: str
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    db_run_id: int | None = None
    started_at: str = field(default_factory=utc_now_iso)
    duration_ms: int = 0
    http_status: int | None = None
    target_endpoint_or_url: str = ""
    pages_fetched: int = 0
    raw_found: int = 0
    new_inserted: int = 0
    duplicates_merged: int = 0
    kept_confirmed_ctc: int = 0
    kept_undisclosed_high_prob: int = 0
    dropped_count: int = 0
    dropped_reasons: dict[str, int] = field(default_factory=dict)
    error_code: str = ""
    error_message: str = ""
    response_preview: str = ""
    next_eligible_run_at: str | None = None
    remediation_hint: str = ""
    missing_env_vars: list[str] = field(default_factory=list)

    @property
    def post_filter_kept(self) -> int:
        return int(self.kept_confirmed_ctc) + int(self.kept_undisclosed_high_prob)

    def ensure_hint(self) -> None:
        if not self.remediation_hint:
            from .portal_config import get_portal_config

            pcfg = get_portal_config(self.site_id)
            self.remediation_hint = build_remediation_hint(
                self.site_id,
                self.status,
                missing_fields=self.missing_env_vars,
                tier=self.tier,
                integration_id=pcfg.integration_id if pcfg else None,
            )

    def to_dict(self) -> dict[str, Any]:
        self.ensure_hint()
        d = asdict(self)
        d["post_filter_kept"] = self.post_filter_kept
        return d


def get_jsonl_log_path() -> Path | None:
    db_path = settings.db_path
    if not db_path or db_path == ":memory:" or db_path.startswith("file:"):
        return None
    return Path(db_path).resolve().parent / "portal_runs.jsonl"


def _get_jsonl_handler(path: Path) -> RotatingFileHandler:
    key = str(path)
    handler = _JSONL_HANDLERS.get(key)
    if handler is not None and path.exists():
        return handler
    if handler is not None:
        try:
            handler.close()
        except Exception:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        path,
        maxBytes=10 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(message)s"))
    _JSONL_HANDLERS[key] = handler
    return handler


def write_jsonl_telemetry(telemetry: PortalRunTelemetry) -> Path | None:
    path = get_jsonl_log_path()
    if path is None:
        return None
    payload = json.dumps(telemetry.to_dict(), ensure_ascii=False)
    try:
        with _JSONL_LOCK:
            handler = _get_jsonl_handler(path)
            rec = logging.LogRecord(
                name="portal_runs_jsonl",
                level=logging.INFO,
                pathname="",
                lineno=0,
                msg=payload,
                args=(),
                exc_info=None,
            )
            handler.emit(rec)
            handler.flush()
        return path
    except Exception as exc:
        logger.warning("Failed to append portal_runs.jsonl: %s", exc)
        return None


def _status_color(status: str) -> str:
    st = str(status or "").upper()
    if st == RunStatus.HEALTHY.value:
        return _ANSI["green"]
    if st in {RunStatus.OK_ALL_FILTERED.value, RunStatus.OK_EMPTY_SOURCE.value}:
        return _ANSI["yellow"]
    if st in {
        RunStatus.RATE_LIMITED_COOLDOWN.value,
        RunStatus.WAF_CHALLENGE.value,
        RunStatus.CSR_EMPTY_SHELL.value,
        RunStatus.AUTH_REQUIRED.value,
        RunStatus.CONFIG_MISSING.value,
    }:
        return _ANSI["orange"]
    if st == RunStatus.DISABLED.value:
        return _ANSI["dim"]
    return _ANSI["red"]


def format_console_telemetry(telemetry: PortalRunTelemetry, *, use_color: bool = True) -> str:
    st = telemetry.status
    c_start = _status_color(st) if use_color else ""
    c_reset = _ANSI["reset"] if use_color else ""
    c_bold = _ANSI["bold"] if use_color else ""
    http_str = str(telemetry.http_status) if telemetry.http_status is not None else "-"
    kept = telemetry.post_filter_kept
    line = (
        f"{c_bold}[{telemetry.site_id}]{c_reset} ({telemetry.tier}) "
        f"{c_start}{st}{c_reset} | "
        f"HTTP={http_str} | {telemetry.duration_ms}ms | "
        f"raw={telemetry.raw_found} -> kept={kept} "
        f"(conf={telemetry.kept_confirmed_ctc}, undisc={telemetry.kept_undisclosed_high_prob}, "
        f"dupes={telemetry.duplicates_merged}, drop={telemetry.dropped_count})"
    )
    if telemetry.error_code or telemetry.error_message:
        line += f" | {telemetry.error_code}: {sanitize_preview(telemetry.error_message, 160)}"
    return line


def log_console_telemetry(telemetry: PortalRunTelemetry) -> None:
    line = format_console_telemetry(telemetry, use_color=os.isatty(1))
    if is_debug_scraper_enabled():
        logger.info("%s", line)
        if telemetry.target_endpoint_or_url:
            logger.info("  url=%s", telemetry.target_endpoint_or_url)
        if telemetry.dropped_reasons:
            logger.info("  dropped_reasons=%s", json.dumps(telemetry.dropped_reasons))
        if telemetry.response_preview:
            logger.info("  response_preview=%s", telemetry.response_preview)
    elif telemetry.status in {RunStatus.ERROR.value, RunStatus.PARSE_SCHEMA_DRIFT.value}:
        logger.warning("%s", line)
    else:
        logger.info("%s", line)
