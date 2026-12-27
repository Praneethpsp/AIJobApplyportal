from __future__ import annotations

import hashlib
import logging
import random
import re
import time
from typing import Any
from urllib.parse import urlencode

import httpx
from lxml import html

from ..config import settings
from ..identity import IdentityTrust
from ..linkedin_guard import (
    cooldown_remaining_seconds,
    is_linkedin_in_cooldown,
    is_linkedin_rate_limited,
    linkedin_request_slot,
    record_linkedin_rate_limit,
)
from ..parsing import extract_experience_requirement, extract_skills, format_experience_requirement
from ..portal_config import get_portal_config
from ..telemetry import is_debug_scraper_enabled
from .base import JobSource, NormalizedJob, SourceBlockedException, SourceMode

logger = logging.getLogger(__name__)

_FRESHNESS_TPR_MAP = {
    "24h": "r86400",
    "1d": "r86400",
    "3d": "r259200",
    "7d": "r604800",
    "1w": "r604800",
    "30d": "r2592000",
    "1m": "r2592000",
}

_WORK_MODE_WT_MAP = {
    "onsite": "1",
    "on-site": "1",
    "remote": "2",
    "hybrid": "3",
}


def build_linkedin_query_plan(
    search_config: dict[str, Any],
    *,
    max_requests: int = 6,
) -> list[dict[str, str]]:
    """
    Build deduplicated LinkedIn guest-API queries strictly from user search_configs:
    - Never hardcodes India or geoId=102713980.
    - Maps work_modes dynamically to `f_WT` (onsite=1, remote=2, hybrid=3).
    - Edge case: when `work_modes` is `any` (or empty) AND `target_locations` mixes
      "Remote" with city names (e.g. Remote, Bangalore, Hyderabad), applies `f_WT=2`
      ONLY to the "Remote" query (paired with `target_country`) and queries cities normally
      without forcing `f_WT=2`.
    """
    roles = [str(r).strip() for r in (search_config.get("target_roles") or []) if str(r).strip()]
    locations = [str(l).strip() for l in (search_config.get("target_locations") or []) if str(l).strip()]
    country = str(search_config.get("target_country") or "").strip()
    raw_modes = [str(m).strip().lower() for m in (search_config.get("work_modes") or []) if str(m).strip()]

    effective_roles = roles[:2] if roles else ["Software Engineer"]
    effective_locs = locations[:3] if locations else ([country] if country else [""])

    explicit_wts = sorted({
        _WORK_MODE_WT_MAP[m] for m in raw_modes if m in _WORK_MODE_WT_MAP
    })
    is_any_mode = (not raw_modes) or ("any" in raw_modes) or (not explicit_wts)

    plan: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()

    for role in effective_roles:
        for loc in effective_locs:
            loc_l = loc.lower()
            is_remote_loc = any(tok in loc_l for tok in ("remote", "work from home", "wfh", "anywhere"))

            if is_any_mode:
                if is_remote_loc:
                    query_loc = country if country else "Worldwide"
                    f_wt = "2"
                else:
                    if country and country.lower() not in loc_l:
                        query_loc = f"{loc}, {country}"
                    else:
                        query_loc = loc
                    f_wt = ""
            else:
                if is_remote_loc:
                    query_loc = country if country else "Worldwide"
                elif country and country.lower() not in loc_l:
                    query_loc = f"{loc}, {country}"
                else:
                    query_loc = loc
                f_wt = ",".join(explicit_wts)

            key = (role.lower(), query_loc.lower(), f_wt)
            if key in seen:
                continue
            seen.add(key)
            plan.append({
                "role": role,
                "raw_loc": loc,
                "location": query_loc,
                "f_WT": f_wt,
            })
            if len(plan) >= max(1, int(max_requests)):
                return plan

    return plan


class LinkedInSource(JobSource):
    """
    Tier 1 LinkedIn Public Guest Search Connector (`jobs-guest/jobs/api/seeMoreJobPostings/search`).
    - Zero hardcoded country/geoId/salary filters.
    - Dynamic `f_WT` mapping from user `work_modes` + mixed Remote/city edge case handling.
    - Configurable recency `f_TPR` via `config/portals.config.json` (`default_tpr`).
    - Strict concurrency=1, jittered 3000-7000ms pacing, capped pages, persisted SQLite 429 cooldown.
    """

    def __init__(self) -> None:
        self.last_fetch_metadata: dict[str, Any] = {}

    def source_name(self) -> str:
        return "linkedin"

    def display_name(self) -> str:
        return "LinkedIn"

    def mode(self) -> str:
        return SourceMode.PUBLIC_WEB

    def is_enabled(self) -> bool:
        return settings.source_linkedin_enabled

    @staticmethod
    def _build_manual_search_url(role: str, query_loc: str, f_wt: str = "", f_tpr: str = "") -> str:
        params: dict[str, str] = {"keywords": role}
        if query_loc:
            params["location"] = query_loc
        if f_wt:
            params["f_WT"] = f_wt
        if f_tpr:
            params["f_TPR"] = f_tpr
        return f"https://www.linkedin.com/jobs/search?{urlencode(params)}"

    @staticmethod
    def _resolve_tpr(search_config: dict[str, Any], pcfg: Any) -> str:
        freshness = str(search_config.get("freshness") or "").strip().lower()
        if freshness in _FRESHNESS_TPR_MAP:
            return _FRESHNESS_TPR_MAP[freshness]
        if pcfg is not None:
            extra = getattr(pcfg, "model_extra", None) or {}
            default_tpr = str(extra.get("default_tpr") or getattr(pcfg, "default_tpr", "") or "").strip()
            if default_tpr:
                return default_tpr
        return "r604800"

    def search(self, search_config: dict[str, Any]) -> list[NormalizedJob]:
        pcfg = get_portal_config(self.source_name())
        max_pages = max(1, min(int(pcfg.max_pages if pcfg else 6), 8))
        delay_min_s = max(0.0, int(pcfg.delay_min_ms if pcfg else 3000) / 1000.0)
        delay_max_s = max(delay_min_s, int(pcfg.delay_max_ms if pcfg else 7000) / 1000.0)
        cooldown_secs_default = max(60, int(pcfg.cooldown_minutes_on_429 if pcfg else 30) * 60)
        ignore_cooldown = bool(search_config.get("ignore_cooldown"))

        f_tpr = self._resolve_tpr(search_config, pcfg)
        queries = build_linkedin_query_plan(search_config, max_requests=max_pages)
        first_q = queries[0]
        first_manual_url = self._build_manual_search_url(first_q["role"], first_q["location"], first_q["f_WT"], f_tpr)

        if not ignore_cooldown:
            rem_secs = cooldown_remaining_seconds()
            if rem_secs > 0:
                self.last_fetch_metadata = {
                    "pages_fetched": 0,
                    "http_status": 429,
                    "cooldown_active": True,
                    "cooldown_remaining_seconds": rem_secs,
                    "target_endpoint_or_url": first_manual_url,
                }
                raise SourceBlockedException(
                    f"LinkedIn cooldown active ({max(1, rem_secs // 60)}m remaining after rate limit). Manual search URL: {first_manual_url}",
                    mode=SourceMode.BROWSER_LOGIN_REQUIRED,
                    url=first_manual_url,
                )

        jobs: list[NormalizedJob] = []
        headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        }
        seen_ids: set[str] = set()
        pages_fetched = 0
        last_status: int | None = None
        last_api_url = first_manual_url
        pacing_delays_ms: list[int] = []
        cooldown_triggered = False
        cooldown_note = ""

        for idx, q in enumerate(queries):
            if not ignore_cooldown and is_linkedin_in_cooldown():
                cooldown_triggered = True
                cooldown_note = "Halted remaining queries: persisted LinkedIn cooldown engaged."
                break
            if idx > 0:
                wait_s = random.uniform(delay_min_s, delay_max_s)
                pacing_delays_ms.append(int(round(wait_s * 1000)))
                if is_debug_scraper_enabled():
                    logger.info("[DEBUG_SCRAPER] linkedin pacing sleep %.2fs before query %d/%d", wait_s, idx + 1, len(queries))
                time.sleep(wait_s)

            params: dict[str, Any] = {
                "keywords": q["role"],
                "start": 0,
            }
            if q["location"]:
                params["location"] = q["location"]
            if q["f_WT"]:
                params["f_WT"] = q["f_WT"]
            if f_tpr:
                params["f_TPR"] = f_tpr

            url = f"https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?{urlencode(params)}"
            manual_url = self._build_manual_search_url(q["role"], q["location"], q["f_WT"], f_tpr)
            last_api_url = url

            try:
                with linkedin_request_slot(min_spacing=delay_min_s):
                    response = httpx.get(url, headers=headers, timeout=10.0, follow_redirects=True)
                pages_fetched += 1
                last_status = response.status_code

                if is_debug_scraper_enabled():
                    logger.info(
                        "[DEBUG_SCRAPER] linkedin <- HTTP %d for role=%r loc=%r f_WT=%r f_TPR=%r",
                        response.status_code,
                        q["role"],
                        q["location"],
                        q["f_WT"],
                        f_tpr,
                    )

                if response.status_code == 200 and not is_linkedin_rate_limited(response.status_code, str(response.url)):
                    tree = html.fromstring(response.text or "<ul></ul>")
                    cards = tree.xpath("//li")
                    for card in cards:
                        titles = card.xpath(".//h3[contains(@class, 'base-search-card__title')]/text()")
                        comps = card.xpath(".//h4[contains(@class, 'base-search-card__subtitle')]//text()")
                        locs = card.xpath(".//span[contains(@class, 'job-search-card__location')]/text()")
                        links = card.xpath(".//a[contains(@class, 'base-card__full-link')]/@href")
                        dates = card.xpath(".//time/@datetime")

                        if not titles and not links:
                            continue
                        job_title = titles[0].strip() if titles else q["role"]
                        comp_name = "".join(comps).strip() if comps else ""
                        job_loc = locs[0].strip() if locs else q["raw_loc"]
                        job_url = links[0].split("?")[0] if links else url
                        posted_at = dates[0].strip() if dates else None

                        id_match = re.search(r"([0-9]{7,})", job_url)
                        if id_match:
                            ext_suffix = id_match.group(1)
                            id_trust = IdentityTrust.VERIFIED_NATIVE.value
                        else:
                            ext_suffix = f"sha256-{hashlib.sha256(f'{job_url}|{job_title}|{comp_name}'.lower().encode('utf-8')).hexdigest()[:16]}"
                            id_trust = IdentityTrust.UNTRUSTED.value
                        external_id = f"linkedin-{ext_suffix}"
                        if external_id in seen_ids:
                            continue
                        seen_ids.add(external_id)

                        desc = (
                            f"{job_title} at {comp_name} located in {job_loc}. "
                            f"Discovered via LinkedIn search for {q['role']} in {q['location'] or q['raw_loc']}."
                        )
                        extracted_skills = extract_skills(desc)
                        exp_req = extract_experience_requirement(desc)
                        experience_text = format_experience_requirement(exp_req) if exp_req else ""

                        card_text = " ".join(card.xpath(".//text()")).lower()
                        is_card_closed = bool(
                            card.xpath(".//*[contains(@class, 'closed-job')]")
                            or "no longer accepting applications" in card_text
                        )
                        is_remote_card = (
                            q["f_WT"] == "2"
                            or "remote" in job_loc.lower()
                            or "remote" in job_title.lower()
                        )
                        raw_meta: dict[str, Any] = {
                            "search_url": url,
                            "linkedin_url": job_url,
                            "query_f_WT": q["f_WT"],
                            "query_f_TPR": f_tpr,
                            "needs_full_jd": True,
                        }
                        if is_card_closed:
                            raw_meta["availability_status"] = "closed"
                            raw_meta["closed_reason"] = "LinkedIn: No longer accepting applications."

                        jobs.append(
                            NormalizedJob(
                                title=job_title,
                                company=comp_name,
                                location=job_loc if (not is_remote_card or "remote" in job_loc.lower()) else f"Remote - {job_loc}",
                                work_mode="remote" if is_remote_card else ("hybrid" if q["f_WT"] == "3" else "any"),
                                employment_type="full-time",
                                url=job_url,
                                application_url=job_url,
                                source=self.source_name(),
                                external_id=external_id,
                                identity_trust=id_trust,
                                posted_at=posted_at,
                                experience_text=experience_text,
                                description=desc,
                                salary="",
                                skills=extracted_skills,
                                raw_data=raw_meta,
                            )
                        )
                elif is_linkedin_rate_limited(response.status_code, str(response.url)):
                    dur = record_linkedin_rate_limit(
                        response.status_code,
                        response.headers,
                        "linkedin_search",
                        default_seconds=cooldown_secs_default,
                    )
                    cooldown_triggered = True
                    mins = max(1, (dur + 59) // 60)
                    cooldown_note = f"HTTP {response.status_code} rate limit hit; engaged {mins}m persisted cooldown and halted immediately."
                    if not jobs:
                        raise SourceBlockedException(
                            f"LinkedIn rate limited/requires browser login (HTTP {response.status_code}, {mins}m remaining after rate limit). Manual search URL: {manual_url}",
                            mode=SourceMode.BROWSER_LOGIN_REQUIRED,
                            url=manual_url,
                        )
                    break
            except SourceBlockedException:
                raise
            except Exception as exc:
                logger.info("LinkedIn query error for '%s' in '%s': %s", q["role"], q["location"], exc)

        self.last_fetch_metadata = {
            "pages_fetched": pages_fetched,
            "http_status": last_status,
            "query_plan": queries,
            "f_TPR": f_tpr,
            "pacing_delays_ms": pacing_delays_ms,
            "cooldown_triggered": cooldown_triggered,
            "cooldown_note": cooldown_note,
            "target_endpoint_or_url": last_api_url,
        }
        return jobs

    def fetch_job(self, external_id_or_url: str) -> NormalizedJob | None:
        return None

    def health_check(self) -> tuple[bool, str]:
        rem = cooldown_remaining_seconds()
        if rem > 0:
            return False, f"LinkedIn public discovery cooling down ({max(1, rem // 60)}m remaining after HTTP 429/403)"
        return True, "LinkedIn permitted public discovery operational"
