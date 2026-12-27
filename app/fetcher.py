from __future__ import annotations

import json
import logging
import re
from typing import Any
from urllib.parse import quote_plus

import httpx
from lxml import html

from .availability import (
    detect_unavailable_from_http,
    detect_unavailable_from_job,
    has_positive_job_evidence,
    is_test_or_dummy_url,
    verify_job_availability,
)
from .linkedin_guard import (
    is_linkedin_in_cooldown,
    is_linkedin_rate_limited,
    is_linkedin_url_or_source,
    linkedin_request_slot,
    record_linkedin_rate_limit,
)
from .parsing import (
    extract_experience_requirement,
    extract_skills,
    format_experience_requirement,
    parse_json_ld_experience,
)

logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


def iter_json_ld_job_postings(tree: Any) -> list[dict[str, Any]]:
    """Extract Schema.org JobPosting objects from JSON-LD scripts (including @graph/lists)."""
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


def parse_json_ld_salary(base_salary: Any) -> str:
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


def _extract_scoped_exp_hint(tree: Any) -> str:
    """Safely inspect main content nodes for a short experience badge, skipping nav/similar-job sections."""
    skip_tokens = ("similar", "related", "recommend", "sidebar", "footer", "header", "nav", "menu")
    for elem in tree.xpath('//*[contains(translate(text(), "YEAR", "year"), "year") or contains(translate(text(), "YR", "yr"), "yr") or contains(translate(text(), "YOE", "yoe"), "yoe")]'):
        ancestor_meta = " ".join(
            f"{a.get('class', '')} {a.get('id', '')}".lower()
            for a in elem.iterancestors()
        )
        if any(tok in ancestor_meta for tok in skip_tokens):
            continue
        t_clean = " ".join((elem.text or "").split())
        if t_clean and len(t_clean) <= 40 and extract_experience_requirement(t_clean):
            return t_clean
    return ""


def classify_jd_status(description: str) -> str:
    """
    Classify JD status:
    - FULL_JD_AVAILABLE: Rich description containing comprehensive details (> 50 chars and has details, not a boilerplate search snippet).
    - PARTIAL_JD: Moderate details.
    - SNIPPET_ONLY: Short search snippet, title card, or search metadata only.
    - FAILED_TO_FETCH: Empty or explicitly failed retrieval.
    """
    text = (description or "").strip()
    if not text:
        return "FAILED_TO_FETCH"
    
    # Check if text is just boilerplate search discovery summary or preview card
    if text.startswith("Job discovered via web index") or "Discovered via LinkedIn search for" in text or "Discovered via Naukri search for" in text or "Discovered via Indeed search for" in text:
        return "SNIPPET_ONLY"
    
    if len(text) >= 50:
        return "FULL_JD_AVAILABLE"
    return "SNIPPET_ONLY"


def _normalize_availability_status(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip().lower()
    return cleaned or None


def fetch_full_job_description(
    job: dict[str, Any],
    timeout: float = 6.0,
    check_availability: bool = True,
) -> dict[str, Any]:
    """
    Attempts to fetch full canonical job description from job URL if description is only a snippet or partial.
    Also detects closed/expired/no-longer-accepting postings and sets `availability_status` & `closed_reason`.
    Leaves `availability_status` unset (None) unless the source or live check explicitly confirms open/closed.
    """
    curr_desc = job.get("description", "")
    curr_status = job.get("jd_status") or classify_jd_status(curr_desc)
    incoming_availability = _normalize_availability_status(job.get("availability_status"))

    # Check static closed indicators first
    static_closed, static_reason = detect_unavailable_from_job(job)
    if static_closed:
        return {
            **job,
            "jd_status": curr_status,
            "skills": job.get("skills") or extract_skills(curr_desc),
            "availability_status": "closed",
            "closed_reason": static_reason,
        }

    url = job.get("url") or job.get("application_url") or ""
    source = (job.get("source") or "").lower()

    # If already full JD with substantial length, still verify live URL availability if requested
    raw_meta = job.get("raw") if isinstance(job.get("raw"), dict) else (job.get("raw_data") if isinstance(job.get("raw_data"), dict) else {})
    needs_full_jd = bool(raw_meta.get("needs_full_jd"))
    if curr_status == "FULL_JD_AVAILABLE" and len(curr_desc) >= 300 and not needs_full_jd:
        skills = job.get("skills") or extract_skills(curr_desc)
        exp_req = extract_experience_requirement(curr_desc)
        exp_text = job.get("experience_text") or ""
        if exp_req and not exp_text:
            exp_text = format_experience_requirement(exp_req)
        result_job = {
            **job,
            "description": curr_desc,
            "jd_status": "FULL_JD_AVAILABLE",
            "skills": skills,
            "experience_text": exp_text,
            "availability_status": incoming_availability,
        }
        if check_availability and not is_test_or_dummy_url(url) and not incoming_availability:
            if not (is_linkedin_url_or_source(url, source) and is_linkedin_in_cooldown()):
                result_job = verify_job_availability(
                    result_job, timeout=min(timeout, 4.0), unverified_status=None
                )
        return result_job

    if not url or not url.startswith("http") or is_test_or_dummy_url(url):
        return {
            **job,
            "jd_status": curr_status,
            "skills": job.get("skills") or extract_skills(curr_desc),
            "availability_status": incoming_availability,
            "closed_reason": job.get("closed_reason") or "",
        }

    fetched_text = ""
    ld_exp_fallback = ""
    ld_posted_at: str | None = None
    ld_salary = ""
    availability_status = incoming_availability
    closed_reason = job.get("closed_reason") or ""

    try:
        # 1. LinkedIn Job Details API (protected by shared cooldown & concurrency guard)
        if "linkedin.com" in url or source == "linkedin":
            if is_linkedin_in_cooldown():
                return {
                    **job,
                    "jd_status": curr_status,
                    "skills": job.get("skills") or extract_skills(curr_desc),
                    "availability_status": availability_status,
                    "closed_reason": closed_reason,
                }
            job_id_match = re.search(r"(\d{8,})", url)
            if not job_id_match and job.get("external_id"):
                job_id_match = re.search(r"(\d{8,})", job.get("external_id", ""))

            if job_id_match:
                lid = job_id_match.group(1)
                guest_api_url = f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{lid}"
                with linkedin_request_slot():
                    resp = httpx.get(guest_api_url, headers=HEADERS, timeout=timeout, follow_redirects=True)
                if check_availability:
                    is_closed, c_reason = detect_unavailable_from_http(
                        guest_api_url, "linkedin", resp.status_code, resp.text, str(resp.url)
                    )
                    if is_closed:
                        availability_status = "closed"
                        closed_reason = c_reason
                    elif is_linkedin_rate_limited(resp.status_code, str(resp.url)):
                        # Single main-URL availability check (skip re-hitting guest API) before tripping cooldown if blocked
                        checked = verify_job_availability(
                            {**job, "url": url},
                            timeout=min(timeout, 4.0),
                            skip_guest_api=True,
                            unverified_status=None,
                        )
                        if checked.get("availability_status") == "closed":
                            availability_status = "closed"
                            closed_reason = checked.get("closed_reason", "")
                        elif checked.get("availability_status") == "open":
                            availability_status = "open"
                            closed_reason = ""
                        elif is_linkedin_rate_limited(resp.status_code, str(resp.url)):
                            record_linkedin_rate_limit(resp.status_code, resp.headers, "linkedin_jd_fetch")
                elif is_linkedin_rate_limited(resp.status_code, str(resp.url)):
                    record_linkedin_rate_limit(resp.status_code, resp.headers, "linkedin_jd_fetch")
                if resp.status_code == 200 and not is_linkedin_rate_limited(resp.status_code, str(resp.url)) and availability_status != "closed":
                    tree = html.fromstring(resp.text)
                    desc_nodes = tree.xpath('//div[contains(@class, "show-more-less-html__markup")]//text()')
                    if not desc_nodes:
                        desc_nodes = tree.xpath('//div[contains(@class, "description")]//text()')
                    if not desc_nodes:
                        desc_nodes = tree.xpath("//section//text()")
                    if desc_nodes:
                        fetched_text = " ".join(" ".join(desc_nodes).split())
                        if check_availability and has_positive_job_evidence(guest_api_url, "linkedin", resp.text, str(resp.url)):
                            availability_status = "open"
                            closed_reason = ""

        # 2. Greenhouse ATS Detail API
        elif "greenhouse.io" in url or source == "company_careers":
            gh_match = re.search(r"boards\.greenhouse\.io/([^/]+)/jobs/(\d+)", url)
            if gh_match:
                board, jid = gh_match.group(1), gh_match.group(2)
                api_url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}"
                resp = httpx.get(api_url, timeout=timeout, follow_redirects=True)
                if resp.status_code in (404, 410):
                    availability_status = "closed"
                    closed_reason = f"Greenhouse job posting is no longer available (HTTP {resp.status_code})."
                elif resp.status_code == 200:
                    payload = resp.json()
                    if isinstance(payload, dict) and (payload.get("content") or (payload.get("id") and payload.get("title"))):
                        if check_availability:
                            availability_status = "open"
                            closed_reason = ""
                        raw_content = payload.get("content", "")
                        if raw_content:
                            tree = html.fromstring(f"<div>{raw_content}</div>")
                            fetched_text = " ".join(" ".join(tree.xpath("//text()")).split())
            else:
                resp = httpx.get(url, headers=HEADERS, timeout=timeout, follow_redirects=True)
                if check_availability:
                    is_closed, c_reason = detect_unavailable_from_http(
                        url, source, resp.status_code, resp.text, str(resp.url)
                    )
                    if is_closed:
                        availability_status = "closed"
                        closed_reason = c_reason
                if resp.status_code == 200 and availability_status != "closed":
                    tree = html.fromstring(resp.text)
                    texts = tree.xpath('//div[contains(@id, "content")]//text()') or tree.xpath('//main//text()') or tree.xpath('//body//text()')
                    fetched_text = " ".join(" ".join(texts).split())
                    if check_availability and has_positive_job_evidence(url, source, resp.text, str(resp.url)):
                        availability_status = "open"
                        closed_reason = ""

        # 3. General Web / Feeds / Instahyre / Shine / Other
        else:
            resp = httpx.get(url, headers=HEADERS, timeout=timeout, follow_redirects=True)
            if check_availability:
                is_closed, c_reason = detect_unavailable_from_http(
                    url, source, resp.status_code, resp.text, str(resp.url)
                )
                if is_closed:
                    availability_status = "closed"
                    closed_reason = c_reason
            if resp.status_code == 200 and availability_status != "closed":
                raw_tree = html.fromstring(resp.text)
                # 3a. Prefer structured JobPosting JSON-LD (clean description, datePosted, experienceRequirements, salary)
                postings = iter_json_ld_job_postings(raw_tree)
                if postings:
                    jp = postings[0]
                    ld_posted_raw = str(jp.get("datePosted") or "").strip()
                    if ld_posted_raw:
                        ld_posted_at = ld_posted_raw
                    ld_exp_fallback = parse_json_ld_experience(jp.get("experienceRequirements"))
                    ld_salary = parse_json_ld_salary(jp.get("baseSalary"))
                    raw_ld_desc = str(jp.get("description") or "")
                    if raw_ld_desc:
                        try:
                            d_tree = html.fromstring(f"<div>{raw_ld_desc}</div>")
                            ld_desc = " ".join(" ".join(d_tree.xpath("//text()")).split())
                        except Exception:
                            ld_desc = " ".join(re.sub(r"<[^>]+>", " ", raw_ld_desc).split())
                        if len(ld_desc) >= 80:
                            fetched_text = ld_desc

                # 3b. Fall back to cleaned DOM text when JSON-LD didn't supply the description
                if len(fetched_text) < 200:
                    tree = html.fromstring(resp.text)
                    for bad in tree.xpath("//script|//style|//noscript|//nav|//header|//footer"):
                        parent = bad.getparent()
                        if parent is not None:
                            parent.remove(bad)
                    header_exp_hint = _extract_scoped_exp_hint(tree)
                    nodes = (
                        tree.xpath('//article//text()')
                        or tree.xpath('//main//text()')
                        or tree.xpath('//div[contains(@class, "description")]//text()')
                        or tree.xpath('//body//text()')
                    )
                    if nodes:
                        dom_text = " ".join(" ".join(nodes).split())
                        dom_text = re.sub(r"\[\[[^\]]+\]\]", "", dom_text)
                        dom_text = " ".join(dom_text.split())
                        if len(dom_text) > len(fetched_text):
                            fetched_text = dom_text
                        if header_exp_hint and not extract_experience_requirement(fetched_text):
                            fetched_text = f"Experience required: {header_exp_hint}. {fetched_text}"
                if check_availability and has_positive_job_evidence(url, source, resp.text, str(resp.url)):
                    availability_status = "open"
                    closed_reason = ""

    except Exception as exc:
        logger.info(f"Full JD fetch for '{job.get('title')}' at '{url}' encountered: {exc}")

    if fetched_text and len(fetched_text) >= 200:
        clean_desc = fetched_text
        new_status = "FULL_JD_AVAILABLE" if len(clean_desc) >= 300 else "PARTIAL_JD"
        extracted_skills = extract_skills(clean_desc)
        exp_req = extract_experience_requirement(clean_desc)
        exp_text = job.get("experience_text") or ""
        if exp_req:
            exp_text = format_experience_requirement(exp_req)
        elif ld_exp_fallback:
            exp_text = ld_exp_fallback

        sal_text = job.get("salary") or ld_salary or ""
        if not sal_text:
            from .salary_estimator import extract_stated_salary
            sal_text = extract_stated_salary(clean_desc)

        return {
            **job,
            "posted_at": job.get("posted_at") or ld_posted_at,
            "description": clean_desc,
            "jd_status": new_status,
            "skills": extracted_skills,
            "experience_text": exp_text,
            "salary": sal_text,
            "availability_status": availability_status,
            "closed_reason": closed_reason,
        }

    # Fallback to current description
    sal_fallback = job.get("salary") or ""
    if not sal_fallback:
        from .salary_estimator import extract_stated_salary
        sal_fallback = extract_stated_salary(curr_desc)

    return {
        **job,
        "jd_status": curr_status,
        "skills": job.get("skills") or extract_skills(curr_desc),
        "salary": sal_fallback,
        "availability_status": availability_status,
        "closed_reason": closed_reason,
    }
