from __future__ import annotations

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx
from lxml import html

from .linkedin_guard import (
    is_linkedin_in_cooldown,
    is_linkedin_rate_limited,
    is_linkedin_url_or_source,
    linkedin_request_slot,
    record_linkedin_rate_limit,
)

logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

CLOSED_STATUS_VALUES = frozenset({
    "closed",
    "expired",
    "unavailable",
    "inactive",
    "not_accepting",
    "filled",
    "removed",
    "archived",
})

CLOSED_TEXT_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bno longer accepting applications?\b", re.I), "Job is no longer accepting applications."),
    (
        re.compile(r"\bno longer accepting (?:candidates|responses|resumes|submissions|new applicants?)\b", re.I),
        "Job is no longer accepting applications.",
    ),
    (re.compile(r"\bnot accepting (?:any\s+)?(?:more\s+)?applications?\b", re.I), "Job is not accepting applications."),
    (re.compile(r"\bapplications?\s+(?:are|is|have been)\s+closed\b", re.I), "Applications for this job are closed."),
    (re.compile(r"\bclosed\s+(?:for|to)\s+(?:new\s+)?applications?\b", re.I), "Job is closed for applications."),
    (
        re.compile(
            r"\b(?:this\s+)?(?:job|position|role|opening|vacancy|posting|listing)\s+"
            r"(?:is|has been|was)\s+(?:closed|expired|filled|removed|deactivated|archived|unavailable)\b",
            re.I,
        ),
        "Job posting is closed, expired, or filled.",
    ),
    (
        re.compile(
            r"\b(?:this\s+)?(?:job|position|role|opening|vacancy|posting|listing)\s+"
            r"is\s+no\s+longer\s+(?:available|open|active|accepting)\b",
            re.I,
        ),
        "Job posting is no longer available or open.",
    ),
    (re.compile(r"\bthis job is no longer accepting\b", re.I), "Job is no longer accepting applications."),
    (re.compile(r"\bposting\s+(?:is\s+)?closed\b", re.I), "Job posting is closed."),
    (re.compile(r"\bjob\s+(?:has\s+expired|is\s+expired|not\s+found)\b", re.I), "Job has expired or was removed."),
    (re.compile(r"\bexpired\s+job\b", re.I), "Job has expired."),
]

_DUMMY_HOSTS = frozenset({
    "localhost",
    "127.0.0.1",
    "0.0.0.0",
    "example.com",
    "www.example.com",
    "example.org",
    "www.example.org",
    "example.net",
    "www.example.net",
})


def is_test_or_dummy_url(url: str) -> bool:
    """Return True if URL is empty, non-HTTP, or points to a placeholder/test host."""
    if not url or not isinstance(url, str):
        return True
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return True
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return True
    host = (parsed.hostname or "").lower()
    if not host or host in _DUMMY_HOSTS:
        return True
    if host.endswith((".example", ".local", ".test", ".invalid")):
        return True
    return False


_CONDITIONAL_PREFIX_RE = re.compile(r"\b(?:until|unless|once|when|before|if)\s+(?:the\s+|this\s+)?$", re.I)


def detect_unavailable_from_text(text: str) -> tuple[bool, str]:
    """Detect unambiguous closed/expired job phrases in plain or visible text."""
    if not text:
        return False, ""
    for pattern, reason in CLOSED_TEXT_PATTERNS:
        for match in pattern.finditer(text):
            prefix = text[max(0, match.start() - 25) : match.start()]
            if _CONDITIONAL_PREFIX_RE.search(prefix):
                continue
            return True, reason
    return False, ""


def detect_unavailable_from_job(job: dict[str, Any]) -> tuple[bool, str]:
    """
    Purely in-memory check for closed/expired/unavailable signals on a job dict.
    Safe to invoke inside matching gates without performing any network calls.
    """
    if not job:
        return False, ""

    avail = str(job.get("availability_status") or "").strip().lower()
    if avail in CLOSED_STATUS_VALUES:
        return True, str(job.get("closed_reason") or f"Job marked as '{avail}' (no longer accepting applications).")

    if (
        job.get("is_active") is False
        or job.get("is_available") is False
        or job.get("accepting_applications") is False
        or job.get("is_listed") is False
    ):
        return True, str(job.get("closed_reason") or "Job posting is marked inactive or no longer accepting applications.")

    jd_status = str(job.get("jd_status") or "").strip().upper()
    if jd_status in ("CLOSED", "EXPIRED", "UNAVAILABLE"):
        return True, str(job.get("closed_reason") or f"Job posting status is {jd_status}.")

    raw = job.get("raw") or job.get("raw_data")
    if isinstance(raw, dict):
        raw_avail = str(raw.get("availability_status") or "").strip().lower()
        raw_status = str(raw.get("status") or "").strip().lower()
        if (
            raw_avail in CLOSED_STATUS_VALUES
            or raw_status in CLOSED_STATUS_VALUES
            or raw.get("is_active") is False
            or raw.get("is_available") is False
            or raw.get("accepting_applications") is False
            or raw.get("isListed") is False
            or raw.get("closed") is True
            or raw.get("expired") is True
        ):
            return True, str(
                raw.get("closed_reason")
                or job.get("closed_reason")
                or "Source metadata indicates job is closed or no longer accepting applications."
            )

    for field in (job.get("closed_reason"), job.get("title"), job.get("description")):
        if isinstance(field, str) and field.strip():
            closed, reason = detect_unavailable_from_text(field)
            if closed:
                return True, reason

    return False, ""


def extract_visible_text(html_text: str) -> tuple[str, str]:
    """Extract clean visible body text and <title> from HTML, stripping scripts/styles."""
    if not html_text:
        return "", ""
    try:
        tree = html.fromstring(html_text)
        title_nodes = tree.xpath("//title//text()")
        page_title = " ".join(" ".join(title_nodes).split()) if title_nodes else ""
        for bad in tree.xpath("//script|//style|//noscript|//svg"):
            parent = bad.getparent()
            if parent is not None:
                parent.remove(bad)
        nodes = tree.xpath("//body//text()") or tree.xpath("//text()")
        visible = " ".join(" ".join(nodes).split()) if nodes else ""
        return visible, page_title
    except Exception:
        cleaned = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html_text, flags=re.I | re.S)
        cleaned = re.sub(r"<[^>]+>", " ", cleaned)
        return " ".join(cleaned.split()), ""


def detect_unavailable_from_http(
    url: str,
    source: str,
    status_code: int,
    body_text: str,
    final_url: str = "",
) -> tuple[bool, str]:
    """
    Evaluate an HTTP response for portal-specific and general closed/expired indicators.
    Never treats rate-limit / anti-bot responses (403, 429) or 5xx errors as closed.
    """
    if status_code in (404, 410):
        return True, f"Job posting is no longer available (HTTP {status_code})."

    if status_code != 200:
        return False, ""

    src_l = (source or "").lower()
    url_l = (url or "").lower()
    final_l = (final_url or "").lower()

    if final_l:
        final_path = urlparse(final_l).path.rstrip("/")
        if any(seg in final_path for seg in ("/404", "/job-expired", "/expired-job", "/not-found")):
            return True, "Job URL redirected to an expired or not-found page."

    # Instahyre structured checks (embedded Angular JSON + application-alert banner)
    if "instahyre.com" in url_l or src_l == "instahyre":
        if re.search(r'"is_active"\s*:\s*false\b', body_text, re.I):
            return True, "Instahyre: This job is no longer accepting applications (inactive)."
        try:
            tree = html.fromstring(body_text)
            alerts = tree.xpath('//*[contains(@class, "application-alert")]//text()')
            alert_text = " ".join("".join(alerts).split())
            if alert_text and any(k in alert_text.lower() for k in ("no longer", "not accepting", "closed", "expired")):
                return True, f"Instahyre: {alert_text}"
        except Exception:
            pass

    # LinkedIn structured checks (guest API and view page closed banner)
    if "linkedin.com" in url_l or src_l == "linkedin":
        try:
            tree = html.fromstring(body_text)
            closed_nodes = tree.xpath('//*[contains(@class, "closed-job")]//text()')
            closed_msg = " ".join("".join(closed_nodes).split())
            if closed_msg:
                return True, f"LinkedIn: {closed_msg}"
        except Exception:
            pass

    visible_text, page_title = extract_visible_text(body_text)
    if page_title:
        pt_l = page_title.lower()
        if "job not found" in pt_l or "posting not found" in pt_l or pt_l.startswith("404"):
            return True, f"Job posting not found ({page_title})."

    closed, reason = detect_unavailable_from_text(visible_text)
    if closed:
        return True, reason

    return False, ""


_HARD_CHALLENGE_RE = re.compile(
    r"\b(?:"
    r"verify you are human"
    r"|please verify you are a human"
    r"|checking your browser"
    r"|enable javascript and cookies"
    r"|unusual traffic"
    r"|pardon our interruption"
    r"|authwall"
    r")\b",
    re.I,
)
_TITLE_OR_SHORT_CHALLENGE_RE = re.compile(
    r"\b(?:"
    r"just a moment"
    r"|attention required"
    r"|access denied"
    r"|request blocked"
    r"|captcha|recaptcha|hcaptcha"
    r"|cloudflare"
    r")\b",
    re.I,
)
_LOGIN_TITLE_RE = re.compile(r"\b(?:sign in|log ?in)\b", re.I)
_SOFT_LOGIN_WALL_RE = re.compile(
    r"\b(?:"
    r"sign in to (?:continue|view|apply|your account)"
    r"|log ?in to (?:continue|view|apply|your account)"
    r"|please (?:sign|log) ?in"
    r"|join (?:linkedin|now) to (?:view|apply|continue)"
    r")\b",
    re.I,
)
_LOGIN_WALL_URL_SEGMENTS = ("/authwall", "/uas/login", "/checkpoint/challenge", "/login", "/signin")


def _parse_iso_valid_through(raw_val: Any) -> tuple[datetime, bool] | None:
    """Parse an ISO-8601 date or datetime into UTC; returns (dt_utc, is_date_only)."""
    s = str(raw_val or "").strip()
    if not s:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        try:
            dt = datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            return dt, True
        except ValueError:
            return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt, False
    except ValueError:
        return None


def _is_job_posting_valid(obj: dict[str, Any], now_utc: datetime) -> bool:
    """Return False when a JobPosting JSON-LD object carries an expired or unparseable validThrough."""
    raw_vt = obj.get("validThrough")
    if raw_vt is None or str(raw_vt).strip() == "":
        return True
    parsed = _parse_iso_valid_through(raw_vt)
    if parsed is None:
        return False
    vt_dt, is_date_only = parsed
    if is_date_only:
        return now_utc.date() <= vt_dt.date()
    return now_utc <= vt_dt


def _has_job_posting_json_ld(body_text: str, now_utc: datetime | None = None) -> bool:
    if not body_text:
        return False
    try:
        tree = html.fromstring(body_text)
    except Exception:
        return False

    ref_now = now_utc or datetime.now(timezone.utc)

    def _walk(obj: Any) -> bool:
        if isinstance(obj, dict):
            typ = obj.get("@type")
            types = typ if isinstance(typ, list) else [typ]
            if any(str(t).lower() == "jobposting" for t in types if t):
                if _is_job_posting_valid(obj, ref_now):
                    return True
            if "@graph" in obj:
                return _walk(obj["@graph"])
        elif isinstance(obj, list):
            return any(_walk(item) for item in obj)
        return False

    for raw_ld in tree.xpath('//script[@type="application/ld+json"]/text()'):
        raw_ld = (raw_ld or "").strip()
        if not raw_ld:
            continue
        try:
            if _walk(json.loads(raw_ld)):
                return True
        except Exception:
            continue
    return False


def has_positive_job_evidence(
    url: str,
    source: str,
    body_text: str,
    final_url: str = "",
) -> bool:
    """
    Return True only when an HTTP 200 response contains strict positive evidence of a live
    job posting (non-expired JobPosting JSON-LD, Instahyre active posting flag, or LinkedIn's
    own posting description container) and is not a bot-check/captcha/login-redirect wall.
    """
    if not body_text or not body_text.strip():
        return False

    if final_url:
        final_path = urlparse(final_url.strip().lower()).path
        if any(seg in final_path for seg in _LOGIN_WALL_URL_SEGMENTS):
            return False

    visible_text, page_title = extract_visible_text(body_text)

    # F-20: Check hard bot-check/captcha/challenge walls first.
    if _HARD_CHALLENGE_RE.search(f"{page_title} {visible_text}"):
        return False
    if page_title and _TITLE_OR_SHORT_CHALLENGE_RE.search(page_title):
        return False
    if len(visible_text) < 600 and _TITLE_OR_SHORT_CHALLENGE_RE.search(visible_text):
        return False

    # F-20: Check structured positive evidence BEFORE soft inline login-CTA phrases.
    if _has_job_posting_json_ld(body_text):
        return True

    url_l = (url or "").lower()
    src_l = (source or "").lower()
    if "instahyre.com" in url_l or src_l == "instahyre":
        if re.search(r'"is_active"\s*:\s*true\b', body_text, re.I):
            return True

    # Soft login-wall / login-title checks apply when no structured positive evidence matched.
    if page_title and _LOGIN_TITLE_RE.search(page_title):
        return False
    if _SOFT_LOGIN_WALL_RE.search(f"{page_title} {visible_text}"):
        return False

    # F-08: On LinkedIn, accept only the posting's own description container with non-trivial text.
    if "linkedin.com" in url_l or src_l == "linkedin":
        try:
            tree = html.fromstring(body_text)
            desc_nodes = tree.xpath('//div[contains(@class, "show-more-less-html__markup")]//text()')
            desc_text = " ".join(" ".join(desc_nodes).split())
            if len(desc_text) >= 50:
                return True
        except Exception:
            return False

    return False


def verify_job_availability(
    job: dict[str, Any],
    timeout: float = 4.0,
    skip_guest_api: bool = False,
    unverified_status: str | None = "open",
) -> dict[str, Any]:
    """
    Verify live availability of a job posting.
    Updates `availability_status` ('open' or 'closed') and `closed_reason`.
    Treats network errors, timeouts, and rate limits (403/429/999) conservatively as non-fatal
    so valid open jobs are not falsely excluded, and engages shared cooldown on LinkedIn blocks.
    """
    fallback_status = job.get("availability_status") or unverified_status
    closed_static, static_reason = detect_unavailable_from_job(job)
    if closed_static:
        return {
            **job,
            "availability_status": "closed",
            "closed_reason": static_reason,
        }

    url = (job.get("url") or job.get("application_url") or "").strip()
    source = (job.get("source") or "").lower()
    if is_test_or_dummy_url(url):
        return {
            **job,
            "availability_status": fallback_status,
            "closed_reason": job.get("closed_reason") or "",
        }

    is_li = is_linkedin_url_or_source(url, source)
    if is_li and is_linkedin_in_cooldown():
        return {
            **job,
            "availability_status": fallback_status,
            "closed_reason": job.get("closed_reason") or "",
        }

    try:
        # LinkedIn: prefer lightweight guest jobPosting endpoint, fall back once to main URL
        if is_li:
            if not skip_guest_api:
                lid_match = re.search(r"(\d{8,})", url) or re.search(r"(\d{8,})", str(job.get("external_id") or ""))
                if lid_match:
                    guest_url = f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{lid_match.group(1)}"
                    try:
                        with linkedin_request_slot():
                            gr = httpx.get(guest_url, headers=HEADERS, timeout=timeout, follow_redirects=True)
                        is_closed, reason = detect_unavailable_from_http(
                            guest_url, "linkedin", gr.status_code, gr.text, str(gr.url)
                        )
                        if is_closed:
                            return {**job, "availability_status": "closed", "closed_reason": reason}
                        if gr.status_code == 200 and not is_linkedin_rate_limited(gr.status_code, str(gr.url)):
                            if has_positive_job_evidence(guest_url, "linkedin", gr.text, str(gr.url)):
                                return {**job, "availability_status": "open", "closed_reason": ""}
                            return {**job, "availability_status": fallback_status, "closed_reason": job.get("closed_reason") or ""}
                    except Exception:
                        pass

            with linkedin_request_slot():
                resp = httpx.get(url, headers=HEADERS, timeout=timeout, follow_redirects=True)
            is_closed, reason = detect_unavailable_from_http(
                url, source, resp.status_code, resp.text, str(resp.url)
            )
            if is_closed:
                return {**job, "availability_status": "closed", "closed_reason": reason}
            if is_linkedin_rate_limited(resp.status_code, str(resp.url)):
                record_linkedin_rate_limit(resp.status_code, resp.headers, "linkedin_availability")
            elif resp.status_code == 200 and has_positive_job_evidence(url, source, resp.text, str(resp.url)):
                return {**job, "availability_status": "open", "closed_reason": ""}
            return {
                **job,
                "availability_status": fallback_status,
                "closed_reason": job.get("closed_reason") or "",
            }

        # Greenhouse API check for direct Greenhouse job URLs
        gh_match = re.search(r"boards\.greenhouse\.io/([^/]+)/jobs/(\d+)", url)
        if gh_match:
            board, jid = gh_match.group(1), gh_match.group(2)
            api_url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}"
            resp = httpx.get(api_url, timeout=timeout, follow_redirects=True)
            if resp.status_code in (404, 410):
                return {
                    **job,
                    "availability_status": "closed",
                    "closed_reason": f"Greenhouse job posting is no longer available (HTTP {resp.status_code}).",
                }
            if resp.status_code == 200:
                payload = resp.json()
                if isinstance(payload, dict) and (payload.get("content") or (payload.get("id") and payload.get("title"))):
                    return {**job, "availability_status": "open", "closed_reason": ""}

        resp = httpx.get(url, headers=HEADERS, timeout=timeout, follow_redirects=True)
        is_closed, reason = detect_unavailable_from_http(
            url, source, resp.status_code, resp.text, str(resp.url)
        )
        if is_closed:
            return {**job, "availability_status": "closed", "closed_reason": reason}
        if resp.status_code == 200 and has_positive_job_evidence(url, source, resp.text, str(resp.url)):
            return {**job, "availability_status": "open", "closed_reason": ""}
    except Exception as exc:
        logger.debug(f"Availability check skipped for '{job.get('title')}' ({url}): {exc}")

    return {
        **job,
        "availability_status": fallback_status,
        "closed_reason": job.get("closed_reason") or "",
    }


def verify_jobs_availability_batch(
    jobs: list[dict[str, Any]],
    max_workers: int = 10,
    timeout: float = 4.0,
) -> list[dict[str, Any]]:
    """Verify availability for a list of job dicts concurrently."""
    if not jobs:
        return []
    workers = max(1, min(max_workers, len(jobs)))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        return list(executor.map(lambda j: verify_job_availability(j, timeout=timeout), jobs))
