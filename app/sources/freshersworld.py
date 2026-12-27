from __future__ import annotations

import hashlib
import logging
import re
from typing import Any
from urllib.parse import quote_plus

import httpx
from lxml import html

from ..identity import IdentityTrust, is_ascii_digits
from ..ingestion_core.http_client import Tier1HttpClient
from ..parsing import extract_experience_requirement, extract_skills, format_experience_requirement
from ..portal_config import get_portal_config
from ..salary_estimator import extract_stated_salary
from ..telemetry import RunStatus
from .base import JobSource, NormalizedJob, SourceBlockedException, SourceMode

logger = logging.getLogger(__name__)

_BASE_ORIGIN = "https://www.freshersworld.com"
_REMOTE_TOKENS = ("remote", "work from home", "wfh", "anywhere", "worldwide", "global")


def build_freshersworld_urls(search_config: dict[str, Any], *, max_pages: int = 2) -> list[str]:
    """Build Freshersworld search URLs strictly from user `search_configs` (zero hardcodes)."""
    roles = [str(r).strip() for r in (search_config.get("target_roles") or []) if str(r).strip()]
    locations = [str(l).strip() for l in (search_config.get("target_locations") or []) if str(l).strip()]
    city_locs = [l for l in locations if not any(t in l.lower() for t in _REMOTE_TOKENS)]

    eff_roles = roles or ["software engineer"]
    eff_locs = city_locs or [""]
    cap = max(1, int(max_pages))
    urls: list[str] = []
    for role in eff_roles:
        role_slug = re.sub(r"[^a-z0-9]+", "-", role.lower()).strip("-") or "software-engineer"
        for loc in eff_locs:
            if loc:
                loc_slug = "bangalore" if "bengaluru" in loc.lower() else re.sub(r"[^a-z0-9]+", "-", loc.lower()).strip("-")
                url = f"{_BASE_ORIGIN}/jobs/jobsearch/{quote_plus(role_slug)}-jobs-in-{quote_plus(loc_slug)}"
            else:
                url = f"{_BASE_ORIGIN}/jobs/jobsearch/{quote_plus(role_slug)}-jobs"
            if url not in urls:
                urls.append(url)
            if len(urls) >= cap:
                return urls
    return urls


def parse_freshersworld_html(html_text: str, *, fallback_url: str = "", source_name: str = "freshersworld") -> list[NormalizedJob]:
    if not (html_text or "").strip():
        return []
    tree = html.fromstring(html_text)
    cards = tree.xpath('//div[contains(@class, "job-container")]')
    jobs: list[NormalizedJob] = []
    seen_ids: set[str] = set()
    for card in cards[:20]:
        title_nodes = [
            t.strip()
            for t in card.xpath('.//span[contains(@class, "wrap-title")]/text() | .//div[contains(@class, "job-new-title")]//text()')
            if t.strip() and t.strip() not in ("Less", "More")
        ]
        if not title_nodes:
            continue
        title = title_nodes[0]

        comp_nodes = [t.strip() for t in card.xpath('.//h3[contains(@class, "company-name")]//text()') if t.strip()]
        company = comp_nodes[0] if comp_nodes else ""

        loc_nodes = [t.strip() for t in card.xpath('.//span[contains(@class, "job-location")]//text()') if t.strip() and t.strip() != ","]
        loc_found = ", ".join(loc_nodes)

        exp_nodes = [t.strip() for t in card.xpath('.//span[contains(@class, "experience")]//text()') if t.strip()]
        exp_raw = exp_nodes[0] if exp_nodes else ""

        job_url = (card.get("job_display_url") or "").strip()
        if not job_url:
            links = card.xpath('.//a[contains(@href, "/jobs/")]/@href')
            job_url = links[0] if links else fallback_url
        if job_url.startswith("/"):
            job_url = f"{_BASE_ORIGIN}{job_url}"

        raw_job_id = (card.get("job_id") or "").strip()
        if raw_job_id:
            id_trust = IdentityTrust.VERIFIED_NATIVE.value if is_ascii_digits(raw_job_id) else IdentityTrust.UNTRUSTED.value
        else:
            raw_job_id = hashlib.sha256(f"{title}|{company}|{job_url}".lower().encode("utf-8")).hexdigest()[:12]
            id_trust = IdentityTrust.UNTRUSTED.value
        ext_id = f"freshersworld-{raw_job_id}"
        if ext_id in seen_ids:
            continue
        seen_ids.add(ext_id)

        card_texts = [t.strip() for t in card.xpath(".//text()") if t.strip() and t.strip() not in ("Less", "More")]
        desc = f"{title} at {company or 'Employer'}" + (f" in {loc_found}." if loc_found else ".") + " " + " | ".join(card_texts)
        extracted_skills = sorted(set(extract_skills(desc)))
        exp_parsed = extract_experience_requirement(exp_raw) or extract_experience_requirement(desc)
        exp_text = format_experience_requirement(exp_parsed) if exp_parsed else exp_raw
        is_remote = any(tok in f"{loc_found} {title}".lower() for tok in _REMOTE_TOKENS)

        jobs.append(
            NormalizedJob(
                title=title,
                company=company,
                location=loc_found,
                work_mode="remote" if is_remote else "any",
                employment_type="full-time",
                url=job_url,
                application_url=job_url,
                source=source_name,
                external_id=ext_id,
                posted_at=None,
                experience_text=exp_text,
                description=desc,
                salary=extract_stated_salary(desc),
                skills=extracted_skills,
                raw_data={"url": job_url},
                identity_trust=id_trust,
            )
        )
    return jobs


class FreshersworldSource(JobSource):
    """Tier 1 Freshersworld HTML Connector routed through `Tier1HttpClient`."""

    def __init__(self, *, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport
        self.last_fetch_metadata: dict[str, Any] = {}

    def source_name(self) -> str:
        return "freshersworld"

    def display_name(self) -> str:
        return "Freshersworld"

    def mode(self) -> str:
        return SourceMode.PUBLIC_WEB

    def is_enabled(self) -> bool:
        return True

    def search(self, search_config: dict[str, Any]) -> list[NormalizedJob]:
        pcfg = get_portal_config(self.source_name())
        max_pages = max(1, int(pcfg.max_pages if pcfg else 2))
        delay_min = int(pcfg.delay_min_ms if pcfg else 1000)
        delay_max = int(pcfg.delay_max_ms if pcfg else 2200)
        cooldown_mins = int(pcfg.cooldown_minutes_on_429 if pcfg else 30)
        respect_cooldown = not bool(search_config.get("ignore_cooldown"))

        urls = build_freshersworld_urls(search_config, max_pages=max_pages)
        client = Tier1HttpClient(
            site_id=self.source_name(),
            delay_min_ms=delay_min,
            delay_max_ms=delay_max,
            max_retries=1,
            timeout=12.0,
            cooldown_minutes_on_429=cooldown_mins,
            transport=self._transport,
        )

        jobs: list[NormalizedJob] = []
        seen_ids: set[str] = set()
        pages_fetched = 0
        last_status: int | None = None
        last_url = urls[0]
        last_err: tuple[RunStatus, str, str] | None = None

        for url in urls:
            last_url = url
            res = client.get(url, headers={"Referer": f"{_BASE_ORIGIN}/"}, respect_cooldown=respect_cooldown)
            pages_fetched += 1
            last_status = res.http_status
            if not res.ok:
                last_err = (res.status, res.error_code, res.error_message)
                continue
            for job in parse_freshersworld_html(res.text, fallback_url=url, source_name=self.source_name()):
                if job.external_id and job.external_id in seen_ids:
                    continue
                if job.external_id:
                    seen_ids.add(job.external_id)
                jobs.append(job)

        self.last_fetch_metadata = {
            "pages_fetched": pages_fetched,
            "http_status": last_status,
            "urls_planned": urls,
            "target_endpoint_or_url": last_url,
        }

        if not jobs and last_err is not None:
            st, code, msg = last_err
            if st in {RunStatus.WAF_CHALLENGE, RunStatus.AUTH_REQUIRED, RunStatus.RATE_LIMITED_COOLDOWN, RunStatus.CSR_EMPTY_SHELL}:
                raise SourceBlockedException(f"Freshersworld {st.value} (HTTP {last_status or '-'}): {msg}", mode=SourceMode.BLOCKED, url=last_url)
            raise RuntimeError(f"Freshersworld error ({code}): {msg}")
        return jobs

    def fetch_job(self, external_id_or_url: str) -> NormalizedJob | None:
        return None

    def health_check(self) -> tuple[bool, str]:
        return True, "Freshersworld Tier 1 connector ready"
