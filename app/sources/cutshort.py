from __future__ import annotations

import hashlib
import html as html_lib
import logging
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from lxml import html as lxml_html

from ..ingestion_core.email_worker import Tier3EmailAlertWorker, register_email_parser
from ..parsing import extract_experience_requirement, extract_skills, format_experience_requirement
from ..portal_config import get_portal_config, resolve_portal_credentials
from ..telemetry import RunStatus
from .base import JobSource, NormalizedJob, SourceBlockedException, SourceMode

logger = logging.getLogger(__name__)

_SKIP_TOKENS = ("unsubscribe", "privacy", "terms", "settings", "preferences", "help", "support", "login", "signup", "profile")
_GENERIC_ANCHOR = {"view job", "apply", "apply now", "view details", "see details", "learn more", "click here", "view", "open"}

_INR_RANGE_RE = re.compile(
    r"(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d+)?)\s*(?:lpa|lakhs?|lacs?|l)?\s*[-–—to]+\s*(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d+)?)\s*(lpa|lakhs?|lacs?)",
    re.IGNORECASE,
)
_INR_SINGLE_RE = re.compile(r"(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d+)?)\s*(lpa|lakhs?|lacs?)", re.IGNORECASE)
_USD_RE = re.compile(r"\$\s*\d{2,3}(?:,\d{3}|\s*k)\s*(?:[-–—to]+\s*\$?\s*\d{2,3}(?:,\d{3}|\s*k))?", re.IGNORECASE)
_REMOTE_RE = re.compile(r"\b(remote|work\s*from\s*home|wfh|anywhere|worldwide)\b", re.IGNORECASE)
_HYBRID_RE = re.compile(r"\bhybrid\b", re.IGNORECASE)


def matches_cutshort_email(sender: str, subject: str, body: str) -> bool:
    s_l = (sender or "").lower()
    sub_l = (subject or "").lower()
    b_l = (body or "").lower()
    return ("cutshort.io" in s_l) or ("cutshort" in sub_l) or ("cutshort.io/job" in b_l)


def _unwrap_url(href: str) -> str:
    raw = str(href or "").strip()
    if not raw.startswith(("http://", "https://")):
        return ""
    parsed = urlparse(raw)
    qs = parse_qs(parsed.query)
    for k in ("url", "redirect", "target", "u", "dest"):
        if k in qs and qs[k]:
            cand = unquote(qs[k][0]).strip()
            if cand.startswith(("http://", "https://")):
                raw = cand
                break
    return raw.split("#")[0]


def _is_cutshort_job_url(url: str) -> bool:
    low = url.lower()
    if any(tok in low for tok in _SKIP_TOKENS):
        return False
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").lower()
    return "cutshort.io" in host and ("/job/" in path or "/jobs/" in path) and len(path.strip("/")) >= 5


def _extract_salary(text: str) -> str:
    if not text or re.search(r"not\s+disclosed|undisclosed|confidential", text, re.IGNORECASE):
        return ""
    m = _INR_RANGE_RE.search(text)
    if m:
        return f"{m.group(1)} - {m.group(2)} LPA"
    m_s = _INR_SINGLE_RE.search(text)
    if m_s:
        return f"{m_s.group(1)} LPA"
    m_u = _USD_RE.search(text)
    if m_u:
        return m_u.group(0).strip()
    return ""


def _extract_location(text: str) -> tuple[str, str]:
    low = text.lower()
    m_rem = re.search(r"(remote\s*[-–—,/|]\s*[A-Za-z][A-Za-z ]{1,30}|remote\s+only|work\s*from\s*home|remote)", text, re.IGNORECASE)
    if m_rem:
        loc = m_rem.group(1).strip(" ,.;|-–—")
        return loc, "remote"
    cities = re.findall(
        r"\b(Bengaluru|Bangalore|Hyderabad|Chennai|Pune|Mumbai|Delhi|Noida|Gurgaon|Gurugram|Kolkata|Ahmedabad|Kochi|Indore|Jaipur|India)\b",
        text,
        re.IGNORECASE,
    )
    if cities:
        uniq = list(dict.fromkeys(c.title() for c in cities))
        mode = "hybrid" if _HYBRID_RE.search(low) else "any"
        return ", ".join(uniq), mode
    if _HYBRID_RE.search(low):
        return "Hybrid", "hybrid"
    return "", "any"


def _clean_text(raw: str) -> str:
    return " ".join(html_lib.unescape(str(raw or "")).split()).strip()


def _parse_title_company(anchor_text: str, card_text: str, url: str) -> tuple[str, str]:
    cand = _clean_text(anchor_text)
    title = ""
    company = ""
    if cand and cand.lower() not in _GENERIC_ANCHOR and 3 <= len(cand) <= 120:
        title = cand
    if " at " in title:
        left, right = title.split(" at ", 1)
        if left.strip() and right.strip():
            title, company = left.strip(), re.split(r"[|•·–—]", right)[0].strip()
    elif not title:
        m = re.search(r"([A-Za-z0-9][A-Za-z0-9 +/&().-]{2,70}?)\s+at\s+([A-Za-z0-9][A-Za-z0-9 &.,'-]{1,50}?)(?=\s*(?:\||•|·|\n|₹|Rs\.?|INR|\$|Remote|Hybrid|Bengaluru|Bangalore|Hyderabad|Chennai|Pune|Mumbai|$))", card_text, re.IGNORECASE)
        if m:
            title, company = m.group(1).strip(), m.group(2).strip(" ,.-")
        else:
            slug = urlparse(url).path.strip("/").split("/")[-1]
            slug = re.sub(r"-[a-z0-9]{6,}$", "", slug)
            title = slug.replace("-", " ").title() or "Cutshort Opportunity"

    if not company:
        m_c = re.search(r"(?:company|employer)\s*[:\-]\s*([^|•·\n]+)", card_text, re.IGNORECASE)
        if m_c:
            company = m_c.group(1).strip()
        else:
            m_at = re.search(r"\bat\s+([A-Z][A-Za-z0-9 &.,'-]{1,45}?)(?=\s*(?:\||•|·|\n|,|₹|Rs\.?|INR|\$|Remote|Hybrid|$))", card_text)
            if m_at:
                company = m_at.group(1).strip(" ,.-")
    return title, company


def _find_card_node(anchor: Any) -> Any:
    """Climb to the tightest enclosing card node containing only 1 distinct Cutshort job link."""
    node = anchor
    best = anchor.getparent() if anchor.getparent() is not None else anchor
    for _ in range(5):
        parent = node.getparent()
        if parent is None:
            break
        tag = str(parent.tag or "").lower()
        if tag in {"body", "html"}:
            break
        job_hrefs = {
            _unwrap_url(a.attrib.get("href", ""))
            for a in parent.xpath(".//a[@href]")
            if _is_cutshort_job_url(_unwrap_url(a.attrib.get("href", "")))
        }
        if len(job_hrefs) > 1:
            break
        best = parent
        if tag in {"tr", "li", "article"}:
            break
        node = parent
    return best


def parse_cutshort_alert_email(
    subject: str,
    body_html_or_text: str,
    sender: str = "",
    *,
    email_date: str | None = None,
) -> list[NormalizedJob]:
    """Parse multi-card HTML or plain-text Cutshort alert emails into NormalizedJob records."""
    content = (body_html_or_text or "").strip()
    if not content:
        return []

    jobs: list[NormalizedJob] = []
    seen_urls: set[str] = set()

    # 1. HTML multi-card parser
    if "<a " in content.lower() or "<html" in content.lower() or "<table" in content.lower() or "<div" in content.lower():
        try:
            tree = lxml_html.fromstring(f"<div>{content}</div>")
            for a in tree.xpath("//a[@href]"):
                clean_url = _unwrap_url(a.attrib.get("href", ""))
                if not _is_cutshort_job_url(clean_url) or clean_url in seen_urls:
                    continue
                seen_urls.add(clean_url)

                card = _find_card_node(a)
                card_text = _clean_text(card.text_content())[:700]
                title, company = _parse_title_company(a.text_content(), card_text, clean_url)
                loc_str, work_mode = _extract_location(card_text)
                salary = _extract_salary(card_text)
                exp_req = extract_experience_requirement(card_text)
                exp_text = format_experience_requirement(exp_req) if exp_req else ""
                skills = sorted(set(extract_skills(f"{title} {card_text}")))
                ext_id = f"cutshort-email-{hashlib.sha256(clean_url.encode('utf-8')).hexdigest()[:12]}"

                jobs.append(
                    NormalizedJob(
                        title=title,
                        company=company,
                        location=loc_str,
                        work_mode=work_mode,
                        employment_type="full-time",
                        url=clean_url,
                        application_url=clean_url,
                        source="cutshort",
                        external_id=ext_id,
                        posted_at=email_date,
                        experience_text=exp_text,
                        description=card_text or f"{title} at {company}.",
                        salary=salary,
                        skills=skills,
                        raw_data={
                            "import_method": "tier3_email_alert",
                            "email_subject": subject,
                            "email_sender": sender,
                            "needs_full_jd": True,
                        },
                    )
                )
        except Exception as exc:
            logger.debug("Cutshort HTML alert parse failed, falling back to plain text: %s", exc)

    # 2. Plain-text fallback
    if not jobs:
        blocks = re.split(r"\n\s*\n+", content)
        for block in blocks:
            urls = [_unwrap_url(u.rstrip(".,;)")) for u in re.findall(r"https?://[^\s<>\")']+", block)]
            job_urls = [u for u in urls if _is_cutshort_job_url(u) and u not in seen_urls]
            if not job_urls:
                continue
            clean_url = job_urls[0]
            seen_urls.add(clean_url)
            block_clean = _clean_text(re.sub(r"https?://\S+", "", block))
            first_line = _clean_text(block.strip().splitlines()[0]) if block.strip() else ""
            title, company = _parse_title_company(first_line if "http" not in first_line else "", block_clean, clean_url)
            loc_str, work_mode = _extract_location(block_clean)
            salary = _extract_salary(block_clean)
            exp_req = extract_experience_requirement(block_clean)
            exp_text = format_experience_requirement(exp_req) if exp_req else ""
            skills = sorted(set(extract_skills(f"{title} {block_clean}")))
            ext_id = f"cutshort-email-{hashlib.sha256(clean_url.encode('utf-8')).hexdigest()[:12]}"

            jobs.append(
                NormalizedJob(
                    title=title,
                    company=company,
                    location=loc_str,
                    work_mode=work_mode,
                    employment_type="full-time",
                    url=clean_url,
                    application_url=clean_url,
                    source="cutshort",
                    external_id=ext_id,
                    posted_at=email_date,
                    experience_text=exp_text,
                    description=block_clean or f"{title} at {company}.",
                    salary=salary,
                    skills=skills,
                    raw_data={
                        "import_method": "tier3_email_alert_text",
                        "email_subject": subject,
                        "email_sender": sender,
                        "needs_full_jd": True,
                    },
                )
            )

    return jobs


register_email_parser("cutshort", parse_cutshort_alert_email, matcher_fn=matches_cutshort_email)


class CutshortSource(JobSource):
    """
    Tier 3 Cutshort Connector (Read-Only IMAP Email Alert Sync + Quick Import).
    Replaces fragile session-gated HTTP requests with honest email-alert ingestion.
    """

    def __init__(self, *, email_worker: Tier3EmailAlertWorker | None = None) -> None:
        self._worker = email_worker or Tier3EmailAlertWorker()
        self.last_fetch_metadata: dict[str, Any] = {}

    def source_name(self) -> str:
        return "cutshort"

    def display_name(self) -> str:
        return "Cutshort"

    def mode(self) -> str:
        return SourceMode.API

    def is_enabled(self) -> bool:
        return True

    def search(self, search_config: dict[str, Any]) -> list[NormalizedJob]:
        pcfg = get_portal_config(self.source_name())
        extra = getattr(pcfg, "model_extra", None) or {} if pcfg else {}
        lookback_days = int(search_config.get("email_lookback_days") or extra.get("lookback_days") or 14)

        creds = search_config.get("resolved_credentials")
        if not isinstance(creds, dict) or not creds:
            raw_cid = search_config.get("candidate_id")
            cand_id = int(raw_cid) if raw_cid is not None else None
            resolved = resolve_portal_credentials(cand_id, self.source_name())
            if not resolved.configured:
                missing_str = ", ".join(resolved.missing_fields) if resolved.missing_fields else "IMAP credentials"
                raise SourceBlockedException(
                    message=f"CONFIG_MISSING: Setup required in Settings -> Integrations ({missing_str}).",
                    mode=SourceMode.DISABLED,
                )
            creds = resolved.all_values()

        res = self._worker.sync_portal_alerts(
            self.source_name(),
            creds=creds,
            lookback_days=lookback_days,
        )
        folder = res.folder or str(creds.get("imap_folder") or "INBOX")
        host = res.host or str(creds.get("imap_host") or "")
        target_uri = f"imap://{host}/{folder}" if host else f"imap:///{folder}"

        self.last_fetch_metadata = {
            "provider": res.provider,
            "folder": folder,
            "lookback_days": res.lookback_days,
            "emails_scanned": res.emails_scanned,
            "matching_emails": res.matching_emails,
            "jobs_extracted": res.jobs_extracted,
            "last_email_synced_at": res.last_email_synced_at,
            "processed_message_ids": res.processed_message_ids,
            "http_status": None,
            "pages_fetched": res.emails_scanned,
            "target_endpoint_or_url": target_uri,
        }

        if res.status == RunStatus.CONFIG_MISSING:
            raise SourceBlockedException(res.error_message, mode=SourceMode.DISABLED, url=target_uri)
        if res.status == RunStatus.AUTH_REQUIRED:
            raise SourceBlockedException(
                f"AUTH_REQUIRED: {res.error_message}",
                mode=SourceMode.BROWSER_LOGIN_REQUIRED,
                url=target_uri,
            )
        if res.status == RunStatus.ERROR:
            raise RuntimeError(res.error_message)
        return res.jobs

    def fetch_job(self, external_id_or_url: str) -> NormalizedJob | None:
        return None

    def health_check(self) -> tuple[bool, str]:
        return True, "Cutshort Tier 3 Email Alert Sync ready"
