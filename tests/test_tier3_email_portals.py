from __future__ import annotations

import imaplib
from email.message import EmailMessage
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.ingestion_core.email_worker import EmailAlertWorker, Tier3EmailAlertWorker, parse_alert_html_or_urls
from app.ingestion_core.pipeline import UserSearchProfile, score_and_filter_jobs
from app.main import app
from app.portal_config import build_dynamic_email_alert_guide, build_remediation_hint
from app.sources.base import SourceBlockedException
from app.sources.cutshort import CutshortSource, parse_cutshort_alert_email
from app.sources.wellfound import WellfoundSource, parse_wellfound_alert_email
from app.telemetry import RunStatus, classify_http_failure


def _build_raw_email(*, sender: str, subject: str, html_body: str = "", text_body: str = "", msg_id: str = "<m1@test>", date_hdr: str = "Thu, 24 Dec 2026 10:00:00 +0000") -> bytes:
    msg = EmailMessage()
    msg["From"] = sender
    msg["Subject"] = subject
    msg["Message-ID"] = msg_id
    msg["Date"] = date_hdr
    if text_body:
        msg.set_content(text_body)
    if html_body:
        if text_body:
            msg.add_alternative(html_body, subtype="html")
        else:
            msg.set_content(html_body, subtype="html")
    return msg.as_bytes()


class _MockImapClient:
    def __init__(self, messages: dict[bytes, bytes], *, fail_login: bool = False) -> None:
        self._messages = messages
        self._fail_login = fail_login
        self.select_calls: list[tuple[str, bool]] = []
        self.search_calls: list[tuple[Any, ...]] = []
        self.fetch_calls: list[tuple[bytes, str]] = []
        self.logged_out = False

    def login(self, user: str, password: str) -> tuple[str, list[bytes]]:
        if self._fail_login:
            raise imaplib.IMAP4.error("AUTHENTICATIONFAILED")
        return "OK", [b"Logged in"]

    def select(self, folder: str, readonly: bool = False) -> tuple[str, list[bytes]]:
        self.select_calls.append((folder, readonly))
        return "OK", [str(len(self._messages)).encode()]

    def search(self, charset: Any, criteria: str) -> tuple[str, list[bytes]]:
        self.search_calls.append((charset, criteria))
        if not self._messages:
            return "OK", [b""]
        return "OK", [b" ".join(self._messages.keys())]

    def fetch(self, msg_id: bytes, query: str) -> tuple[str, list[Any]]:
        self.fetch_calls.append((msg_id, query))
        raw = self._messages.get(msg_id)
        if not raw:
            return "NO", []
        return "OK", [(b"1 (BODY[] ...)", raw)]

    def logout(self) -> tuple[str, list[bytes]]:
        self.logged_out = True
        return "BYE", []


CUTSHORT_MULTI_HTML = """
<html><body>
  <table>
    <tr>
      <td>
        <a href="https://cutshort.io/job/Senior-Backend-Engineer-at-Razorpay-abc123">Senior Backend Engineer</a>
        <div>Company: Razorpay | Remote - India | ₹35 - 50 LPA | 5-8 years | Java, Go, Microservices</div>
      </td>
    </tr>
    <tr>
      <td>
        <a href="https://email.cutshort.io/track?url=https%3A%2F%2Fcutshort.io%2Fjob%2FStaff-Full-Stack-Engineer-xyz999">Staff Full-Stack Engineer at Cred</a>
        <div>Bengaluru | Not disclosed | 6+ yrs | React, Node.js</div>
      </td>
    </tr>
  </table>
  <a href="https://cutshort.io/unsubscribe">Unsubscribe</a>
</body></html>
"""

CUTSHORT_TEXT = """
Senior Software Engineer at Postman
Remote - India | 40 - 60 LPA | 5+ years
https://cutshort.io/job/Senior-Software-Engineer-Postman-p12345

Backend Engineer at Swiggy
Hyderabad | 20 - 25 LPA
https://cutshort.io/job/Backend-Engineer-Swiggy-s98765
"""

WELLFOUND_MULTI_HTML = """
<html><body>
  <div>
    <article>
      <a href="https://wellfound.com/jobs/301122-senior-backend-engineer">Senior Backend Engineer at Linear</a>
      <p>Remote • Worldwide | $120k – $160k | 0.1% - 0.3% equity | Python, Go, PostgreSQL</p>
    </article>
    <article>
      <a href="https://track.wellfound.com/click?redirect=https%3A%2F%2Fwellfound.com%2Fcompany%2Fvercel%2Fjobs%2F409988-staff-ai-engineer">Staff AI Engineer — Vercel</a>
      <p>Remote - India | ₹45L – ₹65L | 0.05% equity | LLM, Python</p>
    </article>
  </div>
  <a href="https://wellfound.com/unsubscribe">Unsubscribe</a>
</body></html>
"""

WELLFOUND_TEXT = """
Senior Fullstack Engineer at Notion
Remote • APAC | $100k - $140k | 0.2% equity
https://wellfound.com/jobs/556677-senior-fullstack-engineer
"""


# ---------------------------------------------------------------------------
# 1. Cutshort & Wellfound Multi-Job HTML + Plain-Text Fixture Parsing
# ---------------------------------------------------------------------------

def test_cutshort_html_and_text_parsers_with_pipeline_scoring():
    email_ts = "2026-12-24T10:00:00+00:00"
    html_jobs = parse_cutshort_alert_email("Cutshort Job Alerts", CUTSHORT_MULTI_HTML, "alerts@cutshort.io", email_date=email_ts)
    assert len(html_jobs) == 2
    assert html_jobs[0].title == "Senior Backend Engineer"
    assert html_jobs[0].company == "Razorpay"
    assert html_jobs[0].salary == "35 - 50 LPA"
    assert html_jobs[0].work_mode == "remote"
    assert html_jobs[0].posted_at == email_ts
    assert html_jobs[1].url == "https://cutshort.io/job/Staff-Full-Stack-Engineer-xyz999"
    assert html_jobs[1].company == "Cred"
    assert html_jobs[1].salary == ""

    text_jobs = parse_cutshort_alert_email("Cutshort Digest", CUTSHORT_TEXT, "alerts@cutshort.io", email_date=email_ts)
    assert len(text_jobs) == 2
    assert text_jobs[0].salary == "40 - 60 LPA"
    assert text_jobs[1].salary == "20 - 25 LPA"

    prof = UserSearchProfile.from_search_config({
        "target_roles": ["Backend Engineer", "Full Stack", "Software Engineer"],
        "target_locations": ["Remote", "Bangalore", "Hyderabad"],
        "target_country": "India",
        "work_modes": ["any"],
        "min_salary": 33,
        "salary_currency": "INR",
        "salary_tolerance_pct": 10,
        "strict_ctc_filter": True,
    })
    kept, dropped, tel = score_and_filter_jobs(html_jobs + text_jobs, prof)
    assert tel["kept_confirmed_ctc"] == 2  # Razorpay 35-50 LPA, Postman 40-60 LPA
    assert tel["kept_undisclosed_high_prob"] == 1  # Cred undisclosed
    assert tel["dropped_reasons"] == {"salary_too_low": 1}  # Swiggy 20-25 LPA


def test_wellfound_html_and_text_parsers_usd_inr_and_equity():
    email_ts = "2026-12-24T12:00:00+00:00"
    html_jobs = parse_wellfound_alert_email("New matches on Wellfound", WELLFOUND_MULTI_HTML, "hello@wellfound.com", email_date=email_ts)
    assert len(html_jobs) == 2
    assert html_jobs[0].title == "Senior Backend Engineer"
    assert html_jobs[0].company == "Linear"
    assert html_jobs[0].salary == "$120,000 - $160,000"
    assert html_jobs[0].raw_data["equity"] == "0.1% - 0.3% equity"
    assert html_jobs[0].work_mode == "remote"
    assert html_jobs[1].url == "https://wellfound.com/company/vercel/jobs/409988-staff-ai-engineer"
    assert html_jobs[1].company == "Vercel"
    assert html_jobs[1].salary == "45 - 65 LPA"

    text_jobs = parse_wellfound_alert_email("Wellfound Weekly", WELLFOUND_TEXT, "team@angel.co", email_date=email_ts)
    assert len(text_jobs) == 1
    assert text_jobs[0].salary == "$100,000 - $140,000"
    assert text_jobs[0].raw_data["equity"] == "0.2% equity"

    prof = UserSearchProfile.from_search_config({
        "target_roles": ["Backend Engineer", "AI Engineer", "Full Stack"],
        "target_locations": ["Remote"],
        "target_country": "India",
        "work_modes": ["remote"],
        "min_salary": 33,
        "salary_currency": "INR",
        "salary_tolerance_pct": 10,
        "strict_ctc_filter": True,
    })
    kept, dropped, tel = score_and_filter_jobs(html_jobs + text_jobs, prof)
    assert len(kept) == 3 and len(dropped) == 0
    assert tel["kept_confirmed_ctc"] == 3  # USD & INR both convert >= 33 LPA


# ---------------------------------------------------------------------------
# 2. Read-only IMAP BODY.PEEK[] safety & status transitions
# ---------------------------------------------------------------------------

def test_imap_worker_uses_readonly_and_body_peek():
    raw_cut = _build_raw_email(
        sender="alerts@cutshort.io",
        subject="New Cutshort job matches",
        html_body=CUTSHORT_MULTI_HTML,
        msg_id="<cut-1@cutshort.io>",
    )
    raw_wf = _build_raw_email(
        sender="hello@wellfound.com",
        subject="Your Wellfound job digest",
        html_body=WELLFOUND_MULTI_HTML,
        msg_id="<wf-1@wellfound.com>",
    )
    mock_conn = _MockImapClient({b"1": raw_cut, b"2": raw_wf})
    worker = Tier3EmailAlertWorker(imap_factory=lambda _h, _p: mock_conn)
    creds = {
        "imap_host": "imap.gmail.com",
        "imap_port": 993,
        "imap_user": "me@example.com",
        "imap_pass": "app-password",
        "imap_folder": "job-alerts",
    }

    res_cut = worker.sync_portal_alerts("cutshort", creds=creds, lookback_days=14)
    assert res_cut.status == RunStatus.HEALTHY
    assert res_cut.emails_scanned == 2
    assert res_cut.matching_emails == 1
    assert res_cut.jobs_extracted == 2
    assert res_cut.processed_message_ids == ["<wf-1@wellfound.com>", "<cut-1@cutshort.io>"]
    assert mock_conn.select_calls == [("job-alerts", True)]
    assert all(q == "(BODY.PEEK[])" for _, q in mock_conn.fetch_calls)
    assert mock_conn.logged_out is True


def test_tier3_status_transitions_config_missing_auth_and_empty(monkeypatch):
    for var in ("ALERT_EMAIL_IMAP_HOST", "ALERT_EMAIL_IMAP_USER", "ALERT_EMAIL_IMAP_PASS", "GMAIL_OAUTH_CREDENTIALS_JSON"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(
        "app.sources.cutshort.resolve_portal_credentials",
        lambda *_a, **_kw: type("RC", (), {"configured": False, "missing_fields": ["Email Address", "App Password / Secret"], "all_values": lambda self: {}})(),
    )
    with pytest.raises(SourceBlockedException, match="CONFIG_MISSING"):
        CutshortSource().search({"target_roles": ["Backend Engineer"], "candidate_id": 999})

    # Invalid IMAP login -> AUTH_REQUIRED
    bad_conn = _MockImapClient({}, fail_login=True)
    bad_worker = EmailAlertWorker(imap_factory=lambda _h, _p: bad_conn)
    creds = {"imap_host": "imap.gmail.com", "imap_port": 993, "imap_user": "me@example.com", "imap_pass": "wrong", "imap_folder": "INBOX"}
    with pytest.raises(SourceBlockedException) as exc_info:
        WellfoundSource(email_worker=bad_worker).search({"target_roles": ["Backend Engineer"], "resolved_credentials": creds})
    status, _ = classify_http_failure(None, "", exc_info.value.url or "", str(exc_info.value))
    assert status == RunStatus.AUTH_REQUIRED

    # Clean IMAP connection with 0 matching emails -> OK_EMPTY_SOURCE
    empty_conn = _MockImapClient({})
    empty_worker = EmailAlertWorker(imap_factory=lambda _h, _p: empty_conn)
    jobs = CutshortSource(email_worker=empty_worker).search({"target_roles": ["Backend Engineer"], "resolved_credentials": creds})
    assert jobs == []
    hint = build_remediation_hint("cutshort", "OK_EMPTY_SOURCE", tier="tier3_email")
    assert "IMAP connected cleanly" in hint and "Cutshort" in hint


# ---------------------------------------------------------------------------
# 3. Quick Import API endpoint & dynamic Email Alert Setup Guide
# ---------------------------------------------------------------------------

def test_quick_import_endpoint_uses_cutshort_and_wellfound_parsers():
    client = TestClient(app)
    r_cut = client.post(
        "/api/ingestion/quick-import",
        json={"portal_id": "cutshort", "content": CUTSHORT_MULTI_HTML, "persist": False},
    )
    assert r_cut.status_code == 200
    d_cut = r_cut.json()
    assert d_cut["status"] == "ok" and d_cut["raw_found"] == 2

    r_wf = client.post(
        "/api/ingestion/quick-import",
        json={"portal_id": "auto", "content": WELLFOUND_MULTI_HTML, "persist": False},
    )
    assert r_wf.status_code == 200
    d_wf = r_wf.json()
    assert d_wf["status"] == "ok" and d_wf["raw_found"] == 2
    assert d_wf["sample_jobs"][0]["source_id"] == "wellfound"


def test_dynamic_email_alert_guide_reflects_user_config():
    guide = build_dynamic_email_alert_guide(
        "wellfound",
        {
            "target_roles": ["Backend Engineer", "AI Engineer"],
            "target_locations": ["Remote"],
            "work_modes": ["remote"],
            "min_salary": 90000,
            "salary_currency": "USD",
        },
        imap_folder="job-alerts",
        configured=True,
        last_email_synced_at="2026-12-24T12:00:00+00:00",
        base_steps=["Step 1"],
    )
    assert "Backend Engineer, AI Engineer" in guide["saved_search_filter"]
    assert "Remote" in guide["saved_search_filter"]
    assert "90000 USD" in guide["saved_search_filter"]
    assert guide["forward_label"] == "job-alerts"
    assert guide["last_email_synced_at"] == "2026-12-24T12:00:00+00:00"
