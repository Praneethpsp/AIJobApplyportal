"""Zero-paid-cost LLM provider abstraction: Gemini Free Tier + Local Ollama fallback.

Strict cost & safety invariants:
- No paid APIs (paid OpenAI API is intentionally blocked).
- No billing activation or automatic upgrades.
- Never retries aggressively on HTTP 429 / quota exhaustion; activates a circuit breaker
  and falls back cleanly to local Ollama (`qwen3.5:9b-q4_K_M`).
- Routine extraction prefers local Ollama to conserve Gemini Free Tier quota.
- Complex semantic reasoning prefers Gemini Helium Free Tier (`HIGH` default; `XHIGH`
  only when explicitly requested) when configured, falling back to Ollama.
- Single local concurrency semaphore protects MacBook Air M4 16 GB RAM.
- SQLite caching keyed by task + JD hash + profile hash avoids repeated inference.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .config import settings
from .database import count_llm_cache, get_llm_cache, set_llm_cache
from .security import redact_pii

logger = logging.getLogger(__name__)

_GEMINI_INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
_GEMINI_API_REVISION = "2026-05-20"
_VALID_THINKING_LEVELS = {"minimal", "low", "medium", "high", "xhigh"}

_state_lock = threading.Lock()
_gemini_cooldown_until: float = 0.0
_gemini_last_error: str = ""
_ollama_semaphore = threading.Semaphore(max(1, settings.ollama_concurrency))


@dataclass
class LLMResult:
    text: str | None = None
    data: dict[str, Any] | None = None
    provider: str = "disabled"
    model: str = ""
    thinking_level: str = ""
    cached: bool = False
    fallback_used: bool = False
    redaction_applied: bool = False
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.data is not None or bool(self.text)


def _sha256(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def normalize_provider(raw: str | None = None) -> str:
    val = str(raw if raw is not None else settings.llm_provider or "disabled")
    # Handle accidental inline comments or surrounding quotes (e.g. from IDE envFile parsing)
    if "#" in val:
        val = val.split("#", 1)[0]
    p = val.strip().strip('"').strip("'").strip().lower()
    if p in ("gemini_free", "gemini", "google", "gemini-helium", "helium"):
        return "gemini_free"
    if p in ("ollama", "local", "local_ollama", "ollama_local", "qwen", "local_only"):
        return "ollama"
    if p == "openai":
        logger.warning("Paid OpenAI API is intentionally disabled (zero-paid-cost policy). Falling back to Ollama if enabled.")
        return "blocked_paid"
    if p and p not in ("disabled", "none", "off"):
        logger.warning(f"Unrecognized LLM_PROVIDER='{p}' — expected 'ollama', 'gemini_free', or 'disabled'.")
    return "disabled"


def _normalize_thinking_level(level: str | None, fallback: str = "high") -> str:
    val = (level or fallback).strip().lower()
    return val if val in _VALID_THINKING_LEVELS else fallback


def _is_gemini_ready() -> tuple[bool, str]:
    provider = normalize_provider()
    if provider != "gemini_free":
        return False, "provider_not_gemini_free"
    if not (settings.gemini_api_key or "").strip():
        return False, "missing_gemini_api_key"
    with _state_lock:
        remaining = _gemini_cooldown_until - time.monotonic()
        if remaining > 0:
            return False, f"cooldown_{int(remaining)}s"
    return True, "ready"


def _trip_gemini_cooldown(seconds: int, reason: str) -> None:
    global _gemini_cooldown_until, _gemini_last_error
    with _state_lock:
        _gemini_cooldown_until = time.monotonic() + max(30, seconds)
        _gemini_last_error = reason
    logger.warning(f"Gemini Free Tier cooldown enabled for {seconds}s: {reason}")


def _extract_gemini_text(payload: dict[str, Any]) -> str:
    direct = payload.get("output_text")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    parts: list[str] = []
    for output in payload.get("outputs") or []:
        if not isinstance(output, dict):
            continue
        if isinstance(output.get("text"), str) and output["text"].strip():
            parts.append(output["text"].strip())
        for block in output.get("content") or []:
            if isinstance(block, dict) and isinstance(block.get("text"), str) and block["text"].strip():
                parts.append(block["text"].strip())
    return "\n".join(parts).strip()


_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_PAID_ONLY_MODEL_HINTS = ("gemini-4-neon", "gpt-4", "gpt-3.5", "claude-", "o1-", "o3-")


def _strip_think_tags(text: str) -> str:
    return _THINK_TAG_RE.sub("", text or "").strip()


def _parse_json_object(raw_text: str) -> dict[str, Any] | None:
    if not raw_text:
        return None
    cleaned = _strip_think_tags(raw_text)
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE).strip()
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            return None
        try:
            parsed = json.loads(match.group(0))
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None


def _validate_required_keys(data: dict[str, Any] | None, required_keys: list[str] | None) -> bool:
    if data is None:
        return False
    if not required_keys:
        return True
    return all(k in data for k in required_keys)


def _call_gemini_free(
    prompt: str,
    system_prompt: str = "",
    thinking_level: str | None = None,
    json_schema: dict[str, Any] | None = None,
    expect_json: bool = False,
) -> tuple[str | None, str, bool]:
    """
    Call Gemini Developer API Free Tier via Interactions REST API.
    Returns (text, error_msg, retryable_format_error).
    """
    ready, reason = _is_gemini_ready()
    if not ready:
        return None, reason, False

    level = _normalize_thinking_level(thinking_level, _normalize_thinking_level(settings.gemini_thinking_level, "high"))
    model_id = (settings.gemini_model or "gemini-helium").strip()
    if any(h in model_id.lower() for h in _PAID_ONLY_MODEL_HINTS):
        logger.warning(f"GEMINI_MODEL='{model_id}' may not be free-tier eligible; recommended free-tier model is 'gemini-helium'.")

    # Hard privacy net: scrub contact PII before sending anything to Gemini Free Tier
    safe_prompt, _ = redact_pii(prompt)
    safe_system, _ = redact_pii(system_prompt) if system_prompt else ("", {})

    body: dict[str, Any] = {
        "model": model_id,
        "input": safe_prompt,
        "generation_config": {"thinking_level": level},
    }
    if safe_system:
        body["system_instruction"] = safe_system
    if expect_json:
        rf: dict[str, Any] = {"type": "text", "mime_type": "application/json"}
        if json_schema:
            rf["schema"] = json_schema
        body["response_format"] = rf

    headers = {
        "x-goog-api-key": settings.gemini_api_key.strip(),
        "Content-Type": "application/json",
        "Api-Revision": _GEMINI_API_REVISION,
    }
    try:
        resp = httpx.post(
            _GEMINI_INTERACTIONS_URL,
            headers=headers,
            json=body,
            timeout=settings.gemini_timeout_seconds,
        )
    except httpx.TimeoutException:
        _trip_gemini_cooldown(120, "timeout")
        return None, "gemini_timeout", False
    except Exception as exc:
        _trip_gemini_cooldown(120, f"network_error:{type(exc).__name__}")
        return None, f"gemini_network_error:{type(exc).__name__}", False

    if resp.status_code == 429:
        _trip_gemini_cooldown(settings.gemini_cooldown_seconds, "quota_exhausted_429")
        return None, "gemini_quota_exhausted", False

    if resp.status_code in (401, 403, 404):
        detail = ""
        try:
            err_obj = resp.json().get("error") or {}
            detail = str(err_obj.get("status") or err_obj.get("message") or "")[:140]
        except Exception:
            detail = ""
        _trip_gemini_cooldown(settings.gemini_cooldown_seconds, f"http_{resp.status_code}:{detail}")
        return None, f"gemini_http_{resp.status_code}", False

    if resp.status_code != 200:
        body_low = (resp.text or "").lower()
        if "quota" in body_low or "resource_exhausted" in body_low or "rate limit" in body_low:
            _trip_gemini_cooldown(settings.gemini_cooldown_seconds, f"quota_http_{resp.status_code}")
            return None, "gemini_quota_exhausted", False
        return None, f"gemini_http_{resp.status_code}", False

    try:
        payload = resp.json()
    except Exception:
        return None, "gemini_invalid_http_json", True

    text = _extract_gemini_text(payload)
    if not text:
        return None, "gemini_empty_output", True
    return text, "", True


def _call_ollama(
    prompt: str,
    system_prompt: str = "",
    json_schema: dict[str, Any] | None = None,
    expect_json: bool = False,
    temperature: float = 0.1,
) -> tuple[str | None, str, bool]:
    """
    Call local Ollama /api/chat with bounded context and concurrency=1 semaphore.
    Returns (text, error_msg, retryable_format_error).
    """
    base_url = (settings.ollama_base_url or "http://localhost:11434").rstrip("/")
    model = settings.ollama_model or "qwen3.5:9b-q4_K_M"
    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
        "think": False,
        "options": {
            "num_ctx": int(settings.ollama_num_ctx),
            "temperature": temperature,
        },
    }
    if expect_json:
        payload["format"] = json_schema if json_schema else "json"

    acquired = _ollama_semaphore.acquire(timeout=settings.ollama_timeout_seconds)
    if not acquired:
        return None, "ollama_busy_timeout", False
    try:
        resp = httpx.post(
            f"{base_url}/api/chat",
            json=payload,
            timeout=settings.ollama_timeout_seconds,
        )
    except httpx.TimeoutException:
        return None, "ollama_timeout", False
    except Exception as exc:
        return None, f"ollama_unavailable:{type(exc).__name__}", False
    finally:
        _ollama_semaphore.release()

    if resp.status_code != 200:
        return None, f"ollama_http_{resp.status_code}", False

    try:
        data = resp.json()
    except Exception:
        return None, "ollama_invalid_http_json", True

    content = _strip_think_tags(str(((data.get("message") or {}).get("content")) or ""))
    if not content:
        return None, "ollama_empty_output", True
    return content, "", True


def _provider_order_for_task(task: str) -> list[str]:
    configured = normalize_provider()
    if configured == "disabled":
        return []
    if configured == "ollama":
        return ["ollama"]
    if configured == "blocked_paid":
        return ["ollama"] if settings.ollama_fallback_enabled else []

    # configured == "gemini_free"
    if task == "extract":
        # Routine extraction prefers local Ollama to conserve Gemini Free Tier quota
        order = ["ollama", "gemini_free"] if settings.ollama_fallback_enabled else ["gemini_free"]
        return order

    # Complex semantic matching, tailoring, and interview reasoning prefer Gemini Helium Free Tier
    order = ["gemini_free"]
    if settings.ollama_fallback_enabled:
        order.append("ollama")
    return order


def _model_for_provider(prov: str) -> str:
    if prov == "gemini_free":
        return (settings.gemini_model or "gemini-helium").strip()
    return (settings.ollama_model or "qwen3.5:9b-q4_K_M").strip()


def _make_cache_key(prov: str, model_name: str, task: str, jd_hash: str, profile_hash: str, thinking_level: str) -> str:
    raw = f"v2|{prov}|{model_name}|{task}|{thinking_level}|{jd_hash}|{profile_hash}"
    return _sha256(raw)


def generate_structured_llm(
    prompt: str,
    *,
    task: str = "analyze",
    system_prompt: str = "",
    json_schema: dict[str, Any] | None = None,
    required_keys: list[str] | None = None,
    thinking_level: str | None = None,
    jd_text: str = "",
    profile_text: str = "",
    use_cache: bool = True,
) -> LLMResult:
    """
    Execute a structured JSON LLM call with task routing, provider-aware SQLite caching,
    schema check, at most one controlled retry on malformed output, PII redaction on cloud,
    and automatic Ollama fallback.
    """
    order = _provider_order_for_task(task)
    if not order:
        return LLMResult(provider="disabled", error="llm_disabled")

    default_level = settings.gemini_extraction_thinking_level if task == "extract" else settings.gemini_thinking_level
    eff_level = _normalize_thinking_level(thinking_level, _normalize_thinking_level(default_level, "high"))

    jd_hash = _sha256(jd_text or prompt)
    profile_hash = _sha256(profile_text)

    last_err = ""
    for idx, prov in enumerate(order):
        if prov == "gemini_free":
            ready, reason = _is_gemini_ready()
            if not ready:
                last_err = reason
                continue
        fallback_used = idx > 0
        model_name = _model_for_provider(prov)
        cache_key = _make_cache_key(prov, model_name, task, jd_hash, profile_hash, eff_level)
        if use_cache and settings.llm_cache_enabled:
            try:
                cached = get_llm_cache(cache_key)
                if cached and isinstance(cached.get("data"), dict) and _validate_required_keys(cached["data"], required_keys):
                    return LLMResult(
                        text=json.dumps(cached["data"]),
                        data=cached["data"],
                        provider=cached["provider"],
                        model=cached["model"],
                        thinking_level=eff_level if prov == "gemini_free" else "off",
                        cached=True,
                        fallback_used=fallback_used,
                        redaction_applied=(prov == "gemini_free"),
                    )
            except Exception as exc:
                logger.debug(f"LLM cache read skipped: {exc}")

        # At most 1 retry strictly for malformed JSON output (never on quota/429/network errors)
        for attempt in range(2):
            cur_prompt = (
                prompt
                if attempt == 0
                else f"{prompt}\n\nIMPORTANT: Your previous output was invalid JSON or missing required keys ({required_keys}). Return strictly one valid JSON object only."
            )
            if prov == "gemini_free":
                raw_text, err, retryable = _call_gemini_free(
                    cur_prompt,
                    system_prompt=system_prompt,
                    thinking_level=eff_level,
                    json_schema=json_schema,
                    expect_json=True,
                )
            else:
                raw_text, err, retryable = _call_ollama(
                    cur_prompt,
                    system_prompt=system_prompt,
                    json_schema=json_schema,
                    expect_json=True,
                )

            if raw_text:
                parsed = _parse_json_object(raw_text)
                if _validate_required_keys(parsed, required_keys):
                    if use_cache and settings.llm_cache_enabled:
                        try:
                            set_llm_cache(cache_key, task, jd_hash, profile_hash, prov, model_name, parsed)
                        except Exception as exc:
                            logger.debug(f"LLM cache write skipped: {exc}")
                    return LLMResult(
                        text=raw_text,
                        data=parsed,
                        provider=prov,
                        model=model_name,
                        thinking_level=eff_level if prov == "gemini_free" else "off",
                        cached=False,
                        fallback_used=fallback_used,
                        redaction_applied=(prov == "gemini_free"),
                    )
                last_err = f"{prov}_malformed_json"
                if attempt == 0:
                    continue
                break

            last_err = err or f"{prov}_failed"
            if not retryable:
                break

    return LLMResult(provider="none", error=last_err or "all_providers_failed")


def generate_llm_completion(
    prompt: str,
    system_prompt: str = "",
    *,
    task: str = "tailor",
    thinking_level: str | None = None,
) -> str | None:
    """
    Free-form text completion helper (used by tailoring/interview enhancement).
    Returns None when disabled or all configured zero-cost providers are unavailable.
    Zero-fabrication invariant: callers must run deterministic fact-check guards on output.
    """
    order = _provider_order_for_task(task)
    if not order:
        return None
    eff_level = _normalize_thinking_level(thinking_level, _normalize_thinking_level(settings.gemini_thinking_level, "high"))

    for prov in order:
        if prov == "gemini_free":
            text, _, _ = _call_gemini_free(prompt, system_prompt=system_prompt, thinking_level=eff_level)
        else:
            text, _, _ = _call_ollama(prompt, system_prompt=system_prompt, expect_json=False, temperature=0.2)
        if text:
            return text
    return None


def is_llm_available() -> bool:
    """Return True if at least one zero-paid-cost provider is configured."""
    return bool(_provider_order_for_task("match"))


def get_llm_status() -> dict[str, Any]:
    """Probe provider configuration, cooldown status, local Ollama model availability, and cache size."""
    provider = normalize_provider()
    gemini_ready, gemini_state = _is_gemini_ready()
    with _state_lock:
        cooldown_secs = max(0, int(_gemini_cooldown_until - time.monotonic()))
        last_gemini_err = _gemini_last_error

    ollama_reachable = False
    ollama_models: list[str] = []
    target_ollama_model = settings.ollama_model or "qwen3.5:9b-q4_K_M"
    ollama_model_present = False
    base_url = (settings.ollama_base_url or "http://localhost:11434").rstrip("/")
    try:
        resp = httpx.get(f"{base_url}/api/tags", timeout=2.0)
        if resp.status_code == 200:
            ollama_reachable = True
            for m in resp.json().get("models") or []:
                name = str(m.get("name") or "")
                if name:
                    ollama_models.append(name)
            ollama_model_present = target_ollama_model in ollama_models
    except Exception:
        ollama_reachable = False

    try:
        cache_entries = count_llm_cache()
    except Exception:
        cache_entries = 0

    return {
        "configured_provider": provider,
        "raw_provider": str(settings.llm_provider or "").split("#", 1)[0].strip().strip('"').strip("'"),
        "zero_paid_cost_policy": True,
        "paid_openai_blocked": True,
        "pii_redaction_enabled": True,
        "gemini_free": {
            "model": settings.gemini_model or "gemini-helium",
            "thinking_level": _normalize_thinking_level(settings.gemini_thinking_level, "high"),
            "extraction_thinking_level": _normalize_thinking_level(settings.gemini_extraction_thinking_level, "low"),
            "api_key_configured": bool((settings.gemini_api_key or "").strip()),
            "ready": gemini_ready,
            "state": gemini_state,
            "cooldown_remaining_seconds": cooldown_secs,
            "last_error": last_gemini_err,
            "free_tier_privacy_note": "Gemini Free Tier may use prompts to improve Google products; use LLM_PROVIDER=ollama for local-only processing.",
        },
        "ollama": {
            "base_url": base_url,
            "model": target_ollama_model,
            "fallback_enabled": bool(settings.ollama_fallback_enabled),
            "reachable": ollama_reachable,
            "model_present": ollama_model_present,
            "available_models": ollama_models,
            "num_ctx": int(settings.ollama_num_ctx),
            "concurrency": int(settings.ollama_concurrency),
        },
        "cache": {
            "enabled": bool(settings.llm_cache_enabled),
            "entries": cache_entries,
        },
    }
