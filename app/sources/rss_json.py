from __future__ import annotations

import hashlib
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any
from xml.etree import ElementTree as ET

import httpx
from lxml import html as lxml_html

from ..config import settings
from ..identity import IdentityTrust
from ..ingestion import import_json_url, import_rss_url
from ..parsing import extract_experience_requirement, extract_skills, format_experience_requirement
from .base import JobSource, NormalizedJob

logger = logging.getLogger(__name__)


def _stable_id_hash(value: str, length: int = 16) -> str:
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()[:length]


def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    if "<" not in raw and ">" not in raw:
        return " ".join(raw.split())
    try:
        tree = lxml_html.fromstring(f"<div>{raw}</div>")
        return " ".join(" ".join(tree.xpath("//text()")).split())
    except Exception:
        return " ".join(re.sub(r"<[^>]+>", " ", raw).split())


def _epoch_to_iso(ts: Any) -> str | None:
    if ts is None or ts == "":
        return None
    if isinstance(ts, str) and not ts.strip().isdigit():
        return ts.strip()
    try:
        val = float(ts)
        if val > 1e12:
            val /= 1000.0
        if val <= 0:
            return None
        return datetime.fromtimestamp(val, tz=timezone.utc).isoformat()
    except (TypeError, ValueError):
        return str(ts).strip() or None


def _format_annual_salary(
    min_val: Any,
    max_val: Any,
    currency: str = "USD",
    period: str = "yearly",
) -> str:
    """Format numeric feed salary fields cleanly into annual currency strings (never emits 0-0)."""
    def _to_pos_float(x: Any) -> float | None:
        if x is None or x == "":
            return None
        try:
            v = float(str(x).replace(",", "").strip())
            return v if v > 0 else None
        except (TypeError, ValueError):
            return None

    lo = _to_pos_float(min_val)
    hi = _to_pos_float(max_val)
    if lo is None and hi is None:
        return ""

    p_low = str(period or "yearly").strip().lower()
    mult = 1.0
    if "hour" in p_low:
        mult = 2080.0
    elif "month" in p_low:
        mult = 12.0
    elif "week" in p_low:
        mult = 52.0
    elif "day" in p_low:
        mult = 260.0

    curr = str(currency or "USD").strip().upper() or "USD"
    lo_a = int(round(lo * mult)) if lo is not None else None
    hi_a = int(round(hi * mult)) if hi is not None else None
    if lo_a and hi_a and hi_a != lo_a:
        return f"{curr} {lo_a:,} - {hi_a:,}/yr"
    val = hi_a or lo_a
    return f"{curr} {val:,}/yr" if val else ""


class RSSJSONFeedSource(JobSource):
    """
    Tier 1 Public Remote/Tech RSS & JSON Feed Connector.
    Verified live HTTP 200 sources:
    - RemoteOK JSON
    - Remotive API (software-dev)
    - Jobicy API (v2 remote-jobs)
    - Himalayas API
    - WeWorkRemotely RSS (programming + backend)
    - Arbeitnow JSON
    - Working Nomads JSON

    Separates fetching from filtering: returns role-matched jobs broadly with clean
    remote/location/salary metadata so the local UserSearchProfile pipeline scores them.
    """

    DEFAULT_PUBLIC_FEEDS: list[dict[str, str]] = [
        {"url": "https://remoteok.com/api", "format": "json", "name": "RemoteOK"},
        {"url": "https://remotive.com/api/remote-jobs?category=software-dev&limit=50", "format": "json", "name": "Remotive"},
        {"url": "https://jobicy.com/api/v2/remote-jobs?count=50&tag=software", "format": "json", "name": "Jobicy"},
        {"url": "https://himalayas.app/jobs/api?limit=50", "format": "json", "name": "Himalayas"},
        {"url": "https://weworkremotely.com/categories/remote-programming-jobs.rss", "format": "rss", "name": "WeWorkRemotely Programming"},
        {"url": "https://weworkremotely.com/categories/remote-back-end-programming-jobs.rss", "format": "rss", "name": "WeWorkRemotely Backend"},
        {"url": "https://www.arbeitnow.com/api/job-board-api", "format": "json", "name": "Arbeitnow"},
        {"url": "https://www.workingnomads.com/api/exposed_jobs/", "format": "json", "name": "WorkingNomads"},
    ]

    def __init__(self, custom_feed_urls: list[dict[str, str]] | None = None) -> None:
        self.custom_feed_urls = custom_feed_urls or []
        self.last_fetch_metadata: dict[str, Any] = {}

    def source_name(self) -> str:
        return "feeds"

    def display_name(self) -> str:
        return "Public Job Feeds (RSS/JSON)"

    def mode(self) -> str:
        return "direct_public_feeds"

    def is_enabled(self) -> bool:
        return settings.source_feeds_enabled

    @staticmethod
    def _matches_user_roles(title: str, roles: list[str]) -> bool:
        if not roles:
            return True
        t_low = (title or "").lower()
        return any(r in t_low for r in roles)

    def _build_job(
        self,
        *,
        feed_name: str,
        external_id: str,
        title: str,
        company: str,
        location: str,
        work_mode: str,
        url: str,
        apply_url: str,
        description: str,
        salary: str = "",
        posted_at: str | None = None,
        tags: list[str] | None = None,
        employment_type: str = "full-time",
        raw_extra: dict[str, Any] | None = None,
        identity_trust: str = IdentityTrust.UNTRUSTED.value,
    ) -> NormalizedJob:
        clean_desc = _strip_html(description)
        tag_text = " ".join(str(t) for t in (tags or []))
        extracted_skills = extract_skills(f"{title} {clean_desc} {tag_text}")
        exp_req = extract_experience_requirement(clean_desc)
        exp_text = format_experience_requirement(exp_req)
        raw_meta = dict(raw_extra or {})
        raw_meta["feed_name"] = feed_name
        return NormalizedJob(
            title=title.strip(),
            company=company.strip(),
            location=location.strip(),
            work_mode=work_mode,
            employment_type=employment_type,
            url=url.strip(),
            application_url=(apply_url or url).strip(),
            source=self.source_name(),
            external_id=external_id,
            posted_at=posted_at,
            experience_text=exp_text,
            description=clean_desc,
            salary=salary.strip(),
            skills=extracted_skills,
            raw_data=raw_meta,
            identity_trust=identity_trust,
        )

    def _fetch_one_feed(
        self,
        item: dict[str, str],
        roles: list[str],
    ) -> tuple[str, int | None, list[NormalizedJob], str]:
        name = item.get("name") or item.get("url") or "feed"
        url = item.get("url", "")
        fmt = item.get("format", "json")
        headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}
        jobs: list[NormalizedJob] = []

        if not url:
            return name, None, [], "empty_url"

        try:
            if "remoteok.com" in url:
                resp = httpx.get(url, headers=headers, timeout=10.0, follow_redirects=True)
                if resp.status_code != 200:
                    return name, resp.status_code, [], f"HTTP_{resp.status_code}"
                for j in resp.json():
                    if not isinstance(j, dict) or not j.get("position"):
                        continue
                    title = str(j.get("position") or "")
                    if not self._matches_user_roles(title, roles):
                        continue
                    loc = str(j.get("location") or "").strip() or "Remote - Worldwide"
                    if "remote" not in loc.lower() and "worldwide" not in loc.lower() and "anywhere" not in loc.lower():
                        loc = f"Remote - {loc}"
                    sal = _format_annual_salary(j.get("salary_min"), j.get("salary_max"), "USD", "yearly")
                    raw_meta = dict(j)
                    if j.get("is_active") is False or j.get("active") is False or j.get("closed") is True:
                        raw_meta["availability_status"] = "closed"
                        raw_meta["closed_reason"] = "Feed listing marked closed/inactive."
                    comp_str = str(j.get("company") or "")
                    native_id = j.get("id")
                    has_native_id = native_id is not None and str(native_id).strip() != ""
                    ext_suffix = native_id if has_native_id else _stable_id_hash(f"{title}|{comp_str}", 12)
                    jobs.append(
                        self._build_job(
                            feed_name=name,
                            external_id=f"remoteok-{ext_suffix}",
                            identity_trust=IdentityTrust.VERIFIED_NATIVE.value if has_native_id else IdentityTrust.UNTRUSTED.value,
                            title=title,
                            company=comp_str,
                            location=loc,
                            work_mode="remote",
                            url=str(j.get("url") or url),
                            apply_url=str(j.get("apply_url") or j.get("url") or ""),
                            description=str(j.get("description") or ""),
                            salary=sal,
                            posted_at=_epoch_to_iso(j.get("date") or j.get("epoch")),
                            tags=j.get("tags") or [],
                            raw_extra=raw_meta,
                        )
                    )
                return name, 200, jobs, "ok"

            if "remotive.com" in url:
                resp = httpx.get(url, headers=headers, timeout=10.0, follow_redirects=True)
                if resp.status_code != 200:
                    return name, resp.status_code, [], f"HTTP_{resp.status_code}"
                for j in resp.json().get("jobs", []):
                    title = str(j.get("title") or "")
                    if not title or not self._matches_user_roles(title, roles):
                        continue
                    req_loc = str(j.get("candidate_required_location") or "").strip() or "Worldwide"
                    loc = req_loc if "remote" in req_loc.lower() else f"Remote - {req_loc}"
                    jobs.append(
                        self._build_job(
                            feed_name=name,
                            external_id=f"remotive-{j.get('id')}",
                            identity_trust=IdentityTrust.VERIFIED_NATIVE.value if j.get("id") is not None and str(j.get("id")).strip() != "" else IdentityTrust.UNTRUSTED.value,
                            title=title,
                            company=str(j.get("company_name") or ""),
                            location=loc,
                            work_mode="remote",
                            url=str(j.get("url") or url),
                            apply_url=str(j.get("url") or ""),
                            description=str(j.get("description") or ""),
                            salary=str(j.get("salary") or ""),
                            posted_at=j.get("publication_date"),
                            tags=j.get("tags") or [],
                            employment_type=str(j.get("job_type") or "full-time").replace("_", "-"),
                            raw_extra=j,
                        )
                    )
                return name, 200, jobs, "ok"

            if "jobicy.com" in url:
                resp = httpx.get(url, headers=headers, timeout=10.0, follow_redirects=True)
                if resp.status_code != 200:
                    return name, resp.status_code, [], f"HTTP_{resp.status_code}"
                for j in resp.json().get("jobs", []):
                    title = str(j.get("jobTitle") or "")
                    if not title or not self._matches_user_roles(title, roles):
                        continue
                    geo = str(j.get("jobGeo") or "").strip() or "Anywhere"
                    loc = geo if "remote" in geo.lower() else f"Remote - {geo}"
                    sal = _format_annual_salary(
                        j.get("salaryMin") or j.get("annualSalaryMin"),
                        j.get("salaryMax") or j.get("annualSalaryMax"),
                        str(j.get("salaryCurrency") or "USD"),
                        str(j.get("salaryPeriod") or "yearly"),
                    )
                    jobs.append(
                        self._build_job(
                            feed_name=name,
                            external_id=f"jobicy-{j.get('id')}",
                            identity_trust=IdentityTrust.VERIFIED_NATIVE.value if j.get("id") is not None and str(j.get("id")).strip() != "" else IdentityTrust.UNTRUSTED.value,
                            title=title,
                            company=str(j.get("companyName") or ""),
                            location=loc,
                            work_mode="remote",
                            url=str(j.get("url") or url),
                            apply_url=str(j.get("url") or ""),
                            description=str(j.get("jobDescription") or j.get("jobExcerpt") or ""),
                            salary=sal,
                            posted_at=j.get("pubDate"),
                            tags=j.get("jobIndustry") if isinstance(j.get("jobIndustry"), list) else [],
                            raw_extra=j,
                        )
                    )
                return name, 200, jobs, "ok"

            if "himalayas.app" in url:
                resp = httpx.get(url, headers=headers, timeout=10.0, follow_redirects=True)
                if resp.status_code != 200:
                    return name, resp.status_code, [], f"HTTP_{resp.status_code}"
                for j in resp.json().get("jobs", []):
                    title = str(j.get("title") or "")
                    if not title or not self._matches_user_roles(title, roles):
                        continue
                    restrictions = j.get("locationRestrictions") or []
                    if isinstance(restrictions, list) and restrictions:
                        loc = f"Remote - {', '.join(str(x).strip() for x in restrictions if str(x).strip())}"
                    else:
                        loc = "Remote - Worldwide"
                    sal = _format_annual_salary(
                        j.get("minSalary"),
                        j.get("maxSalary"),
                        str(j.get("currency") or "USD"),
                        str(j.get("salaryPeriod") or "annual"),
                    )
                    comp_str = str(j.get("companyName") or "")
                    guid = str(j.get("guid") or j.get("applicationLink") or "")
                    ext_id = f"himalayas-{_stable_id_hash(guid or f'{comp_str}|{title}')}"
                    jobs.append(
                        self._build_job(
                            feed_name=name,
                            external_id=ext_id,
                            identity_trust=IdentityTrust.TRUSTED_SCOPED.value if guid.strip() else IdentityTrust.UNTRUSTED.value,
                            title=title,
                            company=comp_str,
                            location=loc,
                            work_mode="remote",
                            url=guid or url,
                            apply_url=str(j.get("applicationLink") or guid or ""),
                            description=str(j.get("description") or j.get("excerpt") or ""),
                            salary=sal,
                            posted_at=_epoch_to_iso(j.get("pubDate")),
                            tags=j.get("categories") if isinstance(j.get("categories"), list) else [],
                            employment_type=str(j.get("employmentType") or "full-time").lower(),
                            raw_extra=j,
                        )
                    )
                return name, 200, jobs, "ok"

            if "weworkremotely.com" in url:
                resp = httpx.get(url, headers=headers, timeout=10.0, follow_redirects=True)
                if resp.status_code != 200:
                    return name, resp.status_code, [], f"HTTP_{resp.status_code}"
                root = ET.fromstring(resp.text)
                for entry in root.findall(".//item"):
                    raw_title = (entry.findtext("title") or "").strip()
                    if ":" in raw_title:
                        comp, title = [x.strip() for x in raw_title.split(":", 1)]
                    else:
                        comp, title = "", raw_title
                    if not title or not self._matches_user_roles(title, roles):
                        continue
                    region = (entry.findtext("region") or "").strip() or "Anywhere in the World"
                    loc = region if "remote" in region.lower() else f"Remote - {region}"
                    link = (entry.findtext("link") or entry.findtext("guid") or "").strip()
                    guid = (entry.findtext("guid") or link).strip()
                    jobs.append(
                        self._build_job(
                            feed_name=name,
                            external_id=f"wwr-{_stable_id_hash(guid or f'{comp}|{title}')}",
                            identity_trust=IdentityTrust.TRUSTED_SCOPED.value if guid.strip() else IdentityTrust.UNTRUSTED.value,
                            title=title,
                            company=comp,
                            location=loc,
                            work_mode="remote",
                            url=link,
                            apply_url=link,
                            description=entry.findtext("description") or "",
                            posted_at=entry.findtext("pubDate"),
                            tags=[entry.findtext("category")] if entry.findtext("category") else [],
                            raw_extra={"region": region, "category": entry.findtext("category") or ""},
                        )
                    )
                return name, 200, jobs, "ok"

            if "arbeitnow.com" in url:
                resp = httpx.get(url, headers=headers, timeout=10.0, follow_redirects=True)
                if resp.status_code != 200:
                    return name, resp.status_code, [], f"HTTP_{resp.status_code}"
                for j in resp.json().get("data", []):
                    title = str(j.get("title") or "")
                    if not title or not self._matches_user_roles(title, roles):
                        continue
                    is_rem = bool(j.get("remote"))
                    raw_loc = str(j.get("location") or "").strip()
                    loc = (
                        (raw_loc if "remote" in raw_loc.lower() else f"Remote - {raw_loc}")
                        if is_rem and raw_loc
                        else ("Remote" if is_rem else raw_loc)
                    )
                    comp_str = str(j.get("company_name") or "")
                    native_slug = str(j.get("slug") or "").strip()
                    ext_suffix = native_slug or _stable_id_hash(f"{comp_str}|{title}", 12)
                    jobs.append(
                        self._build_job(
                            feed_name=name,
                            external_id=f"arbeitnow-{ext_suffix}",
                            identity_trust=IdentityTrust.VERIFIED_NATIVE.value if native_slug else IdentityTrust.UNTRUSTED.value,
                            title=title,
                            company=comp_str,
                            location=loc,
                            work_mode="remote" if is_rem else "any",
                            url=str(j.get("url") or ""),
                            apply_url=str(j.get("url") or ""),
                            description=str(j.get("description") or ""),
                            posted_at=_epoch_to_iso(j.get("created_at")),
                            tags=j.get("tags") or [],
                            raw_extra=j,
                        )
                    )
                return name, 200, jobs, "ok"

            if "workingnomads.com" in url:
                resp = httpx.get(url, headers=headers, timeout=10.0, follow_redirects=True)
                if resp.status_code != 200:
                    return name, resp.status_code, [], f"HTTP_{resp.status_code}"
                for j in resp.json():
                    if not isinstance(j, dict):
                        continue
                    title = str(j.get("title") or "")
                    if not title or not self._matches_user_roles(title, roles):
                        continue
                    raw_loc = str(j.get("location") or "").strip() or "Anywhere"
                    loc = raw_loc if "remote" in raw_loc.lower() else f"Remote - {raw_loc}"
                    j_url = str(j.get("url") or "")
                    raw_tags = j.get("tags")
                    tags_list = (
                        [t.strip() for t in raw_tags.split(",") if t.strip()]
                        if isinstance(raw_tags, str)
                        else (raw_tags if isinstance(raw_tags, list) else [])
                    )
                    comp_str = str(j.get("company_name") or "")
                    jobs.append(
                        self._build_job(
                            feed_name=name,
                            external_id=f"workingnomads-{_stable_id_hash(j_url or f'{comp_str}|{title}')}",
                            identity_trust=IdentityTrust.TRUSTED_SCOPED.value if j_url.strip() else IdentityTrust.UNTRUSTED.value,
                            title=title,
                            company=comp_str,
                            location=loc,
                            work_mode="remote",
                            url=j_url,
                            apply_url=j_url,
                            description=str(j.get("description") or ""),
                            posted_at=j.get("pub_date"),
                            tags=tags_list,
                            raw_extra=j,
                        )
                    )
                return name, 200, jobs, "ok"

            # Generic RSS/JSON fallback for custom user-supplied feed URLs
            raw_jobs = import_rss_url(url) if fmt == "rss" else import_json_url(url)
            for r in raw_jobs:
                title = r.get("title", "Untitled role")
                if not self._matches_user_roles(title, roles):
                    continue
                ext_id = str(r.get("external_id") or "").strip()
                if not ext_id:
                    basis = f"{name}|{r.get('url') or ''}|{r.get('company') or ''}|{title}"
                    ext_id = f"feed:sha256:{hashlib.sha256(basis.encode('utf-8')).hexdigest()[:24]}"
                jobs.append(
                    self._build_job(
                        feed_name=name,
                        external_id=ext_id,
                        title=title,
                        company=str(r.get("company") or ""),
                        location=str(r.get("location") or ""),
                        work_mode="remote" if "remote" in f"{r.get('location', '')} {title}".lower() else "any",
                        url=str(r.get("url") or ""),
                        apply_url=str(r.get("application_url") or r.get("url") or ""),
                        description=str(r.get("description") or ""),
                        salary=str(r.get("salary") or ""),
                        posted_at=r.get("posted_at"),
                        raw_extra=r.get("raw") or {},
                    )
                )
            return name, 200, jobs, "ok"
        except Exception as exc:
            logger.warning("Feed '%s' (%s) failed: %s: %s", name, url, type(exc).__name__, exc)
            return name, None, [], f"{type(exc).__name__}: {exc}"

    def search(self, search_config: dict[str, Any]) -> list[NormalizedJob]:
        roles = [str(r).strip().lower() for r in (search_config.get("target_roles") or []) if str(r).strip()]
        feeds_to_scan = self.custom_feed_urls if self.custom_feed_urls else self.DEFAULT_PUBLIC_FEEDS
        jobs: list[NormalizedJob] = []
        per_feed: dict[str, dict[str, Any]] = {}
        ok_count = 0
        first_status: int | None = None

        with ThreadPoolExecutor(max_workers=6) as executor:
            futures = [executor.submit(self._fetch_one_feed, item, roles) for item in feeds_to_scan]
            for fut in futures:
                name, code, f_jobs, status_note = fut.result()
                if first_status is None and code is not None:
                    first_status = code
                if code == 200:
                    ok_count += 1
                per_feed[name] = {"http_status": code, "matched": len(f_jobs), "status": status_note}
                jobs.extend(f_jobs)

        self.last_fetch_metadata = {
            "pages_fetched": len(feeds_to_scan),
            "feeds_ok": ok_count,
            "per_feed": per_feed,
            "http_status": 200 if ok_count > 0 else first_status,
            "target_endpoint_or_url": f"{len(feeds_to_scan)} public feeds ({ok_count} HTTP 200)",
        }
        return jobs

    def fetch_job(self, external_id_or_url: str) -> NormalizedJob | None:
        return None

    def health_check(self) -> tuple[bool, str]:
        return True, f"Public feeds configured ({len(self.DEFAULT_PUBLIC_FEEDS)} sources)"
