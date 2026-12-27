from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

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

_BASE_ORIGIN = "https://www.shine.com"
_REMOTE_TOKENS = ("remote", "work from home", "wfh", "anywhere", "worldwide", "global")


def build_shine_urls(search_config: dict[str, Any], *, max_pages: int = 2) -> list[str]:
    """Build Shine search URLs strictly from user `search_configs` (zero hardcodes)."""
    roles = [str(r).strip() for r in (search_config.get("target_roles") or []) if str(r).strip()]
    locations = [str(l).strip() for l in (search_config.get("target_locations") or []) if str(l).strip()]
    eff_roles = roles or ["software engineer"]
    eff_locs = locations or [""]
    cap = max(1, int(max_pages))
    urls: list[str] = []

    for role in eff_roles:
        role_clean = re.sub(r"[^a-z0-9]+", "-", role.lower()).strip("-")
        if not role_clean:
            continue
        for loc in eff_locs:
            loc_l = loc.lower()
            if not loc:
                url = f"{_BASE_ORIGIN}/job-search/{role_clean}-jobs"
            elif any(t in loc_l for t in _REMOTE_TOKENS):
                url = f"{_BASE_ORIGIN}/job-search/{role_clean}-jobs-in-remote"
            else:
                loc_clean = "bengaluru" if ("bangalore" in loc_l or "bengaluru" in loc_l) else re.sub(r"[^a-z0-9]+", "-", loc_l).strip("-")
                url = f"{_BASE_ORIGIN}/job-search/{role_clean}-jobs-in-{loc_clean}" if loc_clean else f"{_BASE_ORIGIN}/job-search/{role_clean}-jobs"
            if url not in urls:
                urls.append(url)
            if len(urls) >= cap:
                return urls
    return urls


def parse_shine_html(html_text: str, *, fallback_loc: str = "", source_name: str = "shine") -> list[NormalizedJob]:
    if not (html_text or "").strip():
        return []
    tree = html.fromstring(html_text)
    cards = tree.xpath('//article[contains(@class, "result-card")]')
    if not cards:
        cards = tree.xpath('//h2[contains(@class, "result-card_role")]/.. | //h3[contains(@class, "result-card_role")]/..')

    jobs: list[NormalizedJob] = []
    seen_ids: set[str] = set()
    for card in cards[:15]:
        role_texts = [
            t.strip()
            for t in card.xpath('.//h2[contains(@class, "result-card_role")]//text() | .//h3[contains(@class, "result-card_role")]//text()')
            if t.strip()
        ]
        if not role_texts:
            continue
        job_title = role_texts[0]

        meta_url = card.xpath('.//meta[@itemprop="url"]/@content')
        link_elem = card.xpath('.//h2[contains(@class, "result-card_role")]//a/@href | .//h3[contains(@class, "result-card_role")]//a/@href | .//a/@href')
        rel_url = (meta_url[0] if meta_url else (link_elem[0] if link_elem else "")).strip()
        job_url = f"{_BASE_ORIGIN}{rel_url}" if rel_url.startswith("/") else rel_url

        comp_nodes = [t.strip() for t in card.xpath('.//span[contains(@class, "result-card_company")]//text()') if t.strip()]
        comp_name = comp_nodes[0] if comp_nodes else ""

        meta_items = [t.strip() for t in card.xpath('.//span[contains(@class, "result-card_meta-text")]//text()') if t.strip()]
        exp_raw = ""
        sal_text = ""
        loc_found = fallback_loc
        for item in meta_items:
            item_l = item.lower()
            if ("yr" in item_l or "year" in item_l) and not ("lakh" in item_l or "lac" in item_l or "₹" in item_l):
                exp_raw = item
            elif "lakh" in item_l or "lpa" in item_l or "lac" in item_l or "₹" in item_l:
                sal_text = item
            elif item and any(c.isalpha() for c in item):
                loc_found = item

        card_skills_raw = [
            s.strip().lstrip("·").strip()
            for s in card.xpath('.//span[contains(@class, "result-card_skills-item")]//text()')
            if s.strip() and s.strip() != "·"
        ]
        card_texts = [t.strip() for t in card.xpath(".//text()") if t.strip()]
        desc = f"{job_title} at {comp_name or 'Employer'}" + (f" in {loc_found}." if loc_found else ".") + " " + " | ".join(card_texts)
        extracted_skills = list(dict.fromkeys(extract_skills(desc + " " + " ".join(card_skills_raw))))
        exp_parsed = extract_experience_requirement(exp_raw) or extract_experience_requirement(desc)
        exp_text = format_experience_requirement(exp_parsed) if exp_parsed else exp_raw
        if not sal_text:
            sal_text = extract_stated_salary(desc)

        clean_path = rel_url.split("?")[0].rstrip("/")
        path_tail = clean_path.split("/")[-1] if clean_path else ""
        if is_ascii_digits(path_tail):
            job_id = path_tail
            id_trust = IdentityTrust.VERIFIED_NATIVE.value
        else:
            job_id = path_tail or hashlib.sha256(f"{job_title}|{comp_name}".lower().encode("utf-8")).hexdigest()[:12]
            id_trust = IdentityTrust.UNTRUSTED.value
        ext_id = f"shine-{job_id}"
        if ext_id in seen_ids:
            continue
        seen_ids.add(ext_id)
        is_remote = any(tok in f"{loc_found} {job_title}".lower() for tok in _REMOTE_TOKENS)

        jobs.append(
            NormalizedJob(
                title=job_title,
                company=comp_name,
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
                salary=sal_text,
                skills=extracted_skills,
                raw_data={"url": job_url},
                identity_trust=id_trust,
            )
        )
    return jobs


class ShineSource(JobSource):
    """Tier 1 Shine.com HTML Connector routed through `Tier1HttpClient`."""

    def __init__(self, *, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport
        self.last_fetch_metadata: dict[str, Any] = {}

    def source_name(self) -> str:
        return "shine"

    def display_name(self) -> str:
        return "Shine"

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

        urls = build_shine_urls(search_config, max_pages=max_pages)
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
        last_url = urls[0] if urls else _BASE_ORIGIN
        last_err: tuple[RunStatus, str, str] | None = None

        for url in urls:
            last_url = url
            res = client.get(url, headers={"Referer": f"{_BASE_ORIGIN}/"}, respect_cooldown=respect_cooldown)
            pages_fetched += 1
            last_status = res.http_status
            if not res.ok:
                last_err = (res.status, res.error_code, res.error_message)
                continue
            for job in parse_shine_html(res.text, source_name=self.source_name()):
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
                raise SourceBlockedException(f"Shine {st.value} (HTTP {last_status or '-'}): {msg}", mode=SourceMode.BLOCKED, url=last_url)
            raise RuntimeError(f"Shine error ({code}): {msg}")
        return jobs

    def fetch_job(self, external_id_or_url: str) -> NormalizedJob | None:
        return None

    def health_check(self) -> tuple[bool, str]:
        return True, "Shine Tier 1 connector ready"
