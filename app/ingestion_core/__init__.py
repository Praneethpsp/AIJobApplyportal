"""Phase 1 core 3-tier ingestion framework, local scoring pipeline, and deduplication."""

from .browser_worker import BrowserCaptureResult, BrowserWorkerPool, browser_worker_pool
from .email_worker import (
    EmailAlertWorker,
    check_email_ingestion_config,
    parse_alert_html_or_urls,
    register_email_parser,
)
from .http_client import DomainRateLimiter, HttpFetchResult, Tier1HttpClient
from .pipeline import (
    CTCBucket,
    CanonicalJob,
    UserSearchProfile,
    compute_canonical_key,
    deduplicate_across_portals,
    from_legacy_normalized_job,
    normalize_salary,
    normalize_title,
    score_and_filter_jobs,
    to_legacy_job_dict,
)
from .tiers import BasePortalConnector, ConnectorResult, LegacyJobSourceAdapter, PortalTier

__all__ = [
    "BasePortalConnector",
    "BrowserCaptureResult",
    "BrowserWorkerPool",
    "CTCBucket",
    "CanonicalJob",
    "ConnectorResult",
    "DomainRateLimiter",
    "EmailAlertWorker",
    "HttpFetchResult",
    "LegacyJobSourceAdapter",
    "PortalTier",
    "Tier1HttpClient",
    "UserSearchProfile",
    "browser_worker_pool",
    "check_email_ingestion_config",
    "compute_canonical_key",
    "deduplicate_across_portals",
    "from_legacy_normalized_job",
    "normalize_salary",
    "normalize_title",
    "parse_alert_html_or_urls",
    "register_email_parser",
    "score_and_filter_jobs",
    "to_legacy_job_dict",
]
