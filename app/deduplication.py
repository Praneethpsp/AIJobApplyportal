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


def deduplicate_jobs_detailed(
    jobs: list[dict[str, Any]],
    *,
    strict_imports: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    Content-aware deduplication:
    - Exact duplicates (matching identity + normalized content) are collapsed safely.
    - Same-source trusted duplicates (VERIFIED_NATIVE or TRUSTED_SCOPED) sharing an external_id
      with updated/richer descriptions are merged deterministically, keeping the richer description
      and non-empty metadata without minting provisional IDs (unless core identity fields conflict).
    - Conflicting records sharing the same external_id (including all UNTRUSTED IDs, cross-source
      collisions, or unrelated records) are NEVER dropped: they are assigned deterministic provisional
      IDs (marked UNTRUSTED) and reported in conflict_details.
    - In strict_imports=True mode, records are NEVER auto-merged solely by company+title+location (dedup_key).
    """
    from .identity import (
        EXTERNAL_ID_TRUST_KEY,
        IdentityTrust,
        build_provisional_external_id,
        find_job_content_mismatches,
        is_trusted_identity,
        normalize_identity_text,
        normalize_identity_trust,
    )

    seen_by_ext_id: dict[str, dict[str, Any]] = {}
    seen_by_url: dict[str, dict[str, Any]] = {}
    seen_by_dedup_key: dict[str, dict[str, Any]] = {}

    unique_jobs: list[dict[str, Any]] = []
    exact_duplicate_count = 0
    conflict_details: list[dict[str, Any]] = []
    ambiguous_count = 0
    seen_ambiguous_keys: set[str] = set()

    def _merge_source(existing_job: dict[str, Any], src: Any) -> None:
        if not src:
            return
        if "all_sources" not in existing_job:
            existing_job["all_sources"] = [existing_job.get("source")] if existing_job.get("source") else []
        if src not in existing_job["all_sources"]:
            existing_job["all_sources"].append(src)

    def _can_merge_trusted_same_id(
        existing_job: dict[str, Any],
        incoming_job: dict[str, Any],
    ) -> bool:
        existing_src = normalize_identity_text(existing_job.get("source"))
        incoming_src = normalize_identity_text(incoming_job.get("source"))
        if not existing_src or existing_src != incoming_src:
            return False

        existing_trust = normalize_identity_trust(existing_job.get(EXTERNAL_ID_TRUST_KEY))
        incoming_trust = normalize_identity_trust(incoming_job.get(EXTERNAL_ID_TRUST_KEY))
        if not (is_trusted_identity(existing_trust) and is_trusted_identity(incoming_trust)):
            return False

        def _nonempty_conflict(field: str, *, is_url: bool = False) -> bool:
            if is_url:
                v1 = canonicalize_url(str(existing_job.get(field) or ""))
                v2 = canonicalize_url(str(incoming_job.get(field) or ""))
            else:
                v1 = normalize_identity_text(existing_job.get(field))
                v2 = normalize_identity_text(incoming_job.get(field))
            return bool(v1 and v2 and v1 != v2)

        core_company_conflict = _nonempty_conflict("company")
        core_title_conflict = _nonempty_conflict("title")
        core_url_conflict = _nonempty_conflict("url", is_url=True)

        # For TRUSTED_SCOPED (e.g. RSS GUID hashes), keep conflict protection if core identity disagrees.
        if existing_trust != IdentityTrust.VERIFIED_NATIVE or incoming_trust != IdentityTrust.VERIFIED_NATIVE:
            if core_company_conflict or core_title_conflict or core_url_conflict:
                return False
            return True

        # Even for VERIFIED_NATIVE, protect unrelated records if company+title or url+company/title conflict.
        if core_company_conflict and core_title_conflict:
            return False
        if core_url_conflict and (core_company_conflict or core_title_conflict):
            return False
        return True

    def _is_empty_val(val: Any) -> bool:
        if val is None:
            return True
        if isinstance(val, str):
            return val.strip() == ""
        if isinstance(val, (list, dict, tuple, set)):
            return len(val) == 0
        return False

    def _merge_dict_fill_missing(primary_d: dict[str, Any], secondary_d: dict[str, Any]) -> dict[str, Any]:
        merged_d = dict(secondary_d)
        for k, v in primary_d.items():
            if not _is_empty_val(v) or k not in merged_d:
                merged_d[k] = v
        return merged_d

    def _merge_trusted_jobs(existing_job: dict[str, Any], incoming_job: dict[str, Any]) -> None:
        def _richness_key(rec: dict[str, Any]) -> tuple[int, int, str]:
            desc_text = str(rec.get("description") or "").strip()
            is_full = 1 if str(rec.get("jd_status") or "").strip().upper() == "FULL_JD_AVAILABLE" else 0
            return (len(desc_text), is_full, desc_text)

        if _richness_key(incoming_job) > _richness_key(existing_job):
            primary, secondary = incoming_job, existing_job
        else:
            primary, secondary = existing_job, incoming_job

        merged = dict(primary)
        scalar_fields = (
            "title",
            "company",
            "location",
            "employment_type",
            "url",
            "application_url",
            "posted_at",
            "experience_text",
            "salary",
            "canonical_key",
            "dedup_key",
            "ctc_bucket",
            "salary_min_inr",
            "salary_max_inr",
            "salary_currency",
            "ats_vendor",
            "via_channel",
            "closed_reason",
        )
        for field in scalar_fields:
            if _is_empty_val(merged.get(field)) and not _is_empty_val(secondary.get(field)):
                merged[field] = secondary[field]

        # Preserve specific work_mode over generic "any"/blank.
        p_mode = str(primary.get("work_mode") or "").strip().lower()
        s_mode = str(secondary.get("work_mode") or "").strip().lower()
        if (not p_mode or p_mode == "any") and s_mode and s_mode != "any":
            merged["work_mode"] = secondary.get("work_mode")

        # Preserve fuller jd_status and closed availability safety.
        if (
            str(primary.get("jd_status") or "").strip().upper() == "FULL_JD_AVAILABLE"
            or str(secondary.get("jd_status") or "").strip().upper() == "FULL_JD_AVAILABLE"
        ):
            merged["jd_status"] = "FULL_JD_AVAILABLE"
        elif _is_empty_val(merged.get("jd_status")) and not _is_empty_val(secondary.get("jd_status")):
            merged["jd_status"] = secondary.get("jd_status")

        if (
            str(primary.get("availability_status") or "").strip().lower() == "closed"
            or str(secondary.get("availability_status") or "").strip().lower() == "closed"
        ):
            merged["availability_status"] = "closed"
        elif _is_empty_val(merged.get("availability_status")) and not _is_empty_val(secondary.get("availability_status")):
            merged["availability_status"] = secondary.get("availability_status")

        if primary.get("salary_disclosed") is True or secondary.get("salary_disclosed") is True:
            merged["salary_disclosed"] = True
        if primary.get("employer_confirmed") or secondary.get("employer_confirmed"):
            merged["employer_confirmed"] = True

        # Deterministic case-insensitive union of skills.
        merged_skills: list[Any] = []
        seen_skill_keys: set[str] = set()
        for src_rec in (primary, secondary):
            for sk in src_rec.get("skills") or []:
                sk_key = str(sk).strip().lower()
                if sk_key and sk_key not in seen_skill_keys:
                    seen_skill_keys.add(sk_key)
                    merged_skills.append(sk)
        if merged_skills or "skills" in primary or "skills" in secondary:
            merged["skills"] = merged_skills

        # Preserve highest trust level among the two already-trusted records.
        if (
            normalize_identity_trust(primary.get(EXTERNAL_ID_TRUST_KEY)) == IdentityTrust.VERIFIED_NATIVE
            or normalize_identity_trust(secondary.get(EXTERNAL_ID_TRUST_KEY)) == IdentityTrust.VERIFIED_NATIVE
        ):
            merged[EXTERNAL_ID_TRUST_KEY] = IdentityTrust.VERIFIED_NATIVE.value
        else:
            merged[EXTERNAL_ID_TRUST_KEY] = IdentityTrust.TRUSTED_SCOPED.value

        # Merge raw / raw_data dicts without overwriting non-empty primary values.
        for raw_key in ("raw", "raw_data"):
            p_raw = primary.get(raw_key) if isinstance(primary.get(raw_key), dict) else None
            s_raw = secondary.get(raw_key) if isinstance(secondary.get(raw_key), dict) else None
            if p_raw is not None and s_raw is not None:
                merged[raw_key] = _merge_dict_fill_missing(p_raw, s_raw)
            elif p_raw is None and s_raw is not None:
                merged[raw_key] = dict(s_raw)

        # Merge all_sources / sources deterministically.
        combined_sources: list[Any] = []
        for src_rec in (existing_job, incoming_job):
            for s_item in (src_rec.get("all_sources") or []):
                if s_item and s_item not in combined_sources:
                    combined_sources.append(s_item)
            if src_rec.get("source") and src_rec["source"] not in combined_sources:
                combined_sources.append(src_rec["source"])
        merged["all_sources"] = combined_sources

        # Update existing dict in place so unique_jobs and lookup indexes stay consistent.
        existing_job.clear()
        existing_job.update(merged)

    for row_index, raw_job in enumerate(jobs, start=1):
        job = dict(raw_job)
        ext_id = (str(job.get("external_id")).strip() or None) if job.get("external_id") is not None else None
        if ext_id is not None:
            job["external_id"] = ext_id
        raw_url = str(job.get("url") or job.get("application_url") or "")
        canon_url = canonicalize_url(raw_url)

        company = str(job.get("company") or "")
        title = str(job.get("title") or "")
        location = str(job.get("location") or "")
        description = str(job.get("description") or "")

        # Sanitize untrusted job description
        if description:
            clean_desc, findings = sanitize_job_description(description)
            job["description"] = clean_desc
            job["integrity_guard"] = findings

        dedup_k = job.get("dedup_key") or generate_dedup_key(company, title, location, job.get("description") or "")
        canonical_k = generate_canonical_job_key(company, title, location, raw_url)
        job["dedup_key"] = dedup_k
        job["canonical_key"] = canonical_k
        job["all_sources"] = [job.get("source")] if job.get("source") else []

        # 1. Same external_id inside the batch: exact dup vs trusted same-source merge vs conflicting record
        if ext_id and ext_id in seen_by_ext_id:
            existing = seen_by_ext_id[ext_id]
            mismatches = find_job_content_mismatches(existing, job)
            if not mismatches:
                exact_duplicate_count += 1
                _merge_source(existing, job.get("source"))
                continue

            if _can_merge_trusted_same_id(existing, job):
                _merge_trusted_jobs(existing, job)
                merged_url = canonicalize_url(str(existing.get("url") or existing.get("application_url") or ""))
                if merged_url and merged_url not in seen_by_url:
                    seen_by_url[merged_url] = existing
                exact_duplicate_count += 1
                continue

            # Materially different record reusing an external_id: preserve separately with provisional ID
            provisional_ext_id = build_provisional_external_id(ext_id, job)
            if provisional_ext_id in seen_by_ext_id:
                existing_prov = seen_by_ext_id[provisional_ext_id]
                if not find_job_content_mismatches(existing_prov, job):
                    exact_duplicate_count += 1
                    _merge_source(existing_prov, job.get("source"))
                    continue

            job["external_id"] = provisional_ext_id
            job[EXTERNAL_ID_TRUST_KEY] = IdentityTrust.UNTRUSTED.value
            conflict_entry = {
                "row_index": row_index,
                "supplied_external_id": ext_id,
                "provisional_external_id": provisional_ext_id,
                "company": company,
                "title": title,
                "reason": "duplicate_external_id_content_mismatch",
                "mismatched_fields": mismatches,
                "batch_primary_external_id": ext_id,
                "existing_job_id": None,
                "saved_job_id": None,
            }
            job["_batch_conflict"] = conflict_entry
            conflict_details.append(conflict_entry)
            seen_by_ext_id[provisional_ext_id] = job
            if canon_url and canon_url not in seen_by_url:
                seen_by_url[canon_url] = job
            unique_jobs.append(job)
            continue

        # 2. Same canonical URL inside the batch: only collapse when title & description agree (or not strict)
        if canon_url and canon_url in seen_by_url:
            existing = seen_by_url[canon_url]
            same_title = normalize_identity_text(existing.get("title")) == normalize_identity_text(title)
            same_desc = normalize_identity_text(existing.get("description")) == normalize_identity_text(job.get("description"))
            if strict_imports:
                if not find_job_content_mismatches(existing, job):
                    exact_duplicate_count += 1
                    _merge_source(existing, job.get("source"))
                    continue
                ambiguous_count += 1
            elif same_title and same_desc:
                exact_duplicate_count += 1
                _merge_source(existing, job.get("source"))
                continue
            else:
                ambiguous_count += 1

        # 3. Same company+title+location (dedup_key): never auto-merge in strict_imports mode
        if dedup_k in seen_by_dedup_key:
            existing = seen_by_dedup_key[dedup_k]
            if strict_imports:
                if not find_job_content_mismatches(existing, job):
                    exact_duplicate_count += 1
                    _merge_source(existing, job.get("source"))
                    continue
                ambiguous_count += 1
                seen_ambiguous_keys.add(dedup_k)
            else:
                exact_duplicate_count += 1
                _merge_source(existing, job.get("source"))
                continue

        if ext_id:
            seen_by_ext_id[ext_id] = job
        if canon_url and canon_url not in seen_by_url:
            seen_by_url[canon_url] = job
        if dedup_k not in seen_by_dedup_key:
            seen_by_dedup_key[dedup_k] = job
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

    stats = {
        "exact_duplicate_count": exact_duplicate_count,
        "conflict_count": len(conflict_details),
        "conflict_details": conflict_details,
        "ambiguous_count": ambiguous_count,
        "skipped_count": exact_duplicate_count,
    }
    return unique_jobs, stats


def deduplicate_jobs(jobs: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """
    Deduplicate a list of jobs in memory while preserving conflicting records
    that reuse the same external_id with different content.
    Returns: (unique_jobs, duplicate_count)
    """
    unique_jobs, stats = deduplicate_jobs_detailed(jobs, strict_imports=False)
    return unique_jobs, int(stats["exact_duplicate_count"])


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
