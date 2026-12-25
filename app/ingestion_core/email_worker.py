from __future__ import annotations

import email
import hashlib
import imaplib
import inspect
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from email.utils import parsedate_to_datetime
from typing import Any, Callable
from urllib.parse import urlparse

from lxml import html as lxml_html

from ..sources.base import NormalizedJob
from ..telemetry import RunStatus

logger = logging.getLogger(__name__)

EmailParserFn = Callable[..., list[NormalizedJob]]
_EMAIL_PARSERS: dict[str, EmailParserFn] = {}
_EMAIL_MATCHERS: dict[str, Callable[[str, str, str], bool]] = {}
_BUILTIN_PARSERS_LOADED = False


def register_email_parser(
    portal_id: str,
    parser_fn: EmailParserFn,
    *,
    matcher_fn: Callable[[str, str, str], bool] | None = None,
) -> None:
    """Register a portal-specific email alert template parser (and optional sender/subject matcher)."""
    key = portal_id.strip().lower()
    _EMAIL_PARSERS[key] = parser_fn
    if matcher_fn is not None:
        _EMAIL_MATCHERS[key] = matcher_fn


def _ensure_builtin_parsers() -> None:
    """Lazily load Cutshort & Wellfound parsers so Quick Import always resolves them."""
    global _BUILTIN_PARSERS_LOADED
    if _BUILTIN_PARSERS_LOADED:
        return
    _BUILTIN_PARSERS_LOADED = True
    try:
        from ..sources import cutshort as _cutshort  # noqa: F401
    except Exception as exc:
        logger.debug("Cutshort email parser load skipped: %s", exc)
    try:
        from ..sources import wellfound as _wellfound  # noqa: F401
    except Exception as exc:
        logger.debug("Wellfound email parser load skipped: %s", exc)


def _invoke_parser(
    parser_fn: EmailParserFn,
    subject: str,
    content: str,
    sender: str,
    email_date: str | None,
) -> list[NormalizedJob]:
    try:
        sig = inspect.signature(parser_fn)
        if "email_date" in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        ):
            return parser_fn(subject, content, sender, email_date=email_date)
    except (TypeError, ValueError):
        pass
    return parser_fn(subject, content, sender)


def check_email_ingestion_config() -> tuple[bool, str, list[str]]:
    """
    Check whether Tier 3 Email-Alert ingestion credentials are configured in `.env`.
    Returns: (configured, provider_mode: 'imap' | 'gmail_oauth' | 'none', missing_descriptions).
    """
    imap_host = os.getenv("ALERT_EMAIL_IMAP_HOST", "").strip()
    imap_user = os.getenv("ALERT_EMAIL_IMAP_USER", "").strip()
    imap_pass = os.getenv("ALERT_EMAIL_IMAP_PASS", "").strip()
    if imap_host and imap_user and imap_pass:
        return True, "imap", []

    gmail_creds = os.getenv("GMAIL_OAUTH_CREDENTIALS_JSON", "").strip()
    if gmail_creds:
        return True, "gmail_oauth", []

    return (
        False,
        "none",
        [
            "ALERT_EMAIL_IMAP_HOST + ALERT_EMAIL_IMAP_USER + ALERT_EMAIL_IMAP_PASS",
            "GMAIL_OAUTH_CREDENTIALS_JSON",
        ],
    )


def _decode_mime_header(value: str | None) -> str:
    if not value:
        return ""
    parts = decode_header(value)
    decoded: list[str] = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            decoded.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            decoded.append(str(chunk))
    return "".join(decoded).strip()


def _parse_email_date_iso(raw_date: str | None) -> str | None:
    if not raw_date:
        return None
    try:
        dt = parsedate_to_datetime(raw_date)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except Exception:
        return None


def _extract_email_body(msg: email.message.Message) -> tuple[str, str]:
    html_parts: list[str] = []
    text_parts: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            ctype = (part.get_content_type() or "").lower()
            disp = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disp:
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if ctype == "text/html":
                html_parts.append(decoded)
            elif ctype == "text/plain":
                text_parts.append(decoded)
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if (msg.get_content_type() or "").lower() == "text/html":
                html_parts.append(decoded)
            else:
                text_parts.append(decoded)
    return "\n".join(html_parts), "\n".join(text_parts)


def _infer_portal_from_url_or_sender(url: str, hint_portal: str) -> str:
    if hint_portal and hint_portal not in {"auto", "unknown"}:
        return hint_portal.lower()
    host = (urlparse(url).hostname or "").lower()
    if "wellfound.com" in host or "angel.co" in host:
        return "wellfound"
    if "cutshort.io" in host:
        return "cutshort"
    if "linkedin.com" in host:
        return "linkedin"
    if "naukri.com" in host:
        return "naukri"
    return hint_portal or "email_alert"


def _guess_title_from_url(url: str) -> str:
    path = urlparse(url).path.strip("/")
    if not path:
        return "Imported Alert Role"
    slug = path.split("/")[-1]
    slug = re.sub(r"[-_]+", " ", slug)
    slug = re.sub(r"\b\d{4,}\b", "", slug).strip()
    return slug.title()[:100] if len(slug) >= 4 else "Imported Alert Role"


_SKIP_LINK_TOKENS = (
    "unsubscribe",
    "privacy",
    "terms",
    "settings",
    "preferences",
    "help",
    "support",
    "mailto:",
    "javascript:",
)

_CTC_HINT_RE = re.compile(
    r"(?:₹|rs\.?|inr)\s*\d+(?:\.\d+)?\s*(?:-\s*\d+(?:\.\d+)?)?\s*(?:lpa|lakhs?|lacs?|cr)|\$\s*\d{2,3}(?:,\d{3}|\s*k)\s*(?:-\s*\$?\s*\d{2,3}(?:,\d{3}|\s*k))?",
    re.IGNORECASE,
)


def parse_alert_html_or_urls(
    raw_content: str,
    portal_id: str = "auto",
    *,
    subject: str = "",
    sender: str = "",
    email_date: str | None = None,
) -> list[NormalizedJob]:
    """
    Parse manually pasted alert email HTML or raw job URLs into canonical NormalizedJob items.
    Uses a registered portal-specific parser when available (including auto-detection for
    Cutshort and Wellfound content); otherwise extracts structured links honestly.
    """
    content = (raw_content or "").strip()
    if not content:
        return []

    _ensure_builtin_parsers()
    key = portal_id.strip().lower()
    if key in _EMAIL_PARSERS:
        return _invoke_parser(_EMAIL_PARSERS[key], subject, content, sender, email_date)

    # Auto-detect registered portal parser(s) when portal_id is "auto"
    if key in {"auto", "unknown", ""}:
        combined: list[NormalizedJob] = []
        seen_ids: set[str] = set()
        for pid, matcher in _EMAIL_MATCHERS.items():
            if pid in _EMAIL_PARSERS and matcher(sender, subject, content):
                for job in _invoke_parser(_EMAIL_PARSERS[pid], subject, content, sender, email_date):
                    if job.external_id and job.external_id in seen_ids:
                        continue
                    if job.external_id:
                        seen_ids.add(job.external_id)
                    combined.append(job)
        if combined:
            return combined

    jobs: list[NormalizedJob] = []
    seen_urls: set[str] = set()

    # 1. HTML anchor extraction (for pasted alert emails)
    if "<a " in content.lower() or "<html" in content.lower() or "<div" in content.lower():
        try:
            tree = lxml_html.fromstring(f"<div>{content}</div>")
            for a in tree.xpath("//a[@href]"):
                href = str(a.attrib.get("href") or "").strip()
                if not href.startswith(("http://", "https://")):
                    continue
                href_l = href.lower()
                if any(tok in href_l for tok in _SKIP_LINK_TOKENS):
                    continue
                is_job_like = any(
                    tok in href_l
                    for tok in ("/job", "/jobs/", "/role", "/roles/", "/position", "/careers", "wellfound.com", "cutshort.io", "linkedin.com/jobs", "naukri.com/job")
                )
                if not is_job_like:
                    continue
                clean_url = href.split("#")[0]
                if clean_url in seen_urls:
                    continue
                seen_urls.add(clean_url)

                anchor_text = " ".join(a.text_content().split()).strip()
                title = anchor_text if 4 <= len(anchor_text) <= 120 else _guess_title_from_url(clean_url)
                if title.lower() in {"view job", "apply", "apply now", "see details", "learn more", "click here"}:
                    parent_txt = " ".join(a.getparent().text_content().split()) if a.getparent() is not None else ""
                    title = parent_txt[:100].strip() or _guess_title_from_url(clean_url)

                row_text = ""
                parent = a.getparent()
                if parent is not None:
                    row_text = " ".join(parent.text_content().split())[:400]
                sal_m = _CTC_HINT_RE.search(row_text)
                salary = sal_m.group(0).strip() if sal_m else ""
                is_remote = bool(re.search(r"\b(remote|wfh|work from home|anywhere)\b", row_text, re.IGNORECASE))
                location = "Remote" if is_remote else ""
                source_name = _infer_portal_from_url_or_sender(clean_url, key)
                ext_id = f"{source_name}-alert-{hashlib.sha256(clean_url.encode('utf-8')).hexdigest()[:12]}"

                jobs.append(
                    NormalizedJob(
                        title=title,
                        company="",
                        location=location,
                        work_mode="remote" if is_remote else "any",
                        employment_type="full-time",
                        url=clean_url,
                        application_url=clean_url,
                        source=source_name,
                        external_id=ext_id,
                        posted_at=email_date,
                        description=row_text or f"Imported from {source_name} job alert ({clean_url}).",
                        salary=salary,
                        raw_data={"import_method": "email_alert_quick_import", "subject": subject, "needs_full_jd": True},
                    )
                )
        except Exception as exc:
            logger.debug("HTML quick-import parse fallback to URL scan: %s", exc)

    # 2. Plain URL list fallback (one URL per line or embedded URLs)
    if not jobs:
        for raw_url in re.findall(r"https?://[^\s<>\")']+", content):
            clean_url = raw_url.rstrip(".,;)").split("#")[0]
            if any(tok in clean_url.lower() for tok in _SKIP_LINK_TOKENS):
                continue
            if clean_url in seen_urls:
                continue
            seen_urls.add(clean_url)
            source_name = _infer_portal_from_url_or_sender(clean_url, key)
            ext_id = f"{source_name}-url-{hashlib.sha256(clean_url.encode('utf-8')).hexdigest()[:12]}"
            jobs.append(
                NormalizedJob(
                    title=_guess_title_from_url(clean_url),
                    company="",
                    location="",
                    work_mode="any",
                    employment_type="full-time",
                    url=clean_url,
                    application_url=clean_url,
                    source=source_name,
                    external_id=ext_id,
                    posted_at=email_date,
                    description=f"Imported job alert link from {source_name}: {clean_url}",
                    raw_data={"import_method": "quick_import_url", "needs_full_jd": True},
                )
            )

    return jobs


@dataclass
class EmailSyncResult:
    status: RunStatus
    provider: str = "none"
    folder: str = "INBOX"
    host: str = ""
    lookback_days: int = 14
    emails_scanned: int = 0
    matching_emails: int = 0
    jobs_extracted: int = 0
    last_email_synced_at: str | None = None
    processed_message_ids: list[str] = field(default_factory=list)
    jobs: list[NormalizedJob] = field(default_factory=list)
    error_code: str = ""
    error_message: str = ""
    missing_env_vars: list[str] = field(default_factory=list)


def test_imap_connection(creds: dict[str, Any]) -> tuple[bool, str]:
    """Perform an honest live IMAP SSL login + folder SELECT check (read-only, never mutates messages)."""
    host = str(creds.get("imap_host") or "").strip()
    port = int(creds.get("imap_port") or 993)
    user = str(creds.get("imap_user") or "").strip()
    password = str(creds.get("imap_pass") or "").strip()
    folder = str(creds.get("imap_folder") or "INBOX").strip() or "INBOX"

    if not (host and user and password):
        return False, "Missing IMAP host, email address, or app password."

    conn: imaplib.IMAP4_SSL | None = None
    try:
        conn = imaplib.IMAP4_SSL(host, port, timeout=12)
        conn.login(user, password)
        typ, data = conn.select(folder, readonly=True)
        if typ != "OK":
            return False, f"Authenticated, but folder '{folder}' could not be opened ({typ})."
        msg_count = int(data[0].decode("ascii", errors="ignore")) if data and data[0] else 0
        return True, f"IMAP login OK (read-only). Folder '{folder}' accessible ({msg_count} messages)."
    except imaplib.IMAP4.error as exc:
        return False, f"IMAP auth/folder error: {exc} (verify IMAP is enabled and use an App Password)."
    except Exception as exc:
        return False, f"IMAP connection error: {type(exc).__name__}: {exc}"
    finally:
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass


class EmailAlertWorker:
    """
    Tier 3 Read-Only Email-Alert Ingestion Worker.
    - Polls a user-configured IMAP folder (encrypted DB credentials first, `.env` fallback).
    - Opens folder with `readonly=True` and fetches messages strictly using `(BODY.PEEK[])`
      so emails are NEVER silently marked as read in the user's inbox.
    - Filters by `lookback_days` (`SINCE`) and matches portal sender/subject/body locally so
      forwarded alert digests work as well as direct deliveries.
    """

    def __init__(self, *, imap_factory: Callable[..., Any] | None = None) -> None:
        self._imap_factory = imap_factory or imaplib.IMAP4_SSL

    def sync_portal_alerts(
        self,
        portal_id: str,
        *,
        creds: dict[str, Any] | None = None,
        sender_filter: str | None = None,
        lookback_days: int = 14,
        max_messages: int = 50,
    ) -> EmailSyncResult:
        _ensure_builtin_parsers()
        key = portal_id.strip().lower()
        effective_lookback = max(1, int(lookback_days))

        if creds and creds.get("imap_host") and creds.get("imap_user") and creds.get("imap_pass"):
            host = str(creds["imap_host"]).strip()
            port = int(creds.get("imap_port") or 993)
            user = str(creds["imap_user"]).strip()
            password = str(creds["imap_pass"]).strip()
            folder = str(creds.get("imap_folder") or "INBOX").strip() or "INBOX"
        else:
            configured, provider, missing = check_email_ingestion_config()
            if not configured:
                return EmailSyncResult(
                    status=RunStatus.CONFIG_MISSING,
                    provider="none",
                    lookback_days=effective_lookback,
                    error_code="EMAIL_CREDS_MISSING",
                    error_message="CONFIG_MISSING: Tier 3 Email Alert Sync is not configured. Open Settings -> Integrations.",
                    missing_env_vars=missing,
                )
            if provider == "gmail_oauth":
                return EmailSyncResult(
                    status=RunStatus.CONFIG_MISSING,
                    provider="gmail_oauth",
                    lookback_days=effective_lookback,
                    error_code="GMAIL_OAUTH_NOT_INITIALIZED",
                    error_message="CONFIG_MISSING: Gmail OAuth token exchange not initialized; configure IMAP App Password in Settings -> Integrations.",
                    missing_env_vars=["GMAIL_OAUTH_TOKEN_JSON"],
                )
            host = os.getenv("ALERT_EMAIL_IMAP_HOST", "").strip()
            port = int(os.getenv("ALERT_EMAIL_IMAP_PORT", "993").strip() or "993")
            user = os.getenv("ALERT_EMAIL_IMAP_USER", "").strip()
            password = os.getenv("ALERT_EMAIL_IMAP_PASS", "").strip()
            folder = os.getenv("ALERT_EMAIL_FOLDER", "INBOX").strip() or "INBOX"

        since_str = (datetime.now(timezone.utc) - timedelta(days=effective_lookback)).strftime("%d-%b-%Y")
        all_jobs: list[NormalizedJob] = []
        seen_ext_ids: set[str] = set()
        processed_msg_ids: list[str] = []
        seen_msg_ids: set[str] = set()
        scanned = 0
        matched_emails = 0
        sync_ts = datetime.now(timezone.utc).isoformat()
        imap_conn: Any = None

        try:
            imap_conn = self._imap_factory(host, port)
            imap_conn.login(user, password)
            typ_sel, _ = imap_conn.select(folder, readonly=True)
            if typ_sel != "OK":
                return EmailSyncResult(
                    status=RunStatus.AUTH_REQUIRED,
                    provider="imap",
                    folder=folder,
                    host=host,
                    lookback_days=effective_lookback,
                    error_code="IMAP_FOLDER_ERROR",
                    error_message=f"IMAP authenticated, but folder '{folder}' could not be opened ({typ_sel}).",
                )

            criteria = f'(SINCE "{since_str}" FROM "{sender_filter}")' if sender_filter else f'(SINCE "{since_str}")'
            typ, data = imap_conn.search(None, criteria)
            if typ != "OK" or not data or not data[0]:
                return EmailSyncResult(
                    status=RunStatus.OK_EMPTY_SOURCE,
                    provider="imap",
                    folder=folder,
                    host=host,
                    lookback_days=effective_lookback,
                    emails_scanned=0,
                    matching_emails=0,
                    jobs_extracted=0,
                    last_email_synced_at=sync_ts,
                    error_message=(
                        f"IMAP connected cleanly; no {portal_id.title()} alert emails found in folder "
                        f"'{folder}' within the last {effective_lookback} days — verify saved-search email alerts are active."
                    ),
                )

            msg_ids = data[0].split()[-max(1, int(max_messages)) :]
            matcher = _EMAIL_MATCHERS.get(key)
            for mid in reversed(msg_ids):
                # Strict read-only fetch: BODY.PEEK[] never marks messages as \Seen
                typ_m, msg_data = imap_conn.fetch(mid, "(BODY.PEEK[])")
                if typ_m != "OK" or not msg_data:
                    continue
                raw_bytes = None
                for part in msg_data:
                    if isinstance(part, tuple) and len(part) >= 2:
                        raw_bytes = part[1]
                        break
                if not raw_bytes:
                    continue

                parsed_msg = email.message_from_bytes(raw_bytes)
                rfc_msg_id = _decode_mime_header(parsed_msg.get("Message-ID"))
                if rfc_msg_id and rfc_msg_id in seen_msg_ids:
                    continue
                if rfc_msg_id:
                    seen_msg_ids.add(rfc_msg_id)
                    processed_msg_ids.append(rfc_msg_id)

                subject = _decode_mime_header(parsed_msg.get("Subject"))
                sender = _decode_mime_header(parsed_msg.get("From"))
                email_date = _parse_email_date_iso(parsed_msg.get("Date"))
                html_body, text_body = _extract_email_body(parsed_msg)
                body_content = html_body or text_body
                scanned += 1

                if matcher is not None and not matcher(sender, subject, body_content):
                    continue
                matched_emails += 1

                parsed_jobs = parse_alert_html_or_urls(
                    body_content,
                    portal_id=portal_id,
                    subject=subject,
                    sender=sender,
                    email_date=email_date,
                )
                for job in parsed_jobs:
                    if job.external_id and job.external_id in seen_ext_ids:
                        continue
                    if job.external_id:
                        seen_ext_ids.add(job.external_id)
                    all_jobs.append(job)

            if not all_jobs:
                return EmailSyncResult(
                    status=RunStatus.OK_EMPTY_SOURCE,
                    provider="imap",
                    folder=folder,
                    host=host,
                    lookback_days=effective_lookback,
                    emails_scanned=scanned,
                    matching_emails=matched_emails,
                    jobs_extracted=0,
                    last_email_synced_at=sync_ts,
                    processed_message_ids=processed_msg_ids,
                    error_message=(
                        f"IMAP connected cleanly; no {portal_id.title()} alert emails yielded jobs in folder "
                        f"'{folder}' within the last {effective_lookback} days — verify saved-search email alerts are active."
                    ),
                )

            return EmailSyncResult(
                status=RunStatus.HEALTHY,
                provider="imap",
                folder=folder,
                host=host,
                lookback_days=effective_lookback,
                emails_scanned=scanned,
                matching_emails=matched_emails,
                jobs_extracted=len(all_jobs),
                last_email_synced_at=sync_ts,
                processed_message_ids=processed_msg_ids,
                jobs=all_jobs,
            )
        except imaplib.IMAP4.error as exc:
            return EmailSyncResult(
                status=RunStatus.AUTH_REQUIRED,
                provider="imap",
                folder=folder,
                host=host,
                lookback_days=effective_lookback,
                emails_scanned=scanned,
                matching_emails=matched_emails,
                error_code="IMAP_AUTH_FAILED",
                error_message=f"IMAP login/auth failed: {exc}. Verify IMAP is enabled and use an App Password.",
            )
        except Exception as exc:
            return EmailSyncResult(
                status=RunStatus.ERROR,
                provider="imap",
                folder=folder,
                host=host,
                lookback_days=effective_lookback,
                emails_scanned=scanned,
                matching_emails=matched_emails,
                error_code=type(exc).__name__,
                error_message=f"IMAP sync error: {exc}",
            )
        finally:
            if imap_conn is not None:
                try:
                    imap_conn.logout()
                except Exception:
                    pass


Tier3EmailAlertWorker = EmailAlertWorker
