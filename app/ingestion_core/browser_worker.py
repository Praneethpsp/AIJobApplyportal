from __future__ import annotations

import logging
import os
import random
import re
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from ..telemetry import RunStatus, classify_http_failure, is_debug_scraper_enabled, sanitize_preview

logger = logging.getLogger(__name__)

# Hard global RAM guard: only 1 stealth browser job runs at a time.
MAX_CONCURRENT_BROWSER_JOBS = 1


def resolve_browser_headless(override: bool | None = None) -> bool:
    """Resolve headless mode from explicit override or `BROWSER_HEADLESS` env var (default True)."""
    if override is not None:
        return bool(override)
    raw = os.getenv("BROWSER_HEADLESS", "true").strip().lower()
    if raw in {"0", "false", "no", "off", "headed", "headful"}:
        return False
    return True


def detect_browser_engine() -> dict[str, Any]:
    """Honestly detect available Tier 2 browser engine (Patchright preferred over Playwright)."""
    patchright_ok = False
    playwright_ok = False
    try:
        import patchright  # noqa: F401
        patchright_ok = True
    except ImportError:
        pass
    try:
        import playwright  # noqa: F401
        playwright_ok = True
    except ImportError:
        pass
    chrome_app = os.path.exists("/Applications/Google Chrome.app") or bool(shutil.which("google-chrome"))
    engine = "patchright" if patchright_ok else ("playwright" if playwright_ok else "unavailable")
    return {
        "engine": engine,
        "patchright_available": patchright_ok,
        "playwright_available": playwright_ok,
        "system_chrome_available": chrome_app,
        "headless_default": resolve_browser_headless(),
        "max_concurrent_browser_jobs": MAX_CONCURRENT_BROWSER_JOBS,
    }


@dataclass
class CapturedResponse:
    url: str
    status: int
    content_type: str
    page_url: str = ""
    json_payload: Any = None
    text_preview: str = ""


@dataclass
class BrowserCaptureResult:
    ok: bool
    engine: str
    target_url: str
    final_url: str = ""
    http_status: int | None = None
    captured: list[CapturedResponse] = field(default_factory=list)
    pages_visited: int = 0
    channel_used: str = ""
    headless: bool = True
    status: RunStatus = RunStatus.OK_EMPTY_SOURCE
    latency_ms: int = 0
    error_code: str = ""
    error_message: str = ""
    response_preview: str = ""


def _is_challenge_html(text: str) -> bool:
    low = (text or "").lower()
    return any(
        marker in low
        for marker in (
            "access denied",
            "reference #",
            "errors.edgesuite.net",
            "akamai",
            "just a moment",
            "cf-turnstile",
            "attention required! | cloudflare",
            "verify you are human",
        )
    )


class BrowserWorkerPool:
    """
    Tier 2 Shared Stealth Browser Worker (Passive Network Interception).
    Follows Patchright stealth best practices:
    - Prefers Patchright with real Chrome (`channel="chrome"`), falling back to Chromium.
    - Uses `launch_persistent_context` with a fresh temporary `user_data_dir` cleaned up
      after every run so stale Akamai/bot cookies never poison future runs.
    - Sets `no_viewport=True` and NEVER injects custom `user_agent` or `extra_http_headers`
      that create TLS/JS fingerprint mismatches.
    - Enforces `max_concurrent_browser_jobs = 1`.
    - Passively captures XHR/Fetch JSON via `page.on("response")`; never attempts to solve
      or bypass CAPTCHAs, Turnstile, or WAF challenges.
    """

    def __init__(self, max_concurrency: int = MAX_CONCURRENT_BROWSER_JOBS) -> None:
        self._max_concurrency = max(1, int(max_concurrency))
        self._semaphore = threading.Semaphore(self._max_concurrency)

    def _import_sync_playwright(self) -> tuple[str, Any]:
        try:
            from patchright.sync_api import sync_playwright  # type: ignore[import-not-found]
            return "patchright", sync_playwright
        except ImportError:
            pass
        try:
            from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]
            return "playwright", sync_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Neither patchright nor playwright is installed. Run `pip install patchright && patchright install chrome`."
            ) from exc

    @staticmethod
    def _launch_ephemeral_context(p: Any, user_data_dir: str, headless: bool) -> tuple[Any, str]:
        """
        Launch a clean persistent context in `user_data_dir` using real Chrome when available,
        falling back to bundled Chromium without spoofing UA/headers/viewport.
        """
        base_kwargs: dict[str, Any] = {
            "user_data_dir": user_data_dir,
            "headless": headless,
            "no_viewport": True,
        }
        last_exc: Exception | None = None
        for channel in ("chrome", None):
            kwargs = dict(base_kwargs)
            if channel:
                kwargs["channel"] = channel
            try:
                ctx = p.chromium.launch_persistent_context(**kwargs)
                return ctx, (channel or "chromium")
            except Exception as exc:
                last_exc = exc
                logger.debug("Browser launch failed for channel=%r headless=%s: %s", channel, headless, exc)
                continue
        raise RuntimeError(f"Failed to launch Chrome/Chromium via browser worker: {last_exc}")

    def capture_json_sequence(
        self,
        urls: list[str],
        *,
        capture_url_pattern: str,
        wait_for_ms: int = 5000,
        timeout_ms: int = 30000,
        delay_min_ms: int = 2500,
        delay_max_ms: int = 5000,
        headless: bool | None = None,
    ) -> BrowserCaptureResult:
        """
        Visit one or more URLs sequentially inside a single fresh temporary Chrome profile,
        passively intercepting JSON XHR/Fetch responses matching `capture_url_pattern`.
        Halts immediately if a WAF/403/406/429 challenge occurs.
        """
        started = time.monotonic()
        effective_headless = resolve_browser_headless(headless)
        if not urls:
            return BrowserCaptureResult(
                ok=False,
                engine=detect_browser_engine()["engine"],
                target_url="",
                headless=effective_headless,
                status=RunStatus.OK_EMPTY_SOURCE,
                error_code="EMPTY_URL_LIST",
                error_message="No target URLs supplied to browser worker.",
            )

        pattern = re.compile(capture_url_pattern, re.IGNORECASE)
        all_captured: list[CapturedResponse] = []
        ok_json: list[CapturedResponse] = []
        pages_visited = 0
        channel_used = ""
        engine = "unavailable"
        last_url = urls[0]
        last_nav_status: int | None = None
        last_page_html = ""
        block_reason: tuple[RunStatus, str, int | None, str] | None = None

        if not self._semaphore.acquire(timeout=90):
            return BrowserCaptureResult(
                ok=False,
                engine=detect_browser_engine()["engine"],
                target_url=urls[0],
                headless=effective_headless,
                status=RunStatus.ERROR,
                latency_ms=int((time.monotonic() - started) * 1000),
                error_code="BROWSER_BUSY",
                error_message="Tier 2 browser worker pool busy (max_concurrent_browser_jobs=1).",
            )

        tmp_profile_dir = tempfile.mkdtemp(prefix="tier2_browser_")
        try:
            engine, sync_playwright_fn = self._import_sync_playwright()
            with sync_playwright_fn() as p:
                context, channel_used = self._launch_ephemeral_context(p, tmp_profile_dir, effective_headless)
                try:
                    page = context.pages[0] if context.pages else context.new_page()
                    current_page_target = {"url": urls[0]}
                    page_hit_flag = {"got_json": False, "blocked_status": None, "blocked_preview": ""}

                    def _on_response(response: Any) -> None:
                        try:
                            r_url = str(response.url or "")
                            if not pattern.search(r_url):
                                return
                            r_status = int(response.status)
                            headers = response.headers or {}
                            ctype = str(headers.get("content-type", "")).lower()
                            if is_debug_scraper_enabled():
                                logger.info(
                                    "[DEBUG_SCRAPER][%s/%s headless=%s] XHR %d %s (%s)",
                                    engine,
                                    channel_used,
                                    effective_headless,
                                    r_status,
                                    r_url,
                                    ctype,
                                )
                            payload = None
                            preview = ""
                            if r_status == 200 and "json" in ctype:
                                try:
                                    payload = response.json()
                                except Exception:
                                    try:
                                        preview = sanitize_preview(response.text(), 500)
                                    except Exception:
                                        preview = ""
                            else:
                                try:
                                    preview = sanitize_preview(response.text(), 500)
                                except Exception:
                                    preview = ""
                                if r_status in (403, 406, 429):
                                    page_hit_flag["blocked_status"] = r_status
                                    page_hit_flag["blocked_preview"] = preview

                            rec = CapturedResponse(
                                url=r_url,
                                status=r_status,
                                content_type=ctype,
                                page_url=current_page_target["url"],
                                json_payload=payload,
                                text_preview=preview,
                            )
                            all_captured.append(rec)
                            if r_status == 200 and payload is not None:
                                ok_json.append(rec)
                                page_hit_flag["got_json"] = True
                        except Exception as exc:
                            logger.debug("Response listener error: %s", exc)

                    page.on("response", _on_response)

                    for idx, target_url in enumerate(urls):
                        if idx > 0:
                            lo = max(0.0, int(delay_min_ms) / 1000.0)
                            hi = max(lo, int(delay_max_ms) / 1000.0)
                            wait_s = random.uniform(lo, hi)
                            if is_debug_scraper_enabled():
                                logger.info("[DEBUG_SCRAPER] browser pacing sleep %.2fs before page %d/%d", wait_s, idx + 1, len(urls))
                            time.sleep(wait_s)

                        current_page_target["url"] = target_url
                        page_hit_flag["got_json"] = False
                        page_hit_flag["blocked_status"] = None
                        page_hit_flag["blocked_preview"] = ""
                        last_url = target_url

                        nav_resp = page.goto(target_url, wait_until="domcontentloaded", timeout=timeout_ms)
                        pages_visited += 1
                        last_nav_status = int(nav_resp.status) if nav_resp is not None else None

                        # Poll briefly in slices so we return promptly once XHR JSON lands or block hits
                        elapsed_wait = 0
                        poll_step = 400
                        max_wait = max(1000, int(wait_for_ms))
                        while elapsed_wait < max_wait:
                            if page_hit_flag["got_json"] or page_hit_flag["blocked_status"] is not None:
                                # Allow any secondary/sibling XHR to settle briefly
                                page.wait_for_timeout(500)
                                break
                            page.wait_for_timeout(poll_step)
                            elapsed_wait += poll_step

                        last_url = str(page.url or target_url)
                        try:
                            last_page_html = page.content() or ""
                        except Exception:
                            last_page_html = ""

                        if page_hit_flag["blocked_status"] is not None:
                            b_status = int(page_hit_flag["blocked_status"])
                            b_prev = page_hit_flag["blocked_preview"]
                            classified, err_code = classify_http_failure(b_status, b_prev or last_page_html[:4000], last_url)
                            block_reason = (classified, err_code, b_status, b_prev or last_page_html[:500])
                            break

                        if last_nav_status in (403, 406, 429) or _is_challenge_html(last_page_html[:6000]):
                            classified, err_code = classify_http_failure(last_nav_status, last_page_html[:4000], last_url)
                            if classified == RunStatus.ERROR:
                                classified, err_code = RunStatus.WAF_CHALLENGE, f"WAF_{last_nav_status or 200}"
                            block_reason = (classified, err_code, last_nav_status, last_page_html[:500])
                            break

                        if not page_hit_flag["got_json"] and idx == 0:
                            # First page returned no matching XHR JSON — stop rather than looping blindly
                            break
                finally:
                    try:
                        context.close()
                    except Exception:
                        pass
        except Exception as exc:
            return BrowserCaptureResult(
                ok=False,
                engine=engine,
                target_url=urls[0],
                final_url=last_url,
                pages_visited=pages_visited,
                channel_used=channel_used,
                headless=effective_headless,
                status=RunStatus.ERROR,
                latency_ms=int((time.monotonic() - started) * 1000),
                error_code=type(exc).__name__,
                error_message=str(exc),
                response_preview=sanitize_preview(str(exc), 500),
            )
        finally:
            shutil.rmtree(tmp_profile_dir, ignore_errors=True)
            self._semaphore.release()

        latency_ms = int((time.monotonic() - started) * 1000)
        if ok_json:
            return BrowserCaptureResult(
                ok=True,
                engine=engine,
                target_url=urls[0],
                final_url=last_url,
                http_status=200,
                captured=ok_json,
                pages_visited=pages_visited,
                channel_used=channel_used,
                headless=effective_headless,
                status=RunStatus.HEALTHY,
                latency_ms=latency_ms,
            )

        if block_reason is not None:
            classified, err_code, err_status, err_preview = block_reason
        else:
            first_err_status = next((c.status for c in all_captured if c.status >= 400), last_nav_status)
            first_err_preview = next((c.text_preview for c in all_captured if c.text_preview), "")
            err_preview = first_err_preview or last_page_html
            err_status = first_err_status
            classified, err_code = classify_http_failure(first_err_status, err_preview[:4000], last_url)
            if classified == RunStatus.ERROR and last_nav_status == 200:
                classified = RunStatus.CSR_EMPTY_SHELL
                err_code = "NO_MATCHING_XHR_JSON"

        mode_hint = "headless=True" if effective_headless else "headless=False"
        return BrowserCaptureResult(
            ok=False,
            engine=engine,
            target_url=urls[0],
            final_url=last_url,
            http_status=err_status,
            captured=all_captured,
            pages_visited=pages_visited,
            channel_used=channel_used,
            headless=effective_headless,
            status=classified,
            latency_ms=latency_ms,
            error_code=err_code,
            error_message=(
                f"Browser ({engine}/{channel_used}, {mode_hint}) hit {classified.value} "
                f"(HTTP {err_status or '-'}) on {last_url}; captured 0 matching 200 JSON responses."
            ),
            response_preview=sanitize_preview(err_preview, 500),
        )

    def capture_json_responses(
        self,
        url: str,
        *,
        capture_url_pattern: str,
        wait_for_ms: int = 4500,
        timeout_ms: int = 25000,
        headless: bool | None = None,
    ) -> BrowserCaptureResult:
        """Single-URL wrapper preserving backward compatibility."""
        return self.capture_json_sequence(
            [url],
            capture_url_pattern=capture_url_pattern,
            wait_for_ms=wait_for_ms,
            timeout_ms=timeout_ms,
            headless=headless,
        )


browser_worker_pool = BrowserWorkerPool()
