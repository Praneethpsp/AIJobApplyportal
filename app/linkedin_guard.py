"""Shared thread-safe rate-limit circuit breaker and pacing guard for LinkedIn public endpoints."""

from __future__ import annotations

import logging
import random
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

DEFAULT_COOLDOWN_SECONDS = 1800  # 30 minutes
MAX_COOLDOWN_SECONDS = 7200      # 2 hours max Retry-After honor
MIN_REQUEST_SPACING_SECONDS = 3.0
LINKEDIN_CONCURRENCY_LIMIT = 1

_LOCK = threading.Lock()
_SEMAPHORE = threading.Semaphore(LINKEDIN_CONCURRENCY_LIMIT)
_COOLDOWN_UNTIL: float = 0.0
_LAST_REQUEST_AT: float = 0.0
_LOGGED_THIS_COOLDOWN: bool = False


def is_linkedin_url_or_source(url: str = "", source: str = "") -> bool:
    """Return True if URL host is linkedin.com or source is 'linkedin'."""
    if str(source or "").strip().lower() == "linkedin":
        return True
    raw = str(url or "").strip().lower()
    if not raw:
        return False
    try:
        host = (urlparse(raw).hostname or "").lower()
    except Exception:
        return "linkedin.com" in raw
    return host == "linkedin.com" or host.endswith(".linkedin.com")


def is_linkedin_rate_limited(status_code: int, final_url: str = "") -> bool:
    """Detect LinkedIn rate limits (429), bot walls (403, 999), and authwall redirects."""
    if status_code in (403, 429, 999):
        return True
    final_l = str(final_url or "").lower()
    if any(marker in final_l for marker in ("/authwall", "/uas/login", "/checkpoint/")):
        return True
    return False


def cooldown_remaining_seconds() -> int:
    """Return remaining seconds on the active LinkedIn cooldown window (persisted across restarts)."""
    global _COOLDOWN_UNTIL
    with _LOCK:
        rem = max(0, int(_COOLDOWN_UNTIL - time.monotonic()))
    if rem > 0:
        return rem
    try:
        from .database import get_portal_cooldown

        persisted = get_portal_cooldown("linkedin")
        if persisted and int(persisted.get("remaining_seconds") or 0) > 0:
            persisted_rem = int(persisted["remaining_seconds"])
            with _LOCK:
                _COOLDOWN_UNTIL = max(_COOLDOWN_UNTIL, time.monotonic() + persisted_rem)
            return persisted_rem
    except Exception:
        pass
    return 0


def is_linkedin_in_cooldown() -> bool:
    """Return True while LinkedIn public endpoints are inside a tripped cooldown window."""
    return cooldown_remaining_seconds() > 0


def reset_linkedin_cooldown() -> None:
    """Clear cooldown and request-spacing timers (primarily for isolated test runs)."""
    global _COOLDOWN_UNTIL, _LAST_REQUEST_AT, _LOGGED_THIS_COOLDOWN
    with _LOCK:
        _COOLDOWN_UNTIL = 0.0
        _LAST_REQUEST_AT = 0.0
        _LOGGED_THIS_COOLDOWN = False
    try:
        from .database import clear_portal_cooldown

        clear_portal_cooldown("linkedin")
    except Exception:
        pass


def _parse_retry_after(headers: Any) -> int | None:
    if not headers:
        return None
    try:
        raw = headers.get("retry-after") or headers.get("Retry-After")
    except Exception:
        raw = None
    if not raw:
        return None
    try:
        secs = int(float(str(raw).strip()))
        return max(60, min(MAX_COOLDOWN_SECONDS, secs))
    except (ValueError, TypeError):
        return None


def record_linkedin_rate_limit(
    status_code: int = 429,
    headers: Any = None,
    context: str = "linkedin",
    default_seconds: int = DEFAULT_COOLDOWN_SECONDS,
) -> int:
    """
    Trip the shared LinkedIn circuit-breaker cooldown atomically.
    Logs a single informative warning per cooldown episode to avoid log floods.
    """
    global _COOLDOWN_UNTIL, _LOGGED_THIS_COOLDOWN
    duration = _parse_retry_after(headers) or default_seconds
    now = time.monotonic()

    should_log = False
    with _LOCK:
        was_active = now < _COOLDOWN_UNTIL
        _COOLDOWN_UNTIL = max(_COOLDOWN_UNTIL, now + duration)
        if not was_active or not _LOGGED_THIS_COOLDOWN:
            _LOGGED_THIS_COOLDOWN = True
            should_log = True

    try:
        from .database import set_portal_cooldown

        set_portal_cooldown(
            "linkedin",
            cooldown_until_epoch=time.time() + duration,
            retry_after_seconds=duration,
            http_status=status_code,
            reason=f"LinkedIn HTTP {status_code} during {context}",
        )
    except Exception:
        pass

    if should_log:
        mins = max(1, round(duration / 60))
        logger.warning(
            "LinkedIn public endpoint rate limited/blocked (HTTP %s during %s). "
            "Engaging %dm cooldown and switching LinkedIn calls to browser-manual fallback.",
            status_code,
            context,
            mins,
        )
    return duration


@contextmanager
def linkedin_request_slot(min_spacing: float = MIN_REQUEST_SPACING_SECONDS) -> Iterator[None]:
    """
    Bound concurrent LinkedIn HTTP calls across worker threads and pace consecutive requests
    to reduce guest-API burst throttling.
    """
    global _LAST_REQUEST_AT
    _SEMAPHORE.acquire()
    try:
        sleep_needed = 0.0
        with _LOCK:
            now = time.monotonic()
            if _LAST_REQUEST_AT > 0:
                elapsed = now - _LAST_REQUEST_AT
                if elapsed < min_spacing:
                    sleep_needed = (min_spacing - elapsed) + random.uniform(0.05, 0.25)
            _LAST_REQUEST_AT = now + sleep_needed
        if sleep_needed > 0:
            time.sleep(sleep_needed)
        yield
    finally:
        _SEMAPHORE.release()
