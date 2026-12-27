"""
Background Task Scheduler for periodic automated job discovery and matching.
Supports configurable intervals (30m, 1h, 3h, daily) per Section 34.
Executes complete workflow:
Fetch jobs -> normalize -> dedup -> strict match -> store eligible jobs -> notify user of strong matches & follow-ups.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone, timedelta
from typing import Any

from .config import settings
from .database import (
    add_notification,
    create_scan_run,
    get_candidate,
    get_match_state,
    get_search_config,
    save_search_config,
    upsert_job,
    upsert_match,
)
from .deduplication import deduplicate_jobs
from .fetcher import classify_jd_status, fetch_full_job_description
from .location import location_matches
from .matching import evaluate_match
from .notifications import check_and_notify_followups, create_notification, get_notifications
from .scan_logger import finalize_and_log_scan
from .sources.manager import active_scan_run, source_manager

logger = logging.getLogger(__name__)

INTERVAL_PRESETS = {
    30: "Every 30 minutes",
    60: "Every 1 hour",
    180: "Every 3 hours (Default)",
    1440: "Daily (24 hours)",
}


class BackgroundScheduler:
    """
    Automated background worker for continuous job search, strict matching, and alerts.
    """

    def __init__(self) -> None:
        self._running = False
        self._is_scanning = False
        self._task: asyncio.Task[None] | None = None
        self._interval_minutes = max(15, int(settings.search_interval_minutes or 180))
        self._enabled = True
        self._last_run_at: str | None = None
        self._next_run_at: str | None = None
        self._last_run_stats: dict[str, Any] = {
            "discovered": 0,
            "eligible": 0,
            "strong_matches": 0,
            "duration_seconds": 0,
            "error": None,
        }

    def init_from_config(self) -> None:
        """Load persistent scheduler settings from database search config."""
        try:
            cfg = get_search_config()
            if cfg.get("scheduler_interval_minutes") is not None:
                self._interval_minutes = max(15, int(cfg["scheduler_interval_minutes"]))
            if cfg.get("scheduler_enabled") is not None:
                self._enabled = bool(cfg["scheduler_enabled"])
            if cfg.get("last_scheduled_scan_at") and not self._last_run_at:
                self._last_run_at = str(cfg["last_scheduled_scan_at"])
        except Exception as exc:
            logger.warning(f"Failed to load scheduler config from DB: {exc}")

    def start(self) -> None:
        self.init_from_config()
        if self._task is not None and not self._task.done():
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop())
        self._calculate_next_run()
        logger.info(
            "Background job discovery scheduler started (Interval: %sm, Enabled: %s).",
            self._interval_minutes,
            self._enabled,
        )

    def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            self._task = None
        self._next_run_at = None
        logger.info("Background job discovery scheduler stopped.")

    def _remaining_seconds_until_due(self) -> float:
        """Return seconds remaining before next scheduled scan based on persisted last_run_at."""
        if not self._last_run_at:
            return float(settings.scheduler_startup_delay_seconds)
        try:
            ts = str(self._last_run_at).replace("Z", "+00:00")
            last_dt = datetime.fromisoformat(ts)
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=timezone.utc)
            due_at = last_dt + timedelta(minutes=self._interval_minutes)
            remaining = (due_at - datetime.now(timezone.utc)).total_seconds()
            return max(float(settings.scheduler_startup_delay_seconds), remaining)
        except Exception:
            return float(settings.scheduler_startup_delay_seconds)

    def _calculate_next_run(self) -> None:
        if self._enabled and self._running:
            remaining = self._remaining_seconds_until_due()
            next_time = datetime.now(timezone.utc) + timedelta(seconds=remaining)
            self._next_run_at = next_time.isoformat()
        else:
            self._next_run_at = None

    def update_config(self, interval_minutes: int | None = None, enabled: bool | None = None) -> dict[str, Any]:
        """Update scheduler settings and persist to database."""
        cfg = get_search_config()
        if interval_minutes is not None:
            # Clamp to allowed presets or minimum 15 mins
            self._interval_minutes = max(15, int(interval_minutes))
            cfg["scheduler_interval_minutes"] = self._interval_minutes
        if enabled is not None:
            self._enabled = bool(enabled)
            cfg["scheduler_enabled"] = self._enabled

        save_search_config(cfg)
        self._calculate_next_run()
        logger.info(f"Scheduler config updated: interval={self._interval_minutes}m, enabled={self._enabled}")
        return self.get_status()

    def get_status(self) -> dict[str, Any]:
        """Return rich scheduler status telemetry."""
        status_label = "disabled" if not self._enabled else ("scanning" if self._is_scanning else ("running" if self._running else "stopped"))
        interval_label = INTERVAL_PRESETS.get(self._interval_minutes, f"Every {self._interval_minutes} minutes")

        return {
            "enabled": self._enabled,
            "running": self._running,
            "status": status_label,
            "interval_minutes": self._interval_minutes,
            "interval_display": interval_label,
            "last_run_at": self._last_run_at,
            "next_run_at": self._next_run_at,
            "last_run_stats": self._last_run_stats,
            "presets": INTERVAL_PRESETS,
        }

    async def _run_loop(self) -> None:
        # Respect persisted last_scheduled_scan_at so dev hot-reloads don't immediately re-scrape.
        initial_delay = self._remaining_seconds_until_due()
        if initial_delay > 0:
            await asyncio.sleep(initial_delay)
        while self._running:
            try:
                if self._enabled:
                    logger.info("Scheduler timer triggered; initiating background scan...")
                    # Run scan in threadpool to avoid blocking event loop
                    await asyncio.to_thread(self.run_scheduled_scan)
                self._calculate_next_run()
                interval_secs = max(60, self._interval_minutes * 60)
                await asyncio.sleep(interval_secs)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error(f"Error in background scheduler loop: {exc}", exc_info=True)
                await asyncio.sleep(60)

    def run_scheduled_scan(self) -> dict[str, Any]:
        """
        Execute full Section 34 workflow:
        Fetch -> normalize -> dedup -> strict match -> store eligible -> notify strong matches & follow-ups
        """
        if self._is_scanning:
            logger.info("Scan already in progress; skipping duplicate trigger.")
            return {"status": "in_progress"}

        start_time = datetime.now(timezone.utc)
        self._is_scanning = True
        self._last_run_at = start_time.isoformat()

        candidate = get_candidate()
        if not candidate:
            logger.info("No candidate profile uploaded; scheduler skipping matching.")
            self._is_scanning = False
            self._last_run_stats = {
                "discovered": 0,
                "eligible": 0,
                "strong_matches": 0,
                "duration_seconds": 0,
                "error": "No candidate profile found",
            }
            return {"status": "skipped", "reason": "no_candidate"}

        cand_id = int(candidate["id"])
        config = get_search_config(candidate_id=cand_id)
        target_locations = config.get("target_locations", ["Remote", "Bangalore", "Hyderabad"])
        target_country = config.get("target_country", settings.target_country)

        discovered_count = 0
        location_passed_count = 0
        location_rejected_count = 0
        deduped_count = 0
        dup_count = 0
        ctc_rejected_count = 0
        skill_rejected_count = 0
        experience_rejected_count = 0
        insufficient_jd_count = 0
        new_eligible_count = 0
        strong_matches_count = 0
        notifications_sent = 0
        stats: dict[str, Any] = {}
        per_source_breakdown: dict[str, dict[str, Any]] = {}
        started_monotonic = time.monotonic()
        scan_run_id: int | None = None
        try:
            scan_run_id = create_scan_run(
                trigger_type="scheduler",
                source_filter="all",
                candidate_id=cand_id,
                target_roles=config.get("target_roles", []),
                target_locations=target_locations,
            )
        except Exception as exc:
            logger.warning(f"Failed to create scan_run record: {exc}")

        try:
            # 1. Fetch raw jobs across all active sources
            with active_scan_run(scan_run_id):
                discovered_jobs, stats = source_manager.run_discovery(config)
            discovered_count = len(discovered_jobs)

            for s_name, s_info in stats.items():
                per_source_breakdown[s_name] = {
                    "source": s_name,
                    "display_name": s_info.get("display_name", s_name.replace("_", " ").title()),
                    "mode": s_info.get("mode", "UNKNOWN"),
                    "status": s_info.get("run_status") or s_info.get("status", "UNKNOWN"),
                    "raw_found": s_info.get("raw_found", 0),
                    "location_rejected": 0,
                    "ctc_rejected": 0,
                    "duplicates_skipped": 0,
                    "insufficient_jd": 0,
                    "skill_rejected": 0,
                    "experience_rejected": 0,
                    "eligible": 0,
                    "url": s_info.get("url", ""),
                    "duration_ms": s_info.get("duration_ms", 0),
                }

            # 2. Strict India Location Filter
            location_passed = []
            for j in discovered_jobs:
                src = j.source if j.source in per_source_breakdown else "unknown"
                if location_matches(j.location, target_locations, target_country):
                    location_passed.append(j)
                else:
                    location_rejected_count += 1
                    if src in per_source_breakdown:
                        per_source_breakdown[src]["location_rejected"] += 1
            location_passed_count = len(location_passed)

            # 3. Deduplication
            normalized_dicts = [j.to_dict() for j in location_passed]
            deduped_jobs, dup_count = deduplicate_jobs(normalized_dicts)
            deduped_count = len(deduped_jobs)
            unique_ext_ids = {j.get("external_id") for j in deduped_jobs if j.get("external_id")}
            for j in normalized_dicts:
                src = j.get("source", "unknown")
                if j.get("external_id") and j.get("external_id") not in unique_ext_ids:
                    if src in per_source_breakdown:
                        per_source_breakdown[src]["duplicates_skipped"] += 1

            # 4. Ingest and match
            cand_dict = dict(candidate)
            cand_dict["target_locations"] = target_locations
            cand_dict["target_country"] = target_country

            min_sal = config.get("min_salary")
            min_salary_val = float(min_sal) if min_sal is not None and str(min_sal).strip() != "" and float(min_sal) > 0 else None
            strict_ctc = bool(config.get("strict_ctc_filter", True))
            cand_dict["min_salary"] = min_salary_val
            cand_dict["strict_ctc_filter"] = strict_ctc

            cand_id = int(candidate["id"])
            existing_match_notifs = {
                n.get("job_id")
                for n in get_notifications(unread_only=False, limit=500, candidate_id=cand_id)
                if n.get("type") == "match" and n.get("job_id") is not None
            }
            jobs_saved_count = 0
            jobs_failed_count = 0
            for s_bd in per_source_breakdown.values():
                s_bd["jobs_saved"] = 0
                s_bd["jobs_failed"] = 0

            for job_data in deduped_jobs:
                src = job_data.get("source", "unknown")
                try:
                    # Full JD & live availability check
                    job_data = fetch_full_job_description(job_data, check_availability=True)

                    job_id = upsert_job(job_data)
                    jobs_saved_count += 1
                    if src in per_source_breakdown:
                        per_source_breakdown[src]["jobs_saved"] += 1

                    prev_match = get_match_state(cand_id, job_id)
                    if prev_match and (prev_match.get("decision") == "not_relevant" or prev_match.get("is_deleted") == 1):
                        continue

                    # Strict Match evaluation
                    result = evaluate_match(
                        cand_dict,
                        job_data,
                        require_experience=bool(config.get("require_experience", True)),
                        min_skill_match=int(config.get("min_skill_match", 1)),
                        min_salary=min_salary_val,
                        strict_ctc=strict_ctc,
                        search_config=config,
                    )
                    upsert_match(cand_id, job_id, result)

                    if result["eligible"]:
                        new_eligible_count += 1
                        if src in per_source_breakdown:
                            per_source_breakdown[src]["eligible"] += 1
                        already_strong = bool(
                            prev_match
                            and prev_match.get("eligible") == 1
                            and float(prev_match.get("score") or 0.0) >= 80.0
                        )
                        if result["score"] >= 80.0 and not already_strong and job_id not in existing_match_notifs:
                            strong_matches_count += 1
                            create_notification(
                                title=f"Strong Match: {job_data.get('title')} at {job_data.get('company')}",
                                message=f"Score: {round(result['score'])}/100 · Skills: {', '.join(result.get('matched_skills', [])[:4])} · Experience: {result.get('experience_explanation', 'Verified')}",
                                type_="match",
                                job_id=job_id,
                                candidate_id=cand_id,
                            )
                            existing_match_notifs.add(job_id)
                            notifications_sent += 1
                    else:
                        if result.get("decision") == "insufficient_jd":
                            insufficient_jd_count += 1
                            if src in per_source_breakdown:
                                per_source_breakdown[src]["insufficient_jd"] += 1
                        else:
                            reasons = " ".join(result.get("reasons", []))
                            if "CTC Gate Failed" in reasons:
                                ctc_rejected_count += 1
                                if src in per_source_breakdown:
                                    per_source_breakdown[src]["ctc_rejected"] += 1
                            elif "Skill Gate Failed" in reasons:
                                skill_rejected_count += 1
                                if src in per_source_breakdown:
                                    per_source_breakdown[src]["skill_rejected"] += 1
                            elif "Experience Gate Failed" in reasons or "below the required minimum" in reasons:
                                experience_rejected_count += 1
                                if src in per_source_breakdown:
                                    per_source_breakdown[src]["experience_rejected"] += 1
                except Exception as job_exc:
                    jobs_failed_count += 1
                    if src in per_source_breakdown:
                        per_source_breakdown[src]["jobs_failed"] += 1
                    logger.warning(
                        "Scheduled ingestion failed for source=%s external_id=%s (%s)",
                        src,
                        job_data.get("external_id"),
                        type(job_exc).__name__,
                    )

            # 5. Check and notify upcoming/overdue follow-ups
            followup_alerts = check_and_notify_followups(candidate_id=cand_id)
            notifications_sent += len(followup_alerts)

            # Persist last_scheduled_scan_at so restarts/reloads respect the schedule cadence
            try:
                cfg_persist = get_search_config(candidate_id=cand_id)
                cfg_persist["last_scheduled_scan_at"] = start_time.isoformat()
                save_search_config(cfg_persist, candidate_id=cand_id, accumulate_roles=True)
            except Exception as persist_exc:
                logger.warning(f"Failed to persist last_scheduled_scan_at: {persist_exc}")

            finalize_and_log_scan(
                scan_run_id,
                trigger_type="scheduler",
                source_filter="all",
                started_monotonic=started_monotonic,
                search_config=config,
                stats=stats,
                per_source_breakdown=per_source_breakdown,
                raw_found=discovered_count,
                location_passed=location_passed_count,
                location_rejected=location_rejected_count,
                deduplicated=deduped_count,
                duplicates_skipped=dup_count,
                ctc_rejected=ctc_rejected_count,
                skill_rejected=skill_rejected_count,
                experience_rejected=experience_rejected_count,
                insufficient_jd=insufficient_jd_count,
                eligible=new_eligible_count,
                strong_matches=strong_matches_count,
            )

            duration = round((datetime.now(timezone.utc) - start_time).total_seconds(), 1)
            run_status = (
                "partial"
                if (jobs_saved_count > 0 and jobs_failed_count > 0)
                else ("error" if (jobs_failed_count > 0 and jobs_saved_count == 0) else "success")
            )
            self._last_run_stats = {
                "discovered": discovered_count,
                "saved": jobs_saved_count,
                "failed": jobs_failed_count,
                "eligible": new_eligible_count,
                "strong_matches": strong_matches_count,
                "notifications_sent": notifications_sent,
                "duration_seconds": duration,
                "scan_run_id": scan_run_id,
                "error": f"{jobs_failed_count} job(s) failed during ingestion" if jobs_failed_count else None,
            }
            logger.info(
                f"Scheduled discovery scan finished ({run_status}) in {duration}s. "
                f"Discovered: {discovered_count}, Saved: {jobs_saved_count}, Failed: {jobs_failed_count}, "
                f"Eligible: {new_eligible_count}, Strong: {strong_matches_count}"
            )

            return {
                "status": run_status,
                "stats": self._last_run_stats,
            }

        except Exception as exc:
            logger.error(f"Error during scheduled background discovery: {exc}", exc_info=True)
            finalize_and_log_scan(
                scan_run_id,
                trigger_type="scheduler",
                source_filter="all",
                started_monotonic=started_monotonic,
                search_config=config,
                stats=stats,
                per_source_breakdown=per_source_breakdown,
                raw_found=discovered_count,
                location_passed=location_passed_count,
                location_rejected=location_rejected_count,
                deduplicated=deduped_count,
                duplicates_skipped=dup_count,
                ctc_rejected=ctc_rejected_count,
                skill_rejected=skill_rejected_count,
                experience_rejected=experience_rejected_count,
                insufficient_jd=insufficient_jd_count,
                eligible=new_eligible_count,
                strong_matches=strong_matches_count,
                error_message=str(exc),
            )
            self._last_run_stats = {
                "discovered": discovered_count,
                "eligible": new_eligible_count,
                "strong_matches": strong_matches_count,
                "duration_seconds": round((datetime.now(timezone.utc) - start_time).total_seconds(), 1),
                "scan_run_id": scan_run_id,
                "error": str(exc),
            }
            return {"status": "error", "message": str(exc)}
        finally:
            self._is_scanning = False


scheduler = BackgroundScheduler()
