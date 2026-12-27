from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

import httpx
from xml.etree import ElementTree as ET

from .deduplication import canonicalize_url, generate_dedup_key, generate_canonical_job_key
from .identity import EXTERNAL_ID_TRUST_KEY, IdentityTrust
from .parsing import extract_experience_requirement, extract_skills, format_experience_requirement
from .salary_estimator import extract_stated_salary


def _build_parser_sha256_id(
    source: str,
    *,
    company: str = "",
    title: str = "",
    location: str = "",
    url: str = "",
    application_url: str = "",
    posted_at: Any = None,
    salary: str = "",
    description: str = "",
    supplied_id: str = "",
) -> str:
    ns = _normalize_id_namespace(source, "import")
    basis = {
        "namespace": ns,
        "supplied_id": _normalize_id_component(supplied_id),
        "company": _normalize_id_component(company),
        "title": _normalize_id_component(title),
        "location": _normalize_id_component(location),
        "url": canonicalize_url(url),
        "application_url": canonicalize_url(application_url),
        "posted_at": _normalize_id_component(posted_at),
        "salary": _normalize_id_component(salary),
        "description": _normalize_id_component(description),
    }
    digest = hashlib.sha256(
        json.dumps(basis, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:24]
    return f"{ns}:sha256:{digest}"


def _normalize_id_namespace(value: str | None, fallback: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower()).strip("-")
    return slug or fallback


def _normalize_id_component(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).strip().lower())


def _first_non_empty_id(*values: Any) -> str:
    for val in values:
        if val is None or isinstance(val, bool):
            continue
        cleaned = str(val).strip()
        if cleaned:
            return cleaned
    return ""


def _build_source_context_tag(source_context: str) -> tuple[str, str]:
    raw_ctx = str(source_context or "").strip()
    if not raw_ctx:
        return "", ""
    parsed = urlparse(raw_ctx)
    if parsed.scheme and parsed.netloc:
        canon_ctx = canonicalize_url(raw_ctx)
        host_slug = _normalize_id_namespace(parsed.hostname or parsed.netloc, "url")[:32]
        ctx_hash = hashlib.sha256(canon_ctx.encode("utf-8")).hexdigest()[:8]
        return canon_ctx, f"{host_slug}-{ctx_hash}"
    norm_ctx = _normalize_id_component(raw_ctx)
    ctx_slug = _normalize_id_namespace(norm_ctx, "ctx")[:32]
    ctx_hash = hashlib.sha256(norm_ctx.encode("utf-8")).hexdigest()[:8]
    return norm_ctx, f"{ctx_slug}-{ctx_hash}"


def _strip_matching_namespace_prefix(raw_id: str, ns: str, ctx_tag: str = "") -> str:
    candidate = raw_id
    if ":" in candidate:
        head, tail = candidate.split(":", 1)
        if tail.strip() and _normalize_id_namespace(head, "") == ns:
            candidate = tail.strip()
    if ctx_tag and ":" in candidate:
        head, tail = candidate.split(":", 1)
        if tail.strip() and head.strip().lower() == ctx_tag.lower():
            candidate = tail.strip()
    return candidate


def _build_import_external_id(
    *,
    source: str,
    default_namespace: str,
    supplied_id: Any = None,
    source_context: str = "",
    company: str = "",
    title: str = "",
    location: str = "",
    url: str = "",
    application_url: str = "",
    posted_at: Any = None,
    salary: str = "",
    description: str = "",
) -> tuple[str, IdentityTrust]:
    """Build a scoped import external_id. Always UNTRUSTED because source_context scopes but does not verify authenticity."""
    ns = _normalize_id_namespace(source, default_namespace)
    ctx_norm, ctx_tag = _build_source_context_tag(source_context)
    prefix = f"{ns}:{ctx_tag}" if ctx_tag else ns

    raw_id = _first_non_empty_id(supplied_id)
    if raw_id:
        suffix = _strip_matching_namespace_prefix(raw_id, ns, ctx_tag)
        return f"{prefix}:{suffix}", IdentityTrust.UNTRUSTED

    basis = {
        "namespace": ns,
        "context": ctx_norm,
        "company": _normalize_id_component(company),
        "title": _normalize_id_component(title),
        "location": _normalize_id_component(location),
        "url": canonicalize_url(url),
        "application_url": canonicalize_url(application_url),
        "posted_at": _normalize_id_component(posted_at),
        "salary": _normalize_id_component(salary),
        "description": _normalize_id_component(description),
    }
    digest = hashlib.sha256(
        json.dumps(basis, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:24]
    return f"{prefix}:sha256:{digest}", IdentityTrust.UNTRUSTED


def import_csv(text: str, source_context: str = "") -> list[dict[str, Any]]:
    rows = []
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        company = str(row.get("company") or "")
        title = str(row.get("title") or row.get("role") or "Untitled role")
        location = str(row.get("location") or "")
        description = str(row.get("description") or "")
        url = str(row.get("url") or "")
        application_url = str(row.get("application_url") or url)
        source = str(row.get("source") or "").strip() or "csv"
        posted_at = row.get("posted_at") or None
        salary = str(row.get("salary") or "")
        dedup_key = generate_dedup_key(company, title, location, description)
        external_id, id_trust = _build_import_external_id(
            source=source,
            default_namespace="csv",
            supplied_id=row.get("external_id"),
            source_context=source_context,
            company=company,
            title=title,
            location=location,
            url=url,
            application_url=application_url,
            posted_at=posted_at,
            salary=salary,
            description=description,
        )

        rows.append({
            "external_id": external_id,
            EXTERNAL_ID_TRUST_KEY: id_trust.value,
            "dedup_key": dedup_key,
            "title": title,
            "company": company,
            "location": location,
            "work_mode": str(row.get("work_mode") or "any"),
            "employment_type": str(row.get("employment_type") or "full-time"),
            "url": url,
            "application_url": application_url,
            "source": source,
            "posted_at": posted_at,
            "experience_text": str(row.get("experience_text") or ""),
            "description": description,
            "salary": salary,
            "raw": row,
        })
    return rows


def import_json(text: str, source_context: str = "") -> list[dict[str, Any]]:
    data = json.loads(text)
    if isinstance(data, dict):
        data = data.get("jobs", [data])
    if not isinstance(data, list):
        raise ValueError("JSON must contain a list or an object with a 'jobs' list.")
    result = []
    for item in data:
        if not isinstance(item, dict):
            continue
        company = str(item.get("company") or item.get("company_name") or item.get("companyName") or item.get("author") or "")
        title = str(item.get("title") or item.get("role") or item.get("jobTitle") or item.get("position") or "Untitled role")
        location = str(item.get("location") or item.get("jobGeo") or item.get("jobLocation") or "")
        description = str(item.get("description") or item.get("job_description") or item.get("jobDescription") or item.get("jobExcerpt") or "")
        url = str(item.get("url") or "")
        application_url = str(item.get("application_url") or url)
        source = str(item.get("source") or "").strip() or "json"
        posted_at = item.get("posted_at") or item.get("published_at")
        salary = str(item.get("salary") or "")
        dedup_key = generate_dedup_key(company, title, location, description)
        supplied_id = _first_non_empty_id(item.get("external_id"), item.get("id"))
        external_id, id_trust = _build_import_external_id(
            source=source,
            default_namespace="json",
            supplied_id=supplied_id,
            source_context=source_context,
            company=company,
            title=title,
            location=location,
            url=url,
            application_url=application_url,
            posted_at=posted_at,
            salary=salary,
            description=description,
        )

        result.append({
            "external_id": external_id,
            EXTERNAL_ID_TRUST_KEY: id_trust.value,
            "dedup_key": dedup_key,
            "title": title,
            "company": company,
            "location": location,
            "work_mode": str(item.get("work_mode") or "any"),
            "employment_type": str(item.get("employment_type") or "full-time"),
            "url": url,
            "application_url": application_url,
            "source": source,
            "posted_at": posted_at,
            "experience_text": str(item.get("experience_text") or ""),
            "description": description,
            "salary": salary,
            "availability_status": str(item.get("availability_status") or ""),
            "closed_reason": str(item.get("closed_reason") or ""),
            "raw": item,
        })
    return result


def import_rss_url(url: str) -> list[dict[str, Any]]:
    response = httpx.get(url, timeout=15.0, follow_redirects=True)
    response.raise_for_status()
    root = ET.fromstring(response.text)
    jobs = []
    entries = list(root.findall(".//item"))
    if not entries:
        atom_ns = {"a": "http://www.w3.org/2005/Atom"}
        entries = list(root.findall(".//a:entry", atom_ns))
    for entry in entries:
        def child_text(names: tuple[str, ...]) -> str:
            for name in names:
                node = entry.find(name)
                if node is not None and node.text:
                    return node.text.strip()
            return ""

        title = child_text(("title", "{http://www.w3.org/2005/Atom}title")) or "Untitled role"
        description = child_text(("description", "summary", "content", "{http://www.w3.org/2005/Atom}summary", "{http://www.w3.org/2005/Atom}content"))
        link = child_text(("link",))
        atom_link = entry.find("{http://www.w3.org/2005/Atom}link")
        if atom_link is not None:
            link = atom_link.attrib.get("href", link)
        published = child_text(("pubDate", "published", "updated", "{http://www.w3.org/2005/Atom}published", "{http://www.w3.org/2005/Atom}updated"))
        supplied_id = child_text(("guid", "id", "{http://www.w3.org/2005/Atom}id"))
        company = child_text(("author", "{http://www.w3.org/2005/Atom}name"))
        dedup_key = generate_dedup_key(company, title, "", description)
        external_id, id_trust = _build_import_external_id(
            source="rss",
            default_namespace="rss",
            supplied_id=supplied_id,
            source_context=url,
            company=company,
            title=title,
            location="",
            url=link,
            application_url=link,
            posted_at=published,
            salary="",
            description=description,
        )

        jobs.append({
            "external_id": external_id,
            EXTERNAL_ID_TRUST_KEY: id_trust.value,
            "dedup_key": dedup_key,
            "title": title,
            "company": company,
            "location": "",
            "work_mode": "any",
            "employment_type": "full-time",
            "url": link,
            "application_url": link,
            "source": "rss",
            "posted_at": published,
            "experience_text": "",
            "description": description,
            "salary": "",
            "raw": {},
        })
    return jobs


def import_json_url(url: str, timeout: float = 15.0) -> list[dict[str, Any]]:
    response = httpx.get(url, timeout=timeout, follow_redirects=True)
    response.raise_for_status()
    return import_json(response.text, source_context=url)


_JD_SECTION_HEADER_RE = re.compile(
    r"^(?:job\s+)?(?:description|about\s+(?:the\s+(?:role|team|job|company)|us)|"
    r"(?:key\s+(?:job\s+)?)?responsibilities|what\s+you(?:'ll|\s+will)\s+do|"
    r"basic\s+qualifications?|minimum\s+qualifications?|required\s+qualifications?|"
    r"requirements?|preferred\s+qualifications?|nice\s+to\s+have|bonus(?:\s+points?)?|"
    r"what\s+you\s+bring|qualifications?|who\s+you\s+are)\s*:?$",
    re.IGNORECASE,
)
_QUAL_PROSE_HINT_RE = re.compile(
    r"(?:of\s+(?:non-internship\s+)?(?:professional\s+|relevant\s+|hands-on\s+)?(?:experience|software|development|design)|"
    r"non-internship|life\s*cycle|lifecycle|programming\s+language|design\s+or\s+architecture|"
    r"bachelor'?s?|master'?s?|degree\s+in|hands-on\s+experience|proven\s+experience|"
    r"coding\s+standards|code\s+reviews|source\s+control|build\s+processes)",
    re.IGNORECASE,
)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")
_UI_ACTION_LINE_RE = re.compile(
    r"^(?:view\s+submitted\s+application|apply\s+now|save\s+job|share\s+job|back\s+to\s+jobs|print|report\s+job)\s*$",
    re.IGNORECASE,
)
_POSTED_DATE_RE = re.compile(
    r"^\s*posted\s*(?:on\s*)?:?\s*([A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{4}|\d{4}-\d{2}-\d{2})\s*$",
    re.IGNORECASE,
)
_JOB_ID_RE = re.compile(r"^\s*(?:job\s+|req(?:uisition)?\s+)?id\s*[:#]\s*([A-Za-z0-9_-]{3,})\s*$", re.IGNORECASE)
_EMP_TYPE_RE = re.compile(r"^\s*(full[\s-]?time|part[\s-]?time|contract(?:or)?|intern(?:ship)?|temporary)\s*$", re.IGNORECASE)
_LOC_LINE_RE = re.compile(
    r"(?:bengaluru|bangalore|hyderabad|pune|mumbai|delhi|new\s+delhi|noida|gurgaon|gurugram|"
    r"chennai|kolkata|ahmedabad|kochi|jaipur|indore|coimbatore|remote|hybrid|\bIND\b|\bIndia\b)",
    re.IGNORECASE,
)


def _is_short_exp_badge(line: str, exp_anchor_re: re.Pattern[str]) -> bool:
    """True for short search-card experience badges like '2-5 Yrs' or '4-8 YrsNot DisclosedBengaluru', false for JD bullet sentences."""
    clean = line.strip()
    if not clean or len(clean) > 75:
        return False
    if _QUAL_PROSE_HINT_RE.search(clean):
        return False
    if clean.endswith(".") and len(clean.split()) > 6:
        return False
    return bool(exp_anchor_re.search(clean))


def _looks_like_single_job_jd(raw_lines: list[str], full_text: str, exp_anchor_re: re.Pattern[str]) -> bool:
    section_hits = sum(1 for ln in raw_lines if _JD_SECTION_HEADER_RE.match(ln.strip()))
    if section_hits >= 2:
        return True
    has_job_id = any(_JOB_ID_RE.match(ln.strip()) for ln in raw_lines)
    short_badges = [ln for ln in raw_lines if _is_short_exp_badge(ln, exp_anchor_re)]
    if has_job_id and len(short_badges) <= 1 and len(full_text) >= 200:
        return True
    all_exp_lines = [ln for ln in raw_lines if exp_anchor_re.search(ln)]
    if all_exp_lines and not short_badges and len(full_text) >= 200:
        return True
    # Long prose containing "Description" / "Key job responsibilities" without multiple card badges
    if section_hits >= 1 and len(short_badges) <= 1 and len(full_text) >= 350:
        return True
    return False


def _parse_posted_date_iso(raw_date: str) -> str | None:
    clean = re.sub(r"\s+", " ", (raw_date or "").strip().replace(".", ""))
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(clean, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return clean or None


def _infer_company_and_source(text: str, default_source: str, extracted_urls: list[str]) -> tuple[str, str]:
    company = ""
    source = default_source

    # Explicit "Company: ..." line
    m_comp = re.search(r"(?im)^\s*company\s*[:\-]\s*([^\n]{2,80})$", text)
    if m_comp:
        company = m_comp.group(1).strip()

    # Infer from URL hostname
    for u in extracted_urls:
        host = (urlparse(u).hostname or "").lower()
        if "amazon.work" in host or "amazon.jobs" in host:
            return company or "Amazon", "company_careers"
        if "greenhouse.io" in host or "lever.co" in host or "ashbyhq.com" in host or "myworkdayjobs.com" in host:
            return company, "company_careers"
        if "linkedin.com" in host:
            source = "linkedin"
        elif "naukri.com" in host:
            source = "naukri"
        elif "indeed." in host:
            source = "indeed"
        elif "instahyre.com" in host:
            source = "instahyre"

    if not company:
        for pat in (
            r"\benable\s+([A-Z][A-Za-z0-9&.\-]{1,40})'s\b",
            r"\bjoin\s+([A-Z][A-Za-z0-9&.\-]{1,40})\b",
            r"\b(?:at|with)\s+(Amazon|Google|Microsoft|Meta|Apple|Netflix|Stripe|Razorpay|Flipkart|Swiggy|Zomato|Uber|Atlassian|Salesforce|Adobe|Oracle|Cisco|Intuit|PayPal|Walmart|Visa|Goldman Sachs|JPMorgan|UKG|PhonePe|Meesho|Cred)\b",
        ):
            m = re.search(pat, text)
            if m:
                company = m.group(1).strip()
                break

    if not company and re.search(r"\bamazon\b", text, re.IGNORECASE) and re.search(r"\bgref|atoz\.amazon|earth.?s best\b", text, re.IGNORECASE):
        company = "Amazon"
        if source == "naukri":
            source = "company_careers"

    return company, source


def _parse_single_full_jd(text: str, default_source: str, is_noise: Any) -> dict[str, Any]:
    raw_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    extracted_urls: list[str] = []
    job_url = ""
    posted_at: str | None = None
    external_job_id = ""
    employment_type = "full-time"
    location = ""
    work_mode = "any"
    header_candidates: list[str] = []
    body_lines: list[str] = []
    in_body = False

    for line in raw_lines:
        # Handle markdown links like "[View submitted application](https://atoz.amazon.work/en-us/jobs/applications)"
        md_matches = _MD_LINK_RE.findall(line)
        if md_matches:
            for label, href in md_matches:
                extracted_urls.append(href)
                if not job_url and not re.search(r"/applications?/?$", href, re.IGNORECASE):
                    job_url = href
            stripped_line = _MD_LINK_RE.sub(r"\1", line).strip()
            if _UI_ACTION_LINE_RE.match(stripped_line):
                continue
            line = stripped_line
        elif line.startswith(("http://", "https://")):
            extracted_urls.append(line)
            if not job_url and not re.search(r"/applications?/?$", line, re.IGNORECASE):
                job_url = line
            continue

        if _UI_ACTION_LINE_RE.match(line):
            continue

        if not in_body:
            if _JD_SECTION_HEADER_RE.match(line):
                in_body = True
                body_lines.append(line)
                continue
            m_posted = _POSTED_DATE_RE.match(line)
            if m_posted:
                posted_at = _parse_posted_date_iso(m_posted.group(1))
                continue
            m_jid = _JOB_ID_RE.match(line)
            if m_jid:
                external_job_id = m_jid.group(1).strip()
                continue
            m_emp = _EMP_TYPE_RE.match(line)
            if m_emp:
                employment_type = m_emp.group(1).lower().replace(" ", "-")
                continue
            m_loc = re.match(r"^\s*location\s*[:\-]\s*(.+)$", line, re.IGNORECASE)
            if m_loc:
                location = m_loc.group(1).strip()
                continue
            if not location and len(line) <= 80 and _LOC_LINE_RE.search(line) and header_candidates:
                location = line
                continue
            if re.match(r"^\s*company\s*[:\-]", line, re.IGNORECASE):
                continue
            if not is_noise(line):
                header_candidates.append(line)
        else:
            body_lines.append(line)

    # Also capture bare URLs inside text for company/source inference
    for bare_url in re.findall(r"https?://[^\s)\]>]+", text):
        if bare_url not in extracted_urls:
            extracted_urls.append(bare_url)

    title = header_candidates[0] if header_candidates else "Imported Role"
    company, source = _infer_company_and_source(text, default_source, extracted_urls)
    if not company and len(header_candidates) >= 2 and len(header_candidates[1]) <= 60:
        company = header_candidates[1]
    if not company:
        # Check "Title, Company ..." edge? Avoid guessing aggressively
        company = "Unknown Company"

    description = "\n".join(body_lines).strip() if body_lines else "\n".join(header_candidates[1:]).strip() or text
    exp_req = extract_experience_requirement(description)
    if exp_req is None and header_candidates:
        exp_req = extract_experience_requirement("\n".join(header_candidates))
    experience_text = format_experience_requirement(exp_req)
    salary = extract_stated_salary(description)
    skills = extract_skills(f"{title} {description}")

    low_desc = f"{title} {location} {description}".lower()
    if "remote" in location.lower():
        work_mode = "remote"
    elif "hybrid" in low_desc:
        work_mode = "hybrid"

    ext_id = _build_parser_sha256_id(
        source,
        company=company,
        title=title,
        location=location,
        url=job_url,
        application_url=job_url,
        posted_at=posted_at,
        salary=salary,
        description=description,
        supplied_id=external_job_id,
    )

    return {
        "external_id": ext_id,
        EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value,
        "dedup_key": generate_dedup_key(company, title, location, description),
        "canonical_key": generate_canonical_job_key(company, title, location, job_url),
        "title": title,
        "company": company,
        "location": location,
        "work_mode": work_mode,
        "employment_type": employment_type,
        "url": job_url,
        "application_url": job_url,
        "source": source,
        "posted_at": posted_at,
        "experience_text": experience_text,
        "description": description,
        "salary": salary,
        "skills": skills,
        "raw": {"browser_import": True, "import_method": "browser_paste", "manual_paste": True},
    }


def parse_browser_page_content(content: str, default_source: str = "naukri") -> list[dict[str, Any]]:
    """
    Parses pasted content from a user-controlled browser session (Naukri, Indeed, or general search).
    Supports:
    1. JSON array/object of jobs.
    2. HTML markup copied from browser search results (extracts job tuples: title, company, location, URL, snippet/description).
    3. Anchor-based text stream parser scanning for experience patterns (handling missing spaces like `4-8 YrsNot DisclosedBengaluru` and filtering sidebar noise like `Chargebee logo`, `Filter jobs by`, `Not Useful`, `Neutral`, ratings, and footer buttons).
    4. Multi-line plain text listings (Title \n Company \n Location \n Description).
    5. Single job fallback with intelligent title/company detection.
    """
    text = (content or "").strip()
    if not text:
        return []

    noise_patterns = [
        r'^\s*filter jobs', r'^\s*showing \d+', r'^\s*top companies', r'^\s*sponsored\b',
        r'^\s*posted\b', r'^\s*save\b', r'^\s*apply\b', r'^\s*not useful\b', r'^\s*neutral\b',
        r'^\s*send me jobs', r'^\s*similar jobs', r'^\s*jobs in\b', r'logo\s*$', r'^\s*reviews\b',
        r'^\s*featured\b', r'^\s*hot job\b', r'^\s*urgent\b'
    ]

    def is_noise(line: str) -> bool:
        lower = line.strip().lower()
        if not lower or len(lower) < 2:
            return True
        return any(re.search(pat, lower) for pat in noise_patterns)

    # 1. Try JSON
    if text.startswith("[") or text.startswith("{"):
        try:
            return import_json(text)
        except Exception:
            pass

    # 2. Try HTML parse
    if "<html" in text.lower() or "<div" in text.lower() or "<article" in text.lower() or "<section" in text.lower():
        try:
            from lxml import html
            tree = html.fromstring(text)
            extracted = []

            # Naukri search result containers (expanded for current and legacy Naukri DOMs)
            naukri_cards = tree.xpath(
                '//div[contains(@class, "cust-job-tuple")] | '
                '//div[contains(@class, "srp-jobtuple-wrapper")] | '
                '//div[@data-job-id] | '
                '//article[contains(@class, "jobTuple")] | '
                '//div[contains(@class, "jobTuple")] | '
                '//div[contains(@class, "styles_job-tuple-wrapper")]'
            )
            if naukri_cards:
                for idx, card in enumerate(naukri_cards, 1):
                    t_node = (
                        card.xpath('.//a[contains(@class, "title")]') or
                        card.xpath('.//a[contains(@class, "job-title")]') or
                        card.xpath('.//h2[contains(@class, "title")]//a') or
                        card.xpath('.//a[@data-plugin-item="title"]')
                    )
                    title = t_node[0].text_content().strip() if t_node else ""
                    if not title or is_noise(title):
                        continue
                    url = t_node[0].attrib.get("href", "") if t_node else ""
                    
                    c_node = (
                        card.xpath('.//a[contains(@class, "comp-name")]') or
                        card.xpath('.//a[contains(@class, "companyInfo")]') or
                        card.xpath('.//span[contains(@class, "comp-name")]') or
                        card.xpath('.//a[contains(@class, "company-name")]')
                    )
                    company = c_node[0].text_content().strip() if c_node else ""
                    if is_noise(company):
                        company = ""
                    
                    l_node = (
                        card.xpath('.//span[contains(@class, "loc-wrap")]') or
                        card.xpath('.//span[contains(@class, "locWdth")]') or
                        card.xpath('.//li[contains(@class, "location")]') or
                        card.xpath('.//span[contains(@class, "location")]')
                    )
                    location = l_node[0].text_content().strip() if l_node else ""
                    
                    exp_node = (
                        card.xpath('.//span[contains(@class, "exp-wrap")]') or
                        card.xpath('.//span[contains(@class, "expwdth")]') or
                        card.xpath('.//li[contains(@class, "experience")]') or
                        card.xpath('.//span[contains(@class, "experience")]')
                    )
                    exp_raw = exp_node[0].text_content().strip() if exp_node else ""
                    exp_text = format_experience_requirement(extract_experience_requirement(exp_raw)) or exp_raw

                    sal_node = (
                        card.xpath('.//span[contains(@class, "sal-wrap")]') or
                        card.xpath('.//li[contains(@class, "salary")]') or
                        card.xpath('.//span[contains(@class, "salary")]')
                    )
                    salary = sal_node[0].text_content().strip() if sal_node else ""
                    
                    d_node = (
                        card.xpath('.//div[contains(@class, "row5")]') or
                        card.xpath('.//div[contains(@class, "job-desc")]') or
                        card.xpath('.//div[contains(@class, "job-description")]')
                    )
                    tags_nodes = card.xpath('.//ul[contains(@class, "tags")]//li | .//ul[contains(@class, "tags-gt")]//li')
                    tags_text = ", ".join(t.text_content().strip() for t in tags_nodes if t.text_content().strip())
                    
                    desc_body = d_node[0].text_content().strip() if d_node else ""
                    desc = f"{title} at {company} in {location}. Experience required: {exp_text}. Salary: {salary}. {desc_body}. Skills: {tags_text}".strip()
                    
                    dedup_key = generate_dedup_key(company, title, location, desc)
                    canonical_key = generate_canonical_job_key(company, title, location, url)
                    ext_id = _build_parser_sha256_id(
                        "naukri",
                        company=company,
                        title=title,
                        location=location,
                        url=url,
                        application_url=url,
                        salary=salary,
                        description=desc,
                    )
                    extracted.append({
                        "external_id": ext_id,
                        EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value,
                        "dedup_key": dedup_key,
                        "canonical_key": canonical_key,
                        "title": title,
                        "company": company,
                        "location": location,
                        "work_mode": "any",
                        "employment_type": "full-time",
                        "url": url,
                        "application_url": url,
                        "source": "naukri",
                        "experience_text": exp_text,
                        "description": desc,
                        "salary": salary,
                        "raw": {"browser_import": True, "import_method": "browser_paste"},
                    })
                if extracted:
                    return extracted

            # Indeed search result containers
            indeed_cards = tree.xpath('//div[contains(@class, "job_seen_beacon")] | //div[contains(@class, "jobsearch-SerpJobCard")] | //div[contains(@class, "cardOutline")]')
            if indeed_cards:
                for idx, card in enumerate(indeed_cards, 1):
                    t_node = card.xpath('.//h2[contains(@class, "jobTitle")]//span') or card.xpath('.//a[contains(@class, "jcs-JobTitle")]')
                    title = t_node[0].text_content().strip() if t_node else "Untitled role"
                    if is_noise(title):
                        continue
                    
                    link_node = card.xpath('.//a[contains(@class, "jcs-JobTitle")]') or card.xpath('.//h2//a')
                    url = link_node[0].attrib.get("href", "") if link_node else ""
                    if url.startswith("/"):
                        url = f"https://www.indeed.com{url}"
                        
                    c_node = card.xpath('.//span[contains(@class, "companyName")]') or card.xpath('.//span[@data-testid="company-name"]')
                    company = c_node[0].text_content().strip() if c_node else ""
                    
                    l_node = card.xpath('.//div[contains(@class, "companyLocation")]') or card.xpath('.//div[@data-testid="text-location"]')
                    location = l_node[0].text_content().strip() if l_node else ""
                    
                    snip_node = card.xpath('.//div[contains(@class, "job-snippet")]') or card.xpath('.//ul[contains(@class, "job-snippet")]')
                    desc = snip_node[0].text_content().strip() if snip_node else f"{title} at {company} in {location}"
                    exp_text = format_experience_requirement(extract_experience_requirement(f"{title}\n{desc}"))
                    salary = extract_stated_salary(desc)
                    
                    dedup_key = generate_dedup_key(company, title, location, desc)
                    canonical_key = generate_canonical_job_key(company, title, location, url)
                    ext_id = _build_parser_sha256_id(
                        "indeed",
                        company=company,
                        title=title,
                        location=location,
                        url=url,
                        application_url=url,
                        salary=salary,
                        description=desc,
                    )
                    extracted.append({
                        "external_id": ext_id,
                        EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value,
                        "dedup_key": dedup_key,
                        "canonical_key": canonical_key,
                        "title": title,
                        "company": company,
                        "location": location,
                        "work_mode": "any",
                        "employment_type": "full-time",
                        "url": url,
                        "application_url": url,
                        "source": "indeed",
                        "experience_text": exp_text,
                        "description": desc,
                        "salary": salary,
                        "raw": {"browser_import": True, "import_method": "browser_paste"},
                    })
                if extracted:
                    return extracted
        except Exception:
            pass

    # 3. Detect single full job-description pastes (e.g. Amazon A to Z, Greenhouse, Workday, LinkedIn single role)
    # BEFORE running the multi-card anchor splitter, so qualification bullets ("3+ years...", "2+ years...")
    # are never split into separate fake job records.
    raw_lines = [l.strip() for l in text.split("\n") if l.strip()]
    exp_anchor_re = re.compile(
        r'(\d{1,2}(?:\.\d+)?\s*(?:[-–—]\s*\d{1,2}(?:\.\d+)?|to\s*\d{1,2}(?:\.\d+)?)?\s*\+?\s*(?:yrs?|yr\.?|years?|yoe|y(?![a-z0-9])))(?=[A-Z\s\W\d]|$)',
        re.IGNORECASE,
    )
    if _looks_like_single_job_jd(raw_lines, text, exp_anchor_re):
        return [_parse_single_full_jd(text, default_source, is_noise)]

    # 4. Anchor-Based Text Stream Parser (for multi-job search result cards)
    # Only short card-badge experience markers (e.g. "2-5 Yrs", "4-8 YrsNot DisclosedBengaluru") anchor cards.
    exp_indices = [i for i, line in enumerate(raw_lines) if _is_short_exp_badge(line, exp_anchor_re)]

    if exp_indices:
        jobs_meta = []
        for k, exp_idx in enumerate(exp_indices):
            cand_lines: list[tuple[int, str]] = []
            min_limit = exp_indices[k - 1] + 1 if k > 0 else 0
            for i in range(exp_idx - 1, min_limit - 1, -1):
                line = raw_lines[i]
                # Skip rating / review counters (e.g. "4.1 (340 Reviews)", "3.8★", "4.0")
                if re.match(r'^\d(?:\.\d)?\s*(?:\([^\)]*\)|\★|\*|\bReviews\b)?$', line, re.IGNORECASE):
                    continue
                if is_noise(line):
                    continue
                cand_lines.append((i, line))
                if len(cand_lines) >= 2:
                    break

            cand_lines.reverse()
            title = cand_lines[0][1] if len(cand_lines) > 0 else "Untitled Role"
            company = cand_lines[1][1] if len(cand_lines) > 1 else ""
            start_idx = cand_lines[0][0] if cand_lines else exp_idx

            # Extract experience snippet and normalize losslessly (e.g. '8-12 Yrs' -> '8-12 years')
            exp_match = exp_anchor_re.search(raw_lines[exp_idx])
            raw_exp_text = exp_match.group(0).strip() if exp_match else raw_lines[exp_idx]
            exp_text = format_experience_requirement(extract_experience_requirement(raw_exp_text)) or raw_exp_text

            jobs_meta.append({
                "k": k,
                "title": title,
                "company": company,
                "exp_idx": exp_idx,
                "start_idx": start_idx,
                "exp_text": exp_text,
            })

        extracted_stream = []
        for k, jm in enumerate(jobs_meta):
            exp_idx = jm["exp_idx"]
            end_idx = jobs_meta[k + 1]["start_idx"] if k + 1 < len(jobs_meta) else len(raw_lines)
            
            # Lines following the experience anchor for this card
            exp_line = raw_lines[exp_idx]
            forward_lines = [raw_lines[i] for i in range(exp_idx + 1, end_idx) if not is_noise(raw_lines[i])]

            salary = ""
            location = ""
            desc_lines: list[str] = []

            # Check if salary or location were squished directly onto the experience line (e.g. 4-8 YrsNot DisclosedBengaluru)
            exp_m = exp_anchor_re.search(exp_line)
            if exp_m:
                remainder = exp_line[exp_m.end():].strip()
                if remainder:
                    sal_m = re.search(r'(Not Disclosed|(?:₹|Rs\.?|INR|\$)?\s*\d+(?:\.\d+)?\s*(?:-\s*\d+(?:\.\d+)?)?\s*(?:Lacs?|LPA|Cr|PA)?)', remainder, re.IGNORECASE)
                    if sal_m and sal_m.group(0).strip():
                        salary = sal_m.group(0).strip()
                    loc_m = re.search(r'(Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Delhi|Noida|Gurgaon|Chennai|Kolkata|Remote|Hybrid)', remainder, re.IGNORECASE)
                    if loc_m and loc_m.group(0).strip():
                        location = loc_m.group(0).strip()

            for fl in forward_lines:
                if not salary and re.search(r'(?:₹|Rs\.?|INR|\$|Lacs?|LPA|Cr|PA|per annum|Not Disclosed)', fl, re.IGNORECASE):
                    salary = fl
                elif not location and re.search(r'(?:Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Delhi|Noida|Gurgaon|Chennai|Kolkata|Remote|Hybrid|India)', fl, re.IGNORECASE):
                    location = fl
                elif not re.search(r'^\s*(?:just now|\d+\s*(?:days?|hours?|mins?|weeks?|months?)\s*ago)\s*$', fl, re.IGNORECASE):
                    desc_lines.append(fl)

            title = jm["title"]
            company = jm["company"]
            exp_text = jm["exp_text"]
            desc_body = " ".join(desc_lines)
            full_desc = f"{title} at {company}. Experience required: {exp_text}. Location: {location}. Salary: {salary}. Detailed requirements & skills: {desc_body}".strip()

            dedup_key = generate_dedup_key(company, title, location, full_desc)
            canonical_key = generate_canonical_job_key(company, title, location, "")
            ext_id = _build_parser_sha256_id(
                default_source,
                company=company,
                title=title,
                location=location,
                salary=salary,
                description=full_desc,
            )

            extracted_stream.append({
                "external_id": ext_id,
                EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value,
                "dedup_key": dedup_key,
                "canonical_key": canonical_key,
                "title": title,
                "company": company,
                "location": location,
                "work_mode": "any",
                "employment_type": "full-time",
                "url": "",
                "application_url": "",
                "source": default_source,
                "experience_text": exp_text,
                "description": full_desc,
                "salary": salary,
                "raw": {"browser_import": True, "import_method": "browser_paste"},
            })

        if extracted_stream:
            return extracted_stream

    # 4. Delimited Text Parser (for clean multi-block text)
    blocks = [b.strip() for b in text.split("\n\n") if b.strip()]
    if len(blocks) > 1:
        extracted_blocks = []
        for idx, block in enumerate(blocks, 1):
            lines = [line.strip() for line in block.split("\n") if line.strip() and not is_noise(line)]
            if not lines:
                continue
            title = lines[0]
            company = lines[1] if len(lines) > 1 else ""
            location = lines[2] if len(lines) > 2 else ""
            desc = "\n".join(lines[3:]) if len(lines) > 3 else f"{title} at {company} in {location}"
            exp_text = format_experience_requirement(extract_experience_requirement(block))
            salary = extract_stated_salary(block)
            url = ""
            for line in lines:
                if line.startswith("http://") or line.startswith("https://"):
                    url = line
                    break

            dedup_key = generate_dedup_key(company, title, location, desc)
            canonical_key = generate_canonical_job_key(company, title, location, url)
            ext_id = _build_parser_sha256_id(
                default_source,
                company=company,
                title=title,
                location=location,
                url=url,
                application_url=url,
                salary=salary,
                description=desc,
            )
            extracted_blocks.append({
                "external_id": ext_id,
                EXTERNAL_ID_TRUST_KEY: IdentityTrust.UNTRUSTED.value,
                "dedup_key": dedup_key,
                "canonical_key": canonical_key,
                "title": title,
                "company": company,
                "location": location,
                "work_mode": "any",
                "employment_type": "full-time",
                "url": url,
                "application_url": url,
                "source": default_source,
                "experience_text": exp_text,
                "description": desc,
                "salary": salary,
                "raw": {"browser_import": True, "import_method": "browser_paste"},
            })
        if extracted_blocks:
            return extracted_blocks

    # 5. Single Job Fallback (also used for multi-paragraph single JDs without multiple card headers)
    return [_parse_single_full_jd(text, default_source, is_noise)]
