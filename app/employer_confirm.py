"""Zero-token employer ATS confirmation, vendor detection, and channel attribution.

Mirrors career-ops/confirm-at-employer.mjs + agents rules for Indian & global boards:
- Resolves aggregator listings (LinkedIn, Naukri, Shine, Instahyre, Cutshort, etc.)
  to canonical direct employer ATS URLs (Greenhouse, Lever, Ashby, Workday, Darwinbox, Keka).
- Identifies ATS vendor monocultures and discovery channels (`Direct Employer ATS` vs
  `Aggregator Board` vs `Staffing / Agency`).
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

_AGGREGATOR_DOMAINS = (
    "linkedin.com",
    "naukri.com",
    "indeed.com",
    "indeed.co.in",
    "shine.com",
    "instahyre.com",
    "cutshort.io",
    "hirist.tech",
    "foundit.in",
    "monsterindia.com",
    "wellfound.com",
    "angel.co",
    "freshersworld.com",
    "ambitionbox.com",
    "timesjobs.com",
    "talent500.co",
    "internshala.com",
    "jooble.org",
    "glassdoor.com",
    "glassdoor.co.in",
    "ziprecruiter.com",
    "builtin.com",
    "arbeitnow.com",
    "remoteok.com",
)

_AGENCY_KEYWORDS_RE = re.compile(
    r"\b(?:staffing|manpower|consultanc(?:y|ies)|recruitment\s+agency|placement\s+(?:agency|partner|services)|executive\s+search|hiring\s+partner|client\s+of\s+)\b",
    re.IGNORECASE,
)

_ATS_ORIGIN_RE = re.compile(
    r"https?://(?:"
    r"(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/[A-Za-z0-9_.-]+(?:/jobs/[A-Za-z0-9_.-]+)?"
    r"|jobs(?:\.eu)?\.lever\.co/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9-]+)?"
    r"|jobs\.ashbyhq\.com/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9-]+)?"
    r"|[A-Za-z0-9_-]+\.wd\d+\.myworkdayjobs\.com/[^\s\"'<>]+"
    r"|(?:careers|jobs)\.smartrecruiters\.com/[A-Za-z0-9_.-]+(?:/[^\s\"'<>]+)?"
    r"|apply\.workable\.com/[A-Za-z0-9_.-]+(?:/j/[A-Za-z0-9]+)?"
    r"|[A-Za-z0-9-]+\.darwinbox\.(?:in|com)/[^\s\"'<>]+"
    r"|[A-Za-z0-9-]+\.keka\.com/careers(?:/jobdetails/[A-Za-z0-9-]+)?"
    r")",
    re.IGNORECASE,
)

_LEGAL_SUFFIX_RE = re.compile(
    r"(?:[\s,]+(?:pvt\.?\s*ltd\.?|private\s+limited|limited|ltd\.?|inc\.?|llc|llp|corp\.?|corporation|gmbh|ag|se|bv|technologies|solutions|systems|services|india))+\s*$",
    re.IGNORECASE,
)

_STOP_WORDS = {"and", "or", "for", "the", "a", "an", "in", "of", "at", "with", "to"}


def detect_ats_vendor(url: str = "", source: str = "") -> str:
    """Classify the canonical ATS vendor or job board from a URL or source identifier."""
    raw = (url or "").strip().lower()
    if raw:
        try:
            host = (urlparse(raw).hostname or "").lower()
        except Exception:
            host = ""
        if "greenhouse.io" in host:
            return "Greenhouse"
        if "lever.co" in host:
            return "Lever"
        if "ashbyhq.com" in host:
            return "Ashby"
        if "myworkdayjobs.com" in host or "workday" in host:
            return "Workday"
        if "smartrecruiters.com" in host:
            return "SmartRecruiters"
        if "workable.com" in host:
            return "Workable"
        if "darwinbox." in host:
            return "Darwinbox"
        if "keka.com" in host:
            return "Keka"
        if "bamboohr.com" in host:
            return "BambooHR"
        if "teamtailor.com" in host:
            return "Teamtailor"
        if "linkedin.com" in host:
            return "LinkedIn"
        if "naukri.com" in host:
            return "Naukri"
        if "indeed." in host:
            return "Indeed"
        if "instahyre.com" in host:
            return "Instahyre"
        if "cutshort.io" in host:
            return "Cutshort"
        if "hirist." in host:
            return "Hirist"
        if "shine.com" in host:
            return "Shine"
        if "wellfound.com" in host:
            return "Wellfound"
        if "foundit.in" in host:
            return "Foundit"
        if "freshersworld.com" in host:
            return "Freshersworld"

    src = (source or "").strip().lower()
    mapping = {
        "company_careers": "Direct ATS",
        "linkedin": "LinkedIn",
        "naukri": "Naukri",
        "indeed": "Indeed",
        "instahyre": "Instahyre",
        "cutshort": "Cutshort",
        "hirist": "Hirist",
        "shine": "Shine",
        "foundit": "Foundit",
        "wellfound": "Wellfound",
        "freshersworld": "Freshersworld",
        "timesjobs": "TimesJobs",
        "ambitionbox": "AmbitionBox",
        "feeds": "RSS/JSON Feed",
        "search_discovery": "Web Discovery",
        "manual": "Manual / Corporate",
    }
    return mapping.get(src, "Direct / Other")


def is_aggregator_url(url: str) -> bool:
    """Return True if URL belongs to a third-party job board/aggregator."""
    if not url:
        return False
    try:
        host = (urlparse(url.strip()).hostname or "").lower()
    except Exception:
        return False
    if not host:
        return False
    return any(host == d or host.endswith(f".{d}") for d in _AGGREGATOR_DOMAINS)


def detect_via_channel(job: dict[str, Any]) -> str:
    """Determine clean acquisition channel (`Direct Employer ATS`, `Aggregator`, `Staffing / Agency`, `Manual`)."""
    url = str(job.get("application_url") or job.get("url") or "").strip()
    source = str(job.get("source") or "").strip().lower()
    desc = str(job.get("description") or "")
    comp = str(job.get("company") or "")

    if _AGENCY_KEYWORDS_RE.search(comp) or _AGENCY_KEYWORDS_RE.search(desc[:800]):
        return "Staffing / Agency"

    vendor = detect_ats_vendor(url, source)
    if vendor in {"Greenhouse", "Lever", "Ashby", "Workday", "SmartRecruiters", "Workable", "Darwinbox", "Keka", "BambooHR", "Teamtailor"}:
        return "Direct Employer ATS"
    if url and not is_aggregator_url(url) and source not in {"feeds", "search_discovery"}:
        if source == "company_careers":
            return "Direct Employer ATS"
    if is_aggregator_url(url) or source in {
        "linkedin", "naukri", "indeed", "shine", "instahyre", "cutshort",
        "hirist", "foundit", "wellfound", "freshersworld", "timesjobs", "ambitionbox", "jooble",
    }:
        return "Aggregator Board"
    if source == "feeds":
        return "Public Feed"
    return "Manual / Direct"


def extract_origin_url(text: str) -> str:
    """Extract an embedded direct employer ATS URL from a job description if present."""
    if not text:
        return ""
    m = _ATS_ORIGIN_RE.search(text)
    if not m:
        return ""
    return m.group(0).rstrip(".,);]")


def company_slugs(company: str) -> list[str]:
    """Generate clean hyphenated and joined ASCII ATS board slugs for an employer name."""
    if not company:
        return []
    base = re.sub(r"\([^)]*\)", " ", company).strip()
    base = _LEGAL_SUFFIX_RE.sub("", base).strip()
    folded = unicodedata.normalize("NFKD", base.replace("ß", "ss")).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", folded.lower()).strip("-")
    joined = slug.replace("-", "")
    out: list[str] = []
    for candidate in (slug, joined):
        if candidate and len(candidate) >= 2 and candidate not in out:
            out.append(candidate)
    return out


def title_tokens(title: str) -> list[str]:
    cleaned = re.sub(r"[^a-z0-9+#]+", " ", (title or "").lower())
    return [t for t in cleaned.split() if t and t not in _STOP_WORDS]


def dice_title_similarity(a: str, b: str) -> float:
    ta = set(title_tokens(a))
    tb = set(title_tokens(b))
    if not ta or not tb:
        return 0.0
    if ta == tb:
        return 1.0
    return (2.0 * len(ta & tb)) / (len(ta) + len(tb))


def _default_http_get(url: str, timeout: float = 4.0) -> tuple[int, Any]:
    resp = httpx.get(url, timeout=timeout, follow_redirects=True)
    data = None
    if resp.status_code == 200:
        try:
            data = resp.json()
        except Exception:
            data = None
    return resp.status_code, data


def _extract_board_jobs(board_url: str, http_get: Callable[[str], tuple[int, Any]]) -> tuple[str, list[dict[str, str]] | None]:
    """Query public Greenhouse/Lever/Ashby board JSON without LLM tokens."""
    low = board_url.lower()
    if "greenhouse.io" in low:
        slug = urlparse(board_url).path.strip("/").split("/")[-1]
        status, payload = http_get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
        if status == 200 and isinstance(payload, dict) and isinstance(payload.get("jobs"), list):
            return "Greenhouse", [
                {"title": str(j.get("title") or ""), "url": str(j.get("absolute_url") or "")}
                for j in payload["jobs"]
                if j.get("title")
            ]
        return "Greenhouse", None
    if "lever.co" in low:
        slug = urlparse(board_url).path.strip("/").split("/")[0]
        status, payload = http_get(f"https://api.lever.co/v0/postings/{slug}")
        if status == 200 and isinstance(payload, list):
            return "Lever", [
                {"title": str(j.get("text") or ""), "url": str(j.get("hostedUrl") or "")}
                for j in payload
                if j.get("text")
            ]
        return "Lever", None
    if "ashbyhq.com" in low:
        slug = urlparse(board_url).path.strip("/").split("/")[0]
        status, payload = http_get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
        if status == 200 and isinstance(payload, dict) and isinstance(payload.get("jobs"), list):
            return "Ashby", [
                {"title": str(j.get("title") or ""), "url": str(j.get("jobUrl") or f"https://jobs.ashbyhq.com/{slug}/{j.get('id')}")}
                for j in payload["jobs"]
                if j.get("title") and j.get("isListed") is not False
            ]
        return "Ashby", None
    return detect_ats_vendor(board_url), None


def confirm_at_employer(
    job: dict[str, Any],
    custom_portals: list[str] | None = None,
    verify_network: bool = True,
    http_get: Callable[[str], tuple[int, Any]] | None = None,
) -> dict[str, Any]:
    """
    Confirm whether an aggregator listing is genuinely open on the employer's own ATS.
    Returns structured resolution info without consuming any LLM tokens.
    """
    url = str(job.get("application_url") or job.get("url") or "").strip()
    company = str(job.get("company") or "").strip()
    title = str(job.get("title") or "").strip()
    description = str(job.get("description") or "")

    vendor = detect_ats_vendor(url, str(job.get("source") or ""))
    via_channel = detect_via_channel(job)

    if url and not is_aggregator_url(url):
        return {
            "verdict": "employer_url",
            "match_type": "direct",
            "employer_url": url,
            "board_url": "",
            "ats_vendor": vendor,
            "via_channel": via_channel,
            "live_status": "open",
            "near_matches": [],
            "evidence": f"Already points to non-aggregator employer URL ({vendor}).",
        }

    origin = extract_origin_url(description)
    if origin and not is_aggregator_url(origin):
        origin_vendor = detect_ats_vendor(origin)
        return {
            "verdict": "found",
            "match_type": "origin",
            "employer_url": origin,
            "board_url": "",
            "ats_vendor": origin_vendor,
            "via_channel": "Direct Employer ATS",
            "live_status": "open",
            "near_matches": [],
            "evidence": f"Direct employer link embedded inside description ({origin_vendor}).",
        }

    if not company or re.match(r"^(?:confidential|undisclosed|unknown|employer)$", company, re.I):
        return {
            "verdict": "unidentified",
            "match_type": "",
            "employer_url": "",
            "board_url": "",
            "ats_vendor": vendor,
            "via_channel": via_channel,
            "live_status": "unknown",
            "near_matches": [],
            "evidence": "Posting hides employer identity; cannot verify against direct ATS.",
        }

    if not verify_network:
        return {
            "verdict": "unverified",
            "match_type": "",
            "employer_url": "",
            "board_url": "",
            "ats_vendor": vendor,
            "via_channel": via_channel,
            "live_status": "unknown",
            "near_matches": [],
            "evidence": "Network ATS probe skipped.",
        }

    getter = http_get or _default_http_get
    slugs = company_slugs(company)
    candidate_boards: list[str] = []
    for portal in (custom_portals or []):
        p_str = str(portal).strip()
        if p_str and any(s in p_str.lower() for s in slugs):
            candidate_boards.append(p_str)
    for slug in slugs[:2]:
        candidate_boards.extend([
            f"https://boards.greenhouse.io/{slug}",
            f"https://jobs.lever.co/{slug}",
            f"https://jobs.ashbyhq.com/{slug}",
        ])

    answered_boards: list[str] = []
    all_rows: list[dict[str, Any]] = []
    for board_url in dict.fromkeys(candidate_boards):
        try:
            b_vendor, rows = _extract_board_jobs(board_url, getter)
        except Exception:
            continue
        if rows is None:
            continue
        answered_boards.append(board_url)
        for r in rows:
            sim = dice_title_similarity(title, r["title"])
            all_rows.append({**r, "board": board_url, "vendor": b_vendor, "similarity": sim})

    if not answered_boards:
        return {
            "verdict": "no_board",
            "match_type": "",
            "employer_url": "",
            "board_url": "",
            "ats_vendor": vendor,
            "via_channel": via_channel,
            "live_status": "unknown",
            "near_matches": [],
            "evidence": f"No public Greenhouse/Lever/Ashby board detected for '{company}'.",
        }

    all_rows.sort(key=lambda x: x["similarity"], reverse=True)
    exact = next((r for r in all_rows if r["similarity"] >= 0.99), None)
    near_list = [r for r in all_rows if r["similarity"] >= 0.8]
    sole_near = near_list[0] if len({ " ".join(title_tokens(r["title"])) for r in near_list }) == 1 and near_list else None
    hit = exact or sole_near
    if hit:
        return {
            "verdict": "found",
            "match_type": "exact" if exact else "near",
            "employer_url": hit["url"],
            "board_url": hit["board"],
            "ats_vendor": hit["vendor"],
            "via_channel": "Direct Employer ATS",
            "live_status": "open",
            "near_matches": [],
            "evidence": f"Confirmed on direct {hit['vendor']} board ({hit['board']}): '{hit['title']}'.",
        }

    top_near = [{"title": r["title"], "url": r["url"]} for r in all_rows[:3]]
    return {
        "verdict": "board_without_role",
        "match_type": "",
        "employer_url": "",
        "board_url": answered_boards[0],
        "ats_vendor": vendor,
        "via_channel": via_channel,
        "live_status": "stale_aggregator_suspect",
        "near_matches": top_near,
        "evidence": f"Employer ATS board ({answered_boards[0]}) lists {len(all_rows)} roles, none matching '{title}'. Aggregator listing may be stale.",
    }
