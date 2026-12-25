"""Scrape, sanitize, optionally AI-enrich, and evaluate user-provided job links.

Reuses the exact same deterministic extraction, compensation, matching, and
intelligence pipeline as normal automated job scans. Zero anti-bot/CAPTCHA
bypassing: blocked or login-gated pages return an explicit fallback status so
the user can paste the JD text directly.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import re
import socket
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx
from lxml import html as lxml_html

from .availability import detect_unavailable_from_http
from .config import settings
from .deduplication import generate_canonical_job_key
from .employer_confirm import detect_ats_vendor, detect_via_channel
from .fetcher import HEADERS, classify_jd_status, iter_json_ld_job_postings, parse_json_ld_salary
from .job_intelligence import analyze_job_intelligence
from .linkedin_guard import (
    is_linkedin_in_cooldown,
    is_linkedin_rate_limited,
    linkedin_request_slot,
    record_linkedin_rate_limit,
)
from .llm import generate_structured_llm, is_llm_available, normalize_provider
from .llm_matcher import analyze_semantic_match
from .matching import evaluate_match
from .parsing import (
    extract_experience_requirement,
    extract_skills,
    format_experience_requirement,
    parse_json_ld_experience,
)
from .salary_estimator import estimate_compensation, extract_stated_salary
from .security import sanitize_job_description

logger = logging.getLogger(__name__)

_MAX_URLS_PER_REQUEST = 10
_BLOCKED_MARKERS = (
    "verify you are human",
    "cf-turnstile",
    "attention required! | cloudflare",
    "g-recaptcha",
    "hcaptcha",
    "captcha",
    "sign in to view",
    "log in to continue",
    "join linkedin",
    "authwall",
)
_ATS_HOSTS = (
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "myworkdayjobs.com",
    "smartrecruiters.com",
    "workable.com",
    "bamboohr.com",
    "teamtailor.com",
    "darwinbox.in",
    "darwinbox.com",
    "keka.com",
)


def is_llm_configured() -> bool:
    return is_llm_available()


def _validate_public_http_url(raw_url: str) -> tuple[bool, str]:
    parsed = urlparse((raw_url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False, "Invalid URL. Use a full http:// or https:// job posting link."
    host = parsed.hostname.lower()
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        return False, "Local/internal URLs are not allowed."
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False, "Private or internal IP addresses are not allowed."
        return True, ""
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            ip_str = info[4][0]
            ip = ipaddress.ip_address(ip_str)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False, "Target host resolves to a private or internal address."
    except socket.gaierror:
        # Let HTTP client report network/DNS failure cleanly when live-fetching
        pass
    return True, ""


def _infer_source(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if "linkedin.com" in host:
        return "linkedin"
    if "naukri.com" in host:
        return "naukri"
    if "indeed." in host:
        return "indeed"
    if "instahyre.com" in host:
        return "instahyre"
    if "cutshort.io" in host:
        return "cutshort"
    if "hirist." in host:
        return "hirist"
    if "shine.com" in host:
        return "shine"
    if "foundit." in host:
        return "foundit"
    if "wellfound.com" in host or "angel.co" in host:
        return "wellfound"
    if "timesjobs.com" in host:
        return "timesjobs"
    if "freshersworld.com" in host:
        return "freshersworld"
    if "ambitionbox.com" in host:
        return "ambitionbox"
    if any(h in host for h in _ATS_HOSTS):
        return "company_careers"
    return "web"


def _html_to_text(raw_html: str) -> str:
    if not raw_html:
        return ""
    try:
        tree = lxml_html.fromstring(f"<div>{raw_html}</div>")
        for bad in tree.xpath("//script|//style|//noscript"):
            parent = bad.getparent()
            if parent is not None:
                parent.remove(bad)
        text = " ".join(tree.xpath("//text()"))
        return re.sub(r"\s+", " ", text).strip()
    except Exception:
        return re.sub(r"<[^>]+>", " ", raw_html).strip()


def _detect_block_page(status_code: int, body_text: str, final_url: str) -> str:
    if status_code == 999:
        return "Portal blocked automated access (HTTP 999). Paste the JD text below to analyze it."
    if status_code in (401, 403):
        return f"Access denied by site (HTTP {status_code}). Open the link in your browser and paste the JD text below."
    if status_code == 429:
        return "Rate limited by site (HTTP 429). Try again later or paste the JD text below."
    low_url = (final_url or "").lower()
    if any(tok in low_url for tok in ("/login", "/signin", "/authwall", "checkpoint/challenge")):
        return "Page redirected to a login or verification wall. Paste the JD text below to analyze it."
    sample = (body_text or "")[:6000].lower()
    for marker in _BLOCKED_MARKERS:
        if marker in sample and len(body_text or "") < 40000:
            # Avoid false positives on huge legitimate pages mentioning "captcha" in scripts/footer
            if marker in ("captcha", "g-recaptcha", "hcaptcha") and len(body_text or "") > 15000:
                continue
            return "Page requires login or anti-bot verification. Please paste the JD text directly below."
    return ""


def _iter_json_ld_job_postings(tree: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []

    def _walk(obj: Any) -> None:
        if isinstance(obj, dict):
            typ = obj.get("@type")
            types = typ if isinstance(typ, list) else [typ]
            if any(str(t).lower() == "jobposting" for t in types if t):
                found.append(obj)
            if "@graph" in obj:
                _walk(obj["@graph"])
        elif isinstance(obj, list):
            for item in obj:
                _walk(item)

    for raw_ld in tree.xpath('//script[@type="application/ld+json"]/text()'):
        raw_ld = (raw_ld or "").strip()
        if not raw_ld:
            continue
        try:
            _walk(json.loads(raw_ld))
        except Exception:
            continue
    return found


def _parse_json_ld_salary(base_salary: Any) -> str:
    if not isinstance(base_salary, dict):
        return ""
    currency = str(base_salary.get("currency") or "").strip()
    val = base_salary.get("value")
    if isinstance(val, dict):
        min_v = val.get("minValue")
        max_v = val.get("maxValue")
        unit = str(val.get("unitText") or "").strip()
        if min_v is not None and max_v is not None:
            return f"{currency} {min_v} - {max_v} {unit}".strip()
        if val.get("value") is not None:
            return f"{currency} {val['value']} {unit}".strip()
    elif val is not None:
        return f"{currency} {val}".strip()
    return ""


def _parse_json_ld_location(job_loc: Any, job_loc_type: Any = None) -> str:
    if str(job_loc_type or "").upper() == "TELECOMMUTE":
        return "Remote"
    items = job_loc if isinstance(job_loc, list) else ([job_loc] if isinstance(job_loc, dict) else [])
    parts: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        addr = item.get("address")
        if isinstance(addr, dict):
            segs = [
                str(addr.get("addressLocality") or "").strip(),
                str(addr.get("addressRegion") or "").strip(),
                str(addr.get("addressCountry") or "").strip(),
            ]
            joined = ", ".join(s for s in segs if s)
            if joined:
                parts.append(joined)
        elif isinstance(addr, str) and addr.strip():
            parts.append(addr.strip())
    return " / ".join(dict.fromkeys(parts))


def _scrape_url(url: str, timeout: float = 12.0) -> dict[str, Any]:
    """Fetch structured job fields from a posting URL via ATS API, JSON-LD, or HTML DOM."""
    source = _infer_source(url)
    base: dict[str, Any] = {
        "url": url,
        "application_url": url,
        "source": source,
        "title": "",
        "company": "",
        "location": "",
        "work_mode": "any",
        "employment_type": "full-time",
        "posted_at": None,
        "salary": "",
        "description": "",
        "availability_status": "open",
        "closed_reason": "",
        "fetch_status": "error",
        "fetch_method": "",
        "error": "",
    }

    try:
        # 1. Greenhouse Job Board API
        gh_match = re.search(r"(?:job-)?boards\.greenhouse\.io/([^/]+)/jobs/(\d+)", url)
        if gh_match:
            board, jid = gh_match.group(1), gh_match.group(2)
            api_url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}"
            resp = httpx.get(api_url, headers=HEADERS, timeout=timeout, follow_redirects=True)
            if resp.status_code in (404, 410):
                return {**base, "fetch_status": "ok", "fetch_method": "greenhouse_api", "availability_status": "closed", "closed_reason": f"Greenhouse posting unavailable (HTTP {resp.status_code})."}
            if resp.status_code == 200:
                data = resp.json()
                desc = _html_to_text(data.get("content") or "")
                loc = ((data.get("location") or {}).get("name") or "").strip()
                company_name = board.replace("-", " ").title()
                return {
                    **base,
                    "title": str(data.get("title") or "").strip(),
                    "company": company_name,
                    "location": loc,
                    "application_url": str(data.get("absolute_url") or url),
                    "posted_at": data.get("first_published") or data.get("updated_at"),
                    "description": desc,
                    "fetch_status": "ok" if len(desc) >= 80 else "insufficient_content",
                    "fetch_method": "greenhouse_api",
                    "error": "" if len(desc) >= 80 else "Fetched Greenhouse page had very little JD text.",
                }

        # 2. Lever Postings API
        lv_match = re.search(r"jobs\.lever\.co/([^/]+)/([a-f0-9-]{8,})", url, re.IGNORECASE)
        if lv_match:
            company_slug, jid = lv_match.group(1), lv_match.group(2)
            api_url = f"https://api.lever.co/v0/postings/{company_slug}/{jid}"
            resp = httpx.get(api_url, headers=HEADERS, timeout=timeout, follow_redirects=True)
            if resp.status_code in (404, 410):
                return {**base, "fetch_status": "ok", "fetch_method": "lever_api", "availability_status": "closed", "closed_reason": f"Lever posting unavailable (HTTP {resp.status_code})."}
            if resp.status_code == 200:
                data = resp.json()
                parts = [str(data.get("descriptionPlain") or "").strip()]
                for lst in data.get("lists") or []:
                    hdr = str(lst.get("text") or "").strip()
                    content = _html_to_text(str(lst.get("content") or ""))
                    if hdr or content:
                        parts.append(f"{hdr}: {content}".strip(": "))
                if data.get("additionalPlain"):
                    parts.append(str(data["additionalPlain"]).strip())
                desc = "\n".join(p for p in parts if p).strip()
                cats = data.get("categories") or {}
                created_ms = data.get("createdAt")
                posted_iso = None
                if isinstance(created_ms, (int, float)) and created_ms > 0:
                    posted_iso = datetime.fromtimestamp(created_ms / 1000.0, tz=timezone.utc).isoformat()
                return {
                    **base,
                    "title": str(data.get("text") or "").strip(),
                    "company": company_slug.replace("-", " ").title(),
                    "location": str(cats.get("location") or "").strip(),
                    "employment_type": str(cats.get("commitment") or "full-time").lower(),
                    "application_url": str(data.get("applyUrl") or data.get("hostedUrl") or url),
                    "posted_at": posted_iso,
                    "description": desc,
                    "fetch_status": "ok" if len(desc) >= 80 else "insufficient_content",
                    "fetch_method": "lever_api",
                    "error": "" if len(desc) >= 80 else "Fetched Lever posting had very little JD text.",
                }

        # 3. LinkedIn Guest API (respects shared cooldown/guard)
        if source == "linkedin":
            if is_linkedin_in_cooldown():
                return {
                    **base,
                    "fetch_status": "blocked",
                    "fetch_method": "linkedin_guest_api",
                    "error": "LinkedIn rate-limit cooldown is active. Please paste the JD text directly below.",
                }
            lid_match = re.search(r"(\d{8,})", url)
            if lid_match:
                guest_url = f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{lid_match.group(1)}"
                with linkedin_request_slot():
                    resp = httpx.get(guest_url, headers=HEADERS, timeout=timeout, follow_redirects=True)
                if is_linkedin_rate_limited(resp.status_code, str(resp.url)):
                    record_linkedin_rate_limit(resp.status_code, resp.headers, "link_analyzer")
                    return {
                        **base,
                        "fetch_status": "blocked",
                        "fetch_method": "linkedin_guest_api",
                        "error": "LinkedIn temporarily rate-limited automated fetch. Paste the JD text below to analyze it.",
                    }
                is_closed, c_reason = detect_unavailable_from_http(guest_url, "linkedin", resp.status_code, resp.text, str(resp.url))
                if is_closed:
                    base["availability_status"] = "closed"
                    base["closed_reason"] = c_reason
                if resp.status_code == 200:
                    tree = lxml_html.fromstring(resp.text)
                    title = " ".join(tree.xpath('//h2[contains(@class,"top-card-layout__title")]//text() | //h1//text()')).strip()
                    company = " ".join(tree.xpath('//a[contains(@class,"topcard__org-name-link")]//text()')).strip()
                    location = " ".join(tree.xpath('//span[contains(@class,"topcard__flavor--bullet")]//text()')).strip()
                    desc_nodes = tree.xpath('//div[contains(@class,"show-more-less-html__markup")]//text()') or tree.xpath('//div[contains(@class,"description")]//text()')
                    desc = re.sub(r"\s+", " ", " ".join(desc_nodes)).strip()
                    return {
                        **base,
                        "title": title,
                        "company": company,
                        "location": location,
                        "description": desc,
                        "fetch_status": "ok" if len(desc) >= 80 else "insufficient_content",
                        "fetch_method": "linkedin_guest_api",
                        "error": "" if len(desc) >= 80 else "Could not read full LinkedIn JD text. Paste it below to analyze.",
                    }

        # 4. General HTTP fetch (JSON-LD JobPosting -> HTML meta + DOM)
        resp = httpx.get(url, headers=HEADERS, timeout=timeout, follow_redirects=True)
        block_msg = _detect_block_page(resp.status_code, resp.text, str(resp.url))
        if block_msg:
            return {**base, "fetch_status": "blocked", "fetch_method": "html", "error": block_msg}

        is_closed, c_reason = detect_unavailable_from_http(url, source, resp.status_code, resp.text, str(resp.url))
        if is_closed:
            base["availability_status"] = "closed"
            base["closed_reason"] = c_reason

        if resp.status_code != 200:
            return {**base, "fetch_status": "error", "fetch_method": "html", "error": f"Site returned HTTP {resp.status_code}. Paste the JD text below to analyze it."}

        tree = lxml_html.fromstring(resp.text)
        postings = iter_json_ld_job_postings(tree)
        if postings:
            jp = postings[0]
            org = jp.get("hiringOrganization")
            comp_name = str(org.get("name") or "").strip() if isinstance(org, dict) else (str(org).strip() if org else "")
            desc = _html_to_text(str(jp.get("description") or ""))
            loc = _parse_json_ld_location(jp.get("jobLocation"), jp.get("jobLocationType"))
            sal = parse_json_ld_salary(jp.get("baseSalary"))
            exp_req = extract_experience_requirement(desc)
            exp_text = format_experience_requirement(exp_req) or parse_json_ld_experience(jp.get("experienceRequirements"))
            emp_type = jp.get("employmentType")
            if isinstance(emp_type, list):
                emp_type = emp_type[0] if emp_type else "full-time"
            wm = "remote" if str(jp.get("jobLocationType") or "").upper() == "TELECOMMUTE" else "any"
            return {
                **base,
                "title": str(jp.get("title") or "").strip(),
                "company": comp_name,
                "location": loc,
                "work_mode": wm,
                "employment_type": str(emp_type or "full-time").lower().replace("_", "-"),
                "posted_at": str(jp.get("datePosted")).strip() if jp.get("datePosted") else None,
                "experience_text": exp_text,
                "salary": sal,
                "description": desc,
                "fetch_status": "ok" if len(desc) >= 80 else "insufficient_content",
                "fetch_method": "json_ld",
                "error": "" if len(desc) >= 80 else "Structured job metadata found, but JD text was too short.",
            }

        # Fallback: HTML meta + main content DOM
        og_title = tree.xpath('//meta[@property="og:title"]/@content')
        page_title = tree.xpath('//title/text()')
        h1_title = tree.xpath('//h1//text()')
        og_site = tree.xpath('//meta[@property="og:site_name"]/@content')
        title = (
            " ".join(h1_title).strip()
            or (og_title[0].strip() if og_title else "")
            or (page_title[0].strip() if page_title else "")
        )
        company = og_site[0].strip() if og_site else ""

        for bad in tree.xpath("//script|//style|//noscript|//nav|//header|//footer"):
            parent = bad.getparent()
            if parent is not None:
                parent.remove(bad)
        nodes = (
            tree.xpath("//article//text()")
            or tree.xpath("//main//text()")
            or tree.xpath('//div[contains(@class, "description")]//text()')
            or tree.xpath("//body//text()")
        )
        desc = re.sub(r"\s+", " ", " ".join(nodes)).strip()
        if len(desc) < 120:
            title_low = title.lower()
            is_login_title = any(k in title_low for k in ("login", "log in", "sign in", "sso", "authenticate", "verify you are human"))
            return {
                **base,
                "title": title[:160],
                "company": company[:120],
                "description": desc,
                "fetch_status": "blocked" if is_login_title else "insufficient_content",
                "fetch_method": "html",
                "error": (
                    f"Page requires login ('{title[:80]}'). Open it in your browser, copy the JD text, and paste it below to analyze it."
                    if is_login_title
                    else "Could not extract full JD text (the page may be JavaScript-rendered or login-gated). Paste the JD text below to analyze it."
                ),
            }
        return {
            **base,
            "title": title[:160],
            "company": company[:120],
            "description": desc[:15000],
            "fetch_status": "ok",
            "fetch_method": "html",
            "error": "",
        }
    except httpx.TimeoutException:
        return {**base, "fetch_status": "error", "fetch_method": "http", "error": "Request timed out while fetching the job link. Paste the JD text below to analyze it."}
    except Exception as exc:
        logger.info(f"Link analyzer fetch failed for {url}: {exc}")
        return {**base, "fetch_status": "error", "fetch_method": "http", "error": f"Failed to fetch job link ({exc}). Paste the JD text below to analyze it."}


_EXTRACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "company": {"type": "string"},
        "location": {"type": "string"},
        "work_mode": {"type": "string", "enum": ["remote", "hybrid", "on-site", "any"]},
        "experience_text": {"type": "string"},
        "salary": {"type": "string"},
        "summary": {"type": "string"},
    },
    "required": ["title", "company", "location", "work_mode", "experience_text", "salary", "summary"],
}


def _ai_enrich_job_fields(job: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    Optionally run routine structured extraction (Ollama-first to save Gemini Free Tier quota,
    falling back to Gemini Free Tier LOW if Ollama is unavailable) strictly over scraped/pasted JD text.
    Never overrides deterministic gates or invents facts.
    """
    if not is_llm_configured():
        return job, {"used": False, "provider": "disabled", "model": "", "summary": "", "cached": False, "fallback_used": False}

    desc = (job.get("description") or "").strip()
    if len(desc) < 60:
        return job, {"used": False, "provider": "disabled", "model": "", "summary": "", "cached": False, "fallback_used": False}

    system_prompt = (
        "You extract factual structured fields from a job description. "
        "Never invent facts; leave unknown string fields empty. Return strictly valid JSON."
    )
    prompt = (
        "Extract JSON with keys: title, company, location, work_mode (remote|hybrid|on-site|any), "
        "experience_text, salary, summary (max 2 factual sentences summarizing the role).\n\n"
        f"Existing metadata:\n"
        f"- title: {job.get('title', '')}\n"
        f"- company: {job.get('company', '')}\n"
        f"- location: {job.get('location', '')}\n"
        f"- salary: {job.get('salary', '')}\n\n"
        f"Job description:\n{desc[:7000]}"
    )
    llm_res = generate_structured_llm(
        prompt,
        task="extract",
        system_prompt=system_prompt,
        json_schema=_EXTRACTION_SCHEMA,
        required_keys=["title", "company", "location", "work_mode", "experience_text", "salary", "summary"],
        jd_text=desc[:7000],
    )
    if not llm_res.ok or not llm_res.data:
        return job, {"used": False, "provider": llm_res.provider, "model": llm_res.model, "summary": "", "cached": False, "fallback_used": llm_res.fallback_used}

    parsed = llm_res.data
    enriched = dict(job)
    for key in ("title", "company", "location", "experience_text", "salary"):
        val = str(parsed.get(key) or "").strip()
        if val and not str(enriched.get(key) or "").strip():
            enriched[key] = val
    wm = str(parsed.get("work_mode") or "").strip().lower()
    if wm in ("remote", "hybrid", "on-site", "any") and (not enriched.get("work_mode") or enriched.get("work_mode") == "any"):
        enriched["work_mode"] = wm

    summary = str(parsed.get("summary") or "").strip()
    return enriched, {
        "used": True,
        "provider": llm_res.provider,
        "model": llm_res.model,
        "summary": summary,
        "cached": llm_res.cached,
        "fallback_used": llm_res.fallback_used,
    }


def _finalize_job_dict(raw_job: dict[str, Any], manual_overrides: dict[str, str] | None = None) -> dict[str, Any]:
    job = dict(raw_job)
    overrides = manual_overrides or {}
    for k in ("title", "company", "location"):
        if (overrides.get(k) or "").strip():
            job[k] = overrides[k].strip()

    raw_desc = str(job.get("description") or "")
    if raw_desc:
        clean_desc, findings = sanitize_job_description(raw_desc)
        job["description"] = clean_desc
        job["integrity_guard"] = findings
    desc = str(job.get("description") or "")

    url = str(job.get("url") or "").strip()
    if not job.get("external_id") and url:
        url_hash = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
        job["external_id"] = f"link:{url_hash}"
    job["title"] = (job.get("title") or "").strip() or "Untitled Role"
    job["company"] = (job.get("company") or "").strip() or "Unknown Company"
    job["location"] = (job.get("location") or "").strip() or "India"
    job["source"] = (job.get("source") or "").strip() or (_infer_source(url) if url else "manual")
    job["application_url"] = job.get("application_url") or url
    job["dedup_key"] = generate_canonical_job_key(job["company"], job["title"], job["location"], job["application_url"])
    job["jd_status"] = classify_jd_status(desc)
    job["skills"] = extract_skills(f"{job['title']} {desc}")

    if not job.get("experience_text"):
        exp_req = extract_experience_requirement(desc)
        if exp_req:
            job["experience_text"] = format_experience_requirement(exp_req)
    if not job.get("salary"):
        job["salary"] = extract_stated_salary(desc)

    job["ats_vendor"] = detect_ats_vendor(job.get("application_url") or url, job["source"])
    job["via_channel"] = detect_via_channel(job)
    now_iso = datetime.now(timezone.utc).isoformat()
    job.setdefault("fetched_at", now_iso)
    job.setdefault("job_created_at", now_iso)
    return job


def _build_candidate_eval_context(candidate: dict[str, Any], config: dict[str, Any]) -> tuple[dict[str, Any], float | None, bool]:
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
    cand_dict["target_country"] = config.get("target_country", settings.target_country)
    cand_dict["min_salary"] = min_salary_val
    cand_dict["strict_ctc_filter"] = strict_ctc
    return cand_dict, min_salary_val, strict_ctc


def evaluate_prepared_job(
    job: dict[str, Any],
    candidate: dict[str, Any],
    config: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    cand_dict, min_salary_val, strict_ctc = _build_candidate_eval_context(candidate, config)
    result = evaluate_match(
        cand_dict,
        job,
        require_experience=bool(config.get("require_experience", True)),
        min_skill_match=int(config.get("min_skill_match", 1)),
        min_salary=min_salary_val,
        strict_ctc=strict_ctc,
        search_config=config,
    )
    comp = result.get("compensation_analysis") or estimate_compensation(job, cand_dict)
    if not job.get("salary") and comp.get("is_stated"):
        job["salary"] = comp["stated_package"]
    intel = result.get("intelligence") or analyze_job_intelligence(
        job,
        candidate=cand_dict,
        search_config=config,
        score_100=float(result.get("score") or 0.0),
        comp_analysis=comp,
    )
    return result, comp, intel


def analyze_job_links(
    urls: list[str],
    candidate: dict[str, Any],
    config: dict[str, Any],
    manual_jd: str = "",
    title: str = "",
    company: str = "",
    location: str = "",
) -> dict[str, Any]:
    deduped_urls: list[str] = []
    seen: set[str] = set()
    for u in urls:
        clean = (u or "").strip()
        if not clean or clean in seen:
            continue
        seen.add(clean)
        deduped_urls.append(clean)
    deduped_urls = deduped_urls[:_MAX_URLS_PER_REQUEST]

    results: list[dict[str, Any]] = []
    overrides = {"title": title, "company": company, "location": location}

    for url in deduped_urls:
        ok, err_msg = _validate_public_http_url(url)
        if not ok and not manual_jd.strip():
            results.append({
                "url": url,
                "fetch_status": "error",
                "fetch_method": "validation",
                "error": err_msg,
                "ai_used": False,
                "ai_provider": settings.llm_provider,
                "ai_summary": "",
                "saved": False,
                "job_id": None,
                "job": None,
                "match": None,
                "compensation_analysis": None,
                "intelligence": None,
            })
            continue

        if manual_jd.strip():
            scraped = {
                "url": url,
                "application_url": url,
                "source": _infer_source(url) if url.startswith("http") else "manual",
                "title": title.strip(),
                "company": company.strip(),
                "location": location.strip(),
                "work_mode": "any",
                "employment_type": "full-time",
                "posted_at": None,
                "salary": "",
                "description": manual_jd.strip(),
                "availability_status": "open",
                "closed_reason": "",
                "fetch_status": "ok",
                "fetch_method": "manual_jd",
                "error": "",
            }
        else:
            scraped = _scrape_url(url)

        if scraped["fetch_status"] != "ok":
            results.append({
                "url": url,
                "fetch_status": scraped["fetch_status"],
                "fetch_method": scraped["fetch_method"],
                "error": scraped["error"],
                "ai_used": False,
                "ai_provider": settings.llm_provider,
                "ai_summary": "",
                "saved": False,
                "job_id": None,
                "job": {
                    "url": url,
                    "source": scraped["source"],
                    "title": scraped.get("title") or "",
                    "company": scraped.get("company") or "",
                    "location": scraped.get("location") or "",
                },
                "match": None,
                "compensation_analysis": None,
                "intelligence": None,
            })
            continue

        enriched, ai_meta = _ai_enrich_job_fields(scraped)
        job = _finalize_job_dict(enriched, manual_overrides=overrides)
        match_res, comp, intel = evaluate_prepared_job(job, candidate, config)

        semantic_info = None
        if is_llm_configured():
            semantic_info = analyze_semantic_match(candidate, job, deterministic_match=match_res, deep=False)

        provider_label = ai_meta["provider"]
        if ai_meta["model"]:
            provider_label = f"{ai_meta['provider']}:{ai_meta['model']}"
        elif semantic_info and semantic_info.get("available"):
            provider_label = f"{semantic_info['provider']}:{semantic_info['model']}"

        results.append({
            "url": url,
            "fetch_status": "ok",
            "fetch_method": scraped["fetch_method"],
            "error": "",
            "ai_used": bool(ai_meta["used"] or (semantic_info and semantic_info.get("available"))),
            "ai_provider": provider_label if (ai_meta["used"] or (semantic_info and semantic_info.get("available"))) else settings.llm_provider,
            "ai_summary": ai_meta["summary"] or ((semantic_info or {}).get("analysis") or {}).get("summary", ""),
            "semantic_match": semantic_info,
            "saved": False,
            "job_id": None,
            "job": job,
            "match": match_res,
            "compensation_analysis": comp,
            "intelligence": intel,
        })

    return {
        "results": results,
        "llm_configured": is_llm_configured(),
        "llm_provider": normalize_provider(),
    }
