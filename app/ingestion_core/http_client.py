from __future__ import annotations

import logging
import random
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

import httpx

from ..telemetry import (
    RunStatus,
    classify_http_failure,
    ensure_httpx_secret_filter,
    is_debug_scraper_enabled,
    redact_url_secrets,
    sanitize_preview,
)

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENTS = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
]


@dataclass
class HttpFetchResult:
    ok: bool
    url: str
    final_url: str = ""
    http_status: int | None = None
    text: str = ""
    json_data: Any = None
    headers: dict[str, str] = field(default_factory=dict)
    latency_ms: int = 0
    attempts: int = 0
    status: RunStatus = RunStatus.HEALTHY
    error_code: str = ""
    error_message: str = ""
    response_preview: str = ""
    retry_after_seconds: int | None = None
    next_eligible_run_at: str | None = None


def parse_retry_after_seconds(headers: Any, default_seconds: int = 1800, max_seconds: int = 7200) -> int:
    if not headers:
        return default_seconds
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if not raw:
        return default_seconds
    try:
        secs = int(float(str(raw).strip()))
        return max(30, min(max_seconds, secs))
    except (TypeError, ValueError):
        return default_seconds


class DomainRateLimiter:
    """Thread-safe per-domain pacer enforcing min/max random jitter between requests."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_allowed: dict[str, float] = {}

    def acquire(self, domain: str, delay_min_ms: int = 300, delay_max_ms: int = 800) -> float:
        key = (domain or "default").lower()
        lo = max(0, int(delay_min_ms)) / 1000.0
        hi = max(lo, int(delay_max_ms) / 1000.0)
        sleep_for = 0.0
        with self._lock:
            now = time.monotonic()
            scheduled = self._next_allowed.get(key, 0.0)
            if scheduled > now:
                sleep_for = scheduled - now
            jitter = random.uniform(lo, hi) if hi > 0 else 0.0
            self._next_allowed[key] = max(now, scheduled) + jitter
        if sleep_for > 0:
            time.sleep(sleep_for)
        return sleep_for


_GLOBAL_LIMITER = DomainRateLimiter()


class Tier1HttpClient:
    """
    Shared Tier 1 HTTP client:
    - Zero browser overhead
    - Realistic headers + same-origin Referer support
    - Per-domain pacing with random jitter
    - Bounded retries with exponential backoff on 429/503/transient network failures
    - Persistent portal cooldown integration (via SQLite portal_cooldowns table)
    - DEBUG_SCRAPER verbose console tracing
    """

    def __init__(
        self,
        *,
        site_id: str,
        delay_min_ms: int = 300,
        delay_max_ms: int = 900,
        max_retries: int = 2,
        timeout: float = 12.0,
        cooldown_minutes_on_429: int = 30,
        rate_limiter: DomainRateLimiter | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Any = time.sleep,
    ) -> None:
        self.site_id = site_id
        self.delay_min_ms = delay_min_ms
        self.delay_max_ms = delay_max_ms
        self.max_retries = max(0, int(max_retries))
        self.timeout = timeout
        self.cooldown_minutes_on_429 = max(1, int(cooldown_minutes_on_429))
        self._limiter = rate_limiter or _GLOBAL_LIMITER
        self._transport = transport
        self._sleep = sleep_fn

    def _build_headers(self, extra_headers: dict[str, str] | None = None, accept_json: bool = False) -> dict[str, str]:
        ua = random.choice(DEFAULT_USER_AGENTS)
        headers = {
            "User-Agent": ua,
            "Accept-Language": "en-US,en;q=0.9",
            "Accept": (
                "application/json, text/plain, */*"
                if accept_json
                else "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
            ),
            "Sec-Fetch-Dest": "empty" if accept_json else "document",
            "Sec-Fetch-Mode": "cors" if accept_json else "navigate",
        }
        if extra_headers:
            headers.update(extra_headers)
        return headers

    def _check_persisted_cooldown(self, url: str) -> HttpFetchResult | None:
        try:
            from ..database import get_portal_cooldown

            cd = get_portal_cooldown(self.site_id)
            if cd and cd.get("remaining_seconds", 0) > 0:
                rem = int(cd["remaining_seconds"])
                next_at = datetime.fromtimestamp(float(cd["cooldown_until_epoch"]), tz=timezone.utc).isoformat()
                return HttpFetchResult(
                    ok=False,
                    url=url,
                    final_url=url,
                    http_status=cd.get("http_status") or 429,
                    status=RunStatus.RATE_LIMITED_COOLDOWN,
                    error_code="COOLDOWN_ACTIVE",
                    error_message=f"Portal '{self.site_id}' in persisted cooldown ({max(1, (rem + 59) // 60)}m remaining).",
                    retry_after_seconds=rem,
                    next_eligible_run_at=next_at,
                )
        except Exception as exc:
            logger.debug("Cooldown lookup skipped for %s: %s", self.site_id, exc)
        return None

    def _persist_cooldown(self, http_status: int, retry_after_seconds: int, reason: str) -> str:
        until_epoch = time.time() + retry_after_seconds
        next_at = datetime.fromtimestamp(until_epoch, tz=timezone.utc).isoformat()
        try:
            from ..database import set_portal_cooldown

            set_portal_cooldown(
                self.site_id,
                cooldown_until_epoch=until_epoch,
                retry_after_seconds=retry_after_seconds,
                http_status=http_status,
                reason=reason,
            )
        except Exception as exc:
            logger.debug("Failed persisting cooldown for %s: %s", self.site_id, exc)
        return next_at

    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        headers: dict[str, str] | None = None,
        accept_json: bool = False,
        respect_cooldown: bool = True,
    ) -> HttpFetchResult:
        ensure_httpx_secret_filter()
        safe_url = redact_url_secrets(url)
        if respect_cooldown:
            cooled = self._check_persisted_cooldown(safe_url)
            if cooled is not None:
                return cooled

        domain = (urlparse(url).hostname or self.site_id).lower()
        req_headers = self._build_headers(headers, accept_json=accept_json)
        started = time.monotonic()
        last_result: HttpFetchResult | None = None

        with httpx.Client(timeout=self.timeout, follow_redirects=True, transport=self._transport) as client:
            for attempt in range(1, self.max_retries + 2):
                self._limiter.acquire(domain, self.delay_min_ms, self.delay_max_ms)
                try:
                    if is_debug_scraper_enabled():
                        logger.info("[DEBUG_SCRAPER] %s %s %s (attempt %d)", self.site_id, method.upper(), safe_url, attempt)
                    resp = client.request(method.upper(), url, params=params, json=json_body, headers=req_headers)
                    latency_ms = int((time.monotonic() - started) * 1000)
                    resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                    body_text = resp.text or ""
                    final_url = redact_url_secrets(str(resp.url))

                    if is_debug_scraper_enabled():
                        logger.info(
                            "[DEBUG_SCRAPER] %s <- HTTP %d (%dms, %d bytes) final_url=%s",
                            self.site_id,
                            resp.status_code,
                            latency_ms,
                            len(body_text),
                            final_url,
                        )

                    # Retryable transient status codes
                    if resp.status_code in (429, 503):
                        retry_secs = parse_retry_after_seconds(
                            resp.headers,
                            default_seconds=self.cooldown_minutes_on_429 * 60,
                        )
                        if attempt <= self.max_retries:
                            backoff = min(10.0, (2 ** (attempt - 1)) + random.uniform(0.2, 0.7))
                            self._sleep(backoff)
                            continue
                        status, err_code = (
                            (RunStatus.RATE_LIMITED_COOLDOWN, f"HTTP_{resp.status_code}")
                            if resp.status_code == 429
                            else (RunStatus.ERROR, f"HTTP_{resp.status_code}")
                        )
                        next_at = None
                        if resp.status_code == 429:
                            next_at = self._persist_cooldown(resp.status_code, retry_secs, f"HTTP 429 from {domain}")
                        return HttpFetchResult(
                            ok=False,
                            url=safe_url,
                            final_url=final_url,
                            http_status=resp.status_code,
                            text=body_text,
                            headers=resp_headers,
                            latency_ms=latency_ms,
                            attempts=attempt,
                            status=status,
                            error_code=err_code,
                            error_message=f"HTTP {resp.status_code} from {final_url} after {attempt} attempt(s).",
                            response_preview=sanitize_preview(body_text, 500),
                            retry_after_seconds=retry_secs if resp.status_code == 429 else None,
                            next_eligible_run_at=next_at,
                        )

                    # Non-2xx or challenge bodies
                    if resp.status_code >= 400:
                        status, err_code = classify_http_failure(resp.status_code, body_text, final_url)
                        return HttpFetchResult(
                            ok=False,
                            url=safe_url,
                            final_url=final_url,
                            http_status=resp.status_code,
                            text=body_text,
                            headers=resp_headers,
                            latency_ms=latency_ms,
                            attempts=attempt,
                            status=status,
                            error_code=err_code,
                            error_message=f"HTTP {resp.status_code} from {final_url}",
                            response_preview=sanitize_preview(body_text, 500),
                        )

                    # Detect soft WAF / CSR shells returned with HTTP 200
                    json_data: Any = None
                    content_type = resp_headers.get("content-type", "").lower()
                    if accept_json or "application/json" in content_type:
                        try:
                            json_data = resp.json()
                        except ValueError as exc:
                            soft_status, soft_code = classify_http_failure(resp.status_code, body_text, final_url)
                            if soft_status in {RunStatus.WAF_CHALLENGE, RunStatus.AUTH_REQUIRED, RunStatus.CSR_EMPTY_SHELL}:
                                return HttpFetchResult(
                                    ok=False,
                                    url=url,
                                    final_url=final_url,
                                    http_status=resp.status_code,
                                    text=body_text,
                                    headers=resp_headers,
                                    latency_ms=latency_ms,
                                    attempts=attempt,
                                    status=soft_status,
                                    error_code=soft_code,
                                    error_message=f"Expected JSON but received {soft_status.value} HTML/text.",
                                    response_preview=sanitize_preview(body_text, 500),
                                )
                            return HttpFetchResult(
                                ok=False,
                                url=url,
                                final_url=final_url,
                                http_status=resp.status_code,
                                text=body_text,
                                headers=resp_headers,
                                latency_ms=latency_ms,
                                attempts=attempt,
                                status=RunStatus.PARSE_SCHEMA_DRIFT,
                                error_code="INVALID_JSON",
                                error_message=f"JSON decode error: {exc}",
                                response_preview=sanitize_preview(body_text, 500),
                            )

                    return HttpFetchResult(
                        ok=True,
                        url=safe_url,
                        final_url=final_url,
                        http_status=resp.status_code,
                        text=body_text,
                        json_data=json_data,
                        headers=resp_headers,
                        latency_ms=latency_ms,
                        attempts=attempt,
                        status=RunStatus.HEALTHY,
                    )
                except httpx.RequestError as exc:
                    latency_ms = int((time.monotonic() - started) * 1000)
                    safe_err = redact_url_secrets(str(exc))
                    last_result = HttpFetchResult(
                        ok=False,
                        url=safe_url,
                        final_url=safe_url,
                        http_status=None,
                        latency_ms=latency_ms,
                        attempts=attempt,
                        status=RunStatus.ERROR,
                        error_code=type(exc).__name__,
                        error_message=f"Network error: {safe_err}",
                        response_preview=sanitize_preview(safe_err, 500),
                    )
                    if attempt <= self.max_retries:
                        self._sleep(min(6.0, 2 ** (attempt - 1)))
                        continue
                    return last_result

        return last_result or HttpFetchResult(
            ok=False,
            url=url,
            status=RunStatus.ERROR,
            error_code="UNKNOWN_HTTP_FAILURE",
            error_message="HTTP request exited without a response.",
        )

    def get(self, url: str, **kwargs: Any) -> HttpFetchResult:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> HttpFetchResult:
        return self.request("POST", url, **kwargs)
