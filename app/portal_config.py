from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .config import PROJECT_ROOT

logger = logging.getLogger(__name__)

TierLiteral = Literal["tier1_api", "tier2_browser", "tier3_email"]

DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "portals.config.json"
_CONFIG_LOCK = threading.Lock()
_CACHED_CONFIG: PortalsConfigFile | None = None
_CACHED_MTIME: float | None = None
_CACHED_PATH: Path | None = None


class IntegrationOption(BaseModel):
    value: str
    label: str


class IntegrationFieldSchema(BaseModel):
    model_config = ConfigDict(extra="allow")

    key: str
    label: str
    type: Literal["text", "password", "select", "number"] = "text"
    required: bool = False
    secret: bool = False
    default: Any = None
    placeholder: str = ""
    options: list[IntegrationOption] = Field(default_factory=list)
    show_when: dict[str, str] = Field(default_factory=dict)
    env_var: str = ""


class IntegrationSchema(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    portal_ids: list[str] = Field(default_factory=list)
    description: str = ""
    docs_url: str = ""
    provider_field: str | None = None
    required_when: Literal["always", "by_provider"] = "always"
    provider_requirements: dict[str, list[str]] = Field(default_factory=dict)
    fields: list[IntegrationFieldSchema] = Field(default_factory=list)


class EmailAlertGuide(BaseModel):
    saved_search_filter: str = ""
    forward_label: str = ""
    steps: list[str] = Field(default_factory=list)


class PortalConfig(BaseModel):
    """Pure portal-level technical metadata (zero user/persona preferences)."""
    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    tier: TierLiteral = "tier1_api"
    use_remote_ctc_filter: bool = False
    schedule_interval_minutes: int = 180
    max_pages: int = 3
    concurrency: int = 1
    delay_min_ms: int = 500
    delay_max_ms: int = 1500
    cooldown_minutes_on_429: int = 30
    base_url: str = ""
    integration_id: str | None = None
    email_alert_guide: EmailAlertGuide | None = None
    notes: str = ""


class PortalsConfigFile(BaseModel):
    model_config = ConfigDict(extra="allow")

    schema_version: str = "2.0.0"
    fx_rates_to_inr: dict[str, float] = Field(
        default_factory=lambda: {"INR": 1.0, "USD": 84.0, "EUR": 91.0, "GBP": 106.0}
    )
    integrations: list[IntegrationSchema] = Field(default_factory=list)
    portals: list[PortalConfig] = Field(default_factory=list)

    def portal_map(self) -> dict[str, PortalConfig]:
        return {p.id: p for p in self.portals}

    def integration_map(self) -> dict[str, IntegrationSchema]:
        return {i.id: i for i in self.integrations}


@dataclass
class ResolvedCredentials:
    configured: bool
    source: Literal["user_db", "env", "none", "not_required"]
    integration_id: str | None = None
    config: dict[str, Any] = field(default_factory=dict)
    secrets: dict[str, str] = field(default_factory=dict)
    missing_fields: list[str] = field(default_factory=list)
    error: str = ""

    def all_values(self) -> dict[str, Any]:
        merged: dict[str, Any] = dict(self.config)
        merged.update(self.secrets)
        return merged


def get_portals_config_path() -> Path:
    raw = os.getenv("PORTALS_CONFIG_PATH", "").strip()
    if raw:
        p = Path(raw)
        return p if p.is_absolute() else (PROJECT_ROOT / p).resolve()
    return DEFAULT_CONFIG_PATH


def load_portals_config(force_reload: bool = False) -> PortalsConfigFile:
    """Load and validate pure infra config/portals.config.json with mtime-aware caching."""
    global _CACHED_CONFIG, _CACHED_MTIME, _CACHED_PATH
    path = get_portals_config_path()
    with _CONFIG_LOCK:
        if not path.exists():
            logger.warning("Portals config file not found at %s; using empty infra defaults.", path)
            return PortalsConfigFile()
        mtime = path.stat().st_mtime
        if not force_reload and _CACHED_CONFIG is not None and _CACHED_PATH == path and _CACHED_MTIME == mtime:
            return _CACHED_CONFIG
        data = json.loads(path.read_text(encoding="utf-8"))
        parsed = PortalsConfigFile.model_validate(data)
        _CACHED_CONFIG = parsed
        _CACHED_MTIME = mtime
        _CACHED_PATH = path
        return parsed


def get_portal_config(portal_id: str) -> PortalConfig | None:
    return load_portals_config().portal_map().get(portal_id)


def get_all_portal_ids() -> list[str]:
    return [p.id for p in load_portals_config().portals]


def get_fx_rates_to_inr() -> dict[str, float]:
    rates = load_portals_config().fx_rates_to_inr
    out = {k.upper(): float(v) for k, v in rates.items() if v and float(v) > 0}
    out.setdefault("INR", 1.0)
    return out


def get_integrations_schema() -> list[IntegrationSchema]:
    return load_portals_config().integrations


def get_integration_schema(integration_id: str) -> IntegrationSchema | None:
    return load_portals_config().integration_map().get(integration_id)


def _missing_fields_for_values(schema: IntegrationSchema, values: dict[str, Any]) -> list[str]:
    """Evaluate required fields for a given integration schema & merged values dict."""
    field_map = {f.key: f for f in schema.fields}
    missing: list[str] = []

    if schema.required_when == "by_provider" and schema.provider_field:
        prov = str(values.get(schema.provider_field) or "").strip()
        if not prov:
            # Infer provider from whichever provider key is present (for .env fallback)
            for p_name, req_keys in schema.provider_requirements.items():
                if req_keys and all(str(values.get(k) or "").strip() for k in req_keys):
                    prov = p_name
                    break
        if not prov:
            default_field = field_map.get(schema.provider_field)
            prov = str(default_field.default or "") if default_field else ""
        req_keys = schema.provider_requirements.get(prov, [])
        for k in req_keys:
            if not str(values.get(k) or "").strip():
                fdef = field_map.get(k)
                missing.append(fdef.label if fdef else k)
        return missing

    for fdef in schema.fields:
        if fdef.required and not str(values.get(fdef.key) or "").strip():
            missing.append(fdef.label)
    return missing


def _read_env_values_for_integration(schema: IntegrationSchema) -> dict[str, Any]:
    vals: dict[str, Any] = {}
    for fdef in schema.fields:
        raw = os.getenv(fdef.env_var, "").strip() if fdef.env_var else ""
        if raw:
            vals[fdef.key] = int(raw) if fdef.type == "number" and raw.isdigit() else raw
        elif fdef.default is not None and fdef.required:
            # Only apply safe non-secret defaults like region_domain / imap_host / imap_port
            if not fdef.secret:
                vals[fdef.key] = fdef.default
    return vals


def resolve_integration_credentials(
    candidate_id: int | None,
    integration_id: str | None,
) -> ResolvedCredentials:
    """
    Resolve credentials for an integration with strict priority:
      1. Active user's encrypted credentials stored in SQLite (`user_portal_credentials`).
      2. Process environment / `.env` fallback ONLY if the user has not saved credentials in UI.
    """
    if not integration_id:
        return ResolvedCredentials(configured=True, source="not_required")

    schema = get_integration_schema(integration_id)
    if schema is None:
        return ResolvedCredentials(configured=True, source="not_required", integration_id=integration_id)

    # 1. Check active user's encrypted DB credentials first
    if candidate_id is not None:
        try:
            from .database import get_user_integration_credentials

            stored = get_user_integration_credentials(int(candidate_id), integration_id, decrypt_secrets=True)
            if stored is not None:
                if stored.get("decrypt_error"):
                    return ResolvedCredentials(
                        configured=False,
                        source="user_db",
                        integration_id=integration_id,
                        error=str(stored["decrypt_error"]),
                        missing_fields=["Re-save credentials (decryption key mismatch)"],
                    )
                cfg_vals = stored.get("config") or {}
                sec_vals = stored.get("secrets") or {}
                merged = {**cfg_vals, **sec_vals}
                missing = _missing_fields_for_values(schema, merged)
                return ResolvedCredentials(
                    configured=len(missing) == 0,
                    source="user_db",
                    integration_id=integration_id,
                    config=cfg_vals,
                    secrets=sec_vals,
                    missing_fields=missing,
                )
        except Exception as exc:
            logger.warning("Failed reading user credentials (%s/%s): %s", candidate_id, integration_id, exc)

    # 2. Fall back to .env only if user has not saved UI credentials
    env_vals = _read_env_values_for_integration(schema)
    missing_env = _missing_fields_for_values(schema, env_vals)
    # Check if user actually provided ANY secret/key in env (avoid treating default host/port alone as user_db/env saved)
    has_any_secret_or_nondefault = any(
        bool(os.getenv(f.env_var, "").strip())
        for f in schema.fields
        if f.env_var and (f.secret or f.default is None)
    )
    if len(missing_env) == 0 and has_any_secret_or_nondefault:
        cfg_out = {f.key: env_vals[f.key] for f in schema.fields if not f.secret and f.key in env_vals}
        sec_out = {f.key: str(env_vals[f.key]) for f in schema.fields if f.secret and f.key in env_vals}
        return ResolvedCredentials(
            configured=True,
            source="env",
            integration_id=integration_id,
            config=cfg_out,
            secrets=sec_out,
            missing_fields=[],
        )

    return ResolvedCredentials(
        configured=False,
        source="none",
        integration_id=integration_id,
        config={},
        secrets={},
        missing_fields=missing_env,
    )


def resolve_portal_credentials(candidate_id: int | None, portal_id: str) -> ResolvedCredentials:
    pcfg = get_portal_config(portal_id)
    if pcfg is None or not pcfg.integration_id:
        return ResolvedCredentials(configured=True, source="not_required")
    return resolve_integration_credentials(candidate_id, pcfg.integration_id)


def tier_display_label(tier: str | None) -> str:
    return {
        "tier1_api": "API",
        "tier2_browser": "Browser",
        "tier3_email": "Email",
    }.get(str(tier or "").strip().lower(), "API")


def build_remediation_hint(
    portal_id: str,
    status: str,
    *,
    missing_fields: list[str] | None = None,
    retry_after_seconds: int | None = None,
    tier: str | None = None,
    integration_id: str | None = None,
) -> str:
    """Return concise, neutral remediation guidance (zero hardcoded persona/salary assumptions)."""
    st = str(status or "").strip().upper()
    if st == "CONFIG_MISSING":
        if missing_fields:
            return f"Setup required in Settings → Integrations: provide {', '.join(missing_fields)}."
        if integration_id:
            return "Setup required in Settings → Integrations to enable this portal."
        return "Configure required credentials in Settings → Integrations."

    if st == "RATE_LIMITED_COOLDOWN":
        if retry_after_seconds and retry_after_seconds > 0:
            mins = max(1, (retry_after_seconds + 59) // 60)
            return f"Rate limit cooldown active (~{mins}m remaining). Wait for expiry before retrying."
        return "Portal returned rate limit (429/999). Wait for cooldown expiry or slow request pacing."

    if st == "WAF_CHALLENGE":
        if tier == "tier2_browser":
            return "WAF / bot challenge detected. Try setting BROWSER_HEADLESS=false locally (or --headed in CLI), use a residential IP, or switch to Tier 3 email sync / manual import."
        return "WAF / bot challenge detected. Route via Tier 2 browser worker on a residential IP, Tier 3 email sync, or manual import."

    if st == "CSR_EMPTY_SHELL":
        return "HTTP 200 returned client-side HTML without job data. Route through Tier 2 passive XHR interception or an API endpoint."

    if st == "AUTH_REQUIRED":
        return "Login wall / session required. Switch to Tier 3 Email Alert Sync in Settings → Integrations or use Quick Import."

    if st == "PARSE_SCHEMA_DRIFT":
        return "Response succeeded but expected payload fields changed. Inspect response_preview and update parser."

    if st == "OK_ALL_FILTERED":
        return "Raw jobs were fetched, but your active search config filtered out 100% of them. Inspect dropped_reasons pills."

    if st == "OK_EMPTY_SOURCE":
        if tier == "tier3_email":
            return f"IMAP connected cleanly; no {portal_id.title()} alert emails found in your configured folder/lookback window — verify saved-search email alerts are active."
        return "Endpoint returned 0 matching listings for your active search roles/locations."

    if st == "DISABLED":
        return "Turned off in your Search Config. Toggle on anytime if you want to include this portal."

    if st == "ERROR":
        return "Unexpected error during fetch. Inspect error_message and sanitized response_preview."

    if st == "HEALTHY":
        return "Operating normally."

    if tier == "tier3_email":
        return "Configure Email Alert Sync in Settings → Integrations or use Quick Import."
    return ""


def build_dynamic_email_alert_guide(
    portal_id: str,
    search_config: dict[str, Any] | None = None,
    *,
    imap_folder: str = "",
    configured: bool = False,
    last_email_synced_at: str | None = None,
    base_steps: list[str] | None = None,
) -> dict[str, Any]:
    """
    Build a zero-hardcode Email Alert Setup Guide dynamically from the active user's
    `search_configs` row and configured IMAP folder.
    """
    cfg = search_config or {}
    roles = [str(r).strip() for r in (cfg.get("target_roles") or []) if str(r).strip()]
    locs = [str(l).strip() for l in (cfg.get("target_locations") or []) if str(l).strip()]
    country = str(cfg.get("target_country") or "").strip()
    modes = [str(m).strip() for m in (cfg.get("work_modes") or []) if str(m).strip()]
    min_sal = cfg.get("min_salary")
    curr = str(cfg.get("salary_currency") or "INR").strip().upper()

    parts: list[str] = []
    if roles:
        parts.append(f"Roles: {', '.join(roles[:5])}")
    if locs:
        parts.append(f"Locations: {', '.join(locs[:5])}")
    elif country:
        parts.append(f"Country: {country}")
    if modes and "any" not in {m.lower() for m in modes}:
        parts.append(f"Work Mode: {', '.join(modes)}")
    if min_sal is not None and str(min_sal).strip() != "":
        try:
            mv = float(min_sal)
            if mv > 0:
                unit = "LPA" if curr == "INR" and mv < 1000 else curr
                parts.append(f"Optional Salary Reference: >= {mv:g} {unit}")
        except (TypeError, ValueError):
            pass

    saved_filter = " | ".join(parts) if parts else "Set your target roles and locations in Search Config to customize this alert filter."
    folder_label = imap_folder.strip() if configured and imap_folder.strip() else (
        "INBOX" if configured else "Configure IMAP folder/label in Settings → Integrations → Email Alert Sync"
    )
    return {
        "portal_id": portal_id,
        "saved_search_filter": saved_filter,
        "forward_label": folder_label,
        "last_email_synced_at": last_email_synced_at,
        "imap_configured": configured,
        "steps": list(base_steps or []),
    }
