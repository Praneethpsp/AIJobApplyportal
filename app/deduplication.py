from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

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
_TECH_TOKEN_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?<![a-z0-9])c\+\+(?![a-z])", re.IGNORECASE), "cpp"),
    (re.compile(r"(?<![a-z0-9])([cf])#(?![a-z])", re.IGNORECASE), r"\1sharp"),
)
_TRACKING_QUERY_PARAMS = frozenset({
    "ref",
    "source",
    "trackingid",
    "fbclid",
    "gclid",
    "spm",
    "trk",
})

COMPANY_MAX = 40
TITLE_MAX = 60
HASH_LEN = 6


def _normalize_tech_tokens(text: str) -> str:
    result = text
    for pattern, repl in _TECH_TOKEN_PATTERNS:
        result = pattern.sub(repl, result)
    return result


def _has_non_latin_chars(text: str) -> bool:
    if not text:
        return False
    folded = unicodedata.normalize("NFKD", text.translate(_LATIN_FOLD_TABLE))
    return any(
        ord(ch) > 127 and unicodedata.category(ch).startswith(("L", "N"))
        for ch in folded
    )


def slugify(text: str) -> str:
    """
    Produce a deterministic lowercase ASCII slug.
    Normalizes symbol-bearing tech tokens (e.g. C++ -> cpp, C# -> csharp),
    folds Latin extensions, decomposes Unicode accents, collapses non-alphanumeric chars.
    """
    if not text:
        return ""
    # 0. Normalize symbol-bearing tech tokens before stripping punctuation
    normalized_tech = _normalize_tech_tokens(text)
    # 1. Fold specific Latin ligatures & letters
    folded = normalized_tech.translate(_LATIN_FOLD_TABLE)
    # 2. Decompose Unicode accents
    decomposed = unicodedata.normalize("NFKD", folded)
    ascii_text = decomposed.encode("ascii", "ignore").decode("ascii")
    # 3. Lowercase & collapse separators
    slug = _NON_SLUG.sub("-", ascii_text.lower()).strip("-")
    return slug


def canonicalize_url(url: str) -> str:
    """
    Normalize URL by strictly stripping tracking query parameters (utm_*, fbclid, gclid,
    ref, trackingId, source, spm, trk) and trailing slashes while preserving route-like
    fragments (#/..., #!...) and distinct non-tracking identifiers (e.g. refId, trackId, spm_id).
    Strips refId only on linkedin.com / *.linkedin.com hosts (F-21).
    """
    if not url:
        return ""
    try:
        parsed = urlparse(url.strip())
        scheme = parsed.scheme.lower()
        netloc = parsed.netloc.lower()
        host = (parsed.hostname or "").lower()
        is_linkedin_host = host == "linkedin.com" or host.endswith(".linkedin.com")
        clean_path = parsed.path.rstrip("/")
        kept_params = [
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=True)
            if not k.lower().startswith("utm_")
            and k.lower() not in _TRACKING_QUERY_PARAMS
            and not (is_linkedin_host and k.lower() == "refid")
        ]
        kept_params.sort(key=lambda kv: (kv[0].lower(), kv[0], kv[1]))
        clean_query = urlencode(kept_params)
        frag = parsed.fragment
        if frag.startswith(("/", "!")):
            clean_frag = frag if frag == "/" else frag.rstrip("/")
        else:
            clean_frag = ""
        return urlunparse((scheme, netloc, clean_path, "", clean_query, clean_frag)).strip()
    except Exception:
        return url.strip().lower()


def generate_canonical_job_key(company: str, title: str, location: str = "", url: str = "") -> str:
    """
    Generate deterministic canonical deduplication key following the industry standard:
    <company_slug>_<title_slug>_<disambiguation_hash>

    Hashes full NFKC-normalized values before truncation when truncation or non-Latin
    characters are present so non-Latin names and >60-char titles do not collide,
    while keeping ordinary short Latin/ASCII keys backward-compatible.
    """
    from app.salary_estimator import normalize_company_name
    from app.location import normalize_location

    company_str = company or ""
    title_str = title or ""
    location_str = location or ""

    norm_comp = normalize_company_name(company_str) if company_str else ""
    comp_to_slug = norm_comp if norm_comp else company_str
    full_comp_slug = slugify(comp_to_slug)
    full_title_slug = slugify(title_str)

    norm_loc = normalize_location(location_str) if location_str else ""
    loc_basis_raw = norm_loc if norm_loc else location_str
    full_loc_slug = slugify(loc_basis_raw)

    comp_slug = full_comp_slug[:COMPANY_MAX].strip("-")
    title_slug = full_title_slug[:TITLE_MAX].strip("-")
    loc_slug = full_loc_slug[:30].strip("-")

    was_truncated = (
        len(full_comp_slug) > COMPANY_MAX
        or len(full_title_slug) > TITLE_MAX
        or len(full_loc_slug) > 30
    )
    needs_full_nfkc_hash = (
        was_truncated
        or _has_non_latin_chars(comp_to_slug)
        or _has_non_latin_chars(title_str)
        or _has_non_latin_chars(loc_basis_raw)
    )
    if needs_full_nfkc_hash:
        comp_nfkc = " ".join(unicodedata.normalize("NFKC", comp_to_slug).strip().lower().split())
        title_nfkc = " ".join(unicodedata.normalize("NFKC", title_str).strip().lower().split())
        loc_nfkc = " ".join(unicodedata.normalize("NFKC", loc_basis_raw).strip().lower().split())
        content_basis = f"nfkc:{comp_nfkc}:{title_nfkc}:{loc_nfkc}"
    else:
        content_basis = f"{comp_slug}:{title_slug}:{loc_slug}"
    slug_hash = hashlib.sha256(content_basis.encode("utf-8")).hexdigest()[:HASH_LEN]

    # Non-Latin or empty fallback
    if not comp_slug and not title_slug:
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
    return hashlib.sha256(canonical_key.encode("utf-8")).hexdigest()[:24]


def has_high_description_similarity(desc_a: str, desc_b: str) -> bool:
    """Return True when two non-empty job descriptions match closely via exact, SimHash, Jaccard, or containment."""
    norm_a = re.sub(r"[^\w\s]", " ", normalize_text(desc_a or ""))
    norm_b = re.sub(r"[^\w\s]", " ", normalize_text(desc_b or ""))
    compact_a = " ".join(norm_a.split())
    compact_b = " ".join(norm_b.split())
    if not compact_a or not compact_b:
        return False
    if compact_a == compact_b:
        return True
    sh_a = compute_simhash(desc_a)
    sh_b = compute_simhash(desc_b)
    if sh_a and sh_b and simhash_similarity(sh_a, sh_b) >= CROSSLIST_SIMILARITY_THRESHOLD:
        return True
    tokens_a = set(compact_a.split())
    tokens_b = set(compact_b.split())
    if not tokens_a or not tokens_b:
        return False
    jaccard = len(tokens_a & tokens_b) / len(tokens_a | tokens_b)
    if jaccard >= 0.65:
        return True
    short_t, long_t = (tokens_a, tokens_b) if len(tokens_a) <= len(tokens_b) else (tokens_b, tokens_a)
    short_s, long_s = (compact_a, compact_b) if len(compact_a) <= len(compact_b) else (compact_b, compact_a)
    if len(short_t) >= 12 and len(short_s) >= 60:
        containment = len(short_t & long_t) / len(short_t)
        if containment >= 0.90 and short_s in long_s:
            return True
    return False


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
        matches_untrusted_core_identity_and_url,
        normalize_identity_text,
        normalize_identity_trust,
    )

    seen_by_ext_id: dict[str, dict[str, Any]] = {}
    seen_by_url: dict[str, list[dict[str, Any]]] = {}
    seen_by_dedup_key: dict[str, list[dict[str, Any]]] = {}

    unique_jobs: list[dict[str, Any]] = []
    # Parallel side structure indexed by position in unique_jobs so no private keys leak onto output dicts.
    kept_trusted_ids: list[set[tuple[str, str]]] = []
    obj_to_kept_idx: dict[int, int] = {}
    exact_duplicate_count = 0
    conflict_details: list[dict[str, Any]] = []
    ambiguous_count = 0
    seen_ambiguous_keys: set[str] = set()

    def _trusted_id_pair(rec: dict[str, Any]) -> tuple[str, str] | None:
        if not is_trusted_identity(rec.get(EXTERNAL_ID_TRUST_KEY)):
            return None
        src = normalize_identity_text(rec.get("source"))
        ext = str(rec.get("external_id") or "").strip()
        if not src or not ext:
            return None
        return (src, ext)

    def _append_kept(target_job: dict[str, Any]) -> None:
        idx = len(unique_jobs)
        unique_jobs.append(target_job)
        pair = _trusted_id_pair(target_job)
        kept_trusted_ids.append({pair} if pair is not None else set())
        obj_to_kept_idx[id(target_job)] = idx

    def _absorb_trusted_id(existing_job: dict[str, Any], incoming_job: dict[str, Any]) -> None:
        idx = obj_to_kept_idx.get(id(existing_job))
        if idx is None:
            return
        pair = _trusted_id_pair(incoming_job)
        if pair is not None:
            kept_trusted_ids[idx].add(pair)

    def _merge_source(existing_job: dict[str, Any], src: Any) -> None:
        if not src:
            return
        if "all_sources" not in existing_job:
            existing_job["all_sources"] = [existing_job.get("source")] if existing_job.get("source") else []
        if src not in existing_job["all_sources"]:
            existing_job["all_sources"].append(src)
        existing_job["all_sources"] = sorted(
            [s for s in existing_job["all_sources"] if s],
            key=lambda s: str(s).lower(),
        )

    def _has_distinct_trusted_same_source_ids(a: dict[str, Any], b: dict[str, Any]) -> bool:
        inc_pair = _trusted_id_pair(b)
        if inc_pair is None:
            return False
        inc_src, inc_ext = inc_pair
        idx = obj_to_kept_idx.get(id(a))
        tracked = set(kept_trusted_ids[idx]) if idx is not None else set()
        ex_pair = _trusted_id_pair(a)
        if ex_pair is not None:
            tracked.add(ex_pair)
        for ex_src, ex_ext in tracked:
            if ex_src == inc_src and ex_ext != inc_ext:
                return True
        return False

    def _register_url(canon_url_val: str, target_job: dict[str, Any]) -> None:
        if not canon_url_val:
            return
        bucket = seen_by_url.setdefault(canon_url_val, [])
        if target_job not in bucket:
            bucket.append(target_job)

    def _register_dedup_key(key_val: str, target_job: dict[str, Any]) -> None:
        bucket = seen_by_dedup_key.setdefault(key_val, [])
        if target_job not in bucket:
            bucket.append(target_job)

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

    def _merge_trusted_over_untrusted(
        target_job: dict[str, Any],
        trusted_rec: dict[str, Any],
        untrusted_rec: dict[str, Any],
    ) -> None:
        merged = dict(trusted_rec)

        combined_sources_set: dict[str, Any] = {}
        for src_rec in (trusted_rec, untrusted_rec):
            for s_item in (src_rec.get("all_sources") or []):
                if s_item:
                    combined_sources_set.setdefault(str(s_item).lower(), s_item)
            if src_rec.get("source"):
                combined_sources_set.setdefault(str(src_rec["source"]).lower(), src_rec["source"])
        merged["all_sources"] = [combined_sources_set[k] for k in sorted(combined_sources_set)]

        if "sources" in trusted_rec or "sources" in untrusted_rec:
            merged_src_entries: list[Any] = []
            seen_src_entries: set[str] = set()
            for src_rec in (trusted_rec, untrusted_rec):
                for entry in (src_rec.get("sources") or []):
                    if isinstance(entry, dict):
                        key = "dict:" + json.dumps(entry, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
                    elif isinstance(entry, str) and entry.strip():
                        key = "str:" + entry.strip().lower()
                    else:
                        continue
                    if key not in seen_src_entries:
                        seen_src_entries.add(key)
                        merged_src_entries.append(entry)
            merged["sources"] = merged_src_entries

        target_job.clear()
        target_job.update(merged)
        _absorb_trusted_id(target_job, trusted_rec)
        merged_ext_id = str(target_job.get("external_id") or "").strip()
        if merged_ext_id:
            seen_by_ext_id[merged_ext_id] = target_job
        merged_url = canonicalize_url(str(target_job.get("url") or target_job.get("application_url") or ""))
        if merged_url:
            _register_url(merged_url, target_job)

    def _merge_trusted_jobs(
        existing_job: dict[str, Any],
        incoming_job: dict[str, Any],
        *,
        same_trusted_id: bool = True,
    ) -> None:
        def _desc_richness_key(rec: dict[str, Any]) -> tuple[int, int, str, str, str, str]:
            desc_text = str(rec.get("description") or "").strip()
            is_full = 1 if str(rec.get("jd_status") or "").strip().upper() == "FULL_JD_AVAILABLE" else 0
            return (
                len(desc_text),
                is_full,
                desc_text,
                normalize_identity_text(rec.get("source")),
                str(rec.get("external_id") or ""),
                canonicalize_url(str(rec.get("url") or rec.get("application_url") or "")),
            )

        def _identity_rank_key(rec: dict[str, Any]) -> tuple[int, int, int, str, str, str, str]:
            trust_val = normalize_identity_trust(rec.get(EXTERNAL_ID_TRUST_KEY))
            trust_rank = (
                2 if trust_val == IdentityTrust.VERIFIED_NATIVE
                else (1 if trust_val == IdentityTrust.TRUSTED_SCOPED else 0)
            )
            return (trust_rank, *_desc_richness_key(rec))

        # F-14: When trust levels are mismatched (one trusted, one untrusted), never let the
        # untrusted duplicate alter the trusted record's content, identity, URL, metadata,
        # raw_data, or availability_status—merge ONLY provenance (all_sources / sources).
        ex_trusted = is_trusted_identity(existing_job.get(EXTERNAL_ID_TRUST_KEY))
        in_trusted = is_trusted_identity(incoming_job.get(EXTERNAL_ID_TRUST_KEY))
        if not same_trusted_id and ex_trusted != in_trusted:
            trusted_rec = existing_job if ex_trusted else incoming_job
            untrusted_rec = incoming_job if ex_trusted else existing_job
            _merge_trusted_over_untrusted(existing_job, trusted_rec, untrusted_rec)
            return

        if same_trusted_id:
            if _desc_richness_key(incoming_job) > _desc_richness_key(existing_job):
                primary, secondary = incoming_job, existing_job
            else:
                primary, secondary = existing_job, incoming_job
            desc_owner = primary
        else:
            if _identity_rank_key(incoming_job) > _identity_rank_key(existing_job):
                primary, secondary = incoming_job, existing_job
            else:
                primary, secondary = existing_job, incoming_job
            desc_owner = incoming_job if _desc_richness_key(incoming_job) > _desc_richness_key(existing_job) else existing_job

        merged = dict(primary)
        merged["description"] = desc_owner.get("description", primary.get("description", ""))
        if "integrity_guard" in desc_owner:
            merged["integrity_guard"] = desc_owner["integrity_guard"]
        # Clear simhash so the final pass recomputes it strictly from the retained description.
        merged["simhash"] = ""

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

        # Preserve highest trust level among merged records.
        p_trust = normalize_identity_trust(primary.get(EXTERNAL_ID_TRUST_KEY))
        s_trust = normalize_identity_trust(secondary.get(EXTERNAL_ID_TRUST_KEY))

        if same_trusted_id:
            if p_trust == IdentityTrust.VERIFIED_NATIVE or s_trust == IdentityTrust.VERIFIED_NATIVE:
                merged[EXTERNAL_ID_TRUST_KEY] = IdentityTrust.VERIFIED_NATIVE.value
            else:
                merged[EXTERNAL_ID_TRUST_KEY] = IdentityTrust.TRUSTED_SCOPED.value
        elif EXTERNAL_ID_TRUST_KEY in primary:
            merged[EXTERNAL_ID_TRUST_KEY] = p_trust.value

        # Merge raw / raw_data dicts without overwriting non-empty primary values.
        for raw_key in ("raw", "raw_data"):
            p_raw = primary.get(raw_key) if isinstance(primary.get(raw_key), dict) else None
            s_raw = secondary.get(raw_key) if isinstance(secondary.get(raw_key), dict) else None
            if p_raw is not None and s_raw is not None:
                merged[raw_key] = _merge_dict_fill_missing(p_raw, s_raw)
            elif p_raw is None and s_raw is not None:
                merged[raw_key] = dict(s_raw)

        # Merge all_sources deterministically (order-independent).
        combined_sources_set: dict[str, Any] = {}
        for src_rec in (primary, secondary):
            for s_item in (src_rec.get("all_sources") or []):
                if s_item:
                    combined_sources_set.setdefault(str(s_item).lower(), s_item)
            if src_rec.get("source"):
                combined_sources_set.setdefault(str(src_rec["source"]).lower(), src_rec["source"])
        merged["all_sources"] = [combined_sources_set[k] for k in sorted(combined_sources_set)]

        # Update existing dict in place so unique_jobs and lookup indexes stay consistent.
        existing_job.clear()
        existing_job.update(merged)
        _absorb_trusted_id(existing_job, incoming_job)
        merged_ext_id = str(existing_job.get("external_id") or "").strip()
        if merged_ext_id:
            seen_by_ext_id[merged_ext_id] = existing_job
        merged_url = canonicalize_url(str(existing_job.get("url") or existing_job.get("application_url") or ""))
        if merged_url:
            _register_url(merged_url, existing_job)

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

        # 1. Same external_id inside the batch: exact dup vs trusted precedence (F-18/F-26) vs trusted same-source merge vs conflict
        if ext_id and ext_id in seen_by_ext_id:
            existing = seen_by_ext_id[ext_id]
            ex_trusted = is_trusted_identity(existing.get(EXTERNAL_ID_TRUST_KEY))
            in_trusted = is_trusted_identity(job.get(EXTERNAL_ID_TRUST_KEY))
            mismatches = find_job_content_mismatches(existing, job)
            if not mismatches:
                exact_duplicate_count += 1
                if not ex_trusted and in_trusted:
                    _merge_trusted_over_untrusted(existing, job, existing)
                else:
                    _merge_source(existing, job.get("source"))
                continue

            # F-18 / F-26: Untrusted arrived first and trusted arrived second with same external_id.
            if not ex_trusted and in_trusted:
                if matches_untrusted_core_identity_and_url(existing, job):
                    _merge_trusted_over_untrusted(existing, job, existing)
                    exact_duplicate_count += 1
                    continue

                # Different posting: promote trusted to hold native external_id and retain
                # the distinct untrusted record separately as a provisional conflict (symmetric
                # with [trusted, untrusted]).
                untrusted_copy = dict(existing)
                untrusted_url = canonicalize_url(str(untrusted_copy.get("url") or untrusted_copy.get("application_url") or ""))
                untrusted_dedup_k = untrusted_copy.get("dedup_key")
                provisional_ext_id = build_provisional_external_id(ext_id, untrusted_copy)

                # Replace `existing` in place so unique_jobs keeps trusted under the native ID first.
                existing.clear()
                existing.update(job)
                _absorb_trusted_id(existing, job)
                seen_by_ext_id[ext_id] = existing
                if untrusted_url and untrusted_url != canon_url and untrusted_url in seen_by_url:
                    seen_by_url[untrusted_url] = [x for x in seen_by_url[untrusted_url] if x is not existing]
                if untrusted_dedup_k and untrusted_dedup_k != dedup_k and untrusted_dedup_k in seen_by_dedup_key:
                    seen_by_dedup_key[untrusted_dedup_k] = [x for x in seen_by_dedup_key[untrusted_dedup_k] if x is not existing]
                _register_url(canon_url, existing)
                _register_dedup_key(dedup_k, existing)

                if provisional_ext_id in seen_by_ext_id:
                    existing_prov = seen_by_ext_id[provisional_ext_id]
                    if not find_job_content_mismatches(existing_prov, untrusted_copy):
                        exact_duplicate_count += 1
                        _merge_source(existing_prov, untrusted_copy.get("source"))
                        continue

                untrusted_copy["external_id"] = provisional_ext_id
                untrusted_copy[EXTERNAL_ID_TRUST_KEY] = IdentityTrust.UNTRUSTED.value
                conflict_entry = {
                    "row_index": row_index,
                    "supplied_external_id": ext_id,
                    "provisional_external_id": provisional_ext_id,
                    "company": str(untrusted_copy.get("company") or ""),
                    "title": str(untrusted_copy.get("title") or ""),
                    "reason": "duplicate_external_id_content_mismatch",
                    "mismatched_fields": mismatches,
                    "batch_primary_external_id": ext_id,
                    "existing_job_id": None,
                    "saved_job_id": None,
                }
                untrusted_copy["_batch_conflict"] = conflict_entry
                conflict_details.append(conflict_entry)
                seen_by_ext_id[provisional_ext_id] = untrusted_copy
                _register_url(untrusted_url, untrusted_copy)
                if untrusted_dedup_k:
                    _register_dedup_key(untrusted_dedup_k, untrusted_copy)
                _append_kept(untrusted_copy)
                continue

            if _can_merge_trusted_same_id(existing, job):
                _merge_trusted_jobs(existing, job, same_trusted_id=True)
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
            _register_url(canon_url, job)
            _append_kept(job)
            continue

        # 2. Same canonical URL inside the batch: only collapse when title & description agree (or exact match in strict mode)
        if canon_url and canon_url in seen_by_url:
            url_merged = False
            for existing in seen_by_url[canon_url]:
                if strict_imports:
                    if not find_job_content_mismatches(existing, job):
                        exact_duplicate_count += 1
                        _merge_source(existing, job.get("source"))
                        url_merged = True
                        break
                elif not _has_distinct_trusted_same_source_ids(existing, job):
                    same_title = normalize_identity_text(existing.get("title")) == normalize_identity_text(title)
                    same_desc = normalize_identity_text(existing.get("description")) == normalize_identity_text(job.get("description"))
                    if same_title and same_desc:
                        _merge_trusted_jobs(existing, job, same_trusted_id=False)
                        exact_duplicate_count += 1
                        url_merged = True
                        break
            if url_merged:
                continue
            ambiguous_count += 1

        # 3. Same company+title+location (dedup_key):
        #    - Never auto-merge in strict_imports mode.
        #    - Never collapse two jobs from the same source with distinct trusted external IDs.
        #    - Otherwise require matching non-empty canonical URL OR high description similarity.
        if dedup_k in seen_by_dedup_key:
            key_merged = False
            saw_ambiguous = False
            for existing in seen_by_dedup_key[dedup_k]:
                if strict_imports:
                    if not find_job_content_mismatches(existing, job):
                        exact_duplicate_count += 1
                        _merge_source(existing, job.get("source"))
                        key_merged = True
                        break
                    saw_ambiguous = True
                    continue

                if _has_distinct_trusted_same_source_ids(existing, job):
                    continue

                existing_url = canonicalize_url(str(existing.get("url") or existing.get("application_url") or ""))
                urls_match = bool(existing_url and canon_url and existing_url == canon_url)
                desc_similar = has_high_description_similarity(
                    str(existing.get("description") or ""),
                    str(job.get("description") or ""),
                )
                if urls_match or desc_similar:
                    _merge_trusted_jobs(existing, job, same_trusted_id=False)
                    exact_duplicate_count += 1
                    key_merged = True
                    break
            if key_merged:
                continue
            if saw_ambiguous:
                ambiguous_count += 1
                seen_ambiguous_keys.add(dedup_k)

        if ext_id:
            seen_by_ext_id[ext_id] = job
        _register_url(canon_url, job)
        _register_dedup_key(dedup_k, job)
        _append_kept(job)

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


def deduplicate_jobs(
    jobs: list[dict[str, Any]],
    *,
    strict_imports: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    """
    Deduplicate a list of jobs in memory while preserving conflicting records
    that reuse the same external_id with different content.
    Returns: (unique_jobs, duplicate_count)
    """
    unique_jobs, stats = deduplicate_jobs_detailed(jobs, strict_imports=strict_imports)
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
