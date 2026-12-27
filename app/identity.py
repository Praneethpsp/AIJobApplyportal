from __future__ import annotations

import hashlib
import json
import re
from enum import Enum
from typing import Any


class IdentityTrust(str, Enum):
    """Server-side trust classification for a job record's external_id."""

    VERIFIED_NATIVE = "verified_native"  # Reliable provider-native posting/req ID scoped to its provider
    TRUSTED_SCOPED = "trusted_scoped"    # Stable upstream GUID/URL identity from a server-fetched connector
    UNTRUSTED = "untrusted"              # Fail-closed default: client, parser, context-free, or hash-derived IDs


EXTERNAL_ID_TRUST_KEY = "_identity_trust"
_TRUSTED_LEVELS = frozenset({IdentityTrust.VERIFIED_NATIVE, IdentityTrust.TRUSTED_SCOPED})
_ASCII_DIGITS_RE = re.compile(r"[0-9]+")
_ASCII_SIGNED_INT_RE = re.compile(r"-?[0-9]+")


def is_ascii_digits(value: Any) -> bool:
    """Return True only when value is a non-empty ASCII digit string ([0-9]+)."""
    return isinstance(value, str) and _ASCII_DIGITS_RE.fullmatch(value) is not None


def is_ascii_signed_int(value: Any) -> bool:
    """Return True only when value is a non-empty signed ASCII integer string (-?[0-9]+)."""
    return isinstance(value, str) and _ASCII_SIGNED_INT_RE.fullmatch(value) is not None


def normalize_identity_trust(value: Any) -> IdentityTrust:
    """Resolve an internal trust classification, failing closed to UNTRUSTED."""
    if isinstance(value, IdentityTrust):
        return value
    if isinstance(value, str):
        cleaned = value.strip().lower()
        for member in IdentityTrust:
            if member.value == cleaned:
                return member
    return IdentityTrust.UNTRUSTED


def is_trusted_identity(value: Any) -> bool:
    return normalize_identity_trust(value) in _TRUSTED_LEVELS


def strip_internal_identity_fields(payload: dict[str, Any]) -> dict[str, Any]:
    """Strip underscore-prefixed internal control keys from untrusted external payloads."""
    return {
        k: v
        for k, v in payload.items()
        if not (isinstance(k, str) and (k.startswith("_") or k == "identity_trust"))
    }


def normalize_identity_text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).strip().lower())


def normalize_identity_location(value: Any) -> str:
    """Normalize comma spacing, casing, whitespace, and token order for location comparisons."""
    if value is None:
        return ""
    tokens = {
        re.sub(r"\s+", " ", part.strip().lower())
        for part in str(value).split(",")
        if part.strip()
    }
    return ", ".join(sorted(tokens))


def normalize_namespace(value: str | None, fallback: str = "import") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower()).strip("-")
    return slug or fallback


def build_provisional_external_id(requested_external_id: str, job: dict[str, Any]) -> str:
    """Build a deterministic SHA-256 provisional external_id without mutating existing records."""
    from .deduplication import canonicalize_url

    ns = normalize_namespace(str(job.get("source") or "import"), "import")
    basis = {
        "requested_external_id": requested_external_id,
        "source": normalize_identity_text(job.get("source")),
        "company": normalize_identity_text(job.get("company")),
        "title": normalize_identity_text(job.get("title")),
        "location": normalize_identity_location(job.get("location")),
        "url": canonicalize_url(str(job.get("url") or "")),
        "application_url": canonicalize_url(str(job.get("application_url") or "")),
        "posted_at": normalize_identity_text(job.get("posted_at")),
        "salary": normalize_identity_text(job.get("salary")),
        "description": normalize_identity_text(job.get("description")),
    }
    digest = hashlib.sha256(
        json.dumps(basis, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:24]
    return f"{ns}:prov:{digest}"


def find_job_content_mismatches(existing: Any, incoming: dict[str, Any]) -> list[str]:
    """Compare normalized content evidence between an existing job row/dict and incoming job dict."""
    from .deduplication import canonicalize_url

    def _get(obj: Any, key: str) -> Any:
        if isinstance(obj, dict):
            return obj.get(key)
        return obj[key]

    mismatched: list[str] = []
    for field in ("source", "company", "title", "description", "posted_at", "salary"):
        if normalize_identity_text(_get(existing, field)) != normalize_identity_text(incoming.get(field)):
            mismatched.append(field)
    if normalize_identity_location(_get(existing, "location")) != normalize_identity_location(incoming.get("location")):
        mismatched.append("location")
    for url_field in ("url", "application_url"):
        if canonicalize_url(str(_get(existing, url_field) or "")) != canonicalize_url(str(incoming.get(url_field) or "")):
            mismatched.append(url_field)
    return mismatched


def matches_untrusted_core_identity_and_url(existing: Any, incoming: dict[str, Any]) -> bool:
    """
    Return True only when source, company, title, and normalized location agree AND
    both stored and incoming URLs are non-empty and canonically equal.
    """
    from .deduplication import canonicalize_url

    def _get(obj: Any, key: str) -> Any:
        if isinstance(obj, dict):
            return obj.get(key)
        return obj[key]

    for field in ("source", "company", "title"):
        if normalize_identity_text(_get(existing, field)) != normalize_identity_text(incoming.get(field)):
            return False
    if normalize_identity_location(_get(existing, "location")) != normalize_identity_location(incoming.get("location")):
        return False

    stored_url = canonicalize_url(str(_get(existing, "url") or _get(existing, "application_url") or ""))
    incoming_url = canonicalize_url(str(incoming.get("url") or incoming.get("application_url") or ""))
    if not (stored_url and incoming_url and stored_url == incoming_url):
        return False

    stored_app_url = canonicalize_url(str(_get(existing, "application_url") or ""))
    incoming_app_url = canonicalize_url(str(incoming.get("application_url") or ""))
    if stored_app_url and incoming_app_url and stored_app_url != incoming_app_url:
        return False
    return True
