from __future__ import annotations

import hashlib
import html as html_lib
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from ..database import set_portal_cooldown
from ..identity import IdentityTrust, is_ascii_signed_int
from ..ingestion_core.http_client import Tier1HttpClient
from ..parsing import extract_experience_requirement, extract_skills, format_experience_requirement
from ..portal_config import get_portal_config, resolve_portal_credentials
from ..telemetry import RunStatus, sanitize_preview
from .base import JobSource, NormalizedJob, SourceBlockedException, SourceMode

logger = logging.getLogger(__name__)

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_REMOTE_TOKENS = ("remote", "work from home", "wfh", "anywhere", "worldwide", "global")


def seconds_until_next_midnight_utc(now: datetime | None = None) -> tuple[int, str]:
    """Return `(seconds_remaining, iso_timestamp)` until the next 00:00:00 UTC quota reset."""
    current = now.astimezone(timezone.utc) if now else datetime.now(timezone.utc)
    next_midnight = (current + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    secs = max(60, int((next_midnight - current).total_seconds()))
    return secs, next_midnight.isoformat()


def _clean_domain(raw_domain: str | None) -> str:
    cleaned = str(raw_domain or "").strip().lower()
    cleaned = cleaned.removeprefix("https://").removeprefix("http://").strip("/")
    return cleaned.split("/")[0] or "in.jooble.org"


def _strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    unescaped = html_lib.unescape(str(raw))
    stripped = _HTML_TAG_RE.sub(" ", unescaped)
    stripped = html_lib.unescape(stripped)
    return " ".join(stripped.split())


def _normalize_employment_type(raw_type: str | None) -> str:
    low = str(raw_type or "").strip().lower()
    if "intern" in low:
        return "internship"
    if "contract" in low or "temp" in low or "freelance" in low:
        return "contract"
    if "part" in low:
        return "part-time"
    return "full-time"


def _normalize_jooble_salary(raw_sal: Any) -> str:
    cleaned = _strip_html(str(raw_sal or ""))
    if not cleaned:
        return ""
    low = cleaned.lower()
    if low in {"0", "0 - 0", "0-0", "n/a", "not disclosed", "undisclosed", "competitive"}:
        return ""
    return cleaned


def build_jooble_requests(
    search_config: dict[str, Any],
    *,
    max_requests: int = 2,
    results_per_page: int = 50,
) -> list[dict[str, Any]]:
    """
    Build quota-safe Jooble POST payloads strictly from the active user's `search_configs`.
    - NEVER injects salary/LPA/CTC terms into `keywords` or payload `salary` (`use_remote_ctc_filter: false`).
    - Caps requests strictly at `max_requests` (default 2) with high `ResultOnPage` (50) to stay
      far under Jooble's 100 req/day free quota.
    """
    roles = [str(r).strip() for r in (search_config.get("target_roles") or []) if str(r).strip()]
    locations = [str(l).strip() for l in (search_config.get("target_locations") or []) if str(l).strip()]
    country = str(search_config.get("target_country") or "").strip()
    work_modes = {str(m).strip().lower().replace("_", "-") for m in (search_config.get("work_modes") or []) if str(m).strip()}
    strict_remote_only = bool(work_modes) and work_modes == {"remote"}

    effective_roles = roles if roles else ["Software Engineer"]
    # Pick distinct representative role queries (avoid wasting daily quota on near-identical duplicates)
    role_queries: list[str] = []
    seen_roles: set[str] = set()
    for role in effective_roles:
        norm = " ".join(role.lower().split())
        if norm in seen_roles:
            continue
        seen_roles.add(norm)
        kw = f"{role} remote" if (strict_remote_only and "remote" not in norm) else role
        role_queries.append(kw)
        if len(role_queries) >= max(1, int(max_requests)):
            break

    city_locs = [l for l in locations if not any(t in l.lower() for t in _REMOTE_TOKENS)]
    if strict_remote_only:
        loc_str = country or "Remote"
    elif city_locs and country:
        loc_str = country if len(city_locs) > 1 else (city_locs[0] if country.lower() in city_locs[0].lower() else f"{city_locs[0]}, {country}")
    elif city_locs:
        loc_str = city_locs[0]
    else:
        loc_str = country

    per_page = max(1, min(int(results_per_page), 50))
    cap = max(1, int(max_requests))

    payloads: list[dict[str, Any]] = []
    for kw in role_queries:
        body: dict[str, Any] = {
            "keywords": kw,
            "page": "1",
            "ResultOnPage": str(per_page),
        }
        if loc_str:
            body["location"] = loc_str
        payloads.append(body)

    # If user configured only 1 role and cap >= 2, use the extra slot for page 2
    if len(payloads) == 1 and cap >= 2:
        p2 = dict(payloads[0])
        p2["page"] = "2"
        payloads.append(p2)

    return payloads[:cap]


class JoobleSource(JobSource):
    """
    Tier 1 Jooble Official REST API Connector.
    - Reads per-user `region_domain` (or `regional_domain`) and encrypted `api_key` from
      `user_portal_credentials` (with `.env` fallback).
    - Masks API key everywhere as `https://{regional_domain}/api/***`.
    - Quota-safe: max 2 requests/scan with `ResultOnPage=50`, zero retries on 403/429.
    - Honest status classification: missing key -> CONFIG_MISSING, 403 -> AUTH_REQUIRED,
      429 -> RATE_LIMITED_COOLDOWN persisted until next midnight UTC.
    """

    def __init__(self, *, transport: httpx.BaseTransport | None = None, now_fn: Any = None) -> None:
        self._transport = transport
        self._now_fn = now_fn
        self.last_fetch_metadata: dict[str, Any] = {}

    def source_name(self) -> str:
        return "jooble"

    def display_name(self) -> str:
        return "Jooble (REST API)"

    def mode(self) -> str:
        return SourceMode.API

    def is_enabled(self) -> bool:
        # Per-user ON/OFF lives in search_configs.enabled_sources_json; missing keys report CONFIG_MISSING
        return True

    def _resolve_creds(self, search_config: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        if isinstance(search_config.get("resolved_credentials"), dict) and search_config["resolved_credentials"]:
            return dict(search_config["resolved_credentials"]), []
        raw_cid = search_config.get("candidate_id")
        cand_id = int(raw_cid) if raw_cid is not None else None
        resolved = resolve_portal_credentials(cand_id, self.source_name())
        if not resolved.configured:
            return {}, resolved.missing_fields
        return resolved.all_values(), []

    def search(self, search_config: dict[str, Any]) -> list[NormalizedJob]:
        creds, missing = self._resolve_creds(search_config)
        api_key = str(creds.get("api_key") or "").strip()
        if not api_key:
            missing_str = ", ".join(missing) if missing else "API Key"
            raise SourceBlockedException(
                message=f"CONFIG_MISSING: Setup required in Settings -> Integrations ({missing_str}).",
                mode=SourceMode.DISABLED,
            )

        domain = _clean_domain(creds.get("region_domain") or creds.get("regional_domain"))
        masked_url = f"https://{domain}/api/***"
        real_url = f"https://{domain}/api/{api_key}"

        pcfg = get_portal_config(self.source_name())
        max_requests = max(1, min(int(pcfg.max_pages if pcfg else 2), 3))
        extra = getattr(pcfg, "model_extra", None) or {} if pcfg else {}
        results_per_page = int(extra.get("results_per_page") or 50)
        delay_min = int(pcfg.delay_min_ms if pcfg else 500)
        delay_max = int(pcfg.delay_max_ms if pcfg else 1200)
        respect_cooldown = not bool(search_config.get("ignore_cooldown"))

        payloads = build_jooble_requests(
            search_config,
            max_requests=max_requests,
            results_per_page=results_per_page,
        )

        # max_retries=0 so we never burn daily 100-req quota retrying 403/429
        client = Tier1HttpClient(
            site_id=self.source_name(),
            delay_min_ms=delay_min,
            delay_max_ms=delay_max,
            max_retries=0,
            timeout=15.0,
            cooldown_minutes_on_429=1440,
            transport=self._transport,
        )

        jobs: list[NormalizedJob] = []
        seen_ids: set[str] = set()
        pages_fetched = 0
        last_status: int | None = None
        total_reported: int | None = None
        partial_error = ""
        cooldown_until_iso: str | None = None

        for idx, body in enumerate(payloads):
            res = client.post(
                real_url,
                json_body=body,
                headers={"Content-Type": "application/json"},
                accept_json=True,
                respect_cooldown=respect_cooldown,
            )
            pages_fetched += 1
            last_status = res.http_status

            if not res.ok:
                if res.http_status == 403:
                    msg = (
                        f"Jooble AUTH_REQUIRED (HTTP 403): Invalid API key or mismatched regional domain "
                        f"('{domain}'). Verify credentials in Settings -> Integrations."
                    )
                    if not jobs:
                        raise SourceBlockedException(msg, mode=SourceMode.BROWSER_LOGIN_REQUIRED, url=masked_url)
                    partial_error = msg
                    break

                if res.http_status == 429 or res.status == RunStatus.RATE_LIMITED_COOLDOWN:
                    if res.error_code == "COOLDOWN_ACTIVE":
                        if not jobs:
                            raise SourceBlockedException(res.error_message, mode=SourceMode.BLOCKED, url=masked_url)
                        partial_error = res.error_message
                        break
                    now_dt = self._now_fn() if callable(self._now_fn) else None
                    rem_secs, next_iso = seconds_until_next_midnight_utc(now_dt)
                    cooldown_until_iso = next_iso
                    base_epoch = now_dt.timestamp() if isinstance(now_dt, datetime) else time.time()
                    try:
                        set_portal_cooldown(
                            self.source_name(),
                            cooldown_until_epoch=base_epoch + rem_secs,
                            retry_after_seconds=rem_secs,
                            http_status=429,
                            reason=f"Jooble daily API quota exceeded (HTTP 429) on {domain}; resets midnight UTC.",
                        )
                    except Exception as exc:
                        logger.debug("Failed persisting Jooble midnight-UTC cooldown: %s", exc)
                    mins = max(1, (rem_secs + 59) // 60)
                    msg = (
                        f"Jooble rate limited (HTTP 429, {mins}m remaining until midnight UTC reset) "
                        f"on {domain}."
                    )
                    if not jobs:
                        raise SourceBlockedException(msg, mode=SourceMode.BLOCKED, url=masked_url)
                    partial_error = msg
                    break

                if not jobs:
                    raise RuntimeError(
                        f"Jooble API error (HTTP {res.http_status or '-'}, {res.error_code}): "
                        f"{sanitize_preview(res.error_message, 250)}"
                    )
                partial_error = f"Halted on request {idx + 1} ({res.status.value}, HTTP {res.http_status})"
                break

            payload = res.json_data
            if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
                if not jobs:
                    raise RuntimeError("Jooble schema drift: expected JSON object containing 'jobs' list")
                partial_error = f"Schema drift on request {idx + 1}: missing 'jobs' list"
                break

            if payload.get("totalCount") is not None:
                try:
                    total_reported = int(payload["totalCount"])
                except (TypeError, ValueError):
                    pass

            batch = payload["jobs"]
            if not batch:
                continue

            for item in batch:
                if not isinstance(item, dict):
                    continue
                title = _strip_html(item.get("title"))
                if not title:
                    continue
                company = _strip_html(item.get("company"))
                loc_clean = _strip_html(item.get("location"))
                snippet = _strip_html(item.get("snippet"))
                job_url = str(item.get("link") or "").strip()
                raw_id = item.get("id")
                raw_id_str = str(raw_id).strip() if raw_id is not None else ""
                if raw_id_str:
                    ext_id = f"jooble-{raw_id_str}"
                    id_trust = (
                        IdentityTrust.VERIFIED_NATIVE.value
                        if is_ascii_signed_int(raw_id_str)
                        else IdentityTrust.UNTRUSTED.value
                    )
                else:
                    digest = hashlib.sha256(f"{title}|{company}|{job_url}".lower().encode("utf-8")).hexdigest()[:12]
                    ext_id = f"jooble-{digest}"
                    id_trust = IdentityTrust.UNTRUSTED.value
                if ext_id in seen_ids:
                    continue
                seen_ids.add(ext_id)

                desc = f"{title} at {company or 'Employer'}"
                if loc_clean:
                    desc += f" ({loc_clean})"
                desc += f". {snippet}" if snippet else "."

                salary_clean = _normalize_jooble_salary(item.get("salary"))
                extracted_skills = sorted(set(extract_skills(desc)))
                exp_req = extract_experience_requirement(desc)
                exp_text = format_experience_requirement(exp_req) if exp_req else ""
                loc_l = f"{loc_clean} {title}".lower()
                work_mode = "remote" if any(t in loc_l for t in _REMOTE_TOKENS) else ("hybrid" if "hybrid" in loc_l else "any")

                jobs.append(
                    NormalizedJob(
                        title=title,
                        company=company,
                        location=loc_clean,
                        work_mode=work_mode,
                        employment_type=_normalize_employment_type(item.get("type")),
                        url=job_url,
                        application_url=job_url,
                        source=self.source_name(),
                        external_id=ext_id,
                        posted_at=str(item.get("updated") or "").strip() or None,
                        experience_text=exp_text,
                        description=desc,
                        salary=salary_clean,
                        skills=extracted_skills,
                        raw_data={
                            "jooble_id": raw_id,
                            "jooble_source": str(item.get("source") or "").strip(),
                            "jooble_type": str(item.get("type") or "").strip(),
                            "regional_domain": domain,
                            "needs_full_jd": True,
                        },
                        identity_trust=id_trust,
                    )
                )

            # Stop early if all results for a single-role query already fit on page 1
            if (
                idx == 0
                and len(payloads) > 1
                and payloads[1].get("keywords") == body.get("keywords")
                and total_reported is not None
                and total_reported <= results_per_page
            ):
                break

        self.last_fetch_metadata = {
            "regional_domain": domain,
            "pages_fetched": pages_fetched,
            "http_status": last_status,
            "total_reported": total_reported,
            "queries_sent": payloads,
            "results_per_page": results_per_page,
            "next_eligible_run_at": cooldown_until_iso,
            "partial_error": partial_error,
            "target_endpoint_or_url": masked_url,
        }
        return jobs

    def fetch_job(self, external_id_or_url: str) -> NormalizedJob | None:
        return None

    def health_check(self) -> tuple[bool, str]:
        return True, "Jooble REST API connector ready (configure region & key in Settings -> Integrations)"
