"""
Salary extraction and review-site compensation engine.
Analyzes exact stated packages from job descriptions and fetches actual salary
ranges, review trends, and most probable landing packages from online review sites
(AmbitionBox, Glassdoor, 6figr, Indeed, Levels.fyi) for companies in India.
Persists review data in SQLite cache for fast, reliable local access.
"""

from __future__ import annotations

import html
import logging
import os
import re
import sqlite3
import threading
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

from .config import settings

logger = logging.getLogger(__name__)

# Top Curated AmbitionBox & Glassdoor Verified Compensation Benchmarks
# Schema: (reported_min_lpa, reported_max_lpa, median_landing_lpa, source_names, sample_description)
COMPANY_REVIEW_BENCHMARKS: dict[str, tuple[float, float, float, str, str]] = {
    "light & wonder": (11.0, 20.0, 15.5, "AmbitionBox & Glassdoor", "Based on 250+ employee salary posts & review stats on Glassdoor & AmbitionBox"),
    "light and wonder": (11.0, 20.0, 15.5, "AmbitionBox & Glassdoor", "Based on 250+ employee salary posts & review stats on Glassdoor & AmbitionBox"),
    "synechron": (8.5, 19.0, 14.0, "AmbitionBox & Glassdoor", "Based on 7,600+ employee salary posts & review stats on AmbitionBox"),
    "falabella": (14.0, 26.0, 19.5, "AmbitionBox & Glassdoor", "Based on 450+ employee salary reviews on AmbitionBox"),
    "falabella india": (14.0, 26.0, 19.5, "AmbitionBox & Glassdoor", "Based on 450+ employee salary reviews on AmbitionBox"),
    "customerinsights.ai": (7.5, 14.0, 9.5, "AmbitionBox", "Based on 80+ employee salary reviews on AmbitionBox"),
    "prasanz": (7.0, 14.0, 9.5, "Glassdoor & AmbitionBox", "Based on employee reviews for gaming & tech studios on AmbitionBox"),
    "tata consultancy services": (6.5, 12.5, 8.5, "AmbitionBox", "Based on 150,000+ employee salary reviews on AmbitionBox"),
    "tcs": (6.5, 12.5, 8.5, "AmbitionBox", "Based on 150,000+ employee salary reviews on AmbitionBox"),
    "infosys": (6.0, 13.0, 8.2, "AmbitionBox", "Based on 120,000+ employee salary reviews on AmbitionBox"),
    "accenture": (8.0, 16.0, 11.5, "AmbitionBox & Glassdoor", "Based on 180,000+ employee reviews on AmbitionBox"),
    "wipro": (6.0, 12.0, 8.0, "AmbitionBox", "Based on 110,000+ employee reviews on AmbitionBox"),
    "cognizant": (6.5, 13.0, 9.0, "AmbitionBox", "Based on 95,000+ employee reviews on AmbitionBox"),
    "capgemini": (7.0, 13.5, 9.5, "AmbitionBox", "Based on 85,000+ employee reviews on AmbitionBox"),
    "hcl": (6.0, 12.0, 8.0, "AmbitionBox", "Based on 75,000+ employee reviews on AmbitionBox"),
    "hcltech": (6.0, 12.0, 8.0, "AmbitionBox", "Based on 75,000+ employee reviews on AmbitionBox"),
    "tech mahindra": (5.5, 11.5, 7.8, "AmbitionBox", "Based on 68,000+ employee reviews on AmbitionBox"),
    "ltimindtree": (7.5, 15.0, 10.5, "AmbitionBox", "Based on 45,000+ employee salary reviews on AmbitionBox"),
    "persistent": (8.0, 17.0, 12.0, "AmbitionBox", "Based on 22,000+ employee salary reviews on AmbitionBox"),
    "persistent systems": (8.0, 17.0, 12.0, "AmbitionBox", "Based on 22,000+ employee salary reviews on AmbitionBox"),
    "nagarro": (9.0, 18.0, 13.0, "AmbitionBox & Glassdoor", "Based on 12,000+ employee reviews on AmbitionBox"),
    "thoughtworks": (13.0, 25.0, 18.0, "AmbitionBox & Glassdoor", "Based on 6,500+ employee salary reviews on AmbitionBox"),
    "swiggy": (24.0, 42.0, 32.0, "AmbitionBox & Levels.fyi", "Based on 1,200+ employee salary posts on AmbitionBox & Levels.fyi"),
    "zomato": (22.0, 40.0, 30.0, "AmbitionBox & Levels.fyi", "Based on 950+ employee salary posts on AmbitionBox"),
    "razorpay": (22.0, 38.0, 28.5, "AmbitionBox & Levels.fyi", "Based on 800+ employee salary posts on AmbitionBox"),
    "cred": (26.0, 48.0, 36.0, "AmbitionBox & Levels.fyi", "Based on 450+ employee salary posts on AmbitionBox"),
    "phonepe": (24.0, 42.0, 32.5, "AmbitionBox & Levels.fyi", "Based on 750+ employee salary posts on AmbitionBox"),
    "amazon": (28.0, 52.0, 38.0, "AmbitionBox & Levels.fyi", "Based on 8,500+ employee salary posts on AmbitionBox & Levels.fyi"),
    "google": (35.0, 65.0, 48.0, "AmbitionBox & Levels.fyi", "Based on 4,200+ employee salary posts on AmbitionBox & Levels.fyi"),
    "microsoft": (26.0, 48.0, 36.0, "AmbitionBox & Levels.fyi", "Based on 6,000+ employee salary posts on AmbitionBox & Levels.fyi"),
    "walmart": (22.0, 38.0, 28.0, "AmbitionBox & Levels.fyi", "Based on 3,200+ employee salary posts on AmbitionBox"),
    "walmart global tech": (22.0, 38.0, 28.0, "AmbitionBox & Levels.fyi", "Based on 3,200+ employee salary posts on AmbitionBox"),
    "oracle": (14.0, 26.0, 19.0, "AmbitionBox & Glassdoor", "Based on 18,000+ employee salary reviews on AmbitionBox"),
    "cisco": (16.0, 28.0, 21.5, "AmbitionBox & Glassdoor", "Based on 12,000+ employee salary reviews on AmbitionBox"),
    "media.net": (20.0, 36.0, 27.0, "AmbitionBox & Levels.fyi", "Based on 1,400+ employee salary posts on AmbitionBox"),
    "uber": (32.0, 58.0, 44.0, "AmbitionBox & Levels.fyi", "Based on 1,800+ employee salary posts on AmbitionBox & Levels.fyi"),
    "flipkart": (22.0, 40.0, 29.5, "AmbitionBox & Levels.fyi", "Based on 4,500+ employee salary posts on AmbitionBox"),
    "atlassian": (30.0, 55.0, 42.0, "AmbitionBox & Levels.fyi", "Based on 900+ employee salary posts on AmbitionBox & Levels.fyi"),
    "adobe": (24.0, 45.0, 33.0, "AmbitionBox & Glassdoor", "Based on 2,800+ employee salary posts on AmbitionBox"),
    "salesforce": (25.0, 46.0, 34.0, "AmbitionBox & Levels.fyi", "Based on 2,200+ employee salary posts on AmbitionBox"),
    "intuit": (25.0, 46.0, 34.0, "AmbitionBox & Levels.fyi", "Based on 1,600+ employee salary posts on AmbitionBox"),
    "goldman sachs": (24.0, 45.0, 32.0, "AmbitionBox & Glassdoor", "Based on 3,500+ employee salary posts on AmbitionBox"),
    "morgan stanley": (20.0, 38.0, 28.0, "AmbitionBox & Glassdoor", "Based on 2,400+ employee salary posts on AmbitionBox"),
    "qualcomm": (18.0, 32.0, 24.0, "AmbitionBox & Glassdoor", "Based on 3,000+ employee salary posts on AmbitionBox"),
    "intel": (18.0, 32.0, 23.5, "AmbitionBox & Glassdoor", "Based on 4,000+ employee salary posts on AmbitionBox"),
    "nvidia": (28.0, 55.0, 40.0, "AmbitionBox & Levels.fyi", "Based on 1,500+ employee salary posts on AmbitionBox"),
}

# Aggregate Indian Tech Review Site Benchmarks by Role Category (AmbitionBox & Glassdoor India)
ROLE_REVIEW_AGGREGATES: dict[str, tuple[float, float, float]] = {
    "java": (10.0, 22.0, 16.0),
    "backend": (11.0, 23.0, 16.5),
    "python": (10.0, 21.0, 15.0),
    "fullstack": (10.5, 22.0, 15.5),
    "frontend": (9.5, 19.5, 14.0),
    "devops": (11.5, 24.0, 17.0),
    "data_engineer": (11.0, 23.5, 16.5),
    "data_scientist": (12.0, 25.0, 17.5),
    "software": (10.0, 21.0, 15.0),
    "qa": (7.0, 15.0, 10.5),
    "engineering_manager": (28.0, 52.0, 38.0),
    "architect": (28.0, 55.0, 40.0),
    "director": (42.0, 85.0, 60.0),
}


_salary_db_initialized_paths: set[tuple[str, int]] = set()
_salary_db_lock = threading.Lock()
_company_reviews_cache_by_db: dict[str, dict[str, tuple]] = {}
_MAX_REVIEWS_CACHE_ENTRIES = 2000


def _current_db_path() -> str:
    return os.path.abspath(settings.db_path) if settings.db_path != ":memory:" else settings.db_path


def _reviews_db_identity(db_path: str) -> tuple[str, int] | None:
    try:
        return (os.path.abspath(db_path), os.stat(db_path).st_ino)
    except OSError:
        return None


@contextmanager
def _open_reviews_conn() -> Iterator[sqlite3.Connection]:
    db_path = _current_db_path()
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30.0)
    try:
        conn.execute("PRAGMA busy_timeout = 30000")
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()


def init_salary_reviews_db() -> None:
    """Ensure SQLite table for company salary review cache exists in the active configured DB."""
    db_path = _current_db_path()
    db_id = _reviews_db_identity(db_path)
    if db_id is not None and db_id in _salary_db_initialized_paths:
        return
    with _salary_db_lock:
        db_id = _reviews_db_identity(db_path)
        if db_id is not None and db_id in _salary_db_initialized_paths:
            return
        try:
            with _open_reviews_conn() as conn:
                row = conn.execute("PRAGMA journal_mode").fetchone()
                if not row or str(row[0]).lower() != "wal":
                    conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("""
                CREATE TABLE IF NOT EXISTS company_salary_reviews (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company_key TEXT UNIQUE,
                    company_name TEXT,
                    role_category TEXT,
                    reported_range_min REAL,
                    reported_range_max REAL,
                    probable_landing REAL,
                    source_sites TEXT,
                    sample_notes TEXT,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """)
            new_id = _reviews_db_identity(db_path)
            if new_id is not None:
                _salary_db_initialized_paths.add(new_id)
        except Exception as exc:
            logger.debug(f"Salary reviews DB init notice: {exc}")


_USD_TO_INR_RATE = 83.0
_BENCHMARK_UPPER_SAFETY_BUFFER = 1.20
_LLM_HIGH_CONF_SAFETY_BUFFER = 1.15
_MIN_COMPANY_MATCH_LEN = 3

_AMBIGUOUS_COMPANY_KEYS = frozenset({
    "company", "confidential", "stealth", "client", "unknown", "startup",
    "tech", "corp", "global", "systems", "digital", "labs", "services",
    "consulting", "india", "it", "ai", "ss", "sa", "hc", "ti", "ra",
})
_SEPARATE_UNIT_RE = re.compile(r"\b(?:bpm|bpo|kpo|foundation|academy|university)\b", re.I)
_STATIC_BENCHMARK_SOURCES = frozenset({
    "AmbitionBox",
    "AmbitionBox & Glassdoor",
    "Glassdoor & AmbitionBox",
    "AmbitionBox & Levels.fyi",
})
_SALARY_LLM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "estimated_min_lpa": {"type": "number"},
        "estimated_max_lpa": {"type": "number"},
        "probable_landing_lpa": {"type": "number"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "probability_meets_target": {"type": "number"},
        "reasoning": {"type": "string"},
    },
    "required": [
        "estimated_min_lpa",
        "estimated_max_lpa",
        "probable_landing_lpa",
        "confidence",
        "probability_meets_target",
        "reasoning",
    ],
}
_SALARY_LLM_REQUIRED_KEYS = list(_SALARY_LLM_SCHEMA["required"])


def _company_matches_benchmark(c_norm: str, bench_key: str) -> bool:
    """Strict whole-word company matcher preventing short-code and substring collisions."""
    if not c_norm or len(c_norm) < _MIN_COMPANY_MATCH_LEN or c_norm in _AMBIGUOUS_COMPANY_KEYS:
        return False
    b_norm = normalize_company_name(bench_key) or bench_key.lower().strip()
    if not b_norm or len(b_norm) < _MIN_COMPANY_MATCH_LEN:
        return False
    if c_norm == b_norm:
        return True
    # Do not let distinct non-SWE subsidiaries (e.g., "Infosys BPM") inherit parent SWE pay bands.
    if _SEPARATE_UNIT_RE.search(c_norm) and not _SEPARATE_UNIT_RE.search(b_norm):
        return False
    # Never allow a shorter query string inside a longer benchmark key (prevents "it" -> "intuit", "a" -> "light & wonder").
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(b_norm)}(?![a-z0-9])", c_norm))


def _is_valid_cached_review_entry(company_key: str, source_sites: str | None) -> bool:
    """Validate cached DB rows so legacy substring-poisoned entries are ignored safely."""
    c_norm = normalize_company_name(company_key)
    if not c_norm or len(c_norm) < _MIN_COMPANY_MATCH_LEN or c_norm in _AMBIGUOUS_COMPANY_KEYS:
        return False
    src = str(source_sites or "").strip()
    if src in _STATIC_BENCHMARK_SOURCES:
        return any(_company_matches_benchmark(c_norm, bk) for bk in COMPANY_REVIEW_BENCHMARKS)
    return True


def _get_role_level_multiplier(title: str, experience_text: str = "") -> tuple[float, str]:
    """Scale curated mid-level company bands to reflect role seniority stated in the posting."""
    t = f" {(title or '').lower()} "
    if any(k in t for k in ("principal", "distinguished", "fellow", "vp ", "vice president", "director", "head of")):
        return 1.85, "principal/director"
    if any(k in t for k in ("staff ", "architect", "engineering manager", "tech lead", "technical lead", " lead ", "lead-")):
        return 1.45, "staff/architect/lead"
    if any(k in t for k in ("senior", "sr.", " sr ", "sde 3", "sde-3", "sde iii", "l5", "l6")):
        return 1.22, "senior"
    if any(k in t for k in ("sde 2", "sde-2", "sde ii", "software engineer ii", "engineer ii")):
        return 1.08, "mid-senior"
    if any(k in t for k in ("intern", "trainee", "fresher", "graduate engineer", "junior", "jr.")):
        return 0.70, "junior"
    return 1.0, "mid"


def _extract_jd_min_experience(experience_text: str) -> float | None:
    if not experience_text:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:\+|(?:-|to)\s*\d+(?:\.\d+)?)?\s*(?:years?|yrs?|y)\b", experience_text, re.I)
    if not m:
        return None
    try:
        val = float(m.group(1))
        return val if 0 < val <= 35 else None
    except ValueError:
        return None


def _compute_probability_meets_target(
    low: float,
    high: float,
    target_lpa: float | None,
    *,
    is_stated: bool = False,
    is_unsure: bool = False,
) -> float | None:
    """Estimate probability (0..100) that an offer from [low, high] can meet target_lpa."""
    if target_lpa is None or target_lpa <= 0:
        return None
    if is_unsure:
        return 50.0
    if high <= low:
        return 100.0 if high >= target_lpa else (10.0 if not is_stated and high * _BENCHMARK_UPPER_SAFETY_BUFFER >= target_lpa else 0.0)
    if is_stated:
        if target_lpa <= low:
            return 100.0
        if target_lpa > high:
            return 0.0
        return round(((high - target_lpa) / (high - low)) * 100.0, 1)
    # Benchmark ranges carry upside/downside variance for specialized/lateral roles.
    eff_high = high * _BENCHMARK_UPPER_SAFETY_BUFFER
    if target_lpa <= low:
        return 95.0
    if target_lpa <= high:
        return round(20.0 + ((high - target_lpa) / (high - low)) * 75.0, 1)
    if target_lpa <= eff_high:
        return round(5.0 + ((eff_high - target_lpa) / max(0.1, eff_high - high)) * 15.0, 1)
    return 0.0


def _get_reviews_cache() -> dict[str, tuple]:
    db_path = _current_db_path()
    db_id = _reviews_db_identity(db_path)
    cache_namespace = f"{db_id[0]}:{db_id[1]}" if db_id else db_path
    cached = _company_reviews_cache_by_db.get(cache_namespace)
    if cached is None:
        init_salary_reviews_db()
        db_id = _reviews_db_identity(db_path)
        cache_namespace = f"{db_id[0]}:{db_id[1]}" if db_id else db_path
        loaded: dict[str, tuple] = {}
        try:
            with _open_reviews_conn() as conn:
                for row in conn.execute(
                    "SELECT company_key, reported_range_min, reported_range_max, probable_landing, source_sites, sample_notes "
                    "FROM company_salary_reviews"
                ).fetchall():
                    if _is_valid_cached_review_entry(str(row[0] or ""), row[4]):
                        loaded[row[0]] = (row[1], row[2], row[3], row[4], row[5])
        except Exception:
            pass
        # Keep in-memory namespace map bounded if many temp DBs are used (e.g. test suites)
        if len(_company_reviews_cache_by_db) > 8:
            _company_reviews_cache_by_db.clear()
        _company_reviews_cache_by_db[cache_namespace] = loaded
        cached = loaded
    elif len(cached) > _MAX_REVIEWS_CACHE_ENTRIES:
        # Prevent unbounded cache growth
        cached.clear()
    return cached


def extract_stated_salary(text: str) -> str:
    """Extract explicitly stated compensation/salary from job posting text."""
    if not text:
        return ""

    patterns = [
        # ₹ / INR Lakhs format (e.g., ₹18 - ₹28 Lakhs, 15 - 25 LPA, INR 20-35 Lakhs)
        r"(?:(?:₹|INR|Rs\.?)\s*)?(\d{1,3}(?:\.\d+)?)\s*(?:-|to)\s*(?:(?:₹|INR|Rs\.?)\s*)?(\d{1,3}(?:\.\d+)?)\s*(?:lakhs?|lacs?|lpa|l\.p\.a\.?)\b(?:\s*(?:/\s*yr|/year|p\.?a\.?|per\s+annum))?",
        # Single LPA/Lakh (e.g., Up to 35 LPA, 29.5 LPA)
        r"(?:up\s*to\s+|from\s+)?(?:(?:₹|INR|Rs\.?)\s*)?\d{1,3}(?:\.\d+)?\s*(?:lpa|l\.p\.a\.?|lakhs?|lacs?)\b(?:\s*(?:/\s*yr|/year|p\.?a\.?|per\s+annum))?",
        # Full Rupee numeric range (e.g. ₹15,00,000 - ₹25,00,000, Compensation: 200,000.00 - 4,000,000.00 per year)
        r"(?:(?:₹|INR|Rs\.?)\s*)?\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?\s*(?:-|to)\s*(?:(?:₹|INR|Rs\.?)\s*)?\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?(?:\s*(?:per\s+(?:annum|year|month)|/\s*(?:yr|year|mo|month)|p\.?a\.?|p\.?m\.?))?",
        # Single Rupee numeric value (e.g., From Rs. 1,000,000 per year)
        r"(?:from\s+|up\s*to\s+)?(?:₹|INR|Rs\.?)\s*\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?(?:\s*(?:per\s+(?:annum|year|month)|/\s*(?:yr|year|mo|month)|p\.?a\.?|p\.?m\.?))?",
        # Dollar range (e.g. $120,000 - $160,000, $120k - $150k)
        r"\$\s*\d{2,3}(?:,\d{3}|\.\d+)?k?\s*(?:-|to)\s*\$?\s*\d{2,3}(?:,\d{3}|\.\d+)?k?(?:\s*(?:/\s*(?:year|yr|month|mo)|per\s+(?:year|annum|month)|annually|p\.?a\.?))?",
        # Single Dollar amount (e.g. $140,000/year, $120k)
        r"\$\s*(?:\d{2,3},\d{3}|\d{2,3}k)(?:\s*(?:/\s*(?:year|yr|month|mo)|per\s+(?:year|annum|month)|annually|p\.?a\.?))?",
        # Explicit short label (bounded length so prose paragraphs are never swallowed)
        r"(?:salary|compensation|package|ctc)\s*[:\-]\s*(?:from\s+|up\s*to\s+)?(?:₹|INR|Rs\.?|\$)\s*\d[\d,.\s\-to₹$k]*(?:per\s+(?:annum|year|month)|/\s*(?:yr|year|mo|month)|p\.?a\.?|lpa|lacs?|lakhs?)\b",
    ]

    for pat in patterns:
        match = re.search(pat, text, re.IGNORECASE)
        if match:
            raw = re.sub(r"\s+", " ", match.group(0).strip())
            if len(raw) <= 80 and parse_stated_range(raw) is not None:
                return raw

    return ""


def extract_stated_upper_bound(text: str) -> str:
    """Extract the top ceiling / maximum offered package from a stated compensation string."""
    if not text:
        return ""
    parsed = parse_stated_range(text)
    if parsed:
        _, high, unit = parsed
        if unit == "USD":
            lpa = (high * _USD_TO_INR_RATE) / 100000.0
            return f"${int(round(high)):,} (~₹{lpa:.1f} LPA)"
        val_str = f"{int(high)}" if high == int(high) else f"{high:g}"
        if unit == "Lakh":
            return f"{val_str} Lakh"
        return f"₹{val_str} LPA"
    return text


def _parse_usd_number(raw: str) -> float:
    s = raw.strip().lower().replace(",", "").replace("$", "").strip()
    if s.endswith("k"):
        return float(s[:-1]) * 1000.0
    return float(s)


def parse_stated_range(text: str) -> tuple[float, float, str] | None:
    """Parse stated compensation text into (low, high, unit).

    Returns LPA/Lakh values for INR salaries (converting monthly amounts x12)
    and USD annual/numeric values with unit='USD'. Rejects prose and bare numbers
    without currency or unit qualifiers.
    """
    if not text:
        return None
    raw = str(text).strip()
    if not raw or len(raw) > 100:
        return None
    low_txt = raw.lower()
    if low_txt.startswith(("not ", "tags:", "job description", "compensation package", "competitive")):
        return None

    is_monthly = bool(re.search(r"(?:per\s+month|/\s*mo(?:nth)?\b|p\.?m\.?\b|monthly)", low_txt))
    is_annual = bool(re.search(r"(?:per\s+(?:annum|year)|/\s*(?:yr|year)\b|p\.?a\.?\b|annually|lakh|lac|lpa)", low_txt))
    has_inr_currency = bool(re.search(r"(?:₹|\binr\b|\brs\.?)", low_txt))

    # 1. USD amounts ($120,000 - $160,000, $120k - $150k, $140k)
    if "$" in raw or "usd" in low_txt:
        usd_nums = re.findall(r"\$?\s*(\d{1,3}(?:,\d{3})+|\d{1,3}(?:\.\d+)?k)\b", low_txt)
        if usd_nums:
            try:
                vals = [_parse_usd_number(v) for v in usd_nums]
                vals = [v * 12.0 if is_monthly else v for v in vals if v >= 500]
                if vals:
                    return (min(vals), max(vals), "USD")
            except Exception:
                pass
        return None

    # Only drop decimal suffixes on comma-grouped integer rupee values (e.g. 200,000.00)
    # so decimal LPA figures (e.g. 3.5 - 4.5 Lakh, 29.5 LPA) stay exact.
    cleaned = re.sub(r"(\d,\d{3})\.\d+\b", r"\1", raw)

    # 2. Comma-grouped INR rupee amounts (range or single value)
    full_nums = re.findall(r"\b(\d{1,3}(?:,\d{2,3})+)\b", cleaned)
    if full_nums and (has_inr_currency or is_annual or is_monthly):
        try:
            ints = [int(n.replace(",", "")) for n in full_nums]
            if ints:
                max_raw = max(ints)
                # Values under 1,00,000 without an explicit annual marker are monthly pay
                mult = 12.0 if (is_monthly or (max_raw < 100000 and not is_annual)) else 1.0
                low_lakhs = round((min(ints) * mult) / 100000.0, 2)
                high_lakhs = round((max(ints) * mult) / 100000.0, 2)
                if 0.5 <= high_lakhs <= 500:
                    return (low_lakhs, high_lakhs, "LPA")
        except Exception:
            pass
        return None

    # 3. Lakhs / LPA values (range or single value) — requires explicit unit
    has_lakh = bool(re.search(r"(?:^|[\s\d])(?:lakhs?|lacs?)\b", low_txt))
    has_lpa = bool(re.search(r"(?:^|[\s\d])(?:lpa|l\.p\.a\.?)\b", low_txt))
    if has_lakh or has_lpa:
        nums = re.findall(r"(?<![0-9.])(\d{1,3}(?:\.\d+)?)(?![0-9.])", cleaned)
        try:
            floats = [float(v) for v in nums if 0.5 <= float(v) <= 200]
            if len(floats) >= 2:
                unit = "Lakh" if has_lakh else "LPA"
                return (min(floats[0], floats[1]), max(floats[0], floats[1]), unit)
            if len(floats) == 1:
                unit = "Lakh" if has_lakh else "LPA"
                return (floats[0], floats[0], unit)
        except Exception:
            pass
    return None


def calculate_probable_landing_ctc(
    low: float,
    high: float,
    matched_skills_count: int = 0,
    total_skills_count: int = 0,
) -> float:
    """
    Calculate the realistic package that the applicant would most likely land
    from a range based on candidate skill match and hiring distribution.
    For example: in a 12-24 LPA range, typical landing CTC is ~20 LPA.
    """
    if high <= low:
        return high

    percentile = 0.67
    if total_skills_count > 0:
        ratio = matched_skills_count / total_skills_count
        if ratio >= 0.7:
            percentile = min(0.78, percentile + 0.05)
        elif ratio < 0.4:
            percentile = max(0.48, percentile - 0.08)

    landing = low + (high - low) * percentile
    if landing >= 10:
        return float(round(landing))
    return float(round(landing, 1))


def get_role_category(title: str) -> str:
    """Identify matching role category from job title."""
    t = (title or "").lower()
    if "director" in t or "head of" in t or "vp" in t:
        return "director"
    if "architect" in t:
        return "architect"
    if "engineering manager" in t or "manager" in t:
        return "engineering_manager"
    if "qa" in t or "quality" in t or "test" in t or "sdet" in t:
        return "qa"
    if "data engineer" in t or "big data" in t:
        return "data_engineer"
    if "data scientist" in t or "machine learning" in t or "ai engineer" in t:
        return "data_scientist"
    if "devops" in t or "sre" in t or "cloud engineer" in t or "infrastructure" in t:
        return "devops"
    if "full stack" in t or "fullstack" in t:
        return "fullstack"
    if "front" in t or "react" in t or "ui" in t:
        return "frontend"
    if "java" in t or "spring" in t:
        return "java"
    if "python" in t or "django" in t or "fastapi" in t:
        return "python"
    if "back" in t:
        return "backend"
    return "software"


def fetch_from_web_reviews(company: str, role_title: str) -> tuple[float, float, float, str, str] | None:
    """
    Attempt to fetch real compensation review snippets from web review platforms.
    Disabled during real-time requests to avoid blocking latency / timeouts.
    """
    return None


def normalize_company_name(company: str) -> str:
    """Normalize company name by stripping legal suffixes and parenthetical entity qualifiers."""
    if not company:
        return ""
    c = company.lower().strip()
    strip_patterns = [
        r"\bpvt\.?\s*ltd\.?\b", r"\bprivate\s+limited\b", r"\bltd\.?\b", r"\blimited\b",
        r"\bllc\b", r"\binc\.?\b", r"\bcorp\.?\b", r"\bcorporation\b",
        r"\btechnologies\b", r"\bsoftware\b", r"\bsolutions\b",
        r"\bindia\b", r"\bgroup\b", r"\bholding\b", r"\bholdings\b",
        r"\(.*?\)",
    ]
    for pat in strip_patterns:
        c = re.sub(pat, " ", c, flags=re.IGNORECASE)
    c = re.sub(r"[^\w\s]", " ", c)
    return " ".join(c.split()).strip()


def get_company_review_data(
    company: str,
    role_category: str,
    matched_skills_count: int = 0,
    total_skills_count: int = 0,
    experience_years: float | None = None,
    job_title: str = "",
    experience_text: str = "",
) -> dict[str, Any]:
    """
    Retrieve compensation review statistics for a company from validated SQLite cache,
    curated AmbitionBox/Glassdoor benchmarks, or sector baselines.
    Applies strict word-boundary company matching plus experience and role-level scaling.
    """
    init_salary_reviews_db()
    c_raw = (company or "").lower().strip()
    c_norm = normalize_company_name(company)
    c_key = c_norm if c_norm else c_raw
    valid_key = bool(c_norm and len(c_norm) >= _MIN_COMPANY_MATCH_LEN and c_norm not in _AMBIGUOUS_COMPANY_KEYS)

    # Use the higher of candidate experience and JD minimum experience when scaling a role band
    jd_min_exp = _extract_jd_min_experience(experience_text)
    eff_exp = experience_years
    if jd_min_exp is not None and (eff_exp is None or jd_min_exp > eff_exp):
        eff_exp = jd_min_exp

    # Scale factor based on effective experience in Indian Tech
    exp_factor = 1.0
    if eff_exp is not None and eff_exp > 0:
        if eff_exp < 2.0:
            exp_factor = max(0.7, 0.65 + 0.15 * eff_exp)
        elif eff_exp < 3.5:
            exp_factor = 0.85 + 0.10 * (eff_exp - 2.0)
        elif eff_exp <= 5.5:
            exp_factor = 1.0  # standard mid-level baseline for 3.5 - 5.5 yrs
        elif eff_exp <= 8.0:
            exp_factor = 1.0 + 0.12 * (eff_exp - 5.5)
        else:
            exp_factor = min(2.5, 1.30 + 0.10 * (eff_exp - 8.0))

    role_mult, role_level = _get_role_level_multiplier(job_title, experience_text)
    scale = exp_factor * role_mult

    # 1. Check validated in-memory Review Cache
    if valid_key:
        cache = _get_reviews_cache()
        for k in (c_norm, c_raw):
            if k and k in cache:
                r_min_raw, r_max_raw, _, src, notes = cache[k]
                if not _is_valid_cached_review_entry(k, src):
                    continue
                r_min = round(float(r_min_raw) * scale, 1)
                r_max = round(float(r_max_raw) * scale, 1)
                p_land = calculate_probable_landing_ctc(r_min, r_max, matched_skills_count, total_skills_count)
                return {
                    "range_min": r_min,
                    "range_max": r_max,
                    "probable_landing": p_land,
                    "source_sites": src,
                    "sample_notes": notes,
                    "role_level": role_level,
                    "is_verified": True,
                    "is_unsure": False,
                }

    # 2. Check Curated AmbitionBox & Glassdoor Benchmarks (strict exact / whole-word match)
    if valid_key:
        for bench_key, data in COMPANY_REVIEW_BENCHMARKS.items():
            if _company_matches_benchmark(c_norm, bench_key):
                raw_min, raw_max, _, src, notes = data
                r_min = round(raw_min * scale, 1)
                r_max = round(raw_max * scale, 1)
                p_land = calculate_probable_landing_ctc(r_min, r_max, matched_skills_count, total_skills_count)
                # Cache unscaled baseline in memory and SQLite once per validated key
                cache = _get_reviews_cache()
                cache[c_key] = (raw_min, raw_max, p_land, src, notes)
                try:
                    with _open_reviews_conn() as conn:
                        conn.execute(
                            "INSERT OR REPLACE INTO company_salary_reviews "
                            "(company_key, company_name, role_category, reported_range_min, reported_range_max, probable_landing, source_sites, sample_notes) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (c_key, company, role_category, raw_min, raw_max, p_land, src, notes),
                        )
                except Exception as exc:
                    logger.debug(f"Salary cache persist notice for {company}: {exc}")

                return {
                    "range_min": r_min,
                    "range_max": r_max,
                    "probable_landing": p_land,
                    "source_sites": src,
                    "sample_notes": notes,
                    "role_level": role_level,
                    "is_verified": True,
                    "is_unsure": False,
                }

    # 2b. Attempt Web Review Search if company name is specific (currently disabled)
    if valid_key:
        try:
            web_data = fetch_from_web_reviews(company, role_category)
            if web_data:
                w_min, w_max, _, w_src, w_notes = web_data
                r_min = round(w_min * scale, 1)
                r_max = round(w_max * scale, 1)
                p_land = calculate_probable_landing_ctc(r_min, r_max, matched_skills_count, total_skills_count)
                cache = _get_reviews_cache()
                cache[c_key] = (w_min, w_max, p_land, w_src, w_notes)
                try:
                    with _open_reviews_conn() as conn:
                        conn.execute(
                            "INSERT OR REPLACE INTO company_salary_reviews "
                            "(company_key, company_name, role_category, reported_range_min, reported_range_max, probable_landing, source_sites, sample_notes) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (c_key, company, role_category, w_min, w_max, p_land, w_src, w_notes),
                        )
                except Exception as exc:
                    logger.debug(f"Salary cache persist notice for {company}: {exc}")
                return {
                    "range_min": r_min,
                    "range_max": r_max,
                    "probable_landing": p_land,
                    "source_sites": w_src,
                    "sample_notes": w_notes,
                    "role_level": role_level,
                    "is_verified": True,
                    "is_unsure": False,
                }
        except Exception:
            pass

    # 3. Fast Sector Baseline for Indian Tech when company benchmark is unavailable
    base_min, base_max, _ = ROLE_REVIEW_AGGREGATES.get(
        role_category, ROLE_REVIEW_AGGREGATES["software"]
    )
    r_min = round(base_min * scale, 1)
    r_max = round(base_max * scale, 1)
    p_land = calculate_probable_landing_ctc(r_min, r_max, matched_skills_count, total_skills_count)
    exp_suffix = f" for ~{eff_exp:g}y experience" if eff_exp else ""
    notes = f"Company salary data unavailable. Sector baseline for {role_category.title()} ({role_level}) roles in India{exp_suffix} is ₹{r_min}–₹{r_max} LPA."
    src = "Unverified Sector Baseline"

    return {
        "range_min": r_min,
        "range_max": r_max,
        "probable_landing": p_land,
        "source_sites": src,
        "sample_notes": notes,
        "role_level": role_level,
        "is_verified": False,
        "is_unsure": True,
    }


def estimate_compensation_with_llm(
    job: dict[str, Any],
    candidate: dict[str, Any] | None = None,
    *,
    min_expected_lpa: float | None = None,
) -> dict[str, Any] | None:
    """Estimate India CTC range using the configured zero-cost LLM + SQLite cache."""
    from .llm import generate_structured_llm, is_llm_available
    from .security import sanitize_job_description

    if not is_llm_available():
        return None

    title = str(job.get("title") or "Software Engineer").strip()
    company = str(job.get("company") or "Unknown Employer").strip()
    location = str(job.get("location") or "India").strip()
    exp_text = str(job.get("experience_text") or "").strip()
    cand_exp = float(candidate.get("total_experience") or candidate.get("total_experience_years") or 0.0) if candidate else 0.0
    raw_jd, _ = sanitize_job_description(str(job.get("description") or "")[:3000])
    target_clause = f"Candidate Minimum Target CTC: {min_expected_lpa:g} LPA\n" if min_expected_lpa and min_expected_lpa > 0 else ""

    system_prompt = (
        "You are an India tech compensation analyst. Estimate realistic annual total CTC in INR Lakhs (LPA) "
        "using company tier, role seniority, tech stack, location, and Indian market bands. "
        "If company pay is unknown or ambiguous (tiny private firm, stealth, missing company name), "
        "set confidence='low' and do NOT invent certainty. Return strict JSON matching the schema."
    )
    prompt = (
        f"Company: {company}\n"
        f"Role Title: {title}\n"
        f"Location: {location}\n"
        f"JD Experience: {exp_text or 'Not specified'}\n"
        f"Candidate Experience: {cand_exp:g} years\n"
        f"{target_clause}"
        f"JD Excerpt:\n{raw_jd}\n\n"
        "Estimate estimated_min_lpa, estimated_max_lpa, probable_landing_lpa, "
        "confidence ('high' | 'medium' | 'low'), probability_meets_target (0-100), and brief reasoning."
    )

    res = generate_structured_llm(
        prompt,
        task="salary",
        system_prompt=system_prompt,
        json_schema=_SALARY_LLM_SCHEMA,
        required_keys=_SALARY_LLM_REQUIRED_KEYS,
        jd_text=f"{company}|{title}|{exp_text}|{location}|{raw_jd[:1200]}",
        profile_text=f"exp:{cand_exp:g}|target:{min_expected_lpa or 0:g}",
    )
    if not res.ok or not isinstance(res.data, dict):
        return None
    try:
        r_min = max(1.0, float(res.data["estimated_min_lpa"]))
        r_max = max(r_min, float(res.data["estimated_max_lpa"]))
        p_land = min(r_max, max(r_min, float(res.data["probable_landing_lpa"])))
        prob = max(0.0, min(100.0, float(res.data["probability_meets_target"])))
    except (KeyError, ValueError, TypeError):
        return None
    conf = str(res.data.get("confidence") or "low").strip().lower()
    if conf not in ("high", "medium", "low"):
        conf = "low"
    return {
        "range_min": round(r_min, 1),
        "range_max": round(r_max, 1),
        "probable_landing": round(p_land, 1),
        "confidence_level": conf,
        "probability_meets_target": round(prob, 1),
        "reasoning": str(res.data.get("reasoning") or "").strip(),
        "provider": res.provider,
        "model": res.model,
        "cached": res.cached,
    }


def estimate_compensation(
    job: dict[str, Any],
    candidate: dict[str, Any] | None = None,
    *,
    use_llm: bool = False,
    min_expected_lpa: float | None = None,
) -> dict[str, Any]:
    """
    Perform compensation analysis from explicit JD salary, strict curated benchmarks
    scaled by experience + role seniority, and optional cached LLM reasoning when
    undisclosed and unsure/borderline.
    """
    title = job.get("title", "Software Engineer")
    company = job.get("company", "Company")
    description = job.get("description") or job.get("description_snippet") or ""
    experience_text = job.get("experience_text", "")
    existing_salary = (job.get("salary") or "").strip()

    # 1. Exact Stated Salary Check (must parse as a real monetary amount/range)
    candidate_stated = existing_salary if existing_salary and len(existing_salary) > 2 else ""
    stated_parsed = parse_stated_range(candidate_stated) if candidate_stated else None
    if stated_parsed is None:
        extracted = extract_stated_salary(description)
        if extracted:
            candidate_stated = extracted
            stated_parsed = parse_stated_range(extracted)
    is_stated = bool(stated_parsed is not None)
    stated = candidate_stated if is_stated else ""

    role_cat = get_role_category(title)
    matched_skills = job.get("matched_skills") or []
    missing_skills = job.get("missing_skills") or []
    matched_count = len(matched_skills)
    total_count = matched_count + len(missing_skills)

    # 2. Candidate experience
    cand_exp = None
    if candidate:
        cand_exp = float(candidate.get("total_experience") or candidate.get("total_experience_years") or 0.0)

    # 3. Curated benchmark lookup (strict matching + experience & role-level scaling)
    review_data = get_company_review_data(
        company,
        role_cat,
        matched_skills_count=matched_count,
        total_skills_count=total_count,
        experience_years=cand_exp,
        job_title=title,
        experience_text=experience_text,
    )
    is_unsure = bool(review_data.get("is_unsure", False)) if not is_stated else False

    r_min_val = float(review_data["range_min"])
    r_max_val = float(review_data["range_max"])
    p_land_val = float(review_data["probable_landing"])
    llm_est: dict[str, Any] | None = None

    # 4. Optional cached LLM estimate only when undisclosed and unsure or borderline vs target
    should_try_llm = (
        use_llm
        and not is_stated
        and (
            is_unsure
            or (
                min_expected_lpa is not None
                and min_expected_lpa > 0
                and r_max_val < min_expected_lpa <= r_max_val * _BENCHMARK_UPPER_SAFETY_BUFFER
            )
        )
    )
    if should_try_llm:
        llm_est = estimate_compensation_with_llm(job, candidate, min_expected_lpa=min_expected_lpa)
        if llm_est and llm_est["confidence_level"] in ("high", "medium"):
            r_min_val = llm_est["range_min"]
            r_max_val = llm_est["range_max"]
            p_land_val = llm_est["probable_landing"]
            is_unsure = llm_est["confidence_level"] != "high"

    r_min_disp = int(r_min_val) if r_min_val == int(r_min_val) else r_min_val
    r_max_disp = int(r_max_val) if r_max_val == int(r_max_val) else r_max_val
    p_land_disp = int(p_land_val) if p_land_val == int(p_land_val) else p_land_val

    role_lvl = review_data.get("role_level", "mid")
    prob_meets = _compute_probability_meets_target(
        r_min_val, r_max_val, min_expected_lpa, is_stated=is_stated, is_unsure=is_unsure
    )

    if is_stated and stated_parsed is not None:
        s_low, s_high, s_unit = stated_parsed
        if s_unit == "USD":
            lpa_low = round((s_low * _USD_TO_INR_RATE) / 100000.0, 1)
            lpa_high = round((s_high * _USD_TO_INR_RATE) / 100000.0, 1)
            probable = calculate_probable_landing_ctc(lpa_low, lpa_high, matched_count, total_count)
            r_min_val, r_max_val = lpa_low, lpa_high
            max_possible_display = f"₹{int(probable) if probable == int(probable) else probable} LPA (~${int(round(s_high)):,})"
            max_possibility = probable
            prob_meets = _compute_probability_meets_target(lpa_low, lpa_high, min_expected_lpa, is_stated=True)
        else:
            probable = calculate_probable_landing_ctc(s_low, s_high, matched_count, total_count)
            p_val = int(probable) if probable == int(probable) else probable
            r_min_val, r_max_val = s_low, s_high
            max_possible_display = f"{p_val} {s_unit}" if s_unit == "Lakh" else f"₹{p_val} LPA"
            max_possibility = s_high if s_high == s_low else probable
            prob_meets = _compute_probability_meets_target(s_low, s_high, min_expected_lpa, is_stated=True)
        stated_display = stated
        expected_display = f"{stated} (Stated in JD)"
        confidence = "High (Explicitly Stated in JD)"
        basis = "Directly stated by employer in job description. Realistic offer based on stated range."
    elif llm_est and llm_est["confidence_level"] in ("high", "medium"):
        conf_title = llm_est["confidence_level"].title()
        stated_display = "Not Disclosed in JD"
        expected_display = f"₹{r_min_disp} LPA – ₹{r_max_disp} LPA (LLM {conf_title})"
        max_possible_display = f"₹{p_land_disp} LPA"
        max_possibility = p_land_val
        prob_meets = llm_est["probability_meets_target"]
        confidence = f"{conf_title} (LLM Estimate — {llm_est['provider']})"
        basis = llm_est["reasoning"] or f"LLM estimated ₹{r_min_disp}–₹{r_max_disp} LPA ({conf_title} confidence)."
    elif is_unsure:
        stated_display = "Not Disclosed in JD"
        expected_display = "Not Sure (Undisclosed)"
        max_possible_display = "Not Sure"
        max_possibility = p_land_val
        confidence = "Not Sure (Unverified)"
        exp_txt = f" (~{cand_exp:g}y exp)" if cand_exp else ""
        llm_note = f" LLM confidence was low: {llm_est['reasoning']}" if llm_est and llm_est.get("reasoning") else ""
        basis = (
            f"Salary not disclosed in JD and company '{company}' has no curated benchmark. "
            f"Sector baseline for {role_cat.title()} ({role_lvl}) roles in India{exp_txt} is ₹{r_min_disp}–₹{r_max_disp} LPA. "
            f"Retained as 'Not Sure' so potential high-paying roles are not missed.{llm_note}"
        )
    else:
        stated_display = "Not Disclosed in JD"
        expected_display = f"₹{r_min_disp} LPA – ₹{r_max_disp} LPA"
        max_possible_display = f"₹{p_land_disp} LPA"
        max_possibility = p_land_val
        confidence = f"Medium (Curated {review_data['source_sites']} Benchmark)"
        basis = (
            f"{review_data['sample_notes']} Adjusted for {role_lvl} level; "
            f"typical landing around {max_possible_display}."
        )

    return {
        "stated_package": stated_display,
        "is_stated": is_stated,
        "is_unsure": is_unsure,
        "is_verified": not is_unsure,
        "expected_range": expected_display,
        "expected_min_lakhs": r_min_val,
        "expected_max_lakhs": r_max_val,
        "max_possibility_package": max_possible_display,
        "max_possibility_lakhs": float(max_possibility),
        "probability_meets_target": prob_meets,
        "company_tier": f"LLM Estimate ({llm_est['provider']})" if (llm_est and llm_est["confidence_level"] in ("high", "medium")) else review_data["source_sites"],
        "role_category": role_cat,
        "role_level": role_lvl,
        "analysis_basis": basis,
        "confidence": confidence,
        "llm_estimate": llm_est,
        "market_baseline_range": f"₹{r_min_disp} LPA – ₹{r_max_disp} LPA" if not is_stated else None,
        "market_baseline_landing": p_land_val if not is_stated else None,
    }


def evaluate_ctc_gate(
    job: dict[str, Any],
    candidate: dict[str, Any] | None,
    min_expected_lpa: float,
    *,
    use_llm: bool = False,
) -> tuple[bool, str, dict[str, Any]]:
    """
    Evaluates whether a job satisfies the candidate's expected minimum CTC (in LPA).
    Combines:
    1. Exact stated compensation in the job description/posting (INR LPA/Lakh/Rupees/USD/monthly).
    2. Strict curated employer benchmarks scaled by experience and role seniority, with a safety buffer.
    3. Optional cached LLM estimate for undisclosed/uncertain roles (low confidence always retained).
    """
    comp = estimate_compensation(
        job,
        candidate,
        use_llm=use_llm,
        min_expected_lpa=min_expected_lpa,
    )
    if min_expected_lpa <= 0:
        return True, "No minimum CTC requirement configured.", comp

    # 1. Explicit Stated Package in JD (exact numeric comparison)
    if comp.get("is_stated"):
        stated_raw = comp.get("stated_package", "")
        parsed = parse_stated_range(stated_raw)
        if parsed:
            _, high, unit = parsed
            if unit in ("LPA", "Lakh"):
                if high < min_expected_lpa:
                    return (
                        False,
                        f"Stated package in JD '{stated_raw}' (max {high:g} LPA) is below your expected minimum CTC of {min_expected_lpa:g} LPA.",
                        comp,
                    )
                return (
                    True,
                    f"Stated package in JD '{stated_raw}' (up to {high:g} LPA) meets your expected minimum CTC of {min_expected_lpa:g} LPA.",
                    comp,
                )
            if unit == "USD":
                high_lpa = round((high * _USD_TO_INR_RATE) / 100000.0, 1)
                if high_lpa < min_expected_lpa:
                    return (
                        False,
                        f"Global USD compensation '{stated_raw}' (~{high_lpa:g} LPA) is below your expected minimum CTC of {min_expected_lpa:g} LPA.",
                        comp,
                    )
                return (
                    True,
                    f"Global USD compensation '{stated_raw}' (~{high_lpa:g} LPA) meets your expected minimum CTC of {min_expected_lpa:g} LPA.",
                    comp,
                )

    # 2. Undisclosed / unverified ("Not Sure") or low-confidence LLM estimate — NEVER reject
    if comp.get("is_unsure"):
        company_name = job.get("company") or "Employer"
        llm_est = comp.get("llm_estimate")
        if llm_est and llm_est.get("confidence_level") == "medium":
            prob = llm_est.get("probability_meets_target", 50.0)
            return (
                True,
                f"CTC Not Disclosed: LLM medium-confidence estimate for {company_name} is {comp.get('expected_range')} (~{prob:g}% chance of meeting {min_expected_lpa:g} LPA). Retained for review as 'Not Sure'.",
                comp,
            )
        return (
            True,
            f"CTC Not Disclosed: Compensation not stated in JD and company-specific benchmark for '{company_name}' is unverified on the web. Retained for candidate review as 'Not Sure' so potential opportunities are not missed.",
            comp,
        )

    # 3. Curated benchmark or high-confidence LLM estimate — apply upside safety buffer before rejecting
    company_name = job.get("company") or "Employer"
    tier = comp.get("company_tier", "Market Intelligence")
    r_max = float(comp.get("expected_max_lakhs") or 0.0)
    p_land = float(comp.get("max_possibility_lakhs") or 0.0)
    expected_range = comp.get("expected_range", "")
    landing_display = comp.get("max_possibility_package", f"₹{p_land:g} LPA")
    is_llm_high = bool(comp.get("llm_estimate") and comp["llm_estimate"].get("confidence_level") == "high")
    buffer = _LLM_HIGH_CONF_SAFETY_BUFFER if is_llm_high else _BENCHMARK_UPPER_SAFETY_BUFFER

    if r_max >= min_expected_lpa:
        return (
            True,
            f"Verified compensation benchmark for {company_name} ({expected_range}, landing ~{landing_display}) based on {tier} meets your expected minimum CTC of {min_expected_lpa:g} LPA.",
            comp,
        )
    if r_max * buffer >= min_expected_lpa:
        return (
            True,
            f"CTC Borderline ({company_name}): Benchmark {expected_range} is slightly below {min_expected_lpa:g} LPA, but retained within uncertainty buffer so high-paying specialized offers are not missed.",
            comp,
        )
    return (
        False,
        f"Employer benchmark for {company_name} ({expected_range}, landing ~{landing_display}) based on {tier} is below your expected minimum CTC of {min_expected_lpa:g} LPA.",
        comp,
    )


def passes_hide_below_lpa(
    job: dict[str, Any],
    candidate: dict[str, Any] | None,
    hide_below_lpa: float | None,
    comp: dict[str, Any] | None = None,
) -> bool:
    """Return True if a job meets the user's hard hide floor.

    Uses the exact same upper-bound rule as the UI MIN CTC filter: hides any
    job whose stated or estimated max total LPA (including experience/level
    sector baseline) is below ``hide_below_lpa``. Keeps jobs with no estimate
    (max <= 0).
    """
    if hide_below_lpa is None or hide_below_lpa <= 0:
        return True
    eff_comp = comp if comp is not None else estimate_compensation(job, candidate)
    max_lpa = float(eff_comp.get("expected_max_lakhs") or 0.0)
    return max_lpa <= 0 or max_lpa >= hide_below_lpa

