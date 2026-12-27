from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from .config import settings

logger = logging.getLogger(__name__)

_LOG_LOCK = threading.Lock()
_LOG_HANDLERS: dict[str, RotatingFileHandler] = {}
_URL_RE = re.compile(r"https?://[^\s\"'<>]+")

OUTCOME_LABELS = {
    "ok": "OK",
    "partial": "PARTIAL",
    "empty": "EMPTY (0)",
    "blocked": "BLOCKED/LOGIN",
    "failed": "ERROR",
    "disabled": "DISABLED",
}


def classify_source_outcome(status: str | None, found: int = 0) -> str:
    """Map raw adapter/DB status strings (including granular RunStatus values) into a legacy summary bucket."""
    norm = str(status or "").strip().upper()
    if norm == "DISABLED":
        return "disabled"
    if norm == "PARTIAL" or "PARTIAL" in norm:
        return "partial"
    if norm in {"ERROR", "PARSE_SCHEMA_DRIFT"}:
        return "failed"
    if norm in {
        "BROWSER_LOGIN_REQUIRED",
        "BROWSER",
        "BLOCKED",
        "LOGIN_REQUIRED",
        "WAF_CHALLENGE",
        "CSR_EMPTY_SHELL",
        "AUTH_REQUIRED",
        "RATE_LIMITED_COOLDOWN",
        "CONFIG_MISSING",
    }:
        return "blocked"
    if norm in {"NO_RESULTS", "OK_EMPTY_SOURCE", "OK_ALL_FILTERED"}:
        return "empty"
    if norm in {"SUCCESS", "OK", "HEALTHY"}:
        return "ok" if int(found or 0) > 0 else "empty"
    if "ERR" in norm or "FAIL" in norm:
        return "failed"
    if "BLOCK" in norm or "LOGIN" in norm or "BROWSER" in norm or "WAF" in norm or "COOLDOWN" in norm or "AUTH" in norm or "CONFIG_MISSING" in norm:
        return "blocked"
    return "ok" if int(found or 0) > 0 else "empty"


def extract_url_from_message(message: str | None) -> str:
    """Extract the first HTTP(S) URL from an error/status message."""
    if not message:
        return ""
    match = _URL_RE.search(str(message))
    if not match:
        return ""
    return match.group(0).rstrip(".,;)")


def compute_scan_status(
    sources_attempted: int,
    sources_ok: int,
    sources_empty: int,
    sources_blocked: int,
    sources_failed: int,
    fatal_error: str | None = None,
    *,
    has_partial: bool = False,
) -> str:
    if fatal_error:
        return "failed"
    if sources_attempted == 0:
        return "completed"
    if sources_failed > 0 and sources_ok == 0 and sources_empty == 0 and not has_partial:
        return "failed"
    if has_partial or sources_failed > 0 or sources_blocked > 0:
        return "partial"
    return "completed"


def summarize_source_rows(
    source_rows: list[dict[str, Any]],
    disabled_sources: list[str] | None = None,
) -> dict[str, Any]:
    counts = {
        "sources_attempted": 0,
        "sources_ok": 0,
        "sources_empty": 0,
        "sources_blocked": 0,
        "sources_failed": 0,
        "sources_disabled": len(disabled_sources or []),
    }
    for row in source_rows:
        found = int(row.get("raw_found") if row.get("raw_found") is not None else (row.get("jobs_found") or 0))
        outcome = row.get("outcome") or classify_source_outcome(row.get("status"), found)
        if outcome == "disabled":
            continue
        counts["sources_attempted"] += 1
        if outcome in {"ok", "partial"}:
            counts["sources_ok"] += 1
        elif outcome == "empty":
            counts["sources_empty"] += 1
        elif outcome == "blocked":
            counts["sources_blocked"] += 1
        elif outcome == "failed":
            counts["sources_failed"] += 1
    return counts


def get_scan_log_path() -> Path | None:
    """Return scan_history.log path colocated with the active DB (None for in-memory DBs)."""
    db_path = settings.db_path
    if not db_path or db_path == ":memory:" or db_path.startswith("file:"):
        return None
    return Path(db_path).resolve().parent / "scan_history.log"


def _get_rotating_handler(log_path: Path) -> RotatingFileHandler:
    key = str(log_path)
    handler = _LOG_HANDLERS.get(key)
    if handler is not None and log_path.exists():
        return handler
    if handler is not None:
        try:
            handler.close()
        except Exception:
            pass
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        log_path,
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(message)s"))
    _LOG_HANDLERS[key] = handler
    return handler


def _fmt_duration(ms: int | float | None) -> str:
    val = max(0, int(ms or 0))
    if val < 1000:
        return f"{val}ms"
    return f"{val / 1000:.1f}s"


def _truncate(text: str, max_len: int = 160) -> str:
    clean = " ".join(str(text or "").split())
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 3] + "..."


def format_scan_log_block(
    scan_record: dict[str, Any],
    source_rows: list[dict[str, Any]],
) -> str:
    now_local = datetime.now().astimezone()
    tz_label = now_local.strftime("%Z") or now_local.strftime("%z")
    ts_str = f"{now_local.strftime('%Y-%m-%d %H:%M:%S')} {tz_label}"

    scan_id = scan_record.get("id") or "?"
    trigger = str(scan_record.get("trigger_type") or "manual")
    status = str(scan_record.get("status") or "completed").upper()
    duration_str = _fmt_duration(scan_record.get("duration_ms"))
    source_filter = str(scan_record.get("source_filter") or "all")
    roles = scan_record.get("target_roles") or []
    locations = scan_record.get("target_locations") or []

    disabled_sources = scan_record.get("disabled_sources") or []
    lines = [
        "=" * 88,
        f"SCAN #{scan_id} | {ts_str} | Trigger: {trigger} | Status: {status} | Duration: {duration_str}",
        f"Query: roles=[{', '.join(str(r) for r in roles)}] | locations=[{', '.join(str(l) for l in locations)}] | filter={source_filter}",
        (
            f"Sources: {scan_record.get('sources_attempted', 0)} attempted -> "
            f"{scan_record.get('sources_ok', 0)} OK, "
            f"{scan_record.get('sources_empty', 0)} EMPTY, "
            f"{scan_record.get('sources_blocked', 0)} BLOCKED/LOGIN, "
            f"{scan_record.get('sources_failed', 0)} ERROR | "
            f"{len(disabled_sources)} DISABLED"
        ),
        (
            f"Totals: raw={scan_record.get('raw_found', 0)} | "
            f"loc_pass={scan_record.get('location_passed', 0)} (loc_rej={scan_record.get('location_rejected', 0)}) | "
            f"saved={scan_record.get('deduplicated', 0)} (dups={scan_record.get('duplicates_skipped', 0)}) | "
            f"ctc_rej={scan_record.get('ctc_rejected', 0)} | "
            f"skill_rej={scan_record.get('skill_rejected', 0)} | "
            f"exp_rej={scan_record.get('experience_rejected', 0)} | "
            f"insuff_jd={scan_record.get('insufficient_jd', 0)} | "
            f"eligible={scan_record.get('eligible', 0)} (strong={scan_record.get('strong_matches', 0)})"
        ),
    ]
    if scan_record.get("error_message"):
        lines.append(f"Fatal Error: {_truncate(scan_record['error_message'], 300)}")

    lines.append("-" * 88)
    lines.append(f"{'Site':<26} | {'Result':<13} | {'Raw':>4} | {'Saved':>5} | {'Elig':>4} | {'Time':>7} | Note / Error")

    # Sort rows so actionable issues are grouped cleanly after working sources
    outcome_order = {"ok": 0, "empty": 1, "blocked": 2, "failed": 3, "disabled": 4}
    combined: list[dict[str, Any]] = list(source_rows)
    seen_names = {str(r.get("source_name") or r.get("source") or "") for r in combined}
    for d_name in disabled_sources:
        if d_name not in seen_names:
            combined.append({
                "source_name": d_name,
                "display_name": d_name.replace("_", " ").title(),
                "status": "DISABLED",
                "outcome": "disabled",
                "raw_found": None,
                "jobs_saved": None,
                "eligible": None,
                "duration_ms": None,
                "error_message": "Disabled in settings",
            })

    combined.sort(key=lambda r: (
        outcome_order.get(
            r.get("outcome") or classify_source_outcome(r.get("status"), int(r.get("raw_found") or r.get("jobs_found") or 0)),
            9,
        ),
        -(int(r.get("raw_found") if r.get("raw_found") is not None else (r.get("jobs_found") or 0))),
        str(r.get("display_name") or r.get("source_name") or ""),
    ))

    for row in combined:
        raw_val = row.get("raw_found") if row.get("raw_found") is not None else row.get("jobs_found")
        outcome = row.get("outcome") or classify_source_outcome(row.get("status"), int(raw_val or 0))
        label = OUTCOME_LABELS.get(outcome, str(row.get("status") or "UNKNOWN"))
        name = _truncate(str(row.get("display_name") or row.get("source_name") or row.get("source") or "unknown"), 26)
        if outcome == "disabled":
            raw_s, saved_s, elig_s, dur_s = "-", "-", "-", "-"
            note = "Disabled in settings"
        else:
            raw_s = str(int(raw_val or 0))
            saved_s = str(int(row.get("jobs_saved") or 0))
            elig_s = str(int(row.get("eligible") or 0))
            dur_s = _fmt_duration(row.get("duration_ms"))
            note = row.get("error_message") or row.get("message") or (
                f"Discovered {raw_s} jobs" if outcome in {"ok", "empty"} else ""
            )
            note = _truncate(str(note), 160)
        lines.append(f"{name:<26} | {label:<13} | {raw_s:>4} | {saved_s:>5} | {elig_s:>4} | {dur_s:>7} | {note}")

    lines.append("=" * 88)
    lines.append("")
    return "\n".join(lines)


def write_scan_log_entry(
    scan_record: dict[str, Any],
    source_rows: list[dict[str, Any]],
) -> Path | None:
    log_path = get_scan_log_path()
    if log_path is None:
        return None
    block = format_scan_log_block(scan_record, source_rows)
    try:
        with _LOG_LOCK:
            handler = _get_rotating_handler(log_path)
            record = logging.LogRecord(
                name="scan_history",
                level=logging.INFO,
                pathname="",
                lineno=0,
                msg=block,
                args=(),
                exc_info=None,
            )
            handler.emit(record)
            handler.flush()
        return log_path
    except Exception as exc:
        logger.warning("Failed to write scan_history.log: %s", exc)
        return None


def read_scan_log_tail(max_lines: int = 250) -> dict[str, Any]:
    log_path = get_scan_log_path()
    if log_path is None:
        return {"path": None, "exists": False, "content": "", "total_lines": 0}
    if not log_path.exists():
        return {"path": str(log_path), "exists": False, "content": "", "total_lines": 0}
    try:
        safe_max = max(20, min(int(max_lines or 250), 2000))
        all_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        tail = all_lines[-safe_max:]
        return {
            "path": str(log_path),
            "exists": True,
            "content": "\n".join(tail),
            "total_lines": len(all_lines),
            "truncated": len(all_lines) > safe_max,
        }
    except Exception as exc:
        return {
            "path": str(log_path),
            "exists": True,
            "content": f"Error reading log file: {exc}",
            "total_lines": 0,
        }


def build_source_rows_from_metrics(
    stats: dict[str, Any],
    per_source_breakdown: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Convert SourceManager stats + optional pipeline breakdown into normalized DB/log rows."""
    breakdown = per_source_breakdown or {}
    source_rows: list[dict[str, Any]] = []
    disabled_sources: list[str] = []

    for s_name, s_info in stats.items():
        raw_status = s_info.get("run_status") or s_info.get("status") or "UNKNOWN"
        raw_found = int(s_info.get("raw_found") if s_info.get("raw_found") is not None else (s_info.get("found") or 0))
        outcome = classify_source_outcome(raw_status, raw_found)
        if outcome == "disabled":
            disabled_sources.append(s_name)
            continue

        bd = breakdown.get(s_name, {})
        loc_rej = int(bd.get("location_rejected") or 0)
        dups = int(bd.get("duplicates_skipped") or 0)
        if "jobs_saved" in bd and bd["jobs_saved"] is not None:
            saved = max(0, int(bd["jobs_saved"]))
        else:
            saved = max(0, raw_found - loc_rej - dups) if bd else int(s_info.get("found") or raw_found)
        jobs_failed = int(bd["jobs_failed"]) if ("jobs_failed" in bd and bd["jobs_failed"] is not None) else None
        row_status = str(raw_status).upper()
        if jobs_failed is not None and jobs_failed > 0:
            if saved > 0:
                row_status = "PARTIAL"
                outcome = "partial"
            else:
                row_status = "FAILED"
                outcome = "failed"
        err_msg = s_info.get("error") or (s_info.get("message") if outcome in {"blocked", "failed"} else None)
        url = s_info.get("url") or bd.get("url") or extract_url_from_message(err_msg)

        source_rows.append({
            "run_id": s_info.get("run_id"),
            "source_name": s_name,
            "display_name": s_info.get("display_name") or bd.get("display_name") or s_name.replace("_", " ").title(),
            "mode": s_info.get("mode") or bd.get("mode") or "",
            "status": row_status,
            "outcome": outcome,
            "jobs_found": raw_found,
            "raw_found": raw_found,
            "jobs_saved": saved,
            "jobs_failed": jobs_failed,
            "location_rejected": loc_rej,
            "duplicates_skipped": dups,
            "ctc_rejected": int(bd.get("ctc_rejected") or 0),
            "skill_rejected": int(bd.get("skill_rejected") or 0),
            "experience_rejected": int(bd.get("experience_rejected") or 0),
            "insufficient_jd": int(bd.get("insufficient_jd") or 0),
            "eligible": int(bd.get("eligible") or 0),
            "duration_ms": int(s_info.get("duration_ms") or bd.get("duration_ms") or 0),
            "error_message": err_msg,
            "message": s_info.get("message") or "",
            "url": url,
        })

    return source_rows, disabled_sources


def finalize_and_log_scan(
    scan_run_id: int | None,
    *,
    trigger_type: str,
    source_filter: str,
    started_monotonic: float,
    search_config: dict[str, Any] | None,
    stats: dict[str, Any],
    per_source_breakdown: dict[str, dict[str, Any]] | None = None,
    raw_found: int = 0,
    location_passed: int = 0,
    location_rejected: int = 0,
    deduplicated: int = 0,
    duplicates_skipped: int = 0,
    ctc_rejected: int = 0,
    skill_rejected: int = 0,
    experience_rejected: int = 0,
    insufficient_jd: int = 0,
    eligible: int = 0,
    strong_matches: int = 0,
    error_message: str | None = None,
) -> dict[str, Any]:
    """Persist per-source funnel metrics, finalize scan_runs row, and append to scan_history.log."""
    from .database import finalize_scan_run, update_source_run_metrics

    duration_ms = max(0, int((time.monotonic() - started_monotonic) * 1000))
    source_rows, disabled_sources = build_source_rows_from_metrics(stats, per_source_breakdown)

    for row in source_rows:
        run_id = row.get("run_id")
        if run_id:
            try:
                update_source_run_metrics(
                    int(run_id),
                    status=(row["status"] if row.get("jobs_failed") else None),
                    jobs_saved=row["jobs_saved"],
                    jobs_failed=row.get("jobs_failed"),
                    raw_found=row["raw_found"],
                    location_rejected=row["location_rejected"],
                    duplicates_skipped=row["duplicates_skipped"],
                    ctc_rejected=row["ctc_rejected"],
                    skill_rejected=row["skill_rejected"],
                    experience_rejected=row["experience_rejected"],
                    insufficient_jd=row["insufficient_jd"],
                    eligible=row["eligible"],
                    url=row["url"],
                )
            except Exception as exc:
                logger.warning("Failed to update source_runs row #%s: %s", run_id, exc)

    counts = summarize_source_rows(source_rows, disabled_sources)
    has_partial = any(r.get("outcome") == "partial" for r in source_rows)
    overall_status = compute_scan_status(
        sources_attempted=counts["sources_attempted"],
        sources_ok=counts["sources_ok"],
        sources_empty=counts["sources_empty"],
        sources_blocked=counts["sources_blocked"],
        sources_failed=counts["sources_failed"],
        fatal_error=error_message,
        has_partial=has_partial,
    )

    cfg = search_config or {}
    scan_record = {
        "id": scan_run_id,
        "trigger_type": trigger_type,
        "source_filter": source_filter or "all",
        "status": overall_status,
        "target_roles": cfg.get("target_roles") or [],
        "target_locations": cfg.get("target_locations") or [],
        "disabled_sources": disabled_sources,
        **counts,
        "raw_found": int(raw_found),
        "location_passed": int(location_passed),
        "location_rejected": int(location_rejected),
        "deduplicated": int(deduplicated),
        "duplicates_skipped": int(duplicates_skipped),
        "ctc_rejected": int(ctc_rejected),
        "skill_rejected": int(skill_rejected),
        "experience_rejected": int(experience_rejected),
        "insufficient_jd": int(insufficient_jd),
        "eligible": int(eligible),
        "strong_matches": int(strong_matches),
        "duration_ms": duration_ms,
        "error_message": error_message,
    }

    if scan_run_id is not None:
        try:
            finalize_scan_run(scan_run_id, scan_record)
        except Exception as exc:
            logger.warning("Failed to finalize scan_runs row #%s: %s", scan_run_id, exc)

    write_scan_log_entry(scan_record, source_rows)
    return scan_record
