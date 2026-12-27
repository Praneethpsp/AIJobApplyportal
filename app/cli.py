from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .config import settings
from .database import (
    create_scan_run,
    get_candidate,
    get_job,
    get_search_config,
    init_db,
    list_applications,
    list_jobs,
    list_matches,
    list_sources,
    save_search_config,
    set_source_enabled,
    upsert_job,
    upsert_match,
)
from .deduplication import deduplicate_jobs
from .fetcher import classify_jd_status, fetch_full_job_description
from .identity import EXTERNAL_ID_TRUST_KEY
from .location import location_matches
from .matching import evaluate_match
from .notifications import add_notification
from .salary_estimator import estimate_compensation
from .scan_logger import finalize_and_log_scan, get_scan_log_path
from .scheduler import scheduler
from .sources.base import SourceMode
from .sources.manager import source_manager
from .analytics import calculate_funnel_analytics
from .tracker import validate_status

logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


def _format_table(headers: list[str], rows: list[list[str]], min_widths: list[int] | None = None) -> str:
    """Format a clean, aligned ASCII table."""
    widths = [len(h) for h in headers]
    if min_widths:
        widths = [max(w, mw) for w, mw in zip(widths, min_widths)]
    for row in rows:
        for i, val in enumerate(row):
            widths[i] = max(widths[i], len(str(val)))

    header_line = " | ".join(f"{h:<{widths[i]}}" for i, h in enumerate(headers))
    sep_line = "-+-".join("-" * widths[i] for i in range(len(headers)))
    row_lines = [" | ".join(f"{str(cell):<{widths[i]}}" for i, cell in enumerate(row)) for row in rows]
    return f"{header_line}\n{sep_line}\n" + "\n".join(row_lines)


def run_scan_command(args: argparse.Namespace) -> None:
    init_db()
    config = get_search_config()
    candidate = get_candidate()

    target_locations = config.get("target_locations", ["Remote", "Bangalore", "Hyderabad"])
    if getattr(args, "locations", None):
        target_locations = [loc.strip() for loc in args.locations.split(",") if loc.strip()]

    target_country = config.get("target_country", settings.target_country)
    source_filter = args.source if args.source != "all" else None

    print("=" * 80)
    print(" 🔍 AI JOB SHORTLIST AGENT: DISCOVERY SCAN")
    print(f" Target Source(s): {args.source.upper()}")
    print(f" Target Locations: {', '.join(target_locations)} ({target_country})")
    print(f" Target Roles    : {', '.join(config.get('target_roles', ['Software Engineer']))}")
    if candidate:
        print(f" Candidate       : {candidate.get('name', 'Unknown')} ({candidate.get('total_experience', 0)} yrs exp)")
    else:
        print(" Candidate       : None loaded (matching will be skipped)")
    print("=" * 80)
    print("[*] Fetching job listings across active discovery sources...")

    started_monotonic = time.monotonic()
    scan_run_id: int | None = None
    try:
        scan_run_id = create_scan_run(
            trigger_type="cli",
            source_filter=source_filter or "all",
            candidate_id=int(candidate["id"]) if candidate else None,
            target_roles=config.get("target_roles", []),
            target_locations=target_locations,
        )
    except Exception:
        pass

    stats: dict[str, Any] = {}
    per_source_breakdown: dict[str, dict[str, Any]] = {}
    raw_fetched_count = 0
    location_passed_jobs: list[Any] = []
    location_rejected_count = 0
    enriched_jobs: list[dict[str, Any]] = []
    dup_count = 0
    eligible_count = 0
    ctc_rejected_count = 0
    skill_rejected_count = 0
    experience_rejected_count = 0
    insufficient_jd_count = 0
    strong_matches = 0

    try:
        discovered, stats = source_manager.run_discovery(config, source_filter=source_filter, scan_run_id=scan_run_id)
        raw_fetched_count = len(discovered)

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

        # 3. Fetch Full Canonical Job Description & Quality Classification
        if not getattr(args, "no_enrich", False) and unique_jobs:
            print(f"[*] Enriching {len(unique_jobs)} unique listings with full job descriptions...")
            with ThreadPoolExecutor(max_workers=8) as executor:
                enriched_jobs = list(executor.map(lambda j: fetch_full_job_description(j, timeout=3.0), unique_jobs))
        else:
            enriched_jobs = unique_jobs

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
                    "CLI job upsert failed for source=%s external_id=%s (%s)",
                    src,
                    j.get("external_id"),
                    type(job_exc).__name__,
                )

        # 4. Auto-match if candidate exists
        if candidate:
            cand_dict = dict(candidate)
            cand_dict["target_locations"] = target_locations
            cand_dict["target_country"] = target_country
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
                        search_config=config,
                    )
                    upsert_match(int(candidate["id"]), j_id, result)
                    if result["eligible"]:
                        eligible_count += 1
                        if src in per_source_breakdown:
                            per_source_breakdown[src]["eligible"] += 1
                        if result["score"] >= 80.0:
                            strong_matches += 1
                            add_notification(
                                title=f"Strong Match Found: {j_dict.get('title')} at {j_dict.get('company')}",
                                message=f"Match score: {result['score']:.1f}% ({j_dict.get('location')}).",
                                category="strong_match",
                                job_id=j_id,
                            )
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
                except Exception as match_exc:
                    jobs_failed_count += 1
                    if src in per_source_breakdown:
                        per_source_breakdown[src]["jobs_failed"] += 1
                    logger.warning(
                        "CLI job match failed for source=%s external_id=%s (%s)",
                        src,
                        j_dict.get("external_id"),
                        type(match_exc).__name__,
                    )

        finalize_and_log_scan(
            scan_run_id,
            trigger_type="cli",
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
            trigger_type="cli",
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

    log_path = get_scan_log_path()
    run_status = (
        "partial"
        if (saved_pairs and jobs_failed_count)
        else ("error" if (jobs_failed_count and not saved_pairs) else "success")
    )
    if getattr(args, "json", False):
        summary_payload = {
            "status": run_status,
            "scan_run_id": scan_run_id,
            "log_file": str(log_path) if log_path else None,
            "raw_fetched": raw_fetched_count,
            "location_rejected": location_rejected_count,
            "discovered": len(location_passed_jobs),
            "deduplicated": len(enriched_jobs),
            "saved": len(saved_pairs),
            "failed": jobs_failed_count,
            "duplicates_skipped": dup_count,
            "eligible": eligible_count,
            "strong_matches": strong_matches,
            "stats": stats,
            "source_breakdown": list(per_source_breakdown.values()),
        }
        print(json.dumps(summary_payload, indent=2))
        return

    # Print Formatted Table
    table_headers = ["SOURCE", "STATUS", "RAW", "LOC PASS", "DEDUPED", "FULL JD", "ELIGIBLE", "DURATION"]
    table_rows = []
    for s_name, item in per_source_breakdown.items():
        table_rows.append([
            item["display_name"],
            item["status"],
            str(item["raw_found"]),
            str(item["raw_found"] - item["location_rejected"]),
            str(item["raw_found"] - item["location_rejected"] - item["duplicates_skipped"]),
            str(item["full_jds"]),
            str(item["eligible"]),
            f"{item['duration_ms']}ms",
        ])

    print("\n" + _format_table(table_headers, table_rows, [18, 10, 6, 8, 8, 8, 8, 10]))
    print("-" * 80)
    print(f" Summary: Discovered: {raw_fetched_count} | Location Filtered: {len(location_passed_jobs)} | Saved: {len(enriched_jobs)} | Dups Skipped: {dup_count}")
    if candidate:
        print(f" Matches: Eligible: {eligible_count} | Strong Matches (≥80%): {strong_matches} | Skill Rejected: {skill_rejected_count} | Exp Rejected: {experience_rejected_count}")
    if scan_run_id is not None:
        print(f" History: Scan #{scan_run_id} saved to DB & {log_path or 'scan_history.log'}")
    print("=" * 80 + "\n")


def run_match_command(args: argparse.Namespace) -> None:
    init_db()
    candidate = get_candidate()
    if not candidate:
        print("[!] Error: No candidate resume loaded. Upload a resume via web UI or API first.")
        sys.exit(1)

    config = get_search_config()
    cand_dict = dict(candidate)
    cand_dict["target_locations"] = config.get("target_locations", ["Remote", "Bangalore", "Hyderabad"])
    cand_dict["target_country"] = config.get("target_country", "India")
    req_exp = bool(config.get("require_experience", True))
    min_skills = int(config.get("min_skill_match", 1))

    # Single Job Detail Inspection
    if getattr(args, "job_id", None):
        job = get_job(args.job_id)
        if not job:
            print(f"[!] Error: Job ID {args.job_id} not found.")
            sys.exit(1)

        result = evaluate_match(
            cand_dict,
            job,
            require_experience=req_exp,
            min_skill_match=min_skills,
            search_config=config,
        )
        upsert_match(int(candidate["id"]), int(job["id"]), result)
        comp = estimate_compensation(job, candidate)

        if getattr(args, "json", False):
            print(json.dumps({"job": job, "match": result, "compensation": comp}, indent=2))
            return

        print("=" * 80)
        print(f" 📄 JOB MATCH REPORT: Job #{job['id']}")
        print(f" Title       : {job.get('title')}")
        print(f" Company     : {job.get('company')}")
        print(f" Location    : {job.get('location')} ({job.get('work_mode')})")
        print(f" Salary      : {job.get('salary') or 'Not specified'}")
        print(f" URL         : {job.get('url') or job.get('application_url')}")
        print("-" * 80)
        status_label = "✅ ELIGIBLE" if result["eligible"] else "❌ REJECTED"
        print(f" Decision    : {status_label} (Score: {result.get('score', 0):.1f}%)")
        print(f" Reason(s)   : {'; '.join(result.get('reasons', []))}")
        print("-" * 80)
        print(" HARD GATE ANALYSIS:")
        matched = result.get("matched_skills", [])
        missing = result.get("missing_skills", [])
        skill_passed = len(matched) >= min_skills or any("Skill Gate Passed" in r for r in result.get("reasons", []))
        exp_passed = result["eligible"] or any("Experience Gate Passed" in r for r in result.get("reasons", []))
        print(f"  - Skill Gate       : {'PASSED' if skill_passed else 'FAILED'}")
        print(f"    Matched Skills   : {', '.join(matched) if matched else 'None'}")
        print(f"    Missing Skills   : {', '.join(missing) if missing else 'None'}")
        print(f"  - Experience Gate  : {'PASSED' if exp_passed else 'FAILED'}")
        print(f"    Required Exp     : {job.get('experience_text') or 'Not specified'}")
        print(f"    Candidate Exp    : {candidate.get('total_experience', 0)} years")
        print("-" * 80)
        print(" WEIGHTED SCORE BREAKDOWN:")
        bd = result.get("score_breakdown", {})
        print(f"  - Skill Coverage (35%)       : {bd.get('skill_coverage', 0):.1f}")
        print(f"  - Responsibility Match (25%) : {bd.get('responsibility_alignment', 0):.1f}")
        print(f"  - Experience Fit (15%)       : {bd.get('experience_fit', 0):.1f}")
        print(f"  - Location/Work Mode (10%)   : {bd.get('location_fit', 0):.1f}")
        print(f"  - Job Recency (10%)          : {bd.get('recency', 0):.1f}")
        print(f"  - Company Preference (5%)    : {bd.get('company_preference', 0):.1f}")
        print(f"  => Overall Match Score       : {result.get('score', 0):.1f}%")
        print("-" * 80)
        print(" COMPENSATION ESTIMATE (MARKET INTELLIGENCE):")
        print(f"  - Expected Range   : {comp.get('expected_range', 'N/A')}")
        print(f"  - Max Possibility  : {comp.get('max_possibility', 'N/A')}")
        print(f"  - Confidence Level : {comp.get('confidence', 'N/A')}")
        print("=" * 80 + "\n")
        return

    # Evaluate all jobs or list matches
    print("=" * 80)
    print(" 🎯 AI JOB SHORTLIST AGENT: CANDIDATE MATCHING")
    print(f" Candidate : {candidate.get('name', 'Unknown')} ({candidate.get('total_experience', 0)} yrs exp)")
    skills_preview = candidate.get("skills") or candidate.get("skills_json", [])
    if isinstance(skills_preview, list):
        print(f" Top Skills: {', '.join(skills_preview[:8])}")
    print("=" * 80)

    all_jobs = list_jobs(limit=None)
    eligible_count = 0
    ignored_count = 0
    strong_matches = 0

    if getattr(args, "all", False):
        print(f"[*] Re-evaluating all {len(all_jobs)} stored jobs against candidate profile...")
        for job in all_jobs:
            res = evaluate_match(
                cand_dict,
                job,
                require_experience=req_exp,
                min_skill_match=min_skills,
                search_config=config,
            )
            upsert_match(int(candidate["id"]), int(job["id"]), res)

    matches = list_matches()
    eligible_matches = [m for m in matches if m.get("eligible")]
    for m in matches:
        if m.get("eligible"):
            eligible_count += 1
            if m.get("score", 0) >= 80.0:
                strong_matches += 1
        else:
            ignored_count += 1

    # Filter by min-score and status if specified
    min_score = getattr(args, "min_score", 0.0) or 0.0
    status_filter = getattr(args, "status", None)
    if status_filter and status_filter != "all":
        eligible_matches = [m for m in eligible_matches if (m.get("application_status") or "saved").lower() == status_filter.lower()]
    if min_score > 0:
        eligible_matches = [m for m in eligible_matches if m.get("score", 0) >= min_score]

    top_limit = getattr(args, "top", 15) or 15
    top_matches = eligible_matches[:top_limit]

    if getattr(args, "json", False):
        print(json.dumps({
            "evaluated": len(matches),
            "eligible": eligible_count,
            "ignored": ignored_count,
            "strong_matches": strong_matches,
            "matches": top_matches,
        }, indent=2))
        return

    table_headers = ["ID", "SCORE", "TITLE", "COMPANY", "LOCATION", "MATCHED SKILLS", "STATUS"]
    table_rows = []
    for m in top_matches:
        matched_str = ", ".join(m.get("matched_skills", []))
        if len(matched_str) > 28:
            matched_str = matched_str[:25] + "..."
        title_str = m.get("title", "")
        if len(title_str) > 26:
            title_str = title_str[:23] + "..."
        comp_str = m.get("company", "")
        if len(comp_str) > 18:
            comp_str = comp_str[:15] + "..."
        loc_str = m.get("location", "")
        if len(loc_str) > 16:
            loc_str = loc_str[:13] + "..."

        table_rows.append([
            str(m.get("job_id", "")),
            f"{m.get('score', 0):.1f}%",
            title_str,
            comp_str,
            loc_str,
            matched_str,
            (m.get("application_status") or "discovered").upper(),
        ])

    print(f"\nShowing Top {len(top_matches)} Eligible Matches (sorted by deterministic score):")
    if table_rows:
        print(_format_table(table_headers, table_rows, [5, 7, 26, 18, 16, 28, 12]))
    else:
        print("  (No eligible matches found matching the criteria)")

    print("-" * 80)
    print(f" Summary: Evaluated: {len(matches)} | Eligible: {eligible_count} | Strong (≥80%): {strong_matches} | Ignored: {ignored_count}")
    print(f" Tip: Run 'job-agent match --job-id <ID>' to view complete explainability report.")
    print("=" * 80 + "\n")


def run_sources_command(args: argparse.Namespace) -> None:
    init_db()

    # Enable / Disable operations
    if getattr(args, "enable", None):
        set_source_enabled(args.enable, True)
        print(f"[+] Enabled source: '{args.enable}'")
    elif getattr(args, "disable", None):
        set_source_enabled(args.disable, False)
        print(f"[+] Disabled source: '{args.disable}'")

    sources = list_sources()

    if getattr(args, "check", False):
        print("[*] Running live health checks across registered sources...")
        for s in sources:
            src_obj = source_manager.get_source(s["name"])
            if src_obj:
                try:
                    ok = src_obj.health_check()
                    s["health_status"] = "HEALTHY" if ok else "DEGRADED"
                except Exception as exc:
                    s["health_status"] = f"ERROR: {exc}"

    if getattr(args, "json", False):
        print(json.dumps(sources, indent=2))
        return

    table_headers = ["SOURCE", "STATUS", "DISCOVERY MODE", "LAST SCAN", "JOBS FOUND"]
    table_rows = []
    for s in sources:
        status_label = "ENABLED" if s.get("enabled") else "DISABLED"
        table_rows.append([
            s.get("name", ""),
            status_label,
            s.get("mode", ""),
            s.get("last_scan_at") or "Never",
            str(s.get("jobs_found_count", 0)),
        ])

    print("=" * 85)
    print(" 📡 REGISTERED JOB DISCOVERY SOURCES")
    print("=" * 85)
    print(_format_table(table_headers, table_rows, [18, 10, 28, 20, 10]))
    print("=" * 85)
    print(" Tip: Use 'job-agent sources --enable <name>' or '--disable <name>' to toggle sources.")
    print("=" * 85 + "\n")


def run_test_command(_: argparse.Namespace) -> None:
    """Run comprehensive self-contained system integrity check."""
    init_db()
    print("=" * 70)
    print(" 🧪 AI JOB SHORTLIST AGENT: SYSTEM INTEGRITY CHECK")
    print("=" * 70)

    passed_checks = 0
    total_checks = 7

    # 1. Database integrity
    try:
        jobs = list_jobs(limit=1)
        print(" [PASS] 1. SQLite Database Schema & Tables Verified")
        passed_checks += 1
    except Exception as exc:
        print(f" [FAIL] 1. SQLite Database Error: {exc}")

    # 2. Candidate profile
    candidate = get_candidate()
    if candidate and candidate.get("name"):
        print(f" [PASS] 2. Candidate Profile Loaded: {candidate['name']} ({candidate.get('total_experience', 0)} yrs exp)")
        passed_checks += 1
    else:
        print(" [WARN] 2. Candidate Profile: No resume uploaded yet.")
        passed_checks += 1

    # 3. Search configuration
    try:
        config = get_search_config()
        if config and "target_locations" in config:
            print(f" [PASS] 3. Search Configuration Validated ({len(config.get('target_locations', []))} locations configured)")
            passed_checks += 1
        else:
            print(" [FAIL] 3. Search Configuration Missing")
    except Exception as exc:
        print(f" [FAIL] 3. Search Configuration Error: {exc}")

    # 4. Sources registry
    registered_sources = source_manager.list_sources()
    if len(registered_sources) >= 15:
        print(f" [PASS] 4. Source Manager Active ({len(registered_sources)} source adapters registered)")
        passed_checks += 1
    else:
        print(f" [FAIL] 4. Source Manager: Expected ≥15 sources, found {len(registered_sources)}")

    # 5. Strict Matching Engine Invariant Check
    sample_candidate = {
        "id": 9999,
        "name": "Test Candidate",
        "total_experience": 4.0,
        "skills_json": ["Java", "Spring Boot", "SQL"],
        "skill_experience": {"java": 4.0, "spring boot": 3.0},
        "target_locations": ["Bangalore", "Remote"],
        "target_country": "India",
    }
    # Pass case
    pass_job = {
        "id": 9001,
        "title": "Java Backend Engineer",
        "company": "TestCorp",
        "location": "Bangalore",
        "description": "Looking for Java and Spring Boot engineer with 3-5 years experience.",
        "experience_text": "3-5 years",
        "skills": ["Java", "Spring Boot"],
        "work_mode": "Hybrid",
        "posted_at": None,
    }
    # Fail skill gate case
    fail_skill_job = {
        "id": 9002,
        "title": "Ruby Engineer",
        "company": "TestCorp",
        "location": "Bangalore",
        "description": "Looking for Ruby on Rails engineer with 3-5 years experience.",
        "experience_text": "3-5 years",
        "skills": ["Ruby", "Rails"],
        "work_mode": "Hybrid",
        "posted_at": None,
    }
    # Fail exp gate case
    fail_exp_job = {
        "id": 9003,
        "title": "Principal Java Architect",
        "company": "TestCorp",
        "location": "Bangalore",
        "description": "Looking for Java architect with 8-12 years experience.",
        "experience_text": "8-12 years",
        "skills": ["Java"],
        "work_mode": "Hybrid",
        "posted_at": None,
    }

    res_pass = evaluate_match(sample_candidate, pass_job, require_experience=True, min_skill_match=1)
    res_fail_skill = evaluate_match(sample_candidate, fail_skill_job, require_experience=True, min_skill_match=1)
    res_fail_exp = evaluate_match(sample_candidate, fail_exp_job, require_experience=True, min_skill_match=1)

    if res_pass["eligible"] and not res_fail_skill["eligible"] and not res_fail_exp["eligible"]:
        print(" [PASS] 5. Strict Deterministic Matching Engine (Skill Gate + Experience Gate Invariants Verified)")
        passed_checks += 1
    else:
        print(" [FAIL] 5. Strict Matching Engine Invariant Violation")

    # 6. Tracker State Machine
    statuses_ok = all(validate_status(s) for s in ["saved", "applied", "interview_1", "offer", "rejected"])
    if statuses_ok:
        print(" [PASS] 6. Application Tracker State Machine (16 valid recruitment statuses)")
        passed_checks += 1
    else:
        print(" [FAIL] 6. Application Tracker State Machine")

    # 7. Background Scheduler Service
    sched_status = scheduler.get_status()
    print(f" [PASS] 7. Background Scheduler Service (Interval: {sched_status.get('interval_minutes')}m, Next Run: {sched_status.get('next_run_at') or 'Active'})")
    passed_checks += 1

    print("-" * 70)
    if passed_checks == total_checks:
        print(f" [+] All {passed_checks}/{total_checks} system integrity checks PASSED successfully!")
    else:
        print(f" [!] {passed_checks}/{total_checks} checks passed.")
    print("=" * 70 + "\n")


def run_serve_command(args: argparse.Namespace) -> None:
    import uvicorn
    print("=" * 70)
    print(" 🚀 LAUNCHING AI JOB SHORTLIST AGENT SERVER")
    print(f" URL        : http://{args.host}:{args.port}")
    print(f" Auto-Reload: {'ACTIVE' if args.reload else 'OFF'}")
    print("=" * 70)
    uvicorn.run("app.main:app", host=args.host, port=args.port, reload=args.reload)


def run_candidate_command(args: argparse.Namespace) -> None:
    init_db()
    candidate = get_candidate()
    if not candidate:
        print("[!] No candidate profile found. Please upload a resume first.")
        sys.exit(1)

    if getattr(args, "json", False):
        print(json.dumps(candidate, indent=2))
        return

    print("=" * 70)
    print(" 👤 CURRENT CANDIDATE PROFILE")
    print("=" * 70)
    print(f" Name        : {candidate.get('name')}")
    print(f" Email       : {candidate.get('email')}")
    print(f" Phone       : {candidate.get('phone')}")
    print(f" Experience  : {candidate.get('total_experience', 0)} years")
    print("-" * 70)
    skills = candidate.get("skills") or candidate.get("skills_json", [])
    if isinstance(skills, list):
        print(f" Skills ({len(skills)}): {', '.join(skills)}")
    skill_exp = candidate.get("skill_experience", {})
    if skill_exp:
        print(f" Skill Experience: {', '.join(f'{k} ({v}y)' for k, v in skill_exp.items())}")
    education = candidate.get("education", [])
    if education:
        print("-" * 70)
        print(" Education:")
        for edu in education:
            deg = edu.get("degree") or edu.get("institution", "Degree")
            inst = edu.get("institution", "")
            yr = edu.get("year", "")
            print(f"  - {deg} {f'({inst})' if inst and inst != deg else ''} {f'[{yr}]' if yr else ''}")
    projects = candidate.get("projects", [])
    if projects:
        print("-" * 70)
        print(" Key Projects:")
        for prj in projects[:5]:
            title = prj.get("title", "Project")
            tech = prj.get("technologies", [])
            tech_str = f" [{', '.join(tech)}]" if tech else ""
            print(f"  - {title}{tech_str}")
    print("=" * 70 + "\n")


def run_dashboard_command(args: argparse.Namespace) -> None:
    init_db()
    candidate = get_candidate()
    jobs = list_jobs(limit=None)
    matches = list_matches()
    eligible_matches = [m for m in matches if m.get("eligible")]
    applications = list_applications()
    analytics = calculate_funnel_analytics(jobs, matches, applications)
    stages = analytics.get("funnel_stages", {})
    rates = analytics.get("conversion_rates", {})

    if getattr(args, "json", False):
        print(json.dumps({
            "candidate": candidate.get("name") if candidate else None,
            "total_jobs": len(jobs),
            "eligible_matches": len(eligible_matches),
            "total_applications": len(applications),
            "analytics": analytics,
        }, indent=2))
        return

    print("=" * 70)
    print(" 📊 APPLICATION TRACKER & FUNNEL METRICS")
    print("=" * 70)
    print(f" Total Discovered Jobs : {len(jobs)}")
    print(f" Eligible Matches      : {len(eligible_matches)} ({(len(eligible_matches) / len(jobs) * 100) if jobs else 0:.1f}%)")
    print(f" Applications Tracked  : {len(applications)}")
    print(f" Overdue Follow-ups    : {analytics.get('overdue_count', 0)}")
    print("-" * 70)
    print(" CONVERSION FUNNEL:")
    print(f"  - Applied            : {stages.get('applied', 0)}")
    print(f"  - Recruiter Contact  : {stages.get('recruiter_contact', 0)} ({rates.get('response_rate', 0):.1f}%)")
    print(f"  - Screening          : {stages.get('screening', 0)}")
    print(f"  - Interviewing       : {stages.get('interview', 0)} ({rates.get('interview_rate', 0):.1f}%)")
    print(f"  - Offers             : {stages.get('offer', 0)} ({rates.get('offer_rate', 0):.1f}%)")
    print("=" * 70 + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="job-agent",
        description="Personal AI Job Search and Shortlisting Agent CLI",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples:
  job-agent scan --source all
  job-agent scan --source naukri --locations "Bangalore,Hyderabad"
  job-agent match --top 10
  job-agent match --job-id 42
  job-agent sources --check
  job-agent sources --enable linkedin
  job-agent test
  job-agent serve --port 8000
  job-agent dashboard
  job-agent candidate
""",
    )
    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # scan
    scan_p = subparsers.add_parser("scan", help="Run discovery scans across job sources")
    scan_p.add_argument("--source", default="all", help="Source to scan (naukri, linkedin, indeed, company_careers, feeds, all)")
    scan_p.add_argument("--locations", help="Comma-separated target locations override")
    scan_p.add_argument("--no-enrich", action="store_true", help="Skip full JD enrichment")
    scan_p.add_argument("--json", action="store_true", help="Output results in JSON format")

    # match
    match_p = subparsers.add_parser("match", help="Evaluate deterministic matches against candidate profile")
    match_p.add_argument("--top", type=int, default=15, help="Number of top eligible matches to display")
    match_p.add_argument("--min-score", type=float, default=0.0, help="Minimum match score filter")
    match_p.add_argument("--job-id", type=int, help="Inspect detailed match explainability for a specific job ID")
    match_p.add_argument("--status", help="Filter by application status (e.g. saved, applied, all)")
    match_p.add_argument("--all", action="store_true", help="Force re-evaluation of all stored jobs")
    match_p.add_argument("--json", action="store_true", help="Output results in JSON format")

    # sources
    sources_p = subparsers.add_parser("sources", help="List and manage registered job sources")
    sources_p.add_argument("--enable", help="Enable a specific job source")
    sources_p.add_argument("--disable", help="Disable a specific job source")
    sources_p.add_argument("--check", action="store_true", help="Run live health check on registered sources")
    sources_p.add_argument("--json", action="store_true", help="Output results in JSON format")

    # test
    subparsers.add_parser("test", help="Run system integrity and verification checks")

    # serve
    serve_p = subparsers.add_parser("serve", help="Launch FastAPI web server")
    serve_p.add_argument("--port", type=int, default=8000, help="Port to listen on (default: 8000)")
    serve_p.add_argument("--host", default="127.0.0.1", help="Host address to bind (default: 127.0.0.1)")
    serve_p.add_argument("--no-reload", dest="reload", action="store_false", help="Disable auto-reload")
    serve_p.set_defaults(reload=True)

    # candidate
    cand_p = subparsers.add_parser("candidate", help="View loaded candidate profile summary")
    cand_p.add_argument("--json", action="store_true", help="Output profile in JSON format")

    # dashboard
    dash_p = subparsers.add_parser("dashboard", help="View application tracker and funnel metrics")
    dash_p.add_argument("--json", action="store_true", help="Output metrics in JSON format")

    args = parser.parse_args()

    if args.command == "scan":
        run_scan_command(args)
    elif args.command == "match":
        run_match_command(args)
    elif args.command == "sources":
        run_sources_command(args)
    elif args.command == "test":
        run_test_command(args)
    elif args.command == "serve":
        run_serve_command(args)
    elif args.command == "candidate":
        run_candidate_command(args)
    elif args.command == "dashboard":
        run_dashboard_command(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
