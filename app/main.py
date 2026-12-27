from __future__ import annotations

import json
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Response, UploadFile, Request, Query
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field
from .availability import is_test_or_dummy_url, verify_jobs_availability_batch
from .linkedin_guard import is_linkedin_in_cooldown, is_linkedin_url_or_source
from .browser_session import check_browser_status, launch_browser_session
from .sources.browser_assisted import browser_discovery
from .config import settings
from .database import (
    check_db_health,
    cleanup_orphaned_scan_runs,
    count_jobs,
    create_candidate,
    create_scan_run,
    delete_user_integration_credentials,
    get_application_by_job,
    get_application_events_by_job,
    get_candidate,
    get_conn,
    get_job,
    get_portal_run_history,
    get_search_config,
    get_source_health_summary,
    get_tailored_resume,
    get_user_integration_credentials,
    init_db,
    list_applications,
    list_candidates_with_stats,
    list_jobs,
    list_matches,
    list_recent_application_events,
    list_scan_runs,
    list_source_runs,
    list_sources,
    exclude_match,
    mark_application_stale,
    record_source_run,
    restore_candidate,
    restore_match,
    save_candidate,
    save_search_config,
    save_tailored_resume,
    save_user_integration_credentials,
    set_source_enabled,
    set_user_portal_enabled,
    soft_delete_application,
    soft_delete_candidate,
    update_candidate,
    update_job_availability,
    update_job_employer_confirmation,
    update_user_integration_test_result,
    upsert_application,
    upsert_job,
    upsert_job_detailed,
    upsert_job_with_status,
    upsert_match,
    list_excluded_matches,
)
from .interview import generate_interview_prep, evaluate_mock_answer
from .upskill import calculate_skill_gap_heatmap, generate_learning_roadmap
from .lifecycle import detect_quiet_applications, draft_followup_note, sweep_stale_applications
from .pdf_verifier import audit_pdf
from .html_report import generate_offline_html_dashboard
from .security import PostingGuard, sanitize_job_description
from .notifications import (
    check_and_notify_followups,
    clear_all_notifications,
    generate_daily_digest,
    get_notifications as fetch_notifications,
    mark_as_read,
    mark_all_as_read,
    delete_notification as remove_notification,
)
from .analytics import calculate_funnel_analytics, calculate_outcome_calibration
from .deduplication import deduplicate_jobs, deduplicate_jobs_detailed
from .identity import EXTERNAL_ID_TRUST_KEY, IdentityTrust, strip_internal_identity_fields
from .employer_confirm import confirm_at_employer
from .export import export_markdown_to_docx, export_markdown_to_pdf
from .fetcher import classify_jd_status, fetch_full_job_description
from .ingestion import import_csv, import_json, import_json_url, import_rss_url, parse_browser_page_content
from .job_intelligence import analyze_job_intelligence
from .link_analyzer import analyze_job_links, evaluate_prepared_job, _finalize_job_dict
from .llm import get_llm_status
from .llm_matcher import analyze_semantic_match, enrich_matches_batch
from .location import location_matches
from .matching import evaluate_match
from .parsing import build_candidate_profile, extract_document_text
from .salary_estimator import estimate_compensation, passes_hide_below_lpa
from .scan_logger import finalize_and_log_scan, get_scan_log_path, read_scan_log_tail
from .scheduler import scheduler
from .crypto import mask_secret
from .ingestion_core.browser_worker import detect_browser_engine
from .ingestion_core.email_worker import check_email_ingestion_config, parse_alert_html_or_urls, test_imap_connection
from .ingestion_core.pipeline import score_and_filter_jobs, deduplicate_across_portals, to_legacy_job_dict
from .portal_config import (
    get_integration_schema,
    get_integrations_schema,
    load_portals_config,
    resolve_integration_credentials,
)
from .telemetry import get_jsonl_log_path, utc_now_iso
from .sources.manager import source_manager
from .tailoring import (
    build_cover_letter,
    build_outreach_message,
    build_resume_variant,
    build_screening_answers,
    build_short_outreach_note,
    verify_generated_cv_facts,
)
from .tracker import calculate_funnel_metrics, normalize_status, validate_status
import logging
from logging.handlers import RotatingFileHandler

# Daily-use persistent logging
log_dir = Path(__file__).resolve().parent.parent / "data"
log_dir.mkdir(parents=True, exist_ok=True)
log_file = log_dir / "job_agent.log"

logger = logging.getLogger("ai_job_agent")
logger.setLevel(logging.INFO)

if not logger.handlers:
    c_handler = logging.StreamHandler()
    c_handler.setLevel(logging.INFO)
    c_format = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    c_handler.setFormatter(c_format)
    logger.addHandler(c_handler)

    f_handler = RotatingFileHandler(log_file, maxBytes=5 * 1024 * 1024, backupCount=3)
    f_handler.setLevel(logging.INFO)
    f_format = logging.Formatter("%(asctime)s [%(levelname)s] [%(filename)s:%(lineno)d]: %(message)s")
    f_handler.setFormatter(f_format)
    logger.addHandler(f_handler)


@asynccontextmanager
async def lifespan(_: FastAPI):
    logger.info("Initializing AI Job Shortlist Agent database & services...")
    init_db()
    cleaned_runs = cleanup_orphaned_scan_runs()
    if cleaned_runs:
        logger.info("Startup guard marked %d orphaned 'running' scan_run(s) as 'interrupted'.", cleaned_runs)
    logger.info("Starting background scheduler (interval: %s min)...", settings.search_interval_minutes)
    scheduler.start()
    yield
    logger.info("Shutting down background scheduler...")
    scheduler.stop()


from fastapi.staticfiles import StaticFiles

app = FastAPI(title="AI Job Shortlist Agent", version="2.0.1", lifespan=lifespan)

frontend_dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if (frontend_dist / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(frontend_dist / "assets")), name="assets")


class JobInput(BaseModel):
    external_id: str | None = None
    title: str = Field(min_length=1)
    company: str = ""
    location: str = ""
    work_mode: str = "any"
    employment_type: str = "full-time"
    url: str = ""
    application_url: str = ""
    source: str = "manual"
    posted_at: str | None = None
    experience_text: str = ""
    description: str = Field(min_length=1)
    salary: str = ""


class ApplicationInput(BaseModel):
    status: str = "saved"
    notes: str = ""
    resume_variant: str = ""
    outreach_message: str = ""
    cover_letter: str = ""
    screening_answers: dict[str, str] = Field(default_factory=dict)
    recruiter_name: str = ""
    recruiter_contact: str = ""
    referral: str = ""
    via: str = ""
    blocker_reason: str = ""
    resume_version: str = "v1"
    score_at_apply: float | None = None
    applied_at: str | None = None
    next_followup_date: str | None = None
    restore_deleted: bool = False


class ExcludeMatchInput(BaseModel):
    reason: str = "no_longer_exists_not_relevant"
    notes: str = "No longer exists / Not relevant"


class SearchConfigInput(BaseModel):
    target_roles: list[str] = Field(default_factory=list)
    target_locations: list[str] = Field(default_factory=list)
    experience_min: float | None = None
    experience_max: float | None = None
    experience_years: float | None = None
    employment_types: list[str] = Field(default_factory=lambda: ["full-time"])
    work_modes: list[str] = Field(default_factory=lambda: ["any"])
    freshness: str = "any"
    target_companies: list[str] = Field(default_factory=list)
    excluded_companies: list[str] = Field(default_factory=list)
    excluded_keywords: list[str] = Field(default_factory=list)
    excluded_domains: list[str] = Field(default_factory=list)
    dealbreakers: list[str] = Field(default_factory=list)
    custom_portals: list[str] = Field(default_factory=list)
    salary_currency: str = "INR"
    salary_tolerance_pct: float = 10.0
    custom_ats_boards: list[str] = Field(default_factory=list)
    max_posting_age_days: int | None = None
    min_apply_score: float = 80.0
    min_salary: float | None = None
    hide_below_lpa: float | None = None
    strict_ctc_filter: bool = True
    target_country: str = "India"
    enabled_sources: list[str] = Field(default_factory=list)
    require_experience: bool = True
    min_skill_match: int = 1
    # User-editable skills used to drive discovery search queries
    discovery_skills: list[str] = Field(default_factory=list)
    # Default True preserves legacy role-accumulation contract; UI sets False when removing tags explicitly
    accumulate_roles: bool = True


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    frontend_dist_index = Path(__file__).resolve().parent.parent / "frontend" / "dist" / "index.html"
    if frontend_dist_index.exists():
        return frontend_dist_index.read_text(encoding="utf-8")
    template_path = Path(__file__).parent / "templates" / "index.html"
    return template_path.read_text(encoding="utf-8")


@app.get("/classic", response_class=HTMLResponse)
def classic_view() -> str:
    template_path = Path(__file__).parent / "templates" / "index.html"
    return template_path.read_text(encoding="utf-8")


@app.get("/health")
def health(response: Response) -> dict[str, str]:
    db_status = check_db_health()
    if not db_status.get("ok"):
        response.status_code = 503
        return {"status": "degraded", "version": app.version, "database": "error"}
    return {"status": "ok", "version": app.version, "database": "ok"}


# --- Candidate Resolution & Multi-User Matching ---

def resolve_candidate(request: Request, candidate_id: int | None = None) -> dict[str, Any] | None:
    if candidate_id is not None:
        cand = get_candidate(candidate_id)
        if not cand:
            raise HTTPException(status_code=404, detail=f"Candidate profile {candidate_id} not found.")
        return cand
    hdr = request.headers.get("x-candidate-id") or request.headers.get("X-Candidate-Id")
    if hdr is not None and str(hdr).strip() != "":
        try:
            hdr_id = int(str(hdr).strip())
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail="Invalid X-Candidate-Id header.") from exc
        cand = get_candidate(hdr_id)
        if not cand:
            raise HTTPException(status_code=404, detail=f"Candidate profile {hdr_id} not found.")
        return cand
    return get_candidate()


def _should_verify_live(job: dict[str, Any], force: bool = False) -> bool:
    """Return True if the job has a real HTTP URL whose availability should be live-checked."""
    if str(job.get("availability_status") or "").lower() == "closed":
        return False
    url = (job.get("url") or job.get("application_url") or "").strip()
    if is_test_or_dummy_url(url):
        return False
    if is_linkedin_url_or_source(url, str(job.get("source") or "")) and is_linkedin_in_cooldown():
        return False
    if force:
        return True
    last_checked = job.get("last_checked_at")
    if not last_checked:
        return True
    try:
        ts_str = str(last_checked).replace("Z", "+00:00")
        dt = datetime.fromisoformat(ts_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age_seconds = (datetime.now(timezone.utc) - dt).total_seconds()
        return age_seconds > 900  # 15-minute freshness window
    except Exception:
        return True


def _evaluate_jobs_for_candidate(
    candidate: dict[str, Any],
    config: dict[str, Any],
    verify_availability: bool = True,
    force_availability_check: bool = False,
) -> dict[str, int]:
    """Evaluate all stored jobs for a candidate and verify live availability of eligible matches."""
    cand_id = int(candidate["id"])
    jobs_list = list_jobs(limit=None)
    if not jobs_list:
        return {"evaluated": 0, "eligible": 0, "ignored": 0, "strong_matches": 0, "closed_rejected": 0}

    req_exp = bool(config.get("require_experience", True))
    min_skills = int(config.get("min_skill_match", 1))
    min_sal = config.get("min_salary")
    min_salary_val = float(min_sal) if min_sal is not None and str(min_sal).strip() != "" and float(min_sal) > 0 else None
    strict_ctc = bool(config.get("strict_ctc_filter", True))

    cand_dict = dict(candidate)
    if config.get("experience_years") is not None:
        try:
            cand_dict["total_experience"] = float(config["experience_years"])
        except (ValueError, TypeError):
            pass
    has_own_cfg = config.get("candidate_id") is not None
    cand_dict["target_locations"] = (
        config.get("target_locations")
        if (has_own_cfg and config.get("target_locations"))
        else (candidate.get("target_locations") or config.get("target_locations") or [])
    )
    cand_dict["target_country"] = config.get("target_country", "India")
    cand_dict["min_salary"] = min_salary_val
    cand_dict["strict_ctc_filter"] = strict_ctc

    evaluations: list[tuple[dict[str, Any], dict[str, Any]]] = []
    to_verify: list[tuple[int, dict[str, Any]]] = []

    for idx, job in enumerate(jobs_list):
        res = evaluate_match(
            cand_dict,
            job,
            require_experience=req_exp,
            min_skill_match=min_skills,
            min_salary=min_salary_val,
            strict_ctc=strict_ctc,
            search_config=config,
        )
        evaluations.append((job, res))
        if verify_availability and res["eligible"] and _should_verify_live(job, force=force_availability_check):
            to_verify.append((idx, job))

    # Live-verify only jobs that passed static matching gates
    if to_verify:
        checked_batch = verify_jobs_availability_batch([item[1] for item in to_verify], max_workers=10, timeout=4.0)
        for (idx, _), checked_job in zip(to_verify, checked_batch):
            avail_status = checked_job.get("availability_status") or "open"
            closed_reason = checked_job.get("closed_reason") or ""
            update_job_availability(int(checked_job["id"]), avail_status, closed_reason)
            if avail_status == "closed":
                updated_res = evaluate_match(
                    cand_dict,
                    checked_job,
                    require_experience=req_exp,
                    min_skill_match=min_skills,
                    min_salary=min_salary_val,
                    strict_ctc=strict_ctc,
                    search_config=config,
                )
                evaluations[idx] = (checked_job, updated_res)

    eligible_count = 0
    ignored_count = 0
    strong_matches = 0
    closed_rejected = 0

    for job, res in evaluations:
        upsert_match(cand_id, int(job["id"]), res)
        if res["eligible"]:
            eligible_count += 1
            if res["score"] >= 80.0:
                strong_matches += 1
        else:
            ignored_count += 1
            if any("Availability Gate Failed" in r for r in res.get("reasons", [])):
                closed_rejected += 1

    return {
        "evaluated": len(jobs_list),
        "eligible": eligible_count,
        "ignored": ignored_count,
        "strong_matches": strong_matches,
        "closed_rejected": closed_rejected,
    }


def run_matches_for_candidate(candidate_id: int, verify_availability: bool = True) -> int:
    candidate = get_candidate(candidate_id)
    if not candidate:
        return 0
    config = get_search_config(candidate_id)
    summary = _evaluate_jobs_for_candidate(
        candidate,
        config,
        verify_availability=verify_availability,
        force_availability_check=False,
    )
    return summary["evaluated"]


# --- Candidate Endpoints ---

@app.get("/api/candidates")
def get_all_candidates(include_deleted: bool = False) -> list[dict[str, Any]]:
    return list_candidates_with_stats(include_deleted=include_deleted)


@app.post("/api/candidates")
def create_new_candidate(payload: dict[str, Any]) -> dict[str, Any]:
    cand_id = create_candidate(payload)
    run_matches_for_candidate(cand_id)
    profile = get_candidate(cand_id)
    return {"candidate_id": cand_id, "profile": profile}


@app.get("/api/candidates/{candidate_id}")
def get_candidate_by_id(candidate_id: int) -> dict[str, Any]:
    cand = get_candidate(candidate_id)
    if not cand:
        raise HTTPException(status_code=404, detail="Candidate not found.")
    return cand


@app.put("/api/candidates/{candidate_id}")
def update_candidate_by_id(candidate_id: int, payload: dict[str, Any]) -> dict[str, str]:
    update_candidate(payload, candidate_id=candidate_id)
    run_matches_for_candidate(candidate_id)
    return {"status": "updated"}


@app.delete("/api/candidates/{candidate_id}")
def delete_candidate_endpoint(candidate_id: int) -> dict[str, Any]:
    success = soft_delete_candidate(candidate_id)
    if not success:
        raise HTTPException(status_code=400, detail="Cannot delete candidate: at least one active user profile must remain.")
    return {"status": "deleted", "candidate_id": candidate_id}


@app.post("/api/candidates/{candidate_id}/restore")
def restore_candidate_endpoint(candidate_id: int) -> dict[str, Any]:
    success = restore_candidate(candidate_id)
    if not success:
        raise HTTPException(status_code=404, detail="Candidate not found or already active.")
    return {"status": "restored", "candidate_id": candidate_id}


@app.post("/api/candidates/{candidate_id}/rematch")
def rematch_candidate_endpoint(candidate_id: int) -> dict[str, Any]:
    count = run_matches_for_candidate(candidate_id)
    return {"candidate_id": candidate_id, "matches_evaluated": count}


@app.post("/api/candidate/resume")
async def upload_resume(
    request: Request,
    file: UploadFile = File(...),
    candidate_id: int | None = Query(None),
    is_new_user: bool = Query(False)
) -> dict[str, Any]:
    content = await file.read()
    if len(content) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Resume file is too large.")
    try:
        text = extract_document_text(file.filename or "resume.txt", content)
        profile = build_candidate_profile(text)
        
        target_cand_id = None
        if is_new_user:
            target_cand_id = create_candidate(profile)
        elif candidate_id is not None:
            target_cand_id = save_candidate(profile, candidate_id=candidate_id)
        else:
            hdr = request.headers.get("x-candidate-id") or request.headers.get("X-Candidate-Id")
            if hdr:
                try:
                    target_cand_id = save_candidate(profile, candidate_id=int(hdr))
                except (ValueError, TypeError):
                    target_cand_id = save_candidate(profile)
            else:
                target_cand_id = save_candidate(profile)
        
        # Auto-match existing persisted jobs against the target candidate
        run_matches_for_candidate(target_cand_id)
        updated_profile = get_candidate(target_cand_id)
        return {"candidate_id": target_cand_id, "profile": updated_profile}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/candidate")
def get_current_candidate(request: Request, candidate_id: int | None = None) -> dict[str, Any]:
    profile = resolve_candidate(request, candidate_id)
    if not profile:
        raise HTTPException(status_code=404, detail="No candidate profile found.")
    return profile


@app.put("/api/candidate")
def update_current_candidate(payload: dict[str, Any], request: Request, candidate_id: int | None = None) -> dict[str, str]:
    cand = resolve_candidate(request, candidate_id)
    cand_id = int(cand["id"]) if cand else None
    update_candidate(payload, candidate_id=cand_id)
    if cand_id:
        run_matches_for_candidate(cand_id)
    return {"status": "updated"}


# --- Search Config & Discovery Endpoints ---

@app.get("/api/search/config")
def read_search_config(request: Request, candidate_id: int | None = None) -> dict[str, Any]:
    cand = resolve_candidate(request, candidate_id)
    cand_id = int(cand["id"]) if cand else 1
    cfg = get_search_config(candidate_id=cand_id)
    if cand and cand.get("total_experience") is not None:
        cfg["experience_years"] = cand["total_experience"]
    return cfg


@app.post("/api/search/config")
def write_search_config(payload: SearchConfigInput, request: Request, candidate_id: int | None = None) -> dict[str, str]:
    cand = resolve_candidate(request, candidate_id)
    cand_id = int(cand["id"]) if cand else 1
    data = payload.model_dump()
    if "hide_below_lpa" not in payload.model_fields_set:
        data.pop("hide_below_lpa", None)
    accumulate = bool(data.pop("accumulate_roles", True))
    save_search_config(data, candidate_id=cand_id, accumulate_roles=accumulate)
    if payload.experience_years is not None:
        try:
            update_candidate({"total_experience": float(payload.experience_years)}, candidate_id=cand_id)
        except Exception:
            pass
    return {"status": "saved"}


class BrowserLaunchInput(BaseModel):
    url: str = "https://www.naukri.com"


@app.post("/api/browser/launch")
def launch_browser(payload: BrowserLaunchInput | None = None) -> dict[str, Any]:
    target_url = (payload.url if payload else "https://www.naukri.com") or "https://www.naukri.com"
    return launch_browser_session(target_url)


@app.get("/api/browser/status")
def get_browser_status() -> dict[str, Any]:
    return check_browser_status()


class BrowserAssistedScanInput(BaseModel):
    url: str
    source: str = "browser"


@app.get("/api/browser/search-urls")
def get_browser_search_urls(request: Request, candidate_id: int | None = None) -> dict[str, str]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else None
    config = get_search_config(candidate_id=cand_id)
    return browser_discovery.generate_search_urls(config, candidate)


@app.post("/api/browser/assisted-scan")
def run_browser_assisted_scan(
    payload: BrowserAssistedScanInput,
    request: Request,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else None
    config = get_search_config(candidate_id=cand_id)
    target_locations = config.get("target_locations", ["Remote", "Bangalore", "Hyderabad"])
    target_country = config.get("target_country", settings.target_country)
    src_name = payload.source or "browser"
    started_monotonic = time.monotonic()
    scan_run_id: int | None = None
    try:
        scan_run_id = create_scan_run(
            trigger_type="browser_assisted",
            source_filter=src_name,
            candidate_id=cand_id,
            target_roles=config.get("target_roles", []),
            target_locations=target_locations,
        )
    except Exception as exc:
        logger.warning("Failed to create browser scan_run record: %s", exc)

    try:
        scan_res = browser_discovery.run_browser_scan(payload.url, source_name=src_name)
        duration_ms = max(0, int((time.monotonic() - started_monotonic) * 1000))
        if scan_res.get("status") != "success":
            err_msg = scan_res.get("message") or scan_res.get("error") or "Browser-assisted extraction did not complete"
            run_id = record_source_run(
                source_name=src_name,
                status="BROWSER_LOGIN_REQUIRED" if "login" in err_msg.lower() else "ERROR",
                found=0,
                saved=0,
                failed=0 if "login" in err_msg.lower() else 1,
                duration_ms=duration_ms,
                error=err_msg,
                scan_run_id=scan_run_id,
                display_name=src_name.replace("_", " ").title(),
                mode="BROWSER",
                raw_found=0,
                url=payload.url,
            )
            finalize_and_log_scan(
                scan_run_id,
                trigger_type="browser_assisted",
                source_filter=src_name,
                started_monotonic=started_monotonic,
                search_config=config,
                stats={
                    src_name: {
                        "run_id": run_id,
                        "display_name": src_name.replace("_", " ").title(),
                        "mode": "BROWSER",
                        "run_status": "BROWSER_LOGIN_REQUIRED" if "login" in err_msg.lower() else "ERROR",
                        "raw_found": 0,
                        "error": err_msg,
                        "duration_ms": duration_ms,
                        "url": payload.url,
                    }
                },
            )
            return {**scan_res, "scan_run_id": scan_run_id}

        extracted_jobs = scan_res.get("jobs", [])
        if not extracted_jobs:
            run_id = record_source_run(
                source_name=src_name,
                status="NO_RESULTS",
                found=0,
                saved=0,
                failed=0,
                duration_ms=duration_ms,
                scan_run_id=scan_run_id,
                display_name=src_name.replace("_", " ").title(),
                mode="BROWSER",
                raw_found=0,
                url=payload.url,
            )
            finalize_and_log_scan(
                scan_run_id,
                trigger_type="browser_assisted",
                source_filter=src_name,
                started_monotonic=started_monotonic,
                search_config=config,
                stats={
                    src_name: {
                        "run_id": run_id,
                        "display_name": src_name.replace("_", " ").title(),
                        "mode": "BROWSER",
                        "run_status": "NO_RESULTS",
                        "raw_found": 0,
                        "duration_ms": duration_ms,
                        "message": "No job cards extracted from page",
                        "url": payload.url,
                    }
                },
            )
            return {"status": "success", "scan_run_id": scan_run_id, "extracted": 0, "eligible": 0, "jobs": []}

        # Strict location filter
        location_passed = [
            j for j in extracted_jobs
            if location_matches(j.get("location", ""), target_locations, target_country)
        ]
        loc_rejected = len(extracted_jobs) - len(location_passed)

        # Deduplicate
        deduped, dup_count = deduplicate_jobs(location_passed)

        eligible_count = 0
        strong_matches = 0
        cand_dict = dict(candidate) if candidate else {}
        cand_dict["target_locations"] = target_locations
        cand_dict["target_country"] = target_country

        saved_jobs = []
        failed_jobs = 0
        for job_data in deduped:
            try:
                job_data = fetch_full_job_description(job_data, check_availability=True)

                job_id = upsert_job(job_data)
                job_data["id"] = job_id
                saved_jobs.append(job_data)

                if candidate:
                    result = evaluate_match(
                        cand_dict,
                        job_data,
                        require_experience=bool(config.get("require_experience", True)),
                        min_skill_match=int(config.get("min_skill_match", 1)),
                        search_config=config,
                    )
                    upsert_match(int(candidate["id"]), job_id, result)
                    if result["eligible"]:
                        eligible_count += 1
                        if result["score"] >= 80.0:
                            strong_matches += 1
            except Exception as job_exc:
                failed_jobs += 1
                logger.warning(
                    "Browser-assisted ingestion failed for source=%s external_id=%s (%s)",
                    src_name,
                    job_data.get("external_id"),
                    type(job_exc).__name__,
                )

        run_status = (
            "partial"
            if (saved_jobs and failed_jobs)
            else ("error" if (failed_jobs and not saved_jobs) else "success")
        )
        source_run_status = (
            "PARTIAL"
            if (saved_jobs and failed_jobs)
            else ("FAILED" if (failed_jobs and not saved_jobs) else ("SUCCESS" if extracted_jobs else "NO_RESULTS"))
        )
        duration_ms = max(0, int((time.monotonic() - started_monotonic) * 1000))
        run_id = record_source_run(
            source_name=src_name,
            status=source_run_status,
            found=len(extracted_jobs),
            saved=len(saved_jobs),
            failed=failed_jobs,
            duration_ms=duration_ms,
            scan_run_id=scan_run_id,
            display_name=src_name.replace("_", " ").title(),
            mode="BROWSER",
            raw_found=len(extracted_jobs),
            url=payload.url,
        )
        finalize_and_log_scan(
            scan_run_id,
            trigger_type="browser_assisted",
            source_filter=src_name,
            started_monotonic=started_monotonic,
            search_config=config,
            stats={
                src_name: {
                    "run_id": run_id,
                    "display_name": src_name.replace("_", " ").title(),
                    "mode": "BROWSER",
                    "run_status": source_run_status,
                    "raw_found": len(extracted_jobs),
                    "found": len(extracted_jobs),
                    "duration_ms": duration_ms,
                    "message": f"Extracted {len(extracted_jobs)} cards",
                    "url": payload.url,
                }
            },
            per_source_breakdown={
                src_name: {
                    "display_name": src_name.replace("_", " ").title(),
                    "mode": "BROWSER",
                    "raw_found": len(extracted_jobs),
                    "jobs_saved": len(saved_jobs),
                    "jobs_failed": failed_jobs,
                    "location_rejected": loc_rejected,
                    "duplicates_skipped": dup_count,
                    "eligible": eligible_count,
                    "url": payload.url,
                    "duration_ms": duration_ms,
                }
            },
            raw_found=len(extracted_jobs),
            location_passed=len(location_passed),
            location_rejected=loc_rejected,
            deduplicated=len(saved_jobs),
            duplicates_skipped=dup_count,
            eligible=eligible_count,
            strong_matches=strong_matches,
        )

        return {
            "status": run_status,
            "scan_run_id": scan_run_id,
            "url": payload.url,
            "extracted": len(extracted_jobs),
            "location_passed": len(location_passed),
            "saved": len(saved_jobs),
            "failed": failed_jobs,
            "eligible": eligible_count,
            "jobs": saved_jobs,
        }
    except Exception as exc:
        finalize_and_log_scan(
            scan_run_id,
            trigger_type="browser_assisted",
            source_filter=src_name,
            started_monotonic=started_monotonic,
            search_config=config,
            stats={},
            error_message=str(exc),
        )
        raise


def _get_hide_below_lpa(config: dict[str, Any] | None) -> float | None:
    if not config:
        return None
    raw = config.get("hide_below_lpa")
    try:
        val = float(raw) if raw is not None and str(raw).strip() != "" else None
        return val if val is not None and val > 0 else None
    except (ValueError, TypeError):
        return None


def _filter_low_ctc_items(
    items: list[dict[str, Any]],
    candidate: dict[str, Any] | None,
    hide_below_lpa: float | None,
    *,
    attach_comp: bool = False,
) -> list[dict[str, Any]]:
    if not items or (not hide_below_lpa and not attach_comp):
        return items
    kept: list[dict[str, Any]] = []
    for item in items:
        comp = estimate_compensation(item, candidate)
        if hide_below_lpa and not passes_hide_below_lpa(item, candidate, hide_below_lpa, comp=comp):
            continue
        if attach_comp:
            item["compensation_analysis"] = comp
            if not item.get("salary") and comp["is_stated"]:
                item["salary"] = comp["stated_package"]
        kept.append(item)
    return kept


@app.get("/api/search/status")
def get_search_status(
    request: Request,
    candidate_id: int | None = None,
    include_older: bool = False,
    include_low_ctc: bool = False,
) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    config = get_search_config(candidate_id=cand_id)
    max_age_days = None if include_older else settings.max_display_job_age_days
    hide_below = None if include_low_ctc else _get_hide_below_lpa(config)
    sources = list_sources()
    enabled_sources = [s for s in sources if s.get("enabled")]
    runs = list_source_runs(limit=5)
    scan_runs = list_scan_runs(limit=1)
    if max_age_days or hide_below:
        visible_jobs = _filter_low_ctc_items(
            list_jobs(limit=None, include_description=False, max_age_days=max_age_days),
            candidate,
            hide_below,
        )
        total_jobs = len(visible_jobs)
    else:
        total_jobs = count_jobs()
    matches = _filter_low_ctc_items(
        list_matches(cand_id, include_description=False, max_age_days=max_age_days),
        candidate,
        hide_below,
    )
    eligible_matches = [m for m in matches if m.get("eligible")]
    scheduler_status = scheduler.get_status()
    last_run = runs[0] if runs else None

    return {
        "status": "active" if scheduler_status.get("running") else "idle",
        "search_config": config,
        "scheduler": scheduler_status,
        "sources": {
            "total": len(sources),
            "enabled": len(enabled_sources),
            "enabled_names": [s["name"] for s in enabled_sources],
        },
        "stats": {
            "total_jobs": total_jobs,
            "total_matches": len(matches),
            "eligible_matches": len(eligible_matches),
        },
        "last_run": last_run,
        "last_scan_run": scan_runs[0] if scan_runs else None,
        "recent_runs": runs,
    }


@app.post("/api/search/run")
def run_discovery_scan(
    request: Request,
    payload: dict[str, Any] | None = None,
    candidate_id: int | None = None
) -> dict[str, Any]:
    cand = resolve_candidate(request, candidate_id)
    cand_id = int(cand["id"]) if cand else 1
    source_filter = (payload or {}).get("source")
    config = get_search_config(candidate_id=cand_id)
    candidate = cand
    target_locations = config.get("target_locations", ["Remote", "Bangalore", "Hyderabad"])
    target_country = config.get("target_country", settings.target_country)

    started_monotonic = time.monotonic()
    scan_run_id: int | None = None
    try:
        scan_run_id = create_scan_run(
            trigger_type="manual",
            source_filter=source_filter or "all",
            candidate_id=int(cand["id"]) if cand else None,
            target_roles=config.get("target_roles", []),
            target_locations=target_locations,
        )
    except Exception as exc:
        logger.warning("Failed to create scan_run record: %s", exc)

    stats: dict[str, Any] = {}
    per_source_breakdown: dict[str, dict[str, Any]] = {}
    raw_fetched_count = 0
    location_passed_jobs: list[Any] = []
    location_rejected_count = 0
    enriched_jobs: list[dict[str, Any]] = []
    dup_count = 0
    eligible_count = 0
    closed_rejected_count = 0
    skill_rejected_count = 0
    experience_rejected_count = 0
    ctc_rejected_count = 0
    insufficient_jd_count = 0
    strong_matches = 0

    try:
        logger.info("Starting multi-source job discovery scan (scan_id: %s, filter: %s, target_country: %s)...", scan_run_id, source_filter or "all", target_country)
        discovered, stats = source_manager.run_discovery(config, source_filter=source_filter, scan_run_id=scan_run_id)
        raw_fetched_count = len(discovered)
        logger.info("Raw discovery fetched %d jobs across %d sources.", raw_fetched_count, len(stats))

        # Initialize per-source tracking breakdown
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
                "full_jds": 0,
                "insufficient_jd": 0,
                "skill_rejected": 0,
                "experience_rejected": 0,
                "eligible": 0,
                "message": s_info.get("message", ""),
                "url": s_info.get("url", ""),
                "duration_ms": s_info.get("duration_ms", 0),
            }

        # 1. Deterministic Strict Location Filter
        for j in discovered:
            src = j.source if j.source in per_source_breakdown else "unknown"
            if location_matches(j.location, target_locations, target_country):
                location_passed_jobs.append(j)
            else:
                location_rejected_count += 1
                if src in per_source_breakdown:
                    per_source_breakdown[src]["location_rejected"] += 1

        # 2. Ingest & Deduplicate
        job_dicts = [{
            "external_id": j.external_id,
            "title": j.title,
            "company": j.company,
            "location": j.location,
            "work_mode": j.work_mode,
            "employment_type": j.employment_type,
            "url": j.url,
            "application_url": j.application_url,
            "source": j.source,
            "posted_at": j.posted_at,
            "experience_text": j.experience_text,
            "description": j.description,
            "salary": j.salary,
            "skills": j.skills,
            "raw": j.raw_data,
            "availability_status": (j.raw_data or {}).get("availability_status", ""),
            "closed_reason": (j.raw_data or {}).get("closed_reason", ""),
            "jd_status": classify_jd_status(j.description),
            EXTERNAL_ID_TRUST_KEY: j.identity_trust,
        } for j in location_passed_jobs]

        unique_jobs, dup_count = deduplicate_jobs(job_dicts)
        unique_ext_ids = {j.get("external_id") for j in unique_jobs if j.get("external_id")}
        for j in job_dicts:
            src = j.get("source", "unknown")
            if j.get("external_id") and j.get("external_id") not in unique_ext_ids:
                if src in per_source_breakdown:
                    per_source_breakdown[src]["duplicates_skipped"] += 1

        # 3. Fetch Full Canonical Job Description & Quality Classification (Parallelized)
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as executor:
            enriched_jobs = list(executor.map(lambda j: fetch_full_job_description(j, timeout=6.0), unique_jobs))

        for enriched in enriched_jobs:
            src = enriched.get("source", "unknown")
            if enriched.get("jd_status") == "FULL_JD_AVAILABLE" and src in per_source_breakdown:
                per_source_breakdown[src]["full_jds"] += 1

        for s_bd in per_source_breakdown.values():
            s_bd["jobs_saved"] = 0
            s_bd["jobs_failed"] = 0

        saved_pairs: list[tuple[dict[str, Any], int]] = []
        jobs_failed_count = 0
        for j in enriched_jobs:
            src = j.get("source", "unknown")
            try:
                j_id = upsert_job(j)
                saved_pairs.append((j, j_id))
                if src in per_source_breakdown:
                    per_source_breakdown[src]["jobs_saved"] += 1
            except Exception as job_exc:
                jobs_failed_count += 1
                if src in per_source_breakdown:
                    per_source_breakdown[src]["jobs_failed"] += 1
                logger.warning(
                    "Scan job upsert failed for source=%s external_id=%s (%s)",
                    src,
                    j.get("external_id"),
                    type(job_exc).__name__,
                )

        # 4. Auto-match if candidate exists (with strict CTC filter)
        min_sal = config.get("min_salary")
        min_salary_val = None
        if min_sal is not None and str(min_sal).strip() != "":
            try:
                min_salary_val = float(min_sal) if float(min_sal) > 0 else None
            except (ValueError, TypeError):
                min_salary_val = None
        strict_ctc = bool(config.get("strict_ctc_filter", True))

        if candidate:
            cand_dict = dict(candidate)
            if config.get("experience_years") is not None:
                try:
                    cand_dict["total_experience"] = float(config["experience_years"])
                except (ValueError, TypeError):
                    pass
            cand_dict["target_locations"] = target_locations
            cand_dict["target_country"] = target_country
            cand_dict["min_salary"] = min_salary_val
            cand_dict["strict_ctc_filter"] = strict_ctc
            req_exp = bool(config.get("require_experience", True))
            min_skills = int(config.get("min_skill_match", 1))
            for j_dict, j_id in saved_pairs:
                src = j_dict.get("source", "unknown")
                try:
                    result = evaluate_match(
                        cand_dict,
                        j_dict,
                        require_experience=req_exp,
                        min_skill_match=min_skills,
                        min_salary=min_salary_val,
                        strict_ctc=strict_ctc,
                        search_config=config,
                    )
                    upsert_match(int(candidate["id"]), j_id, result)
                    if result["eligible"]:
                        eligible_count += 1
                        if src in per_source_breakdown:
                            per_source_breakdown[src]["eligible"] += 1
                        if result["score"] >= 80.0:
                            strong_matches += 1
                    else:
                        if result.get("decision") == "insufficient_jd":
                            insufficient_jd_count += 1
                            if src in per_source_breakdown:
                                per_source_breakdown[src]["insufficient_jd"] += 1
                        else:
                            reasons = " ".join(result.get("reasons", []))
                            if "Availability Gate Failed" in reasons:
                                closed_rejected_count += 1
                            elif "CTC Gate Failed" in reasons:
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
                except Exception as match_exc:
                    jobs_failed_count += 1
                    if src in per_source_breakdown:
                        per_source_breakdown[src]["jobs_failed"] += 1
                    logger.warning(
                        "Scan job match failed for source=%s external_id=%s (%s)",
                        src,
                        j_dict.get("external_id"),
                        type(match_exc).__name__,
                    )
        elif min_salary_val:
            from .salary_estimator import evaluate_ctc_gate
            for j_dict in enriched_jobs:
                src = j_dict.get("source", "unknown")
                passes, reason, _ = evaluate_ctc_gate(j_dict, None, min_salary_val)
                if not passes:
                    ctc_rejected_count += 1
                    if src in per_source_breakdown:
                        per_source_breakdown[src]["ctc_rejected"] += 1
                else:
                    eligible_count += 1
                    if src in per_source_breakdown:
                        per_source_breakdown[src]["eligible"] += 1

        # Ensure all jobs in database are evaluated statically against updated search config
        # without re-running slow live HTTP availability checks on already-known postings.
        if candidate:
            run_matches_for_candidate(cand_id, verify_availability=False)

        total_matches_count = 0
        total_eligible_count = 0
        if candidate:
            with get_conn() as conn:
                tot_row = conn.execute(
                    "SELECT count(*) as total, sum(case when eligible=1 then 1 else 0 end) as eligible FROM matches WHERE candidate_id=? AND is_deleted=0",
                    (cand_id,)
                ).fetchone()
                total_matches_count = tot_row["total"] if tot_row and tot_row["total"] else 0
                total_eligible_count = tot_row["eligible"] if tot_row and tot_row["eligible"] else 0

        finalize_and_log_scan(
            scan_run_id,
            trigger_type="manual",
            source_filter=source_filter or "all",
            started_monotonic=started_monotonic,
            search_config=config,
            stats=stats,
            per_source_breakdown=per_source_breakdown,
            raw_found=raw_fetched_count,
            location_passed=len(location_passed_jobs),
            location_rejected=location_rejected_count,
            deduplicated=len(enriched_jobs),
            duplicates_skipped=dup_count,
            ctc_rejected=ctc_rejected_count,
            skill_rejected=skill_rejected_count,
            experience_rejected=experience_rejected_count,
            insufficient_jd=insufficient_jd_count,
            eligible=eligible_count,
            strong_matches=strong_matches,
        )
    except Exception as exc:
        finalize_and_log_scan(
            scan_run_id,
            trigger_type="manual",
            source_filter=source_filter or "all",
            started_monotonic=started_monotonic,
            search_config=config,
            stats=stats,
            per_source_breakdown=per_source_breakdown,
            raw_found=raw_fetched_count,
            location_passed=len(location_passed_jobs),
            location_rejected=location_rejected_count,
            deduplicated=len(enriched_jobs),
            duplicates_skipped=dup_count,
            ctc_rejected=ctc_rejected_count,
            skill_rejected=skill_rejected_count,
            experience_rejected=experience_rejected_count,
            insufficient_jd=insufficient_jd_count,
            eligible=eligible_count,
            strong_matches=strong_matches,
            error_message=str(exc),
        )
        raise

    logger.info(
        "Discovery scan #%s finished: %d raw, %d loc passed (%d rejected), %d deduped (%d dups), %d ctc rejected, %d eligible matches (total eligible: %d).",
        scan_run_id,
        raw_fetched_count,
        len(location_passed_jobs),
        location_rejected_count,
        len(enriched_jobs),
        dup_count,
        ctc_rejected_count,
        eligible_count,
        total_eligible_count,
    )

    scan_status = (
        "partial"
        if (saved_pairs and jobs_failed_count)
        else ("error" if (jobs_failed_count and not saved_pairs) else "success")
    )
    return {
        "status": scan_status,
        "scan_run_id": scan_run_id,
        "raw_fetched": raw_fetched_count,
        "location_rejected": location_rejected_count,
        "closed_rejected": closed_rejected_count,
        "ctc_rejected": ctc_rejected_count,
        "discovered": len(location_passed_jobs),
        "deduplicated": len(enriched_jobs),
        "saved": len(saved_pairs),
        "failed": jobs_failed_count,
        "duplicates_skipped": dup_count,
        "insufficient_jd": insufficient_jd_count,
        "skill_rejected": skill_rejected_count,
        "experience_rejected": experience_rejected_count,
        "eligible": eligible_count,
        "new_eligible": eligible_count,
        "total_eligible": total_eligible_count,
        "total_matches": total_matches_count,
        "strong_matches": strong_matches,
        "stats": stats,
        "source_breakdown": list(per_source_breakdown.values()),
    }


# --- Sources Management ---

@app.get("/api/sources")
def get_sources() -> list[dict[str, Any]]:
    return list_sources()


@app.post("/api/sources/{source_name}/enable")
def enable_source(
    source_name: str,
    request: Request,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    cand = resolve_candidate(request, candidate_id)
    cand_id = int(cand["id"]) if cand else None
    enabled_list = set_user_portal_enabled(cand_id, source_name, True)
    return {"status": "enabled", "source": source_name, "candidate_id": cand_id, "enabled_sources": enabled_list}


@app.post("/api/sources/{source_name}/disable")
def disable_source(
    source_name: str,
    request: Request,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    cand = resolve_candidate(request, candidate_id)
    cand_id = int(cand["id"]) if cand else None
    enabled_list = set_user_portal_enabled(cand_id, source_name, False)
    return {"status": "disabled", "source": source_name, "candidate_id": cand_id, "enabled_sources": enabled_list}


class PortalTogglePayload(BaseModel):
    enabled: bool


class IntegrationSavePayload(BaseModel):
    config: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, str] = Field(default_factory=dict)


class CustomAtsBoardsPayload(BaseModel):
    boards: list[str] = Field(default_factory=list)


class QuickImportAlertPayload(BaseModel):
    portal_id: str = "auto"
    content: str
    subject: str = ""
    persist: bool = True


@app.get("/api/portals/health")
def get_portals_health(
    request: Request,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    cand = resolve_candidate(request, candidate_id)
    cand_id = int(cand["id"]) if cand else None
    portals = get_source_health_summary(candidate_id=cand_id)
    email_res = resolve_integration_credentials(cand_id, "email_alerts")
    browser_info = detect_browser_engine()
    jsonl_path = get_jsonl_log_path()
    return {
        "schema_version": load_portals_config().schema_version,
        "candidate_id": cand_id,
        "portals": portals,
        "runtime": {
            "browser_worker": browser_info,
            "email_ingestion": {
                "configured": email_res.configured,
                "source": email_res.source,
                "missing_fields": email_res.missing_fields,
            },
            "jsonl_log": str(jsonl_path) if jsonl_path else None,
            "debug_scraper": settings.debug_scraper,
        },
        "generated_at": utc_now_iso(),
    }


@app.get("/api/portals/{site_id}/history")
def get_single_portal_history(
    site_id: str,
    request: Request,
    limit: int = Query(default=10, ge=1, le=50),
    candidate_id: int | None = None,
) -> dict[str, Any]:
    cand = resolve_candidate(request, candidate_id)
    cand_id = int(cand["id"]) if cand else None
    history = get_portal_run_history(site_id, limit=limit, candidate_id=cand_id)
    return {"site_id": site_id, "candidate_id": cand_id, "runs": history}


@app.post("/api/portals/{site_id}/toggle")
def toggle_portal_enabled(
    site_id: str,
    payload: PortalTogglePayload,
    request: Request,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    """Strictly per-user portal toggle persisted in search_configs.enabled_sources_json."""
    cand = resolve_candidate(request, candidate_id)
    cand_id = int(cand["id"]) if cand else None
    enabled = bool(payload.enabled)
    enabled_list = set_user_portal_enabled(cand_id, site_id, enabled)
    return {
        "site_id": site_id,
        "candidate_id": cand_id,
        "enabled": enabled,
        "enabled_sources": enabled_list,
    }


@app.get("/api/integrations")
def list_user_integrations(
    request: Request,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    cand = resolve_candidate(request, candidate_id)
    cand_id = int(cand["id"]) if cand else None
    scfg = get_search_config(candidate_id=cand_id)
    schemas = get_integrations_schema()
    items: list[dict[str, Any]] = []
    for schema in schemas:
        stored = get_user_integration_credentials(cand_id, schema.id, decrypt_secrets=True) if cand_id is not None else None
        resolved = resolve_integration_credentials(cand_id, schema.id)
        secret_masks: dict[str, str] = {}
        has_secrets: dict[str, bool] = {}
        for fdef in schema.fields:
            if fdef.secret:
                val = (stored.get("secrets", {}) if stored else {}).get(fdef.key) or ""
                if not val and resolved.source == "env":
                    val = resolved.secrets.get(fdef.key, "")
                has_secrets[fdef.key] = bool(val)
                secret_masks[fdef.key] = mask_secret(val)

        cfg_values: dict[str, Any] = {}
        for fdef in schema.fields:
            if not fdef.secret:
                if stored and fdef.key in (stored.get("config") or {}):
                    cfg_values[fdef.key] = stored["config"][fdef.key]
                elif resolved.source == "env" and fdef.key in resolved.config:
                    cfg_values[fdef.key] = resolved.config[fdef.key]
                elif fdef.default is not None:
                    cfg_values[fdef.key] = fdef.default
                else:
                    cfg_values[fdef.key] = ""

        items.append({
            **schema.model_dump(),
            "configured": resolved.configured,
            "credential_source": resolved.source,
            "missing_fields": resolved.missing_fields,
            "config_values": cfg_values,
            "has_secrets": has_secrets,
            "secret_masks": secret_masks,
            "last_tested_at": stored.get("last_tested_at") if stored else None,
            "last_test_status": stored.get("last_test_status") if stored else None,
            "last_test_message": stored.get("last_test_message") if stored else None,
            "decrypt_error": stored.get("decrypt_error") if stored else "",
        })
    return {
        "candidate_id": cand_id,
        "integrations": items,
        "custom_ats_boards": scfg.get("custom_ats_boards") or [],
    }


@app.put("/api/integrations/ats-boards/custom")
def save_custom_ats_boards(
    payload: CustomAtsBoardsPayload,
    request: Request,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    cand = resolve_candidate(request, candidate_id)
    cand_id = int(cand["id"]) if cand else None
    cleaned = list(dict.fromkeys(str(b).strip() for b in payload.boards if str(b).strip()))
    scfg = get_search_config(candidate_id=cand_id)
    scfg["custom_ats_boards"] = cleaned
    save_search_config(scfg, candidate_id=cand_id, accumulate_roles=False)
    return {"candidate_id": cand_id, "custom_ats_boards": cleaned}


@app.put("/api/integrations/{integration_id}")
def save_user_integration(
    integration_id: str,
    payload: IntegrationSavePayload,
    request: Request,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    schema = get_integration_schema(integration_id)
    if schema is None:
        raise HTTPException(status_code=404, detail=f"Unknown integration '{integration_id}'")
    cand = resolve_candidate(request, candidate_id)
    if not cand:
        raise HTTPException(status_code=400, detail="No active user profile found.")
    cand_id = int(cand["id"])
    allowed_cfg = {f.key for f in schema.fields if not f.secret}
    allowed_sec = {f.key for f in schema.fields if f.secret}
    clean_cfg = {k: v for k, v in (payload.config or {}).items() if k in allowed_cfg}
    clean_sec = {k: str(v) for k, v in (payload.secrets or {}).items() if k in allowed_sec}
    save_user_integration_credentials(cand_id, integration_id, clean_cfg, clean_sec)
    resolved = resolve_integration_credentials(cand_id, integration_id)
    return {
        "integration_id": integration_id,
        "candidate_id": cand_id,
        "configured": resolved.configured,
        "credential_source": resolved.source,
        "missing_fields": resolved.missing_fields,
    }


@app.delete("/api/integrations/{integration_id}")
def delete_user_integration(
    integration_id: str,
    request: Request,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    cand = resolve_candidate(request, candidate_id)
    if not cand:
        raise HTTPException(status_code=400, detail="No active user profile found.")
    deleted = delete_user_integration_credentials(int(cand["id"]), integration_id)
    return {"integration_id": integration_id, "deleted": deleted}


def _probe_integration_live(integration_id: str, vals: dict[str, Any]) -> tuple[bool, str]:
    import httpx as _httpx

    if integration_id == "jooble":
        domain = str(vals.get("region_domain") or "in.jooble.org").strip().replace("https://", "").replace("http://", "").strip("/")
        api_key = str(vals.get("api_key") or "").strip()
        if not api_key:
            return False, "Missing Jooble API Key."
        try:
            r = _httpx.post(f"https://{domain}/api/{api_key}", json={"keywords": "engineer", "page": "1"}, timeout=10.0)
            if r.status_code == 200:
                data = r.json()
                total = data.get("totalCount")
                return True, f"Connected to {domain} (HTTP 200, totalCount={total})."
            return False, f"{domain} returned HTTP {r.status_code}: {r.text[:160]}"
        except Exception as exc:
            return False, f"Connection failed: {type(exc).__name__}: {exc}"

    if integration_id == "adzuna":
        country = str(vals.get("country_code") or "in").strip().lower()
        app_id = str(vals.get("app_id") or "").strip()
        app_key = str(vals.get("app_key") or "").strip()
        if not (app_id and app_key):
            return False, "Missing Adzuna App ID or App Key."
        try:
            r = _httpx.get(
                f"https://api.adzuna.com/v1/api/jobs/{country}/search/1",
                params={"app_id": app_id, "app_key": app_key, "results_per_page": 1, "what": "engineer"},
                timeout=10.0,
            )
            if r.status_code == 200:
                cnt = r.json().get("count")
                return True, f"Connected to Adzuna ({country}) (HTTP 200, count={cnt})."
            return False, f"Adzuna returned HTTP {r.status_code}: {r.text[:160]}"
        except Exception as exc:
            return False, f"Connection failed: {type(exc).__name__}: {exc}"

    if integration_id == "search_discovery":
        provider = str(vals.get("provider") or "serper").strip().lower()
        try:
            if provider == "serper":
                key = str(vals.get("serper_api_key") or "").strip()
                if not key:
                    return False, "Missing Serper API Key."
                r = _httpx.post("https://google.serper.dev/search", headers={"X-API-KEY": key}, json={"q": "software engineer", "num": 1}, timeout=10.0)
                return (r.status_code == 200, f"Serper returned HTTP {r.status_code}" + ("" if r.status_code == 200 else f": {r.text[:140]}"))
            if provider == "brave":
                key = str(vals.get("brave_search_api_key") or "").strip()
                if not key:
                    return False, "Missing Brave Search API Key."
                r = _httpx.get("https://api.search.brave.com/res/v1/web/search", headers={"X-Subscription-Token": key}, params={"q": "software engineer", "count": 1}, timeout=10.0)
                return (r.status_code == 200, f"Brave Search returned HTTP {r.status_code}" + ("" if r.status_code == 200 else f": {r.text[:140]}"))
            if provider == "google_cse":
                key = str(vals.get("google_cse_api_key") or "").strip()
                cx = str(vals.get("google_cse_cx") or "").strip()
                if not (key and cx):
                    return False, "Missing Google CSE API Key or Engine ID (CX)."
                r = _httpx.get("https://www.googleapis.com/customsearch/v1", params={"key": key, "cx": cx, "q": "software engineer", "num": 1}, timeout=10.0)
                return (r.status_code == 200, f"Google CSE returned HTTP {r.status_code}" + ("" if r.status_code == 200 else f": {r.text[:140]}"))
            if provider == "searxng":
                base = str(vals.get("searxng_base_url") or "").strip().rstrip("/")
                if not base:
                    return False, "Missing SearXNG Base URL."
                r = _httpx.get(f"{base}/search", params={"q": "software engineer", "format": "json"}, timeout=10.0)
                return (r.status_code == 200, f"SearXNG returned HTTP {r.status_code}" + ("" if r.status_code == 200 else f": {r.text[:140]}"))
            return False, f"Unsupported search provider '{provider}'."
        except Exception as exc:
            return False, f"Connection failed: {type(exc).__name__}: {exc}"

    if integration_id == "email_alerts":
        return test_imap_connection(vals)

    return False, f"No live test handler for integration '{integration_id}'."


@app.post("/api/integrations/{integration_id}/test")
def test_user_integration(
    integration_id: str,
    request: Request,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    schema = get_integration_schema(integration_id)
    if schema is None:
        raise HTTPException(status_code=404, detail=f"Unknown integration '{integration_id}'")
    cand = resolve_candidate(request, candidate_id)
    cand_id = int(cand["id"]) if cand else None
    resolved = resolve_integration_credentials(cand_id, integration_id)
    if not resolved.configured:
        msg = resolved.error or f"Missing required fields: {', '.join(resolved.missing_fields)}"
        if cand_id is not None:
            update_user_integration_test_result(cand_id, integration_id, status="CONFIG_MISSING", message=msg)
        return {"ok": False, "status": "CONFIG_MISSING", "message": msg, "credential_source": resolved.source}

    ok, msg = _probe_integration_live(integration_id, resolved.all_values())
    status_label = "OK" if ok else "FAILED"
    if cand_id is not None and resolved.source == "user_db":
        update_user_integration_test_result(cand_id, integration_id, status=status_label, message=msg)
    return {"ok": ok, "status": status_label, "message": msg, "credential_source": resolved.source}


@app.get("/api/portals/{site_id}/test-stream")
def test_portal_stream(
    site_id: str,
    request: Request,
    persist: bool = Query(default=True),
    candidate_id: int | None = None,
) -> StreamingResponse:
    """SSE endpoint streaming live single-portal test logs + final telemetry & sample jobs."""
    import queue
    import threading

    cand = resolve_candidate(request, candidate_id)
    cand_id = int(cand["id"]) if cand else None
    event_q: queue.Queue[dict[str, Any] | None] = queue.Queue()

    def _cb(stage: str, msg: str, data: dict[str, Any] | None = None) -> None:
        event_q.put({
            "ts": utc_now_iso(),
            "stage": stage,
            "message": msg,
            "data": data or {},
        })

    def _worker() -> None:
        try:
            scfg = get_search_config(candidate_id=cand_id)
            scfg["candidate_id"] = cand_id
            res = source_manager.run_single_portal_diagnostic(
                site_id,
                scfg,
                persist=persist,
                progress_callback=_cb,
            )
            event_q.put({
                "ts": utc_now_iso(),
                "stage": "done",
                "message": f"Completed: {res['telemetry']['status']}",
                "data": {
                    "telemetry": res["telemetry"],
                    "sample_jobs": res["sample_jobs"],
                    "dropped_sample": res["dropped_sample"],
                },
            })
        except Exception as exc:
            event_q.put({
                "ts": utc_now_iso(),
                "stage": "error",
                "message": f"Stream error: {type(exc).__name__}: {exc}",
                "data": {},
            })
        finally:
            event_q.put(None)

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()

    def _sse_gen():
        while True:
            item = event_q.get()
            if item is None:
                yield "event: end\ndata: {}\n\n"
                break
            yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        _sse_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/ingestion/quick-import")
def quick_import_alert_content(
    payload: QuickImportAlertPayload,
    request: Request,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    cand = resolve_candidate(request, candidate_id)
    cand_id = int(cand["id"]) if cand else None
    scfg = get_search_config(candidate_id=cand_id)
    raw_jobs = parse_alert_html_or_urls(
        payload.content,
        portal_id=payload.portal_id,
        subject=payload.subject,
    )
    if not raw_jobs:
        return {
            "status": "no_jobs_found",
            "portal_id": payload.portal_id,
            "raw_found": 0,
            "kept_count": 0,
            "saved_ids": [],
            "dropped_reasons": {},
            "sample_jobs": [],
        }
    kept, dropped, breakdown = score_and_filter_jobs(raw_jobs, scfg)
    merged, dupes_merged = deduplicate_across_portals(kept)
    saved_ids: list[int] = []
    failed_count = 0
    if payload.persist:
        for cj in merged:
            try:
                saved_ids.append(upsert_job(to_legacy_job_dict(cj)))
            except Exception as job_exc:
                failed_count += 1
                logger.warning(
                    "Alert ingestion failed for source=%s external_id=%s (%s)",
                    cj.source_id,
                    cj.external_job_id,
                    type(job_exc).__name__,
                )
    alert_status = (
        "partial"
        if (saved_ids and failed_count)
        else ("error" if (failed_count and not saved_ids) else "ok")
    )
    return {
        "status": alert_status,
        "portal_id": payload.portal_id,
        "raw_found": len(raw_jobs),
        "kept_count": len(merged),
        "duplicates_merged": dupes_merged,
        "kept_confirmed_ctc": breakdown["kept_confirmed_ctc"],
        "kept_undisclosed_high_prob": breakdown["kept_undisclosed_high_prob"],
        "dropped_count": breakdown["dropped_count"],
        "dropped_reasons": breakdown["dropped_reasons"],
        "saved_ids": saved_ids,
        "failed_count": failed_count,
        "sample_jobs": [j.to_dict() for j in merged[:3]],
    }


@app.get("/api/sources/runs")
def get_source_runs() -> list[dict[str, Any]]:
    return list_source_runs()


@app.get("/api/scans/history")
def get_scan_history(
    request: Request,
    limit: int = Query(default=30, ge=1, le=200),
    include_legacy: bool = True,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    cand = resolve_candidate(request, candidate_id)
    cand_id = int(cand["id"]) if cand else None
    runs = list_scan_runs(limit=limit, include_legacy=include_legacy)
    source_summary = get_source_health_summary(candidate_id=cand_id)
    log_path = get_scan_log_path()
    return {
        "log_file": str(log_path) if log_path else None,
        "candidate_id": cand_id,
        "runs": runs,
        "source_summary": source_summary,
    }


@app.get("/api/scans/log-file")
def get_scan_log_file(lines: int = Query(default=250, ge=20, le=2000)) -> dict[str, Any]:
    return read_scan_log_tail(max_lines=lines)


@app.get("/api/history")
def get_system_history(
    request: Request,
    limit: int = 50,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else None
    scan_runs = list_scan_runs(limit=limit)
    source_runs = list_source_runs(limit=limit)
    events = list_recent_application_events(limit=limit, candidate_id=cand_id) if cand_id is not None else []
    return {
        "scan_runs": scan_runs,
        "source_runs": source_runs,
        "application_events": events,
    }


# --- Jobs Endpoints ---

def _persist_import_batch(
    jobs: list[dict[str, Any]],
    dedup_stats: dict[str, Any],
) -> dict[str, Any]:
    saved_ids: list[int] = []
    saved_pairs: list[tuple[dict[str, Any], int]] = []
    primary_id_by_ext_id: dict[str, int] = {}
    conflict_details: list[dict[str, Any]] = []
    imported_count = 0
    exact_duplicate_count = int(dedup_stats.get("exact_duplicate_count") or 0)
    updated_count = 0
    failed_count = 0

    for job in jobs:
        batch_conflict = job.pop("_batch_conflict", None)
        submitted_ext_id = str(job.get("external_id") or "").strip()
        try:
            res = upsert_job_detailed(job)
        except Exception as job_exc:
            failed_count += 1
            logger.warning(
                "Import batch upsert failed for source=%s external_id=%s (%s)",
                job.get("source"),
                submitted_ext_id or None,
                type(job_exc).__name__,
            )
            continue
        saved_id = int(res["job_id"])
        saved_ids.append(saved_id)
        saved_pairs.append((job, saved_id))
        ext_id = res.get("external_id")
        if batch_conflict is None:
            if res.get("conflict") and res["conflict"].get("existing_job_id") and submitted_ext_id:
                primary_id_by_ext_id.setdefault(submitted_ext_id, int(res["conflict"]["existing_job_id"]))
            elif ext_id:
                primary_id_by_ext_id.setdefault(str(ext_id), saved_id)

        if batch_conflict is not None:
            batch_conflict["saved_job_id"] = saved_id
            primary_ext = batch_conflict.pop("batch_primary_external_id", None)
            if primary_ext and primary_ext in primary_id_by_ext_id:
                batch_conflict["existing_job_id"] = primary_id_by_ext_id[primary_ext]
            elif res.get("conflict") and res["conflict"].get("existing_job_id"):
                batch_conflict["existing_job_id"] = res["conflict"]["existing_job_id"]
            conflict_details.append(batch_conflict)
        elif res["conflict"] is not None:
            conflict_details.append(res["conflict"])
        elif res["action"] == "inserted":
            imported_count += 1
        elif res["action"] == "duplicate":
            exact_duplicate_count += 1
        elif res["action"] == "updated":
            updated_count += 1

    batch_status = (
        "partial"
        if (saved_ids and failed_count)
        else ("failed" if (failed_count and not saved_ids) else "success")
    )
    return {
        "status": batch_status,
        "saved_ids": saved_ids,
        "saved_pairs": saved_pairs,
        "imported_count": imported_count,
        "exact_duplicate_count": exact_duplicate_count,
        "updated_count": updated_count,
        "failed_count": failed_count,
        "conflict_count": len(conflict_details),
        "skipped_count": exact_duplicate_count,
        "conflict_details": conflict_details,
        "conflicts": conflict_details,
        "ambiguous_count": int(dedup_stats.get("ambiguous_count") or 0),
    }


@app.post("/api/jobs")
def create_job(payload: JobInput) -> dict[str, Any]:
    job_dict = strip_internal_identity_fields(payload.model_dump())
    job_dict[EXTERNAL_ID_TRUST_KEY] = IdentityTrust.UNTRUSTED.value
    if job_dict.get("description"):
        clean_desc, findings = sanitize_job_description(job_dict["description"])
        job_dict["description"] = clean_desc
        job_dict["integrity_guard"] = findings
    res = upsert_job_detailed(job_dict)
    saved_id = int(res["job_id"])
    conflict = res["conflict"]
    return {
        "job_id": saved_id,
        "job": get_job(saved_id),
        "action": res["action"],
        "conflict_count": 1 if conflict else 0,
        "conflict": conflict,
    }


@app.post("/api/jobs/{job_id}/confirm-employer")
def confirm_job_at_employer(job_id: int, request: Request, candidate_id: int | None = None) -> dict[str, Any]:
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    cand = resolve_candidate(request, candidate_id)
    config = get_search_config(candidate_id=int(cand["id"]) if cand else None)
    confirmation = confirm_at_employer(job, custom_portals=config.get("custom_portals"))
    if confirmation.get("verdict") in {"found", "employer_url"} and confirmation.get("employer_url"):
        update_job_employer_confirmation(
            job_id=job_id,
            employer_url=confirmation["employer_url"],
            ats_vendor=confirmation.get("ats_vendor", ""),
            via_channel=confirmation.get("via_channel", "Direct Employer ATS"),
            confirmed=True,
        )
    elif confirmation.get("verdict") == "board_without_role":
        update_job_employer_confirmation(
            job_id=job_id,
            employer_url="",
            ats_vendor=confirmation.get("ats_vendor", ""),
            via_channel=confirmation.get("via_channel", "Aggregator Board"),
            confirmed=False,
        )
    return {"job_id": job_id, **confirmation}


@app.get("/api/jobs/{job_id}/intelligence")
def get_job_intelligence_endpoint(job_id: int, request: Request, candidate_id: int | None = None) -> dict[str, Any]:
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    cand = resolve_candidate(request, candidate_id)
    config = get_search_config(candidate_id=int(cand["id"]) if cand else None)
    min_sal = config.get("min_salary")
    min_salary_val = float(min_sal) if min_sal is not None and str(min_sal).strip() != "" and float(min_sal) > 0 else None
    comp = estimate_compensation(
        job,
        cand,
        use_llm=settings.llm_salary_estimation_enabled,
        min_expected_lpa=min_salary_val,
    )
    dossier = analyze_job_intelligence(job, candidate=cand, search_config=config, comp_analysis=comp)
    return {"job_id": job_id, "intelligence": dossier, "compensation_analysis": comp}


@app.get("/api/jobs")
def get_all_jobs(
    request: Request,
    candidate_id: int | None = None,
    include_older: bool = False,
    include_low_ctc: bool = False,
) -> list[dict[str, Any]]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    config = get_search_config(candidate_id=cand_id)
    max_age_days = None if include_older else settings.max_display_job_age_days
    hide_below = None if include_low_ctc else _get_hide_below_lpa(config)
    jobs = list_jobs(limit=None if hide_below else 500, max_age_days=max_age_days)
    if hide_below:
        jobs = _filter_low_ctc_items(jobs, candidate, hide_below)[:500]
    return jobs


@app.get("/api/jobs/{job_id}")
def get_single_job(job_id: int) -> dict[str, Any]:
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    return job


@app.post("/api/jobs/import")
def import_jobs_text(payload: dict[str, str]) -> dict[str, Any]:
    fmt = payload.get("format", "json").lower()
    text = payload.get("content", "")
    source_context = str(payload.get("source_context") or "")
    if not text.strip():
        raise HTTPException(status_code=400, detail="Import content is empty.")
    try:
        if fmt == "csv":
            raw_jobs = import_csv(text, source_context=source_context)
        elif fmt == "json":
            raw_jobs = import_json(text, source_context=source_context)
        else:
            raise ValueError("format must be csv or json")
        unique, dedup_stats = deduplicate_jobs_detailed(raw_jobs, strict_imports=True)
        summary = _persist_import_batch(unique, dedup_stats)
        ids = summary["saved_ids"]
        if len(ids) == 0 and summary["failed_count"] > 0:
            raise HTTPException(
                status_code=500,
                detail={
                    "message": f"All {summary['failed_count']} job(s) failed to persist.",
                    "status": "failed",
                    "imported_count": 0,
                    "failed_count": summary["failed_count"],
                },
            )
        return {
            "status": summary["status"],
            "imported": summary["imported_count"],
            "imported_count": summary["imported_count"],
            "exact_duplicate_count": summary["exact_duplicate_count"],
            "failed_count": summary["failed_count"],
            "skipped_count": summary["skipped_count"],
            "job_ids": ids,
            "conflict_count": summary["conflict_count"],
            "conflict_details": summary["conflict_details"],
            "conflicts": summary["conflicts"],
            "ambiguous_count": summary["ambiguous_count"],
        }
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/jobs/import-browser")
def import_browser_discovered_jobs(
    payload: dict[str, Any],
    request: Request,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    content = payload.get("content", "").strip()
    source = payload.get("source", "naukri").lower()
    if not content:
        raise HTTPException(status_code=400, detail="Import content cannot be empty.")

    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else None
    config = get_search_config(candidate_id=cand_id)
    target_locations = config.get("target_locations", ["Remote", "Bangalore", "Hyderabad"])
    target_country = config.get("target_country", settings.target_country)
    
    # 1. Parse multiple jobs from browser content
    parsed_jobs = parse_browser_page_content(content, default_source=source)
    raw_count = len(parsed_jobs)
    if not raw_count:
        raise HTTPException(status_code=400, detail="Could not parse any jobs from the provided browser content.")
        
    # 2. Strict location filter
    location_passed_jobs = []
    location_rejected_count = 0
    for j in parsed_jobs:
        loc = j.get("location", "")
        # If imported without explicit location, default to first target location or accept
        if not loc:
            location_passed_jobs.append(j)
        elif location_matches(loc, target_locations, target_country):
            location_passed_jobs.append(j)
        else:
            location_rejected_count += 1

    # 3. Content-aware deduplication (never drop conflicting external_id records or fuzzy-merge imports)
    unique_jobs, dedup_stats = deduplicate_jobs_detailed(location_passed_jobs, strict_imports=True)
    dup_count = int(dedup_stats["exact_duplicate_count"])

    # 4. Fetch full JD & availability check where accessible (plus optional AI metadata enrichment for single pastes)
    from .link_analyzer import _ai_enrich_job_fields
    enriched_jobs = []
    for j in unique_jobs:
        enriched = fetch_full_job_description(j, check_availability=True)
        if len(unique_jobs) == 1:
            enriched, _ai_meta = _ai_enrich_job_fields(enriched)
        # Preserve server-side identity trust and batch conflict annotation across enrichment.
        enriched[EXTERNAL_ID_TRUST_KEY] = IdentityTrust.UNTRUSTED.value
        if "_batch_conflict" in j:
            enriched["_batch_conflict"] = j["_batch_conflict"]
        enriched_jobs.append(enriched)

    summary = _persist_import_batch(enriched_jobs, dedup_stats)
    saved_ids = summary["saved_ids"]
    saved_pairs = summary["saved_pairs"]
    conflicts = summary["conflict_details"]
    if len(saved_ids) == 0 and summary["failed_count"] > 0:
        raise HTTPException(
            status_code=500,
            detail={
                "message": f"All {summary['failed_count']} job(s) failed to persist.",
                "status": "failed",
                "imported_count": 0,
                "failed_count": summary["failed_count"],
            },
        )

    # 5. Run matching hard gates if candidate exists (same rules as normal scans)
    passed_hard_gates = 0
    ignored_count = 0
    skill_rejected = 0
    experience_rejected = 0
    freshness_rejected = 0
    ctc_rejected = 0
    insufficient_jd = 0
    other_rejected = 0
    strong_matches = 0
    parsed_summary: list[dict[str, Any]] = []

    if candidate:
        cand_dict = dict(candidate)
        if config.get("experience_years") is not None:
            try:
                cand_dict["total_experience"] = float(config["experience_years"])
            except (ValueError, TypeError):
                pass
        min_sal = config.get("min_salary")
        min_salary_val = float(min_sal) if min_sal is not None and str(min_sal).strip() != "" and float(min_sal) > 0 else None
        strict_ctc = bool(config.get("strict_ctc_filter", True))
        cand_dict["target_locations"] = target_locations
        cand_dict["target_country"] = target_country
        cand_dict["min_salary"] = min_salary_val
        cand_dict["strict_ctc_filter"] = strict_ctc
        req_exp = bool(config.get("require_experience", True))
        min_skills = int(config.get("min_skill_match", 1))
        for j_dict, j_id in saved_pairs:
            result = evaluate_match(
                cand_dict,
                j_dict,
                require_experience=req_exp,
                min_skill_match=min_skills,
                min_salary=min_salary_val,
                strict_ctc=strict_ctc,
                search_config=config,
            )
            upsert_match(int(candidate["id"]), j_id, result)
            parsed_summary.append({
                "job_id": j_id,
                "title": j_dict.get("title"),
                "company": j_dict.get("company"),
                "location": j_dict.get("location"),
                "experience_text": j_dict.get("experience_text"),
                "posted_at": j_dict.get("posted_at"),
                "eligible": bool(result["eligible"]),
                "score": result["score"],
                "decision": result["decision"],
                "reasons": list(result.get("reasons", []))[:2],
            })
            if result["eligible"]:
                passed_hard_gates += 1
                if result["score"] >= 80.0:
                    strong_matches += 1
            else:
                ignored_count += 1
                decision = str(result.get("decision") or "").lower()
                reasons_l = " ".join(result.get("reasons", [])).lower()
                if decision == "insufficient_jd":
                    insufficient_jd += 1
                elif "freshness gate" in reasons_l or "posting is" in reasons_l and "days old" in reasons_l:
                    freshness_rejected += 1
                elif decision == "ctc_failed" or "ctc" in reasons_l or "compensation" in reasons_l:
                    ctc_rejected += 1
                elif decision == "hard_skill_failed" or "skill gate failed" in reasons_l:
                    skill_rejected += 1
                elif decision == "experience_out_of_range" or "experience gate failed" in reasons_l or "below the required minimum" in reasons_l:
                    experience_rejected += 1
                else:
                    other_rejected += 1

    return {
        "status": summary["status"],
        "raw_imported": raw_count,
        "location_passed": len(location_passed_jobs),
        "location_rejected": location_rejected_count,
        "deduplicated": len(enriched_jobs),
        "duplicates_skipped": summary["exact_duplicate_count"],
        "imported_count": summary["imported_count"],
        "newly_saved": summary["imported_count"],
        "failed_count": summary["failed_count"],
        "exact_duplicate_count": summary["exact_duplicate_count"],
        "skipped_count": summary["skipped_count"] + location_rejected_count,
        "is_all_duplicates": (
            raw_count > 0
            and summary["imported_count"] == 0
            and summary["conflict_count"] == 0
            and summary["failed_count"] == 0
            and summary["exact_duplicate_count"] > 0
        ),
        "parsed_jobs": parsed_summary,
        "saved_job_ids": saved_ids,
        "conflict_count": summary["conflict_count"],
        "conflict_details": conflicts,
        "conflicts": conflicts,
        "ambiguous_count": summary["ambiguous_count"],
        "passed_hard_gates": passed_hard_gates,
        "ignored_count": ignored_count,
        "skill_rejected": skill_rejected,
        "experience_rejected": experience_rejected,
        "freshness_rejected": freshness_rejected,
        "ctc_rejected": ctc_rejected,
        "insufficient_jd": insufficient_jd,
        "other_rejected": other_rejected,
        "strong_matches": strong_matches,
    }


@app.post("/api/jobs/import-url")
def import_jobs_feed_url(payload: dict[str, str]) -> dict[str, Any]:
    url = payload.get("url", "").strip()
    fmt = payload.get("format", "json").lower()
    if not url:
        raise HTTPException(status_code=400, detail="URL is required.")
    try:
        raw_jobs = import_rss_url(url) if fmt == "rss" else import_json_url(url)
        unique, dedup_stats = deduplicate_jobs_detailed(raw_jobs, strict_imports=True)
        summary = _persist_import_batch(unique, dedup_stats)
        ids = summary["saved_ids"]
        if len(ids) == 0 and summary["failed_count"] > 0:
            raise HTTPException(
                status_code=500,
                detail={
                    "message": f"All {summary['failed_count']} job(s) failed to persist.",
                    "status": "failed",
                    "imported_count": 0,
                    "failed_count": summary["failed_count"],
                },
            )
        return {
            "status": summary["status"],
            "imported": summary["imported_count"],
            "imported_count": summary["imported_count"],
            "exact_duplicate_count": summary["exact_duplicate_count"],
            "failed_count": summary["failed_count"],
            "skipped_count": summary["skipped_count"],
            "job_ids": ids,
            "conflict_count": summary["conflict_count"],
            "conflict_details": summary["conflict_details"],
            "conflicts": summary["conflicts"],
            "ambiguous_count": summary["ambiguous_count"],
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not import URL: {exc}") from exc


class AnalyzeLinksInput(BaseModel):
    urls: list[str]
    manual_jd: str = ""
    title: str = ""
    company: str = ""
    location: str = ""


class SaveAnalyzedJobInput(BaseModel):
    job: dict[str, Any]


@app.post("/api/jobs/analyze-links")
def analyze_job_links_endpoint(
    payload: AnalyzeLinksInput,
    request: Request,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    if not candidate:
        raise HTTPException(status_code=400, detail="Upload a resume first before analyzing job links.")
    urls = [u.strip() for u in payload.urls if (u or "").strip()]
    if not urls:
        raise HTTPException(status_code=400, detail="Provide at least one job URL.")
    cand_id = int(candidate["id"])
    config = get_search_config(candidate_id=cand_id)
    return analyze_job_links(
        urls=urls,
        candidate=candidate,
        config=config,
        manual_jd=payload.manual_jd,
        title=payload.title,
        company=payload.company,
        location=payload.location,
    )


@app.post("/api/jobs/save-analyzed")
def save_analyzed_job_endpoint(
    payload: SaveAnalyzedJobInput,
    request: Request,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    if not candidate:
        raise HTTPException(status_code=400, detail="Upload a resume first.")
    cand_id = int(candidate["id"])
    config = get_search_config(candidate_id=cand_id)
    cleaned_job = strip_internal_identity_fields(payload.job)
    job = _finalize_job_dict(cleaned_job)
    job[EXTERNAL_ID_TRUST_KEY] = IdentityTrust.UNTRUSTED.value
    if not job.get("description"):
        raise HTTPException(status_code=400, detail="Job description is required to save.")
    match_res, comp, intel = evaluate_prepared_job(job, candidate, config)
    res = upsert_job_detailed(job)
    job_id = int(res["job_id"])
    upsert_match(cand_id, job_id, match_res)
    return {
        "job_id": job_id,
        "action": res["action"],
        "conflict_count": 1 if res["conflict"] else 0,
        "conflict": res["conflict"],
        "eligible": bool(match_res.get("eligible")),
        "match": match_res,
        "compensation_analysis": comp,
        "intelligence": intel,
    }


# --- Matching Endpoints ---

@app.post("/api/match/run")
def run_all_matching(request: Request, candidate_id: int | None = None, verify_availability: bool = True) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    if not candidate:
        raise HTTPException(status_code=400, detail="Upload a resume first.")

    cand_id = int(candidate["id"])
    config = get_search_config(candidate_id=cand_id)
    return _evaluate_jobs_for_candidate(
        candidate,
        config,
        verify_availability=verify_availability,
        force_availability_check=verify_availability,
    )


@app.post("/api/jobs/verify-availability")
def verify_jobs_availability_endpoint(request: Request, candidate_id: int | None = None) -> dict[str, Any]:
    """Live-verify availability of candidate-eligible jobs and move closed postings to ignored."""
    candidate = resolve_candidate(request, candidate_id)
    if not candidate:
        raise HTTPException(status_code=400, detail="Upload a resume first.")
    cand_id = int(candidate["id"])
    config = get_search_config(candidate_id=cand_id)
    return _evaluate_jobs_for_candidate(
        candidate,
        config,
        verify_availability=True,
        force_availability_check=True,
    )


@app.get("/api/matches")
def get_matches(
    request: Request,
    eligible_only: bool | None = None,
    application_status: str | None = None,
    candidate_id: int | None = None,
    include_description: bool = False,
    include_older: bool = False,
    include_low_ctc: bool = False,
) -> list[dict[str, Any]]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    config = get_search_config(candidate_id=cand_id)
    max_age_days = None if include_older else settings.max_display_job_age_days
    hide_below = None if include_low_ctc else _get_hide_below_lpa(config)
    matches = list_matches(
        cand_id,
        eligible_only=eligible_only,
        include_description=include_description,
        max_age_days=max_age_days,
    )
    if application_status:
        pre_applied = {"saved", "discovered", "eligible", "preparing", "unapplied", "matched", "shortlisted"}
        if application_status == "unapplied":
            matches = [
                m for m in matches
                if not m.get("application_status")
                or str(m.get("application_status")).lower().strip() in pre_applied
            ]
        elif application_status == "applied":
            matches = [
                m for m in matches
                if m.get("application_status")
                and str(m.get("application_status")).lower().strip() not in pre_applied
            ]
    matches = _filter_low_ctc_items(matches, candidate, hide_below, attach_comp=True)
    compute_missing_intel = eligible_only is True and len(matches) <= 250
    for m in matches:
        comp = m["compensation_analysis"]
        if compute_missing_intel and not m.get("intelligence"):
            m["intelligence"] = analyze_job_intelligence(
                m,
                candidate=candidate,
                score_100=float(m.get("score") or 0.0),
                comp_analysis=comp,
            )
    return matches


@app.get("/api/matches/ignored")
def get_ignored_matches(
    request: Request,
    candidate_id: int | None = None,
    limit: int | None = Query(default=None, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
    include_older: bool = False,
    include_low_ctc: bool = False,
) -> list[dict[str, Any]]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    config = get_search_config(candidate_id=cand_id)
    max_age_days = None if include_older else settings.max_display_job_age_days
    hide_below = None if include_low_ctc else _get_hide_below_lpa(config)
    # Omit multi-MB raw JD descriptions & skip heavy per-row intelligence matrices on list views;
    # full JD + full two-pass intelligence are fetched lazily on /api/jobs/{id} & /api/jobs/{id}/intelligence.
    matches = list_matches(
        cand_id,
        eligible_only=False,
        include_description=False,
        max_age_days=max_age_days,
    )
    if hide_below:
        matches = _filter_low_ctc_items(matches, candidate, hide_below, attach_comp=True)
    if offset or limit is not None:
        end = offset + limit if limit is not None else None
        matches = matches[offset:end]
    if not hide_below:
        for m in matches:
            comp = estimate_compensation(m, candidate)
            m["compensation_analysis"] = comp
            if not m.get("salary") and comp["is_stated"]:
                m["salary"] = comp["stated_package"]
    return matches


@app.post("/api/matches/{job_id}/exclude")
@app.delete("/api/matches/{job_id}")
def exclude_match_endpoint(
    job_id: int,
    request: Request,
    payload: ExcludeMatchInput | None = None,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    reason_text = payload.notes if payload and payload.notes else "No longer exists / Not relevant"
    exclude_match(cand_id, job_id, reason=reason_text)
    return {"status": "excluded", "job_id": job_id, "reason": reason_text}


@app.post("/api/matches/{job_id}/restore")
def restore_match_endpoint(
    job_id: int,
    request: Request,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    res = restore_match(cand_id, job_id)
    return {"status": "restored", "job_id": job_id, "match": res}


@app.get("/api/matches/excluded")
def get_excluded_matches_endpoint(
    request: Request,
    candidate_id: int | None = None,
    include_older: bool = False,
    include_low_ctc: bool = False,
) -> list[dict[str, Any]]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    config = get_search_config(candidate_id=cand_id)
    max_age_days = None if include_older else settings.max_display_job_age_days
    hide_below = None if include_low_ctc else _get_hide_below_lpa(config)
    matches = list_excluded_matches(cand_id, max_age_days=max_age_days)
    return _filter_low_ctc_items(matches, candidate, hide_below, attach_comp=True)


@app.get("/api/matches/{job_id}")
def match_single_job(job_id: int, request: Request, candidate_id: int | None = None) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    job = get_job(job_id)
    if not candidate or not job:
        raise HTTPException(status_code=404, detail="Candidate or job not found.")

    config = get_search_config(candidate_id=int(candidate["id"]))
    min_sal = config.get("min_salary")
    min_salary_val = float(min_sal) if min_sal is not None and str(min_sal).strip() != "" and float(min_sal) > 0 else None
    strict_ctc = bool(config.get("strict_ctc_filter", True))
    cand_dict = dict(candidate)
    if config.get("experience_years") is not None:
        try:
            cand_dict["total_experience"] = float(config["experience_years"])
        except (ValueError, TypeError):
            pass
    cand_dict["target_locations"] = config.get("target_locations", ["Remote", "Bangalore", "Hyderabad"])
    cand_dict["target_country"] = config.get("target_country", "India")
    cand_dict["min_salary"] = min_salary_val
    cand_dict["strict_ctc_filter"] = strict_ctc
    result = evaluate_match(
        cand_dict,
        job,
        require_experience=bool(config.get("require_experience", True)),
        min_skill_match=int(config.get("min_skill_match", 1)),
        min_salary=min_salary_val,
        strict_ctc=strict_ctc,
        search_config=config,
    )
    comp = estimate_compensation(
        job,
        candidate,
        use_llm=settings.llm_salary_estimation_enabled,
        min_expected_lpa=min_salary_val,
    )
    intelligence = result.get("intelligence") or analyze_job_intelligence(job, candidate=cand_dict, search_config=config, score_100=float(result.get("score") or 0.0), comp_analysis=comp)
    return {"job": job, "match": result, "compensation_analysis": comp, "intelligence": intelligence}


# --- Zero-Paid-Cost LLM Endpoints (Gemini Free Tier + Ollama Fallback) ---

class AiBatchInput(BaseModel):
    scope: str = "eligible"  # 'eligible' | 'insufficient_jd'
    limit: int = 5
    deep: bool = False
    job_ids: list[int] | None = None


class AiAnalyzeInput(BaseModel):
    deep: bool = False


@app.get("/api/llm/status")
def llm_status_endpoint() -> dict[str, Any]:
    return get_llm_status()


@app.post("/api/matches/{job_id}/ai-analyze")
def ai_analyze_single_match(
    job_id: int,
    request: Request,
    payload: AiAnalyzeInput | None = None,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    job = get_job(job_id)
    if not candidate or not job:
        raise HTTPException(status_code=404, detail="Candidate or job not found.")
    cand_id = int(candidate["id"])
    config = get_search_config(candidate_id=cand_id)
    match_res, _, _ = evaluate_prepared_job(job, candidate, config)
    deep = bool(payload.deep) if payload else False
    return {
        "job_id": job_id,
        "title": job.get("title"),
        "company": job.get("company"),
        **analyze_semantic_match(candidate, job, deterministic_match=match_res, deep=deep),
    }


@app.post("/api/matches/ai-batch")
def ai_analyze_batch_matches(
    payload: AiBatchInput,
    request: Request,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    if not candidate:
        raise HTTPException(status_code=400, detail="Upload a resume first.")
    cand_id = int(candidate["id"])
    if payload.job_ids:
        wanted = {int(jid) for jid in payload.job_ids}
        all_items = list_matches(cand_id, eligible_only=None)
        by_id = {int(m.get("job_id") or m.get("id")): m for m in all_items if int(m.get("job_id") or m.get("id")) in wanted}
        items = [by_id[int(jid)] for jid in payload.job_ids if int(jid) in by_id]
    elif payload.scope == "insufficient_jd":
        hide_below = _get_hide_below_lpa(get_search_config(candidate_id=cand_id))
        items = _filter_low_ctc_items(
            [
                m for m in list_matches(cand_id, eligible_only=False, max_age_days=settings.max_display_job_age_days)
                if m.get("decision") == "insufficient_jd"
            ],
            candidate,
            hide_below,
        )
    else:
        hide_below = _get_hide_below_lpa(get_search_config(candidate_id=cand_id))
        items = _filter_low_ctc_items(
            list_matches(cand_id, eligible_only=True, max_age_days=settings.max_display_job_age_days),
            candidate,
            hide_below,
        )
    results = enrich_matches_batch(candidate, items, max_batch=payload.limit, deep=payload.deep)
    return {
        "scope": payload.scope,
        "requested_limit": max(1, min(10, int(payload.limit))),
        "processed": len(results),
        "results": results,
    }


# --- Application Tracker Endpoints ---

class StaleSweepInput(BaseModel):
    threshold_days: int = 60
    execute: bool = False


@app.post("/api/applications/stale-sweep")
def stale_sweep_endpoint(
    request: Request,
    payload: StaleSweepInput | None = None,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    if payload is None:
        payload = StaleSweepInput()
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    apps = list_applications(candidate_id=cand_id)
    stale_candidates = sweep_stale_applications(apps, threshold_days=payload.threshold_days)
    updated_count = 0
    if payload.execute:
        for item in stale_candidates:
            target_job_id = item.get("job_id")
            if target_job_id:
                days_quiet = int(item.get("days_quiet") or 0)
                if mark_application_stale(int(target_job_id), days_quiet, candidate_id=cand_id):
                    updated_count += 1
    return {
        "stale_count": len(stale_candidates),
        "updated_count": updated_count,
        "executed": payload.execute,
        "candidates": stale_candidates,
    }


@app.get("/api/applications")
def get_applications(
    request: Request,
    candidate_id: int | None = None,
    include_low_ctc: bool = False,
) -> list[dict[str, Any]]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    hide_below = None if include_low_ctc else _get_hide_below_lpa(get_search_config(candidate_id=cand_id))
    apps = list_applications(candidate_id=cand_id)
    return _filter_low_ctc_items(apps, candidate, hide_below)


def _save_application_request(
    job_id: int,
    payload: ApplicationInput,
    request: Request,
    candidate_id: int | None,
    *,
    allow_clear_applied_at: bool,
    force_restore: bool = False,
) -> dict[str, Any]:
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    data = payload.model_dump(exclude_unset=True)
    explicit_restore = bool(data.pop("restore_deleted", False)) or force_restore
    if "status" in data:
        if data["status"] is None or not validate_status(data["status"]):
            raise HTTPException(status_code=400, detail=f"Invalid application status: '{data['status']}'")
        data["status"] = normalize_status(data["status"])

    # Legacy POST compatibility: full-payload clients may include applied_at=null/"" without
    # intending to clear an existing applied_at; only PATCH treats explicit null/"" as a clear.
    if not allow_clear_applied_at and "applied_at" in data:
        raw_applied = data["applied_at"]
        if raw_applied is None or not str(raw_applied).strip():
            data.pop("applied_at")

    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1

    action = upsert_application(job_id, data, candidate_id=cand_id, allow_restore=explicit_restore)
    if action == "skipped_deleted":
        raise HTTPException(
            status_code=409,
            detail=(
                "Application was deleted. Pass restore_deleted=true or call "
                f"POST /api/applications/{job_id}/restore to restore it without losing history."
            ),
        )
    saved = get_application_by_job(job_id, candidate_id=cand_id)
    return {
        "status": "restored" if action == "restored" else "saved",
        "action": action,
        "id": saved["id"] if saved else None,
        "application_id": saved["id"] if saved else None,
        "job_id": str(job_id),
        "application_status": saved["status"] if saved else data.get("status", "saved"),
        "applied_at": (saved.get("applied_at") or "") if saved else "",
        "application": saved,
    }


@app.post("/api/applications/{job_id}")
def create_or_update_application(job_id: int, payload: ApplicationInput, request: Request, candidate_id: int | None = None) -> dict[str, Any]:
    return _save_application_request(
        job_id,
        payload,
        request,
        candidate_id,
        allow_clear_applied_at=False,
    )


@app.patch("/api/applications/{job_id}")
def patch_application(job_id: int, payload: ApplicationInput, request: Request, candidate_id: int | None = None) -> dict[str, Any]:
    return _save_application_request(
        job_id,
        payload,
        request,
        candidate_id,
        allow_clear_applied_at=True,
    )


@app.post("/api/applications/{job_id}/restore")
def restore_application_endpoint(
    job_id: int,
    request: Request,
    payload: ApplicationInput | None = None,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    with get_conn() as conn:
        exists_row = conn.execute(
            "SELECT id FROM applications WHERE candidate_id=? AND job_id=?",
            (cand_id, job_id),
        ).fetchone()
    if not exists_row:
        raise HTTPException(status_code=404, detail="Application not found.")
    eff_payload = payload if payload is not None else ApplicationInput()
    return _save_application_request(
        job_id,
        eff_payload,
        request,
        cand_id,
        allow_clear_applied_at=False,
        force_restore=True,
    )


@app.delete("/api/applications/{job_id}")
def delete_application_endpoint(job_id: int, request: Request, candidate_id: int | None = None) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    deleted = soft_delete_application(job_id, candidate_id=cand_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Application not found.")
    return {"status": "deleted", "job_id": job_id}


@app.get("/api/applications/{job_id}/events")
def get_events_for_application(job_id: int, request: Request, candidate_id: int | None = None) -> list[dict[str, Any]]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    return get_application_events_by_job(job_id, candidate_id=cand_id)


# --- Resume Tailoring & Application Pack ---

@app.get("/api/tailor/{job_id}")
@app.post("/api/tailor/{job_id}")
@app.post("/api/resume/tailor/{job_id}")
def generate_tailored_pack(job_id: int, request: Request, candidate_id: int | None = None) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    job = get_job(job_id)
    if not candidate or not job:
        raise HTTPException(status_code=404, detail="Candidate or job not found.")
    
    cand_id = int(candidate["id"])
    config = get_search_config(candidate_id=cand_id)
    cand_dict = dict(candidate)
    if config.get("experience_years") is not None:
        try:
            cand_dict["total_experience"] = float(config["experience_years"])
        except (ValueError, TypeError):
            pass
    cand_dict["target_locations"] = config.get("target_locations", ["Remote", "Bangalore", "Hyderabad"])
    cand_dict["target_country"] = config.get("target_country", "India")
    
    result = evaluate_match(
        cand_dict,
        job,
        require_experience=bool(config.get("require_experience", True)),
        min_skill_match=int(config.get("min_skill_match", 1)),
        search_config=config,
    )
    if not result["eligible"]:
        raise HTTPException(status_code=400, detail="Job is not eligible under hard matching rules.")

    resume_variant = build_resume_variant(candidate, job, result["matched_skills"])
    cover_letter = build_cover_letter(candidate, job, result["matched_skills"])
    outreach = build_outreach_message(candidate, job, result["matched_skills"])
    short_outreach = build_short_outreach_note(candidate, job, result["matched_skills"])
    fact_check = verify_generated_cv_facts(resume_variant, candidate, job)

    # Save to SQLite archive
    save_tailored_resume(job_id, int(candidate["id"]), resume_variant, result["matched_skills"])

    # Structured Application Recommendation aligned with Career-Ops 4.0/5 threshold
    score = float(result.get("score", 0.0))
    score_5 = round(score / 20.0, 2)
    matched_str = ", ".join(result["matched_skills"]) if result["matched_skills"] else "core skills"
    min_bar = float(config.get("min_apply_score") or 80.0)
    if score >= 90.0:
        tier_msg = f"Strong Apply ({score:.1f}% / {score_5:.2f}★ — Top Priority Role >= 4.5★)"
    elif score >= min_bar:
        tier_msg = f"Apply ({score:.1f}% / {score_5:.2f}★ — Clears {min_bar:.0f}% selective threshold)"
    else:
        tier_msg = f"Consider Carefully ({score:.1f}% / {score_5:.2f}★ — Below {min_bar:.0f}% Career-Ops apply bar)"
    recommendation = (
        f"{tier_msg}. "
        f"Candidate possesses {len(result['matched_skills'])} verified core technical competencies directly requested in the JD ({matched_str}). "
        f"Fact-Check Gate: {fact_check['verdict'].upper()} | JD Keyword Coverage: {fact_check['keyword_coverage']['coverage_pct']}%."
    )

    default_questions = [
        "How many years of total experience do you have?",
        f"How many years of {result['matched_skills'][0] if result['matched_skills'] else 'software'} experience do you have?",
        "What is your notice period?",
        "Are you authorized to work in India?",
        f"Why are you a strong fit for this role at {job.get('company', 'our company')}?",
    ]
    screening_ans = build_screening_answers(candidate, default_questions, job=job, matched_skills=result["matched_skills"])

    return {
        "job": job,
        "matched_skills": result["matched_skills"],
        "original_resume": candidate.get("source_text", "").strip(),
        "resume_variant": resume_variant,
        "cover_letter": cover_letter,
        "outreach_message": outreach,
        "short_outreach": short_outreach,
        "fact_check": fact_check,
        "intelligence": result.get("intelligence"),
        "application_recommendation": recommendation,
        "screening_answers": screening_ans,
    }


@app.get("/api/tailor/{job_id}/download")
def download_tailored_resume(job_id: int, request: Request, format: str = "docx", candidate_id: int | None = None) -> Response:
    candidate = resolve_candidate(request, candidate_id)
    job = get_job(job_id)
    if not candidate or not job:
        raise HTTPException(status_code=404, detail="Candidate or job not found.")
    
    cand_id = int(candidate["id"])
    config = get_search_config(candidate_id=cand_id)
    cand_dict = dict(candidate)
    if config.get("experience_years") is not None:
        try:
            cand_dict["total_experience"] = float(config["experience_years"])
        except (ValueError, TypeError):
            pass
    cand_dict["target_locations"] = config.get("target_locations", ["Remote", "Bangalore", "Hyderabad"])
    cand_dict["target_country"] = config.get("target_country", "India")
    
    # Try loading cached tailored resume from database first, else build fresh
    cached = get_tailored_resume(job_id, int(candidate["id"]))
    if cached and cached.get("tailored_text"):
        resume_variant = cached["tailored_text"]
    else:
        result = evaluate_match(cand_dict, job, search_config=config)
        resume_variant = build_resume_variant(candidate, job, result["matched_skills"])
    
    safe_company = "".join(c for c in (job.get("company") or "Role") if c.isalnum() or c in (" ", "_", "-")).strip() or "Role"
    
    if format.lower() == "docx":
        docx_bytes = export_markdown_to_docx(resume_variant)
        return Response(
            content=docx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": f'attachment; filename="Tailored_Resume_{safe_company}.docx"'},
        )
    elif format.lower() == "pdf":
        pdf_bytes = export_markdown_to_pdf(resume_variant)
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="Tailored_Resume_{safe_company}.pdf"'},
        )
    return Response(
        content=resume_variant,
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="Tailored_Resume_{safe_company}.md"'},
    )


# --- Dashboard & Analytics ---

@app.get("/api/dashboard")
def get_dashboard_summary(
    request: Request,
    candidate_id: int | None = None,
    include_older: bool = False,
    include_low_ctc: bool = False,
) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    config = get_search_config(candidate_id=cand_id)
    max_age_days = None if include_older else settings.max_display_job_age_days
    hide_below = None if include_low_ctc else _get_hide_below_lpa(config)
    recent_jobs = list_jobs(limit=None, include_description=False, max_age_days=max_age_days)
    all_jobs = _filter_low_ctc_items(recent_jobs, candidate, hide_below)
    all_apps = _filter_low_ctc_items(
        list_applications(candidate_id=cand_id),
        candidate,
        hide_below,
    )
    matches = _filter_low_ctc_items(
        list_matches(cand_id, include_description=False, max_age_days=max_age_days) if candidate else [],
        candidate,
        hide_below,
    )
    recent_events = list_recent_application_events(limit=25, candidate_id=cand_id)
    
    eligible_matches = [m for m in matches if m["eligible"] and m.get("availability_status") != "closed"]
    ignored_matches = [m for m in matches if not m["eligible"] or m.get("availability_status") == "closed"]
    
    insufficient_count = sum(1 for m in ignored_matches if m.get("decision") == "insufficient_jd")
    pure_ignored_count = len(ignored_matches) - insufficient_count
    
    interviews_count = sum(1 for a in all_apps if any(st in (a.get("status") or "").lower() for st in ["interview", "screening", "technical"]))
    offers_count = sum(1 for a in all_apps if any(st in (a.get("status") or "").lower() for st in ["offer", "hired"]))
    
    quiet_apps = detect_quiet_applications(all_apps)
    
    analytics = calculate_funnel_analytics(all_jobs, matches, all_apps, recent_events)
    
    return {
        "candidate": candidate,
        "total_jobs": len(all_jobs),
        "raw_total_jobs": len(recent_jobs),
        "hidden_low_ctc_count": max(0, len(recent_jobs) - len(all_jobs)),
        "max_display_job_age_days": max_age_days,
        "eligible_count": len(eligible_matches),
        "ignored_count": pure_ignored_count,
        "insufficient_jd_count": insufficient_count,
        "interviews_count": interviews_count,
        "offers_count": offers_count,
        "strong_matches_count": sum(1 for m in eligible_matches if m.get("score", 0) >= 80.0),
        "applications_count": len(all_apps),
        "quiet_applications_count": len(quiet_apps),
        "quiet_applications": quiet_apps[:5],
        "overdue_followups": analytics["overdue_followups"],
        "overdue_count": analytics["overdue_count"],
        "funnel_metrics": analytics,
        "recent_eligible": eligible_matches[:10],
    }


@app.get("/api/applications/funnel")
def get_funnel_analytics_endpoint(
    request: Request,
    candidate_id: int | None = None,
    include_older: bool = False,
    include_low_ctc: bool = False,
) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    config = get_search_config(candidate_id=cand_id)
    max_age_days = None if include_older else settings.max_display_job_age_days
    hide_below = None if include_low_ctc else _get_hide_below_lpa(config)
    recent_jobs = list_jobs(limit=None, include_description=False, max_age_days=max_age_days)
    all_jobs = _filter_low_ctc_items(recent_jobs, candidate, hide_below)
    all_apps = _filter_low_ctc_items(
        list_applications(candidate_id=cand_id),
        candidate,
        hide_below,
    )
    matches = _filter_low_ctc_items(
        list_matches(cand_id, include_description=False, max_age_days=max_age_days) if candidate else [],
        candidate,
        hide_below,
    )
    recent_events = list_recent_application_events(limit=30, candidate_id=cand_id)
    return calculate_funnel_analytics(all_jobs, matches, all_apps, recent_events)


@app.get("/api/analytics/calibration")
def get_calibration_analytics_endpoint(request: Request, candidate_id: int | None = None) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    all_jobs = list_jobs(limit=None, include_description=False)
    all_apps = list_applications(candidate_id=cand_id)
    matches = list_matches(cand_id, include_description=False) if candidate else []
    funnel = calculate_funnel_analytics(all_jobs, matches, all_apps)
    return {
        "calibration": funnel.get("score_calibration", calculate_outcome_calibration(matches, all_apps)),
        "vendor_analysis": funnel.get("vendor_analysis", []),
        "via_channel_analysis": funnel.get("via_channel_analysis", []),
        "blocker_analysis": funnel.get("blocker_analysis", []),
        "tech_stack_gaps": funnel.get("tech_stack_gaps", []),
    }


# --- Background Scheduler Endpoints ---

class SchedulerConfigInput(BaseModel):
    interval_minutes: int | None = None
    enabled: bool | None = None


@app.get("/api/scheduler/status")
def get_scheduler_status() -> dict[str, Any]:
    return scheduler.get_status()


@app.post("/api/scheduler/config")
def update_scheduler_config(payload: SchedulerConfigInput) -> dict[str, Any]:
    return scheduler.update_config(
        interval_minutes=payload.interval_minutes,
        enabled=payload.enabled,
    )


@app.post("/api/scheduler/run-now")
def trigger_scheduler_scan_now() -> dict[str, Any]:
    return scheduler.run_scheduled_scan()


# --- Notification System Endpoints ---

@app.get("/api/notifications")
def get_notifications_endpoint(
    request: Request,
    unread_only: bool = False,
    limit: int = 50,
    candidate_id: int | None = None,
    include_low_ctc: bool = False,
) -> list[dict[str, Any]]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else None
    notifs = fetch_notifications(unread_only=unread_only, limit=limit, candidate_id=cand_id)
    hide_below = None if (include_low_ctc or cand_id is None) else _get_hide_below_lpa(get_search_config(candidate_id=cand_id))
    if not hide_below:
        return notifs
    kept: list[dict[str, Any]] = []
    for n in notifs:
        jid = n.get("job_id")
        if jid is None:
            kept.append(n)
            continue
        job = get_job(int(jid))
        if not job or passes_hide_below_lpa(job, candidate, hide_below):
            kept.append(n)
    return kept


@app.post("/api/notifications/{notification_id}/read")
def read_notification(notification_id: int) -> dict[str, str]:
    mark_as_read(notification_id)
    return {"status": "ok"}


@app.post("/api/notifications/read-all")
def read_all_notifications(request: Request, candidate_id: int | None = None) -> dict[str, str]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else None
    mark_all_as_read(candidate_id=cand_id)
    return {"status": "ok"}


@app.delete("/api/notifications")
def clear_all_notifications_endpoint(request: Request, candidate_id: int | None = None) -> dict[str, str]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else None
    clear_all_notifications(candidate_id=cand_id)
    return {"status": "cleared"}


@app.delete("/api/notifications/{notification_id}")
def delete_single_notification(notification_id: int) -> dict[str, str]:
    remove_notification(notification_id)
    return {"status": "deleted"}


@app.post("/api/notifications/digest")
def trigger_daily_digest(request: Request, candidate_id: int | None = None) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else None
    return generate_daily_digest(candidate_id=cand_id)


@app.post("/api/notifications/check-followups")
def trigger_check_followups(request: Request, candidate_id: int | None = None) -> list[dict[str, Any]]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else None
    return check_and_notify_followups(candidate_id=cand_id)


# --- Advanced Interview Prep & STAR Coaching ---

class InterviewPrepInput(BaseModel):
    stage: str = "technical"


@app.post("/api/applications/{job_id}/interview-prep")
def get_interview_prep_endpoint(
    job_id: int,
    request: Request,
    payload: InterviewPrepInput | None = None,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    if not candidate:
        raise HTTPException(status_code=400, detail="Candidate profile not found. Please upload resume first.")

    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    stage = payload.stage if payload and payload.stage else "technical"
    return generate_interview_prep(job=job, candidate=candidate, stage=stage)


class MockEvaluateInput(BaseModel):
    question: str
    answer: str


@app.post("/api/interview/mock-evaluate")
def mock_evaluate_endpoint(payload: MockEvaluateInput) -> dict[str, Any]:
    candidate = get_candidate()
    return evaluate_mock_answer(question=payload.question, answer=payload.answer, context=candidate)


# --- Upskill Studio & Market Skill Gap Heatmap ---

@app.get("/api/upskill/heatmap")
def get_upskill_heatmap_endpoint(
    request: Request,
    candidate_id: int | None = None,
    include_older: bool = False,
    include_low_ctc: bool = False,
) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    config = get_search_config(candidate_id=cand_id)
    max_age_days = None if include_older else settings.max_display_job_age_days
    hide_below = None if include_low_ctc else _get_hide_below_lpa(config)
    jobs = _filter_low_ctc_items(
        list_jobs(limit=None, max_age_days=max_age_days),
        candidate,
        hide_below,
    )
    matches = _filter_low_ctc_items(
        list_matches(cand_id, max_age_days=max_age_days) if candidate else [],
        candidate,
        hide_below,
    )
    return calculate_skill_gap_heatmap(jobs=jobs, candidate=candidate, matches=matches)


class RoadmapInput(BaseModel):
    skills: list[str] = Field(default_factory=list)


@app.post("/api/upskill/roadmap")
def get_upskill_roadmap_endpoint(payload: RoadmapInput, request: Request, candidate_id: int | None = None) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    return generate_learning_roadmap(selected_skills=payload.skills, candidate=candidate)


# --- Lifecycle Automation (Follow-ups & Stale Sweep) ---

@app.get("/api/applications/quiet")
def get_quiet_applications_endpoint(
    request: Request,
    threshold_days: int = 10,
    candidate_id: int | None = None,
    include_low_ctc: bool = False,
) -> list[dict[str, Any]]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    hide_below = None if include_low_ctc else _get_hide_below_lpa(get_search_config(candidate_id=cand_id))
    apps = _filter_low_ctc_items(list_applications(candidate_id=cand_id), candidate, hide_below)
    return detect_quiet_applications(apps, threshold_days=threshold_days)


class FollowupDraftInput(BaseModel):
    channel: str = "email"


@app.post("/api/applications/{job_id}/followup-draft")
def get_followup_draft_endpoint(job_id: int, request: Request, payload: FollowupDraftInput | None = None, candidate_id: int | None = None) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    app_rec = get_application_by_job(job_id, candidate_id=cand_id)
    if not app_rec:
        job = get_job(job_id)
        if job:
            app_rec = {"company": job.get("company"), "title": job.get("title")}
        else:
            raise HTTPException(status_code=404, detail="Application not found")

    channel = payload.channel if payload and payload.channel else "email"
    return draft_followup_note(application=app_rec, candidate=candidate, channel=channel)


# --- ATS Pre-Flight Verifier ---

@app.post("/api/resumes/ats-audit")
async def ats_audit_endpoint(request: Request, file: UploadFile | None = None, candidate_id: int | None = None) -> dict[str, Any]:
    candidate = resolve_candidate(request, candidate_id)
    if file:
        content = await file.read()
        return audit_pdf(content, candidate=candidate)

    # If no file uploaded, check if candidate profile exists
    if candidate and candidate.get("source_text"):
        pdf_bytes = export_markdown_to_pdf(candidate["source_text"])
        return audit_pdf(pdf_bytes, candidate=candidate)

    all_jobs = list_jobs(limit=1)
    if all_jobs and candidate:
        job = all_jobs[0]
        tailored = get_tailored_resume(int(job["id"]), int(candidate["id"]))
        resume_text = tailored.get("tailored_text") if tailored else candidate.get("source_text")
        if resume_text:
            pdf_bytes = export_markdown_to_pdf(resume_text)
            return audit_pdf(pdf_bytes, candidate=candidate)

    if not candidate:
        raise HTTPException(status_code=400, detail="No candidate profile or resume found. Please upload a resume PDF.")

    synth_text = (
        f"# {candidate.get('name', 'Candidate')}\n"
        f"Email: {candidate.get('email', '')}\n"
        f"Phone: {candidate.get('phone', '')}\n\n"
        f"## Skills\n{', '.join(candidate.get('skills', []))}\n\n"
        f"## Experience\n{candidate.get('total_experience', 0)} years"
    )
    pdf_bytes = export_markdown_to_pdf(synth_text)
    return audit_pdf(pdf_bytes, candidate=candidate)


# --- Standalone Offline HTML Report ---

@app.get("/api/export/offline-html")
def export_offline_html_report_endpoint(
    request: Request,
    candidate_id: int | None = None,
    include_older: bool = False,
    include_low_ctc: bool = False,
) -> Response:
    candidate = resolve_candidate(request, candidate_id)
    cand_id = int(candidate["id"]) if candidate else 1
    config = get_search_config(candidate_id=cand_id)
    max_age_days = None if include_older else settings.max_display_job_age_days
    hide_below = None if include_low_ctc else _get_hide_below_lpa(config)
    jobs = _filter_low_ctc_items(
        list_jobs(limit=None, include_description=False, max_age_days=max_age_days),
        candidate,
        hide_below,
    )
    apps = _filter_low_ctc_items(
        list_applications(candidate_id=cand_id),
        candidate,
        hide_below,
    )
    matches = _filter_low_ctc_items(
        list_matches(cand_id, include_description=False, max_age_days=max_age_days) if candidate else [],
        candidate,
        hide_below,
    )
    
    html_content = generate_offline_html_dashboard(
        candidate=candidate,
        jobs=jobs,
        applications=apps,
        matches=matches,
    )
    safe_name = "".join(c for c in (candidate.get("name") if candidate else "Report") if c.isalnum() or c in (" ", "_", "-")).strip() or "Report"
    
    return Response(
        content=html_content,
        media_type="text/html",
        headers={"Content-Disposition": f'attachment; filename="Job_Search_Pipeline_{safe_name}.html"'},
    )


@app.get("/favicon.ico")
def favicon() -> FileResponse:
    raise HTTPException(status_code=404)
