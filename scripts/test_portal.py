#!/usr/bin/env python3
"""
Isolated Single-Portal Verification CLI Harness (Zero-Hardcode Multi-User).

Loads 100% of roles, locations, work modes, salary bounds, and credentials from the
active user's `search_configs` row in SQLite (with optional CLI overrides).

Usage:
  python scripts/test_portal.py --site company_careers --dry-run --verbose
  python scripts/test_portal.py --site jooble --user-id 4 --dry-run
  python scripts/test_portal.py --site instahyre --role "Backend Engineer" --location Remote --min-ctc 25 --dry-run
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.database import get_candidate, get_conn, get_search_config, init_db
from app.portal_config import load_portals_config
from app.sources.manager import source_manager
from app.telemetry import PortalRunTelemetry, RunStatus, format_console_telemetry


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run a single job portal connector in isolation using the active user's DB search config."
    )
    parser.add_argument("--site", required=True, help="Portal ID (e.g., company_careers, instahyre, jooble, naukri)")
    parser.add_argument("--user-id", type=int, default=None, help="Candidate/User ID to load search config & encrypted creds from")
    parser.add_argument("--config-id", type=int, default=None, help="Specific search_configs row ID override")
    parser.add_argument("--role", "--roles", dest="roles", default="", help="Comma-separated target roles override")
    parser.add_argument("--location", "--locations", dest="locations", default="", help="Comma-separated target locations override")
    parser.add_argument("--country", default="", help="Target country override")
    parser.add_argument("--min-ctc", type=float, default=None, help="Minimum salary override (LPA for INR, annual otherwise)")
    parser.add_argument("--currency", default="", help="Salary currency override (e.g., INR, USD, EUR, GBP)")
    parser.add_argument("--tolerance-pct", type=float, default=None, help="Salary tolerance percent below min-ctc before hard reject")
    parser.add_argument("--work-mode", default="", help="Work mode override (remote, hybrid, onsite, any)")
    parser.add_argument("--ignore-cooldown", action="store_true", default=False, help="Dry-run only: bypass persisted cooldown check without clearing DB")
    parser.add_argument("--headed", action="store_true", default=False, help="Run Tier 2 browser portals in headful (visible) Chrome mode")
    parser.add_argument("--dry-run", action="store_true", default=False, help="Do not persist run telemetry to DB/JSONL")
    parser.add_argument("--persist", action="store_true", default=False, help="Persist telemetry to source_runs DB and portal_runs.jsonl")
    parser.add_argument("--verbose", action="store_true", default=False, help="Enable DEBUG_SCRAPER verbose logging")
    parser.add_argument("--json", action="store_true", default=False, help="Output structured JSON only")
    parser.add_argument("--strict", action="store_true", default=False, help="Exit non-zero on WAF/AUTH/COOLDOWN/CONFIG_MISSING")
    return parser.parse_args()


def _load_search_config_by_id(config_id: int) -> dict[str, Any] | None:
    from app.database import _decode_row

    with get_conn() as conn:
        row = conn.execute("SELECT * FROM search_configs WHERE id=?", (int(config_id),)).fetchone()
    return _decode_row(row) if row else None


def main() -> int:
    args = _parse_args()
    if args.verbose:
        os.environ["DEBUG_SCRAPER"] = "true"
        import logging

        logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    init_db()
    load_portals_config(force_reload=True)

    scfg: dict[str, Any]
    cand_id: int | None = args.user_id
    if args.config_id is not None:
        loaded = _load_search_config_by_id(args.config_id)
        if loaded is None:
            print(f"ERROR: search_configs id={args.config_id} not found.", file=sys.stderr)
            return 1
        scfg = loaded
        if cand_id is None and loaded.get("candidate_id") is not None:
            cand_id = int(loaded["candidate_id"])
    else:
        cand = get_candidate(cand_id)
        cand_id = int(cand["id"]) if cand else cand_id
        scfg = get_search_config(candidate_id=cand_id)

    scfg["candidate_id"] = cand_id
    if args.roles:
        scfg["target_roles"] = [r.strip() for r in args.roles.split(",") if r.strip()]
    if args.locations:
        scfg["target_locations"] = [l.strip() for l in args.locations.split(",") if l.strip()]
    if args.country:
        scfg["target_country"] = args.country.strip()
    if args.min_ctc is not None:
        scfg["min_salary"] = args.min_ctc if args.min_ctc > 0 else None
    if args.currency:
        scfg["salary_currency"] = args.currency.strip().upper()
    if args.tolerance_pct is not None:
        scfg["salary_tolerance_pct"] = args.tolerance_pct
    if args.work_mode:
        scfg["work_modes"] = [m.strip().lower() for m in args.work_mode.split(",") if m.strip()]
    if args.ignore_cooldown and args.dry_run:
        scfg["ignore_cooldown"] = True
    if args.headed:
        os.environ["BROWSER_HEADLESS"] = "false"
        scfg["browser_headless"] = False

    persist = bool(args.persist and not args.dry_run)
    result = source_manager.run_single_portal_diagnostic(args.site, scfg, persist=persist)
    tel_dict = result["telemetry"]
    samples = result["sample_jobs"]

    if args.json:
        print(json.dumps({"user_id": cand_id, "telemetry": tel_dict, "sample_jobs": samples}, indent=2, ensure_ascii=False))
    else:
        print("=" * 90)
        print(
            f"User ID: {cand_id} | Roles: {scfg.get('target_roles')} | "
            f"Locs: {scfg.get('target_locations')} | WorkMode: {scfg.get('work_modes')} | "
            f"MinSalary: {scfg.get('min_salary')} {scfg.get('salary_currency', 'INR')} (tol {scfg.get('salary_tolerance_pct', 10)}%)"
        )
        print("-" * 90)
        tel_obj = PortalRunTelemetry(
            site_id=tel_dict["site_id"],
            tier=tel_dict["tier"],
            status=tel_dict["status"],
            run_id=tel_dict["run_id"],
            duration_ms=tel_dict["duration_ms"],
            http_status=tel_dict["http_status"],
            target_endpoint_or_url=tel_dict["target_endpoint_or_url"],
            pages_fetched=tel_dict["pages_fetched"],
            raw_found=tel_dict["raw_found"],
            new_inserted=tel_dict["new_inserted"],
            duplicates_merged=tel_dict["duplicates_merged"],
            kept_confirmed_ctc=tel_dict["kept_confirmed_ctc"],
            kept_undisclosed_high_prob=tel_dict["kept_undisclosed_high_prob"],
            dropped_count=tel_dict["dropped_count"],
            dropped_reasons=tel_dict["dropped_reasons"],
            error_code=tel_dict["error_code"],
            error_message=tel_dict["error_message"],
            response_preview=tel_dict["response_preview"],
            next_eligible_run_at=tel_dict["next_eligible_run_at"],
            remediation_hint=tel_dict["remediation_hint"],
            missing_env_vars=tel_dict["missing_env_vars"],
        )
        print(format_console_telemetry(tel_obj, use_color=sys.stdout.isatty()))
        print("-" * 90)
        print(f"Target URL          : {tel_dict['target_endpoint_or_url'] or '-'}")
        print(f"Pages Fetched       : {tel_dict['pages_fetched']}")
        print(f"Dropped Breakdown   : {json.dumps(tel_dict['dropped_reasons'])}")
        print(f"Next Eligible Run   : {tel_dict['next_eligible_run_at'] or 'now'}")
        print(f"Remediation Hint    : {tel_dict['remediation_hint'] or '-'}")
        if tel_dict["response_preview"]:
            print(f"Response Preview    : {tel_dict['response_preview']}")
        print("-" * 90)
        print(f"Sample Normalized Jobs ({len(samples)} shown):")
        if samples:
            for idx, job in enumerate(samples, 1):
                compact = {
                    k: job.get(k)
                    for k in (
                        "source_id", "external_job_id", "canonical_key", "title", "company",
                        "location_raw", "is_remote", "remote_scope", "salary_min_inr", "salary_max_inr",
                        "salary_currency", "salary_disclosed", "ctc_bucket", "relevance_score",
                        "filter_decision", "apply_url", "posted_at",
                    )
                }
                print(f"  [{idx}] {json.dumps(compact, ensure_ascii=False)}")
        else:
            print("  (none)")
        print("=" * 90)

    status = tel_dict["status"]
    if status == RunStatus.ERROR.value:
        return 1
    if args.strict and status in {
        RunStatus.WAF_CHALLENGE.value,
        RunStatus.CSR_EMPTY_SHELL.value,
        RunStatus.AUTH_REQUIRED.value,
        RunStatus.RATE_LIMITED_COOLDOWN.value,
        RunStatus.CONFIG_MISSING.value,
        RunStatus.PARSE_SCHEMA_DRIFT.value,
    }:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
