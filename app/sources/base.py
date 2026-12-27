from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any


class SourceMode:
    API = "API"
    PUBLIC_WEB = "PUBLIC_WEB"
    BROWSER = "BROWSER"
    BROWSER_LOGIN_REQUIRED = "BROWSER_LOGIN_REQUIRED"
    BLOCKED = "BLOCKED"
    DISABLED = "DISABLED"
    ERROR = "ERROR"


class SourceBlockedException(Exception):
    """Raised when a source requires manual user login or is blocked by site protection."""
    def __init__(self, message: str, mode: str = SourceMode.BLOCKED, url: str | None = None) -> None:
        super().__init__(message)
        self.mode = mode
        self.url = url


from ..identity import EXTERNAL_ID_TRUST_KEY, IdentityTrust


@dataclass
class NormalizedJob:
    title: str
    description: str
    company: str = ""
    location: str = ""
    work_mode: str = "any"  # 'remote', 'hybrid', 'on-site', 'any'
    employment_type: str = "full-time"  # 'full-time', 'contract', 'internship', 'part-time'
    url: str = ""
    application_url: str = ""
    source: str = "unknown"
    external_id: str | None = None
    posted_at: str | None = None
    experience_text: str = ""
    salary: str = ""
    skills: list[str] = field(default_factory=list)
    raw_data: dict[str, Any] = field(default_factory=dict)
    identity_trust: str = IdentityTrust.UNTRUSTED.value

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        trust = payload.pop("identity_trust", IdentityTrust.UNTRUSTED.value)
        payload[EXTERNAL_ID_TRUST_KEY] = trust
        return payload


@dataclass
class SourceRunMetrics:
    source: str
    display_name: str
    mode: str
    status: str
    raw_found: int = 0
    location_rejected: int = 0
    duplicates_skipped: int = 0
    full_jds: int = 0
    insufficient_jd: int = 0
    skill_rejected: int = 0
    experience_rejected: int = 0
    eligible: int = 0
    duration_ms: int = 0
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "display_name": self.display_name,
            "mode": self.mode,
            "status": self.status,
            "raw_found": self.raw_found,
            "location_rejected": self.location_rejected,
            "duplicates_skipped": self.duplicates_skipped,
            "full_jds": self.full_jds,
            "insufficient_jd": self.insufficient_jd,
            "skill_rejected": self.skill_rejected,
            "experience_rejected": self.experience_rejected,
            "eligible": self.eligible,
            "duration_ms": self.duration_ms,
            "message": self.message,
        }


class JobSource(ABC):
    @abstractmethod
    def source_name(self) -> str:
        """Unique identifier for this source adapter."""
        pass

    @abstractmethod
    def display_name(self) -> str:
        """Human-readable display name for this source adapter."""
        pass

    @abstractmethod
    def mode(self) -> str:
        """Source mode: SourceMode.API, SourceMode.PUBLIC_WEB, SourceMode.BROWSER, etc."""
        pass

    @abstractmethod
    def is_enabled(self) -> bool:
        """Returns whether this source is enabled in settings/config."""
        pass

    @abstractmethod
    def search(self, search_config: dict[str, Any]) -> list[NormalizedJob]:
        """Perform search discovery using search config parameters."""
        pass

    @abstractmethod
    def fetch_job(self, external_id_or_url: str) -> NormalizedJob | None:
        """Fetch full job details for a specific job."""
        pass

    @abstractmethod
    def health_check(self) -> tuple[bool, str]:
        """Check if source is reachable and operational."""
        pass
