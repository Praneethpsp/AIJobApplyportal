from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse, urlunparse

from .parsing import normalize_text
from .security import sanitize_job_description

FINGERPRINT_MIN_TEXT = 200
CROSSLIST_SIMILARITY_THRESHOLD = 0.92
REPOST_WINDOW_DAYS = 90
_SHINGLE_WORDS = 3
_FNV_64_OFFSET = 0xCBF29CE484222325
_FNV_64_PRIME = 0x100000001B3
_MASK_64 = 0xFFFFFFFFFFFFFFFF
_REPOST_STOP_WORDS = {"and", "or", "for", "the", "a", "an", "in", "of", "at", "with", "to"}

# Latin letters with no NFKD decomposition that ASCII fold would drop
_LATIN_FOLD = {
    "ø": "o", "Ø": "O",
    "æ": "ae", "Æ": "AE",
    "œ": "oe", "Œ": "OE",
    "ß": "ss", "ẞ": "SS",
    "þ": "th", "Þ": "TH",
    "ð": "d", "Ð": "D",
    "đ": "d", "Đ": "D",
    "ł": "l", "Ł": "L",
    "ı": "i",
    "ħ": "h", "Ħ": "H",
    "ĸ": "k",
    "ŋ": "ng", "Ŋ": "NG",
    "ŧ": "t", "Ŧ": "T",
}
_LATIN_FOLD_TABLE = str.maketrans(_LATIN_FOLD)

_NON_SLUG = re.compile(r"[^a-z0-9]+")
_JOB_ID_REGEX = re.compile(r"(\d{6,})")

COMPANY_MAX = 40
TITLE_MAX = 60
HASH_LEN = 6


def slugify(text: str) -> str:
    """
    Produce a deterministic lowercase ASCII slug.
    Folds Latin extensions, decomposes Unicode accents, collapses non-alphanumeric chars.
    """
    if not text:
        return ""
    # 1. Fold specific Latin ligatures & letters
    folded = text.translate(_LATIN_FOLD_TABLE)
    # 2. Decompose Unicode accents
    decomposed = unicodedata.normalize("NFKD", folded)
    ascii_text = decomposed.encode("ascii", "ignore").decode("ascii")
    # 3. Lowercase & collapse separators
    slug = _NON_SLUG.sub("-", ascii_text.lower()).strip("-")
    return slug


def canonicalize_url(url: str) -> str:
    """Normalize URL by stripping tracking parameters (utm_*, ref, etc.) and trailing slashes."""
    if not url:
        return ""
    try:
        parsed = urlparse(url.strip())
        clean_path = parsed.path.rstrip("/")
        # Remove tracking query parameters
        clean_query = "&".join(
            q for q in parsed.query.split("&")
            if not any(q.lower().startswith(p) for p in ["utm_", "ref=", "source=", "track", "fbclid", "gclid", "spm"])
        )
        return urlunparse((parsed.scheme, parsed.netloc.lower(), clean_path, "", clean_query, "")).strip()
    except Exception:
        return url.strip().lower()


def generate_canonical_job_key(company: str, title: str, location: str = "", url: str = "") -> str:
    """
    Generate deterministic canonical deduplication key following the industry standard:
    <company_slug>_<title_slug>_<disambiguation_hash>
    
    If non-Latin script reduces slug to empty, falls back to URL numeric ID or full hash.
    """
    from app.salary_estimator import normalize_company_name
    from app.location import normalize_location

    norm_comp = normalize_company_name(company) if company else ""
    comp_to_slug = norm_comp if norm_comp else company
    comp_slug = slugify(comp_to_slug)[:COMPANY_MAX].strip("-")
    title_slug = slugify(title)[:TITLE_MAX].strip("-")
    
    norm_loc = normalize_location(location) if location else ""
    loc_slug = slugify(norm_loc)[:30].strip("-") if norm_loc else slugify(location)[:30].strip("-")

    # Hash component for disambiguation across variations or long titles
    content_basis = f"{comp_slug}:{title_slug}:{loc_slug}"
    slug_hash = hashlib.sha256(content_basis.encode("utf-8")).hexdigest()[:HASH_LEN]
    
    # Non-Latin or empty fallback
    if not comp_slug and not title_slug:
        url_match = _JOB_ID_REGEX.search(url or "")
        fallback_id = url_match.group(1) if url_match else hashlib.md5(content_basis.encode("utf-8")).hexdigest()[:8]
        return f"unknown_unknown_{slug_hash}"
    
    if not comp_slug or not title_slug:
        url_match = _JOB_ID_REGEX.search(url or "")
        fallback_id = url_match.group(1) if url_match else hashlib.md5(content_basis.encode("utf-8")).hexdigest()[:8]
        comp_part = comp_slug or "company"
        title_part = title_slug or f"job-{fallback_id}"
        return f"{comp_part}_{title_part}_{slug_hash}"
    
    return f"{comp_slug}_{title_slug}_{slug_hash}"


def generate_dedup_key(company: str, title: str, location: str, description: str = "") -> str:
    """
    Generate normalized deduplication key.
    Provides backward-compatible 24-character hex hash based on canonical normalized inputs.
    """
    canonical_key = generate_canonical_job_key(company, title, location)
    if canonical_key:
        return hashlib.sha256(canonical_key.encode("utf-8")).hexdigest()[:24]

    comp_norm = re.sub(r"[^a-z0-9]", "", normalize_text(company))
    title_norm = re.sub(r"[^a-z0-9]", "", normalize_text(title))
    loc_norm = re.sub(r"[^a-z0-9]", "", normalize_text(location))
    
    if comp_norm and title_norm:
        base = f"{comp_norm}:{title_norm}:{loc_norm}"
        return hashlib.sha256(base.encode("utf-8")).hexdigest()[:24]

    desc_clean = re.sub(r"[^a-z0-9]", "", normalize_text(description))[:300]
    return hashlib.sha256(desc_clean.encode("utf-8")).hexdigest()[:24]


def deduplicate_jobs(jobs: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """
    Deduplicate a list of jobs in memory based on:
    1. external_id
    2. canonical URL
    3. dedup_key (company + title + location)
    
    Also sanitizes job descriptions through PostingGuard.
    Returns: (unique_jobs, duplicate_count)
    """
    seen_ids: set[str] = set()
    seen_urls: set[str] = set()
    seen_keys: set[str] = set()
    
    unique_jobs: list[dict[str, Any]] = []
    duplicate_count = 0

    for job in jobs:
        ext_id = job.get("external_id")
        raw_url = job.get("url") or job.get("application_url") or ""
        canon_url = canonicalize_url(raw_url)
        
        company = job.get("company", "")
        title = job.get("title", "")
        location = job.get("location", "")
        description = job.get("description", "")
        
        # Sanitize untrusted job description
        if description:
            clean_desc, findings = sanitize_job_description(description)
            job["description"] = clean_desc
            job["integrity_guard"] = findings
        
        dedup_k = job.get("dedup_key") or generate_dedup_key(company, title, location, description)
        canonical_k = generate_canonical_job_key(company, title, location, raw_url)
        job["dedup_key"] = dedup_k
        job["canonical_key"] = canonical_k

        job["all_sources"] = [job.get("source")] if job.get("source") else []

        is_dup = False
        if ext_id and ext_id in seen_ids:
            is_dup = True
        elif canon_url and canon_url in seen_urls:
            is_dup = True
        elif dedup_k in seen_keys:
            is_dup = True

        if is_dup:
            duplicate_count += 1
            src = job.get("source")
            if src:
                for existing in unique_jobs:
                    if (ext_id and existing.get("external_id") == ext_id) or \
                       (canon_url and canonicalize_url(existing.get("url") or "") == canon_url) or \
                       (existing.get("dedup_key") == dedup_k):
                        if "all_sources" not in existing:
                            existing["all_sources"] = [existing.get("source")] if existing.get("source") else []
                        if src not in existing["all_sources"]:
                            existing["all_sources"].append(src)
                        break
            continue

        if ext_id:
            seen_ids.add(ext_id)
        if canon_url:
            seen_urls.add(canon_url)
        seen_keys.add(dedup_k)
        unique_jobs.append(job)

    # Annotate cross-listings (64-bit SimHash) and multi-date ghost repost clusters
    intelligence_map = detect_cross_listings_and_reposts(unique_jobs)
    for idx, j in enumerate(unique_jobs):
        meta = intelligence_map.get(str(j.get("external_id") or j.get("dedup_key") or idx))
        if meta:
            j["simhash"] = meta.get("simhash", "")
            j["cross_listed_count"] = meta.get("cross_listed_count", 0)
            j["repost_count"] = meta.get("repost_count", 0)
            j["repost_span_days"] = meta.get("repost_span_days", 0)
            j["is_chronic_repost"] = meta.get("is_chronic_repost", False)
            j["agency_mirror_risk"] = meta.get("agency_mirror_risk", False)

    return unique_jobs, duplicate_count


def _fnv1a_64(token: str) -> int:
    h = _FNV_64_OFFSET
    for b in token.encode("utf-8"):
        h ^= b
        h = (h * _FNV_64_PRIME) & _MASK_64
    return h


def compute_simhash(text: str, min_chars: int = FINGERPRINT_MIN_TEXT) -> str:
    """
    Compute 64-bit SimHash hex digest over normalized 3-word shingles
    (career-ops fingerprint-core.mjs algorithm). Returns '' if text is too short.
    """
    if not text:
        return ""
    norm = re.sub(r"[^\w\s]", " ", normalize_text(text))
    tokens = [t for t in norm.split() if t]
    if len(" ".join(tokens)) < min_chars or len(tokens) < _SHINGLE_WORDS:
        return ""

    weights = [0] * 64
    shingles: dict[str, int] = {}
    for i in range(len(tokens) - _SHINGLE_WORDS + 1):
        sh = " ".join(tokens[i : i + _SHINGLE_WORDS])
        shingles[sh] = shingles.get(sh, 0) + 1

    for sh, count in shingles.items():
        h = _fnv1a_64(sh)
        for bit in range(64):
            if (h >> bit) & 1:
                weights[bit] += count
            else:
                weights[bit] -= count

    fp = 0
    for bit, w in enumerate(weights):
        if w > 0:
            fp |= 1 << bit
    return f"{fp:016x}"


def simhash_similarity(hex_a: str, hex_b: str) -> float:
    """Return bit-level Jaccard/Hamming similarity in [0.0, 1.0] between two 64-bit hex SimHashes."""
    if not hex_a or not hex_b:
        return 0.0
    try:
        xor = int(hex_a, 16) ^ int(hex_b, 16)
    except ValueError:
        return 0.0
    dist = xor.bit_count()
    return round(1.0 - (dist / 64.0), 4)


def _parse_iso_ts(raw: Any) -> datetime | None:
    if not raw:
        return None
    s = str(raw).strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _norm_title_tokens_str(title: str) -> str:
    cleaned = re.sub(r"[^a-z0-9+#]+", " ", (title or "").lower())
    toks = sorted({t for t in cleaned.split() if t and t not in _REPOST_STOP_WORDS})
    return " ".join(toks)


def detect_cross_listings_and_reposts(jobs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """
    Analyze a set of jobs for:
    1. Agency cross-listings: distinct companies/sources sharing >= 0.92 64-bit SimHash.
    2. Ghost repost clusters: same normalized company + title tokens + source host across
       distinct URLs spanning >= 1 day (career-ops detect-reposts.mjs & fingerprint-core.mjs).
    """
    from app.salary_estimator import normalize_company_name

    results: dict[str, dict[str, Any]] = {}
    records: list[dict[str, Any]] = []

    for idx, j in enumerate(jobs):
        jid = str(j.get("id") or j.get("external_id") or j.get("dedup_key") or idx)
        sh = j.get("simhash") or compute_simhash(str(j.get("description") or ""))
        comp = normalize_company_name(str(j.get("company") or ""))
        title_tok = _norm_title_tokens_str(str(j.get("title") or ""))
        canon_url = canonicalize_url(str(j.get("application_url") or j.get("url") or ""))
        try:
            host = (urlparse(canon_url).hostname or "").lower()
        except Exception:
            host = ""
        source_host = host or str(j.get("source") or "").lower()
        dt = _parse_iso_ts(j.get("posted_at")) or _parse_iso_ts(j.get("fetched_at")) or _parse_iso_ts(j.get("created_at"))
        records.append({
            "jid": jid,
            "simhash": sh,
            "comp": comp,
            "title_tok": title_tok,
            "url": canon_url,
            "host": source_host,
            "dt": dt,
            "source": str(j.get("source") or ""),
        })

    # 1. Repost cluster index: (company, normalized title tokens, source_host)
    repost_groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for rec in records:
        if rec["comp"] and rec["title_tok"]:
            k = (rec["comp"], rec["title_tok"], rec["host"])
            repost_groups.setdefault(k, []).append(rec)

    # 2. Cross-listing similarity check on eligible SimHash texts
    cross_hits: dict[str, dict[str, Any]] = {}
    hashed_recs = [r for r in records if r["simhash"]]
    for i, a in enumerate(hashed_recs):
        other_companies: set[str] = set()
        other_sources: set[str] = set()
        matches = 0
        for b in hashed_recs:
            if a["jid"] == b["jid"]:
                continue
            if simhash_similarity(a["simhash"], b["simhash"]) >= CROSSLIST_SIMILARITY_THRESHOLD:
                matches += 1
                if b["comp"] and b["comp"] != a["comp"]:
                    other_companies.add(b["comp"])
                if b["source"] and b["source"] != a["source"]:
                    other_sources.add(b["source"])
        if matches > 0:
            cross_hits[a["jid"]] = {
                "count": matches,
                "other_companies": sorted(other_companies),
                "other_sources": sorted(other_sources),
            }

    for rec in records:
        jid = rec["jid"]
        r_key = (rec["comp"], rec["title_tok"], rec["host"])
        cluster = repost_groups.get(r_key, [rec])
        distinct_urls = {c["url"] for c in cluster if c["url"]}
        dates = [c["dt"] for c in cluster if c["dt"] is not None]
        span_days = 0
        if len(dates) >= 2:
            span_days = int((max(dates) - min(dates)).total_seconds() // 86400)
        repost_count = max(0, len(distinct_urls) - 1) if span_days >= 1 else 0
        # Also detect multiple postings across >= 14 days even when URL stayed similar
        is_chronic = repost_count >= 2 or span_days >= 14

        c_hit = cross_hits.get(jid, {})
        cross_cnt = int(c_hit.get("count", 0))
        other_comps = c_hit.get("other_companies", [])

        results[jid] = {
            "simhash": rec["simhash"],
            "cross_listed_count": cross_cnt,
            "cross_listed_companies": other_comps,
            "agency_mirror_risk": bool(other_comps),
            "repost_count": repost_count,
            "repost_span_days": span_days,
            "is_chronic_repost": is_chronic,
        }

    return results
