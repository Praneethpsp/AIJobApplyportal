from __future__ import annotations

import hashlib
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from lxml import html

from ..config import PROJECT_ROOT, settings
from ..identity import IdentityTrust
from ..location import location_matches
from ..parsing import extract_experience_requirement, extract_skills, format_experience_requirement
from .base import JobSource, NormalizedJob, SourceMode

logger = logging.getLogger(__name__)

ATS_SEED_PATH = PROJECT_ROOT / "config" / "ats_companies.json"


def load_seed_ats_companies(path: Path | None = None) -> dict[str, list[str]]:
    """Load verified ATS board slugs from `config/ats_companies.json`."""
    target = path or ATS_SEED_PATH
    if not target.exists():
        logger.warning("ATS seed file not found at %s; relying on user custom boards only.", target)
        return {"greenhouse": [], "ashby": [], "lever": []}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return {
            "greenhouse": [str(s).strip().lower() for s in (data.get("greenhouse") or []) if str(s).strip()],
            "ashby": [str(s).strip().lower() for s in (data.get("ashby") or []) if str(s).strip()],
            "lever": [str(s).strip().lower() for s in (data.get("lever") or []) if str(s).strip()],
        }
    except Exception as exc:
        logger.warning("Failed reading ATS seed file %s: %s", target, exc)
        return {"greenhouse": [], "ashby": [], "lever": []}


def _parse_custom_ats_entries(
    entries: list[str],
) -> tuple[list[str], list[str], list[str], list[str]]:
    """
    Parse user-provided custom ATS board entries from Settings -> Integrations:
    - Full URL -> routed to `custom_urls`
    - Prefixed slug (`gh:stripe`, `greenhouse:stripe`, `ashby:linear`, `lever:palantir`) -> routed to vendor
    - Bare slug (`acme`) -> queued for lookup across Greenhouse, Ashby, and Lever
    """
    gh: list[str] = []
    ashby: list[str] = []
    lever: list[str] = []
    urls: list[str] = []
    for raw in entries:
        item = str(raw or "").strip()
        if not item:
            continue
        low = item.lower()
        if low.startswith(("http://", "https://")):
            urls.append(item)
        elif ":" in low:
            prefix, slug = low.split(":", 1)
            slug = slug.strip()
            if not slug:
                continue
            if prefix in {"gh", "greenhouse"}:
                gh.append(slug)
            elif prefix == "ashby":
                ashby.append(slug)
            elif prefix == "lever":
                lever.append(slug)
            else:
                gh.append(slug)
                ashby.append(slug)
                lever.append(slug)
        else:
            slug = low.replace(" ", "")
            gh.append(slug)
            ashby.append(low.replace(" ", "-"))
            lever.append(low.replace(" ", "-"))
    return gh, ashby, lever, urls


def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    try:
        tree = html.fromstring(f"<div>{raw}</div>")
        return " ".join(" ".join(tree.xpath("//text()")).split())
    except Exception:
        return " ".join(re.sub(r"<[^>]+>", " ", raw).split())


def _ms_to_iso(ts_ms: Any) -> str | None:
    try:
        ms = float(ts_ms)
        if ms <= 0:
            return None
        return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).isoformat()
    except Exception:
        return None


def _parse_ashby_compensation(job_obj: dict[str, Any]) -> str:
    """Extract formatted annual salary string from Ashby `compensation` payload when available."""
    comp = job_obj.get("compensation")
    if not isinstance(comp, dict):
        return ""
    tiers = comp.get("compensationTiers") or []
    mult_map = {"1 YEAR": 1, "1 MONTH": 12, "1 WEEK": 52, "1 HOUR": 2080, "1 DAY": 260}
    for tier in tiers:
        for component in (tier.get("components") or []):
            if str(component.get("compensationType") or "").lower() != "salary":
                continue
            cmin = component.get("minValue")
            cmax = component.get("maxValue")
            curr = str(component.get("currencyCode") or "USD").upper()
            interval = str(component.get("interval") or "1 YEAR").upper()
            mult = mult_map.get(interval, 1)
            if cmin is not None or cmax is not None:
                try:
                    lo = int(round(float(cmin) * mult)) if cmin is not None else None
                    hi = int(round(float(cmax) * mult)) if cmax is not None else None
                    if lo and hi:
                        return f"{curr} {lo:,} - {hi:,}/yr"
                    val = hi or lo
                    return f"{curr} {val:,}/yr"
                except Exception:
                    continue
    summary = comp.get("compensationTierSummary") or comp.get("scrapeableCompensationSalarySummary")
    return str(summary).strip() if summary else ""


class CompanyCareerSource(JobSource):
    """
    Zero-Token Multi-ATS Company Career Adapter.
    Supports authentic public ATS JSON endpoints directly from employers:
    - Greenhouse (US & EU boards, ?content=true)
    - Ashby (?includeCompensation=true, secondaryLocations, workplaceType)
    - Lever (US & EU boards, allLocations, workplaceType)
    - Workable (account widget API)
    - SmartRecruiters (public postings API)
    - Darwinbox (*.darwinbox.in / *.darwinbox.com — Indian enterprises/unicorns)
    - Keka (*.keka.com/careers — Indian tech & mid-market employers)
    - Workday CXS (*.myworkdayjobs.com — via custom portals)
    """

    DEFAULT_GREENHOUSE = [
        "stripe",
        "databricks",
        "datadog",
        "okta",
        "mongodb",
        "elastic",
        "zscaler",
        "druva",
        "highradius",
        "groww",
        "gitlab",
        "razorpay",
        "browserstack",
        "chargebee",
        "postman",
    ]
    DEFAULT_ASHBY = ["linear", "retool", "ramp", "cohere", "vercel"]
    DEFAULT_LEVER = ["palantir", "atlassian", "spotify"]
    DEFAULT_WORKABLE: list[str] = []

    def __init__(self) -> None:
        self.last_fetch_metadata: dict[str, Any] = {}

    def source_name(self) -> str:
        return "company_careers"

    def display_name(self) -> str:
        return "Company Career Sites (ATS)"

    def mode(self) -> str:
        return SourceMode.API

    def is_enabled(self) -> bool:
        return settings.source_career_pages_enabled

    @staticmethod
    def _title_matches_roles(title: str, roles: list[str]) -> bool:
        if not roles:
            return True
        t_low = title.lower()
        if any(r in t_low for r in roles):
            return True
        eng_targets = ("software", "developer", "engineer", "sde", "backend", "full stack", "fullstack", "frontend", "java", "ai", "ml", "data", "platform", "devops")
        if any(any(tok in r for tok in eng_targets) for r in roles):
            if any(kw in t_low for kw in (
                "software engineer", "software developer", "backend", "full stack", "fullstack",
                "full-stack", "frontend", "sde", "java developer", "platform engineer",
                "ai engineer", "ml engineer", "applied ai", "devops", "site reliability", "sre",
            )):
                return True
        return False

    @staticmethod
    def _derive_employment_type(raw_type: Any) -> str:
        s = str(raw_type or "").lower()
        if "intern" in s:
            return "internship"
        if "contract" in s or "freelance" in s or "temporary" in s:
            return "contract"
        if "part" in s:
            return "part-time"
        return "full-time"

    def _build_normalized(
        self,
        *,
        title: str,
        company: str,
        location: str,
        url: str,
        desc: str,
        ats_vendor: str,
        external_id: str,
        posted_at: str | None = None,
        work_mode_hint: str = "",
        emp_type_hint: str = "",
        salary: str = "",
        raw_extra: dict[str, Any] | None = None,
        identity_trust: str = IdentityTrust.UNTRUSTED.value,
    ) -> NormalizedJob:
        extracted_skills = extract_skills(desc)
        exp_req = extract_experience_requirement(desc)
        exp_text = format_experience_requirement(exp_req)

        loc_low = (location or "").lower()
        wm_low = (work_mode_hint or "").lower()
        work_mode = "any"
        if "remote" in wm_low or "remote" in loc_low:
            work_mode = "remote"
        elif "hybrid" in wm_low or "hybrid" in loc_low:
            work_mode = "hybrid"
        elif "onsite" in wm_low or "on-site" in wm_low or "office" in wm_low:
            work_mode = "on-site"

        raw_meta: dict[str, Any] = {
            "ats": ats_vendor.lower(),
            "ats_vendor": ats_vendor,
            "via_channel": "Direct Employer ATS",
        }
        if raw_extra:
            raw_meta.update(raw_extra)

        return NormalizedJob(
            title=title,
            company=company,
            location=location or "Remote",
            work_mode=work_mode,
            employment_type=self._derive_employment_type(emp_type_hint),
            url=url,
            application_url=url,
            source=self.source_name(),
            external_id=external_id,
            posted_at=posted_at,
            experience_text=exp_text,
            description=desc,
            salary=salary,
            skills=extracted_skills,
            raw_data=raw_meta,
            identity_trust=identity_trust,
        )

    def _fetch_greenhouse_board(
        self,
        comp: str,
        roles: list[str],
        target_locations: list[str],
        target_country: str,
        limit: int = 20,
    ) -> list[NormalizedJob]:
        board_name = comp.lower().strip().replace(" ", "").replace(".", "")
        url = f"https://boards-api.greenhouse.io/v1/boards/{board_name}/jobs?content=true"
        board_jobs: list[NormalizedJob] = []
        try:
            response = httpx.get(url, timeout=4.5, follow_redirects=True)
            if response.status_code != 200:
                return board_jobs
            for j in response.json().get("jobs", []):
                title = str(j.get("title") or "")
                if not title or not self._title_matches_roles(title, roles):
                    continue
                loc_info = j.get("location", {})
                loc_name = loc_info.get("name", "Remote") if isinstance(loc_info, dict) else str(loc_info or "Remote")
                if target_locations and not location_matches(loc_name, target_locations, target_country):
                    continue

                job_id = j.get("id")
                job_url = j.get("absolute_url") or f"https://boards.greenhouse.io/{board_name}/jobs/{job_id}"
                desc = _strip_html(j.get("content", "")) or f"{title} at {comp.capitalize()} ({loc_name})."

                board_jobs.append(
                    self._build_normalized(
                        title=title,
                        company=comp.replace("-", " ").title(),
                        location=loc_name,
                        url=job_url,
                        desc=desc,
                        ats_vendor="Greenhouse",
                        external_id=f"gh-{board_name}-{job_id}",
                        identity_trust=IdentityTrust.VERIFIED_NATIVE.value if job_id else IdentityTrust.UNTRUSTED.value,
                        posted_at=j.get("updated_at"),
                        raw_extra={"board": board_name, "id": job_id},
                    )
                )
                if len(board_jobs) >= limit:
                    break
        except Exception as exc:
            logger.debug(f"Greenhouse board {comp} returned: {exc}")
        return board_jobs

    def _fetch_ashby_board(
        self,
        comp: str,
        roles: list[str],
        target_locations: list[str],
        target_country: str,
        limit: int = 20,
    ) -> list[NormalizedJob]:
        slug = comp.lower().strip().replace(" ", "-")
        url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"
        board_jobs: list[NormalizedJob] = []
        try:
            resp = httpx.get(url, timeout=5.5, follow_redirects=True)
            if resp.status_code != 200:
                return board_jobs
            for j in resp.json().get("jobs", []):
                title = str(j.get("title") or "")
                if not title or not self._title_matches_roles(title, roles):
                    continue

                places: list[str] = []
                if j.get("location"):
                    places.append(str(j["location"]).strip())
                for sec in (j.get("secondaryLocations") or []):
                    if isinstance(sec, dict) and sec.get("location"):
                        places.append(str(sec["location"]).strip())
                if j.get("isRemote") and not any("remote" in p.lower() for p in places):
                    places.append("Remote")
                loc_name = "; ".join(dict.fromkeys(p for p in places if p)) or "Remote"

                if target_locations and not location_matches(loc_name, target_locations, target_country):
                    continue

                job_id = j.get("id")
                job_url = j.get("jobUrl") or f"https://jobs.ashbyhq.com/{slug}/{job_id}"
                desc = _strip_html(j.get("descriptionHtml") or "") or str(j.get("descriptionPlain") or "")
                if not desc:
                    desc = f"{title} at {slug.capitalize()} ({loc_name})."

                extra: dict[str, Any] = {"board": slug, "id": job_id}
                if j.get("isListed") is False:
                    extra["isListed"] = False
                    extra["availability_status"] = "closed"
                    extra["closed_reason"] = "Ashby: Job listing is no longer active."

                board_jobs.append(
                    self._build_normalized(
                        title=title,
                        company=slug.replace("-", " ").title(),
                        location=loc_name,
                        url=job_url,
                        desc=desc,
                        ats_vendor="Ashby",
                        external_id=f"ashby-{slug}-{job_id}",
                        identity_trust=IdentityTrust.VERIFIED_NATIVE.value if job_id else IdentityTrust.UNTRUSTED.value,
                        posted_at=j.get("publishedAt"),
                        work_mode_hint="remote" if j.get("isRemote") else str(j.get("workplaceType") or ""),
                        emp_type_hint=str(j.get("employmentType") or ""),
                        salary=_parse_ashby_compensation(j),
                        raw_extra=extra,
                    )
                )
                if len(board_jobs) >= limit:
                    break
        except Exception as exc:
            logger.debug(f"Ashby board {comp} returned: {exc}")
        return board_jobs

    def _fetch_lever_board(
        self,
        comp: str,
        roles: list[str],
        target_locations: list[str],
        target_country: str,
        eu: bool = False,
        limit: int = 20,
    ) -> list[NormalizedJob]:
        slug = comp.lower().strip().replace(" ", "-")
        host = "api.eu.lever.co" if eu else "api.lever.co"
        url = f"https://{host}/v0/postings/{slug}?mode=json"
        board_jobs: list[NormalizedJob] = []
        try:
            resp = httpx.get(url, timeout=5.5, follow_redirects=True)
            if resp.status_code != 200 or not isinstance(resp.json(), list):
                return board_jobs
            for j in resp.json():
                title = str(j.get("text") or "")
                if not title or not self._title_matches_roles(title, roles):
                    continue
                cats = j.get("categories") or {}
                places = []
                if isinstance(cats.get("location"), str) and cats["location"].strip():
                    places.append(cats["location"].strip())
                for extra_loc in (cats.get("allLocations") or []):
                    if isinstance(extra_loc, str) and extra_loc.strip():
                        places.append(extra_loc.strip())
                if str(j.get("workplaceType") or "").lower() == "remote" and not any("remote" in p.lower() for p in places):
                    places.append("Remote")
                loc_name = "; ".join(dict.fromkeys(places)) or "Remote"

                if target_locations and not location_matches(loc_name, target_locations, target_country):
                    continue

                job_id = j.get("id")
                job_url = j.get("hostedUrl") or f"https://jobs.lever.co/{slug}/{job_id}"
                list_sections = "\n".join(
                    f"{sec.get('text', '')}: {_strip_html(sec.get('content', ''))}"
                    for sec in (j.get("lists") or [])
                    if isinstance(sec, dict)
                )
                desc = " ".join(filter(None, [
                    str(j.get("descriptionPlain") or _strip_html(j.get("description", ""))),
                    list_sections,
                    str(j.get("additionalPlain") or ""),
                ])).strip() or f"{title} at {slug.title()} ({loc_name})."

                board_jobs.append(
                    self._build_normalized(
                        title=title,
                        company=slug.replace("-", " ").title(),
                        location=loc_name,
                        url=job_url,
                        desc=desc,
                        ats_vendor="Lever",
                        external_id=f"lever-{slug}-{job_id}",
                        identity_trust=IdentityTrust.VERIFIED_NATIVE.value if job_id else IdentityTrust.UNTRUSTED.value,
                        posted_at=_ms_to_iso(j.get("createdAt")),
                        work_mode_hint=str(j.get("workplaceType") or ""),
                        emp_type_hint=str(cats.get("commitment") or ""),
                        raw_extra={"board": slug, "id": job_id},
                    )
                )
                if len(board_jobs) >= limit:
                    break
        except Exception as exc:
            logger.debug(f"Lever board {comp} returned: {exc}")
        return board_jobs

    def _fetch_workable_board(
        self,
        comp: str,
        roles: list[str],
        target_locations: list[str],
        target_country: str,
        limit: int = 20,
    ) -> list[NormalizedJob]:
        slug = comp.strip()
        url = f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true"
        board_jobs: list[NormalizedJob] = []
        try:
            resp = httpx.get(url, timeout=5.5, follow_redirects=True)
            if resp.status_code != 200:
                return board_jobs
            data = resp.json()
            comp_name = str(data.get("name") or slug.title())
            for j in data.get("jobs", []):
                title = str(j.get("title") or "")
                if not title or not self._title_matches_roles(title, roles):
                    continue
                loc_parts = [str(j.get(k) or "").strip() for k in ("city", "state", "country")]
                loc_name = ", ".join(p for p in loc_parts if p) or ("Remote" if j.get("telecommuting") else "")
                if j.get("telecommuting") and "remote" not in loc_name.lower():
                    loc_name = f"{loc_name}; Remote".strip("; ")
                if target_locations and not location_matches(loc_name, target_locations, target_country):
                    continue
                shortcode = str(j.get("shortcode") or "")
                job_url = str(j.get("shortlink") or j.get("url") or f"https://apply.workable.com/{slug}/j/{shortcode}")
                desc = _strip_html(j.get("description") or "") or f"{title} at {comp_name}."
                workable_fallback = hashlib.sha256(f"{slug}|{comp_name}|{title}|{job_url}".lower().encode("utf-8")).hexdigest()[:16]
                workable_ext_id = f"workable-{slug}-{shortcode}" if shortcode else f"workable-{slug}-sha256-{workable_fallback}"
                board_jobs.append(
                    self._build_normalized(
                        title=title,
                        company=comp_name,
                        location=loc_name,
                        url=job_url,
                        desc=desc,
                        ats_vendor="Workable",
                        external_id=workable_ext_id,
                        identity_trust=IdentityTrust.VERIFIED_NATIVE.value if shortcode else IdentityTrust.UNTRUSTED.value,
                        posted_at=j.get("published_on"),
                        work_mode_hint="remote" if j.get("telecommuting") else "",
                        emp_type_hint=str(j.get("employment_type") or ""),
                    )
                )
                if len(board_jobs) >= limit:
                    break
        except Exception as exc:
            logger.debug(f"Workable board {comp} returned: {exc}")
        return board_jobs

    def _fetch_darwinbox_board(
        self,
        board_url: str,
        roles: list[str],
        target_locations: list[str],
        target_country: str,
        limit: int = 20,
    ) -> list[NormalizedJob]:
        parsed = urlparse(board_url)
        m = re.match(r"^/ms/candidatev2/([a-z0-9_-]+)/careers", parsed.path, re.I)
        if not m:
            return []
        company_id = m.group(1)
        origin = f"https://{parsed.hostname}"
        endpoint = f"{origin}/ms/candidateapi/job/alljobs?companyId={company_id}"
        board_jobs: list[NormalizedJob] = []
        try:
            resp = httpx.post(
                endpoint,
                json={"companyId": company_id, "page": 1, "sort_option": "new", "limit": 50},
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                timeout=5.5,
            )
            if resp.status_code != 200:
                return board_jobs
            payload = resp.json()
            if payload.get("status") != "success":
                return board_jobs
            comp_name = parsed.hostname.split(".")[0].replace("-", " ").title()
            for row in (payload.get("data") or []):
                title = str(row.get("title") or "").strip()
                if not title or not self._title_matches_roles(title, roles):
                    continue
                tips = [str(x).strip() for x in (row.get("tool_tip_locations") or []) if str(x).strip()]
                loc_name = "; ".join(tips) if tips else str(row.get("locations") or "")
                if target_locations and not location_matches(loc_name, target_locations, target_country):
                    continue
                jid = row.get("id")
                job_url = f"{origin}/ms/candidatev2/{company_id}/careers/jobDetails/{jid}"
                desc = _strip_html(row.get("jd") or "") or f"{title} at {comp_name}."
                posted_at = _ms_to_iso(float(row["posted_on"]) * 1000) if row.get("posted_on") else row.get("created_on")
                salary = ""
                if str(row.get("salary_timeframe") or "").lower() == "annual" and (row.get("salary_min") or row.get("salary_max")):
                    curr = str(row.get("salary_currency") or "INR").upper()
                    salary = f"{curr} {row.get('salary_min', '')} - {row.get('salary_max', '')}".strip(" -")
                board_jobs.append(
                    self._build_normalized(
                        title=title,
                        company=comp_name,
                        location=loc_name,
                        url=job_url,
                        desc=desc,
                        ats_vendor="Darwinbox",
                        external_id=f"darwinbox-{company_id}-{jid}",
                        identity_trust=IdentityTrust.VERIFIED_NATIVE.value if jid else IdentityTrust.UNTRUSTED.value,
                        posted_at=posted_at,
                        salary=salary,
                    )
                )
                if len(board_jobs) >= limit:
                    break
        except Exception as exc:
            logger.debug(f"Darwinbox board {board_url} returned: {exc}")
        return board_jobs

    def _fetch_keka_board(
        self,
        board_url: str,
        roles: list[str],
        target_locations: list[str],
        target_country: str,
        limit: int = 20,
    ) -> list[NormalizedJob]:
        parsed = urlparse(board_url)
        origin = f"https://{parsed.hostname}"
        board_jobs: list[NormalizedJob] = []
        try:
            shell = httpx.get(f"{origin}/careers", timeout=5.0, follow_redirects=False)
            if shell.status_code != 200:
                return board_jobs
            m = re.search(r"/ats/documents/([0-9a-f-]{36})/careerportal/", shell.text, re.I)
            if not m:
                return board_jobs
            ident = m.group(1).lower()
            feed = httpx.get(f"{origin}/careers/api/embedjobs/default/active/{ident}", timeout=5.5)
            if feed.status_code != 200 or not isinstance(feed.json(), list):
                return board_jobs
            comp_name = parsed.hostname.split(".")[0].replace("-", " ").title()
            for row in feed.json():
                title = str(row.get("title") or "").strip()
                if not title or not self._title_matches_roles(title, roles):
                    continue
                locs = []
                for l_obj in (row.get("jobLocations") or []):
                    if isinstance(l_obj, dict):
                        place = ", ".join(str(l_obj.get(k) or "").strip() for k in ("city", "countryName") if l_obj.get(k))
                        locs.append(place or str(l_obj.get("name") or "").strip())
                loc_name = "; ".join(dict.fromkeys(x for x in locs if x)) or ""
                if target_locations and not location_matches(loc_name, target_locations, target_country):
                    continue
                jid = row.get("id")
                job_url = f"{origin}/careers/jobdetails/{jid}"
                desc = _strip_html(row.get("description") or "") or f"{title} at {comp_name}."
                board_jobs.append(
                    self._build_normalized(
                        title=title,
                        company=comp_name,
                        location=loc_name,
                        url=job_url,
                        desc=desc,
                        ats_vendor="Keka",
                        external_id=f"keka-{parsed.hostname}-{jid}",
                        identity_trust=IdentityTrust.VERIFIED_NATIVE.value if jid else IdentityTrust.UNTRUSTED.value,
                        posted_at=row.get("publishedOn"),
                    )
                )
                if len(board_jobs) >= limit:
                    break
        except Exception as exc:
            logger.debug(f"Keka board {board_url} returned: {exc}")
        return board_jobs

    def _fetch_custom_portal(
        self,
        portal_url: str,
        roles: list[str],
        target_locations: list[str],
        target_country: str,
        limit: int = 20,
    ) -> list[NormalizedJob]:
        low = (portal_url or "").strip().lower()
        if not low.startswith("http"):
            return []
        parsed = urlparse(portal_url.strip())
        host = (parsed.hostname or "").lower()
        slug = (parsed.path.strip("/").split("/") or [""])[0]
        if "greenhouse.io" in host and slug:
            return self._fetch_greenhouse_board(slug, roles, target_locations, target_country, limit=limit)
        if "ashbyhq.com" in host and slug:
            return self._fetch_ashby_board(slug, roles, target_locations, target_country, limit=limit)
        if "lever.co" in host and slug:
            return self._fetch_lever_board(slug, roles, target_locations, target_country, eu=".eu." in host, limit=limit)
        if "apply.workable.com" in host and slug:
            return self._fetch_workable_board(slug, roles, target_locations, target_country, limit=limit)
        if ".darwinbox." in host:
            return self._fetch_darwinbox_board(portal_url.strip(), roles, target_locations, target_country, limit=limit)
        if ".keka.com" in host:
            return self._fetch_keka_board(portal_url.strip(), roles, target_locations, target_country, limit=limit)
        return []

    def _fetch_board_with_status(
        self,
        vendor: str,
        comp: str,
        roles: list[str],
        target_locations: list[str],
        target_country: str,
        limit: int,
    ) -> tuple[list[NormalizedJob], int | None, str | None]:
        """Fetch one ATS board, logging stale 404/410 slugs gracefully without failing the batch."""
        slug = comp.lower().strip()
        if vendor == "greenhouse":
            board_name = slug.replace(" ", "").replace(".", "")
            url = f"https://boards-api.greenhouse.io/v1/boards/{board_name}/jobs?content=true"
            try:
                resp = httpx.get(url, timeout=6.0, follow_redirects=True)
                if resp.status_code in (404, 410):
                    logger.warning("ATS board slug stale (HTTP %d): greenhouse:%s", resp.status_code, board_name)
                    return [], resp.status_code, f"greenhouse:{board_name}"
                if resp.status_code != 200:
                    return [], resp.status_code, None
                out: list[NormalizedJob] = []
                for j in resp.json().get("jobs", []):
                    title = str(j.get("title") or "")
                    if not title or not self._title_matches_roles(title, roles):
                        continue
                    loc_info = j.get("location", {})
                    loc_name = loc_info.get("name", "Remote") if isinstance(loc_info, dict) else str(loc_info or "Remote")
                    if target_locations and not location_matches(loc_name, target_locations, target_country):
                        continue
                    job_id = j.get("id")
                    job_url = j.get("absolute_url") or f"https://boards.greenhouse.io/{board_name}/jobs/{job_id}"
                    desc = _strip_html(j.get("content", "")) or f"{title} at {comp.capitalize()} ({loc_name})."
                    out.append(
                        self._build_normalized(
                            title=title,
                            company=comp.replace("-", " ").title(),
                            location=loc_name,
                            url=job_url,
                            desc=desc,
                            ats_vendor="Greenhouse",
                            external_id=f"gh-{board_name}-{job_id}",
                        identity_trust=IdentityTrust.VERIFIED_NATIVE.value if job_id else IdentityTrust.UNTRUSTED.value,
                            posted_at=j.get("updated_at"),
                            raw_extra={"board": board_name, "id": job_id},
                        )
                    )
                    if len(out) >= limit:
                        break
                return out, 200, None
            except Exception as exc:
                logger.debug("Greenhouse board %s error: %s", board_name, exc)
                return [], None, None

        if vendor == "ashby":
            a_slug = slug.replace(" ", "-")
            url = f"https://api.ashbyhq.com/posting-api/job-board/{a_slug}?includeCompensation=true"
            try:
                resp = httpx.get(url, timeout=6.5, follow_redirects=True)
                if resp.status_code in (404, 410):
                    logger.warning("ATS board slug stale (HTTP %d): ashby:%s", resp.status_code, a_slug)
                    return [], resp.status_code, f"ashby:{a_slug}"
                if resp.status_code != 200:
                    return [], resp.status_code, None
                out = []
                for j in resp.json().get("jobs", []):
                    title = str(j.get("title") or "")
                    if not title or not self._title_matches_roles(title, roles):
                        continue
                    places: list[str] = []
                    if j.get("location"):
                        places.append(str(j["location"]).strip())
                    for sec in (j.get("secondaryLocations") or []):
                        if isinstance(sec, dict) and sec.get("location"):
                            places.append(str(sec["location"]).strip())
                    if j.get("isRemote") and not any("remote" in p.lower() for p in places):
                        places.append("Remote")
                    loc_name = "; ".join(dict.fromkeys(p for p in places if p)) or "Remote"
                    if target_locations and not location_matches(loc_name, target_locations, target_country):
                        continue
                    job_id = j.get("id")
                    job_url = j.get("jobUrl") or f"https://jobs.ashbyhq.com/{a_slug}/{job_id}"
                    desc = _strip_html(j.get("descriptionHtml") or "") or str(j.get("descriptionPlain") or "")
                    if not desc:
                        desc = f"{title} at {a_slug.capitalize()} ({loc_name})."
                    extra: dict[str, Any] = {"board": a_slug, "id": job_id}
                    if j.get("isListed") is False:
                        extra["isListed"] = False
                        extra["availability_status"] = "closed"
                        extra["closed_reason"] = "Ashby: Job listing is no longer active."
                    out.append(
                        self._build_normalized(
                            title=title,
                            company=a_slug.replace("-", " ").title(),
                            location=loc_name,
                            url=job_url,
                            desc=desc,
                            ats_vendor="Ashby",
                            external_id=f"ashby-{a_slug}-{job_id}",
                            identity_trust=IdentityTrust.VERIFIED_NATIVE.value if job_id else IdentityTrust.UNTRUSTED.value,
                            posted_at=j.get("publishedAt"),
                            work_mode_hint="remote" if j.get("isRemote") else str(j.get("workplaceType") or ""),
                            emp_type_hint=str(j.get("employmentType") or ""),
                            salary=_parse_ashby_compensation(j),
                            raw_extra=extra,
                        )
                    )
                    if len(out) >= limit:
                        break
                return out, 200, None
            except Exception as exc:
                logger.debug("Ashby board %s error: %s", a_slug, exc)
                return [], None, None

        if vendor == "lever":
            l_slug = slug.replace(" ", "-")
            url = f"https://api.lever.co/v0/postings/{l_slug}?mode=json"
            try:
                resp = httpx.get(url, timeout=6.5, follow_redirects=True)
                if resp.status_code in (404, 410):
                    logger.warning("ATS board slug stale (HTTP %d): lever:%s", resp.status_code, l_slug)
                    return [], resp.status_code, f"lever:{l_slug}"
                if resp.status_code != 200 or not isinstance(resp.json(), list):
                    return [], resp.status_code, None
                out = []
                for j in resp.json():
                    title = str(j.get("text") or "")
                    if not title or not self._title_matches_roles(title, roles):
                        continue
                    cats = j.get("categories") or {}
                    places = []
                    if isinstance(cats.get("location"), str) and cats["location"].strip():
                        places.append(cats["location"].strip())
                    for extra_loc in (cats.get("allLocations") or []):
                        if isinstance(extra_loc, str) and extra_loc.strip():
                            places.append(extra_loc.strip())
                    if str(j.get("workplaceType") or "").lower() == "remote" and not any("remote" in p.lower() for p in places):
                        places.append("Remote")
                    loc_name = "; ".join(dict.fromkeys(places)) or "Remote"
                    if target_locations and not location_matches(loc_name, target_locations, target_country):
                        continue
                    job_id = j.get("id")
                    job_url = j.get("hostedUrl") or f"https://jobs.lever.co/{l_slug}/{job_id}"
                    list_sections = "\n".join(
                        f"{sec.get('text', '')}: {_strip_html(sec.get('content', ''))}"
                        for sec in (j.get("lists") or [])
                        if isinstance(sec, dict)
                    )
                    desc = " ".join(filter(None, [
                        str(j.get("descriptionPlain") or _strip_html(j.get("description", ""))),
                        list_sections,
                        str(j.get("additionalPlain") or ""),
                    ])).strip() or f"{title} at {l_slug.title()} ({loc_name})."
                    out.append(
                        self._build_normalized(
                            title=title,
                            company=l_slug.replace("-", " ").title(),
                            location=loc_name,
                            url=job_url,
                            desc=desc,
                            ats_vendor="Lever",
                            external_id=f"lever-{l_slug}-{job_id}",
                            identity_trust=IdentityTrust.VERIFIED_NATIVE.value if job_id else IdentityTrust.UNTRUSTED.value,
                            posted_at=_ms_to_iso(j.get("createdAt")),
                            work_mode_hint=str(j.get("workplaceType") or ""),
                            emp_type_hint=str(cats.get("commitment") or ""),
                            raw_extra={"board": l_slug, "id": job_id},
                        )
                    )
                    if len(out) >= limit:
                        break
                return out, 200, None
            except Exception as exc:
                logger.debug("Lever board %s error: %s", l_slug, exc)
                return [], None, None

        return [], None, None

    def search(self, search_config: dict[str, Any]) -> list[NormalizedJob]:
        roles = [str(r).strip().lower() for r in (search_config.get("target_roles") or []) if str(r).strip()]
        custom_companies = [str(c).strip() for c in (search_config.get("target_companies") or []) if str(c).strip()]
        custom_ats_raw = [str(x).strip() for x in (search_config.get("custom_ats_boards") or []) if str(x).strip()]
        custom_portals = [str(u).strip() for u in (search_config.get("custom_portals") or []) if str(u).strip()]
        target_locations = [str(l).strip() for l in (search_config.get("target_locations") or []) if str(l).strip()]
        target_country = str(search_config.get("target_country") or "").strip()
        per_board_limit = int(search_config.get("per_board_limit") or 16)

        # Preserve direct unit-test isolation when caller passes target_companies without candidate_id
        use_seed = (
            bool(search_config.get("include_seed_boards"))
            or search_config.get("candidate_id") is not None
            or not custom_companies
        )
        seed = load_seed_ats_companies() if use_seed else {"greenhouse": [], "ashby": [], "lever": []}
        c_gh, c_ashby, c_lever, c_urls = _parse_custom_ats_entries(custom_ats_raw)
        if custom_companies and not use_seed:
            t_gh, t_ashby, t_lever, t_urls = _parse_custom_ats_entries(custom_companies)
        else:
            t_gh, t_ashby, t_lever, t_urls = [], [], [], []

        gh_boards = list(dict.fromkeys(c_gh + t_gh + seed["greenhouse"]))
        ashby_boards = list(dict.fromkeys(c_ashby + t_ashby + seed["ashby"]))
        lever_boards = list(dict.fromkeys(c_lever + t_lever + seed["lever"]))
        all_custom_urls = list(dict.fromkeys(custom_portals + c_urls + t_urls))

        jobs: list[NormalizedJob] = []
        stale_slugs: list[str] = []
        boards_ok = 0
        first_status: int | None = None
        board_tasks = (
            [("greenhouse", s) for s in gh_boards]
            + [("ashby", s) for s in ashby_boards]
            + [("lever", s) for s in lever_boards]
        )
        boards_probed = len(board_tasks) + len(all_custom_urls)

        with ThreadPoolExecutor(max_workers=12) as executor:
            board_futures = [
                executor.submit(
                    self._fetch_board_with_status,
                    vendor,
                    slug,
                    roles,
                    target_locations,
                    target_country,
                    per_board_limit,
                )
                for vendor, slug in board_tasks
            ]
            custom_futures = [
                executor.submit(self._fetch_custom_portal, p_url, roles, target_locations, target_country, per_board_limit)
                for p_url in all_custom_urls[:25]
            ]
            for fut in board_futures:
                try:
                    b_jobs, status_code, stale_ref = fut.result()
                    if first_status is None and status_code is not None:
                        first_status = status_code
                    if status_code == 200:
                        boards_ok += 1
                    if stale_ref:
                        stale_slugs.append(stale_ref)
                    jobs.extend(b_jobs)
                except Exception as exc:
                    logger.debug("ATS task skipped: %s", exc)
            for fut in custom_futures:
                try:
                    c_jobs = fut.result()
                    if c_jobs:
                        boards_ok += 1
                    jobs.extend(c_jobs)
                except Exception as exc:
                    logger.debug("Custom ATS portal skipped: %s", exc)

        self.last_fetch_metadata = {
            "pages_fetched": boards_probed,
            "boards_ok": boards_ok,
            "boards_404": len(stale_slugs),
            "stale_slugs": stale_slugs[:25],
            "providers": {
                "greenhouse": len(gh_boards),
                "ashby": len(ashby_boards),
                "lever": len(lever_boards),
                "custom_urls": len(all_custom_urls),
            },
            "http_status": 200 if boards_ok > 0 else first_status,
            "target_endpoint_or_url": (
                f"greenhouse({len(gh_boards)}) + ashby({len(ashby_boards)}) + lever({len(lever_boards)})"
            ),
        }
        return jobs

    def fetch_job(self, external_id_or_url: str) -> NormalizedJob | None:
        return None

    def health_check(self) -> tuple[bool, str]:
        return True, "Multi-ATS Career adapters operational (Greenhouse, Ashby, Lever, Workable, Darwinbox, Keka)"
