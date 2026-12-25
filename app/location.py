from __future__ import annotations

import re
import unicodedata

# Common country aliases and state/city metadata
INDIA_ALIASES = {"india", "in", "bharat"}

FOREIGN_COUNTRIES = {
    "usa", "united states", "us", "u.s.", "u.s.a.", "canada", "ca", "uk", "united kingdom",
    "germany", "de", "australia", "au", "singapore", "sg", "vietnam", "vn", "brazil", "br",
    "poland", "pl", "sweden", "se", "france", "fr", "netherlands", "nl", "spain", "es",
    "japan", "jp", "korea", "kr", "china", "cn", "ireland", "ie", "mexico", "mx", "egypt",
    "philippines", "ph", "indonesia", "id", "malaysia", "my", "taiwan", "tw", "south africa"
}

# Major foreign cities / states to reject immediately if target country is India
FOREIGN_CITIES = {
    "toronto", "vancouver", "montreal", "ottawa", "calgary", "edmonton",
    "new york", "san francisco", "seattle", "austin", "chicago", "boston", "los angeles",
    "london", "berlin", "paris", "sydney", "melbourne", "tokyo", "seoul", "hanoi",
    "singapore", "stockholm", "warsaw", "dublin", "amsterdam", "madrid", "barcelona",
    "campo grande", "sao paulo", "buenos aires", "mexico city", "manila", "kuala lumpur"
}

# Known Indian cities alias mapping
INDIAN_CITY_ALIASES: dict[str, set[str]] = {
    "bangalore": {"bangalore", "bengaluru", "blr"},
    "hyderabad": {"hyderabad", "secunderabad", "hyd"},
    "pune": {"pune", "poona", "pnq"},
    "mumbai": {"mumbai", "bombay", "navi mumbai", "thane"},
    "delhi": {"delhi", "new delhi", "ncr", "delhi ncr"},
    "noida": {"noida", "greater noida"},
    "gurgaon": {"gurgaon", "gurugram"},
    "chennai": {"chennai", "madras"},
    "kolkata": {"kolkata", "calcutta"},
    "ahmedabad": {"ahmedabad"},
    "kochi": {"kochi", "cochin"},
    "trivandrum": {"trivandrum", "thiruvananthapuram"},
    "coimbatore": {"coimbatore"},
    "indore": {"indore"},
    "jaipur": {"jaipur"},
    "chandigarh": {"chandigarh", "mohali"},
}


def normalize_location_string(text: str) -> str:
    """Normalize location string: strip accents, lower-case, remove special chars, normalize spaces."""
    if not text:
        return ""
    # Normalize unicode
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("utf-8")
    # Replace separators with spaces
    text = re.sub(r"[,/|;()\-–—]+", " ", text.lower())
    # Collapse multiple spaces
    text = re.sub(r"\s+", " ", text).strip()
    return text


def normalize_location(text: str) -> str:
    """Normalize location text and map Indian cities to canonical names."""
    norm = normalize_location_string(text)
    if not norm:
        return ""
    for canonical_city, aliases in INDIAN_CITY_ALIASES.items():
        if any(alias in norm for alias in aliases):
            return canonical_city
    return norm


def _get_target_tokens_and_aliases(target: str, default_country: str = "India") -> set[str]:
    """Given a configured location target (e.g. 'Bangalore', 'Remote', 'Pune'), produce matching tokens."""
    norm = normalize_location_string(target)
    tokens: set[str] = {norm}
    
    # Check if target matches any known city alias
    for canonical, aliases in INDIAN_CITY_ALIASES.items():
        if norm in aliases or canonical == norm:
            tokens.update(aliases)
            
    return tokens


_GLOBAL_REMOTE_TOKENS = (
    "worldwide",
    "anywhere in the world",
    "anywhere",
    "global",
    "all countries",
    "remote global",
    "work from anywhere",
)
_APAC_COUNTRIES = {
    "india", "in", "bharat", "singapore", "sg", "australia", "au",
    "japan", "jp", "korea", "kr", "philippines", "ph", "indonesia", "id",
    "malaysia", "my", "vietnam", "vn", "taiwan", "tw", "new zealand", "nz",
}


def location_matches(
    job_location: str,
    configured_locations: list[str],
    target_country: str = "India"
) -> bool:
    """
    Deterministic location filter driven dynamically by configured_locations and target_country.
    - Explicit global labels ("Worldwide", "Anywhere", "Global") match when "Remote" is configured.
    - Multi-region lists that explicitly include target_country or APAC (for APAC target countries)
      are allowed even if other regions (like USA/Europe) also appear.
    - Single-region foreign listings (e.g., "Remote - USA", "USA Only", "Remote EMEA") are rejected.
    """
    if not configured_locations:
        return True

    norm_job_loc = normalize_location_string(job_location)
    wants_remote = any("remote" in normalize_location_string(c) for c in configured_locations)
    if not norm_job_loc:
        return wants_remote

    job_tokens = set(norm_job_loc.split())
    norm_country = normalize_location_string(target_country)
    is_india = norm_country in INDIA_ALIASES
    is_apac_target = is_india or (norm_country in _APAC_COUNTRIES)

    explicitly_includes_country = bool(
        norm_country and (
            (is_india and any(re.search(rf"\b{re.escape(a)}\b", norm_job_loc) for a in ("india", "bharat")))
            or (not is_india and re.search(rf"\b{re.escape(norm_country)}\b", norm_job_loc))
        )
    )
    is_global_remote = any(tok in norm_job_loc for tok in _GLOBAL_REMOTE_TOKENS) and not ("only" in job_tokens and not explicitly_includes_country)
    includes_apac = is_apac_target and bool(re.search(r"\b(?:apac|asia pacific)\b", norm_job_loc))
    is_remote_job = (
        is_global_remote
        or includes_apac
        or "remote" in norm_job_loc
        or "work from home" in norm_job_loc
        or "wfh" in job_tokens
    )

    # Allow global / explicit-target / APAC remote postings when user accepts Remote
    if wants_remote and (is_global_remote or (is_remote_job and (explicitly_includes_country or includes_apac))):
        return True

    # 1. Foreign country / Foreign city rejection (only when posting does NOT explicitly include target_country/global/APAC)
    if is_india and not (explicitly_includes_country or is_global_remote or includes_apac):
        for fc in FOREIGN_COUNTRIES:
            if fc in norm_job_loc:
                if fc in job_tokens or re.search(rf"\b{re.escape(fc)}\b", norm_job_loc):
                    return False
        for fcity in FOREIGN_CITIES:
            if re.search(rf"\b{re.escape(fcity)}\b", norm_job_loc):
                return False

    # 2. Check each configured location
    for target in configured_locations:
        norm_target = normalize_location_string(target)
        if not norm_target:
            continue

        if "remote" in norm_target:
            if is_remote_job:
                if is_india and not (explicitly_includes_country or is_global_remote or includes_apac):
                    if any(re.search(rf"\b{re.escape(c)}\b", norm_job_loc) for c in ("usa", "us", "uk", "canada", "emea", "latam", "europe", "germany", "france", "brazil")):
                        continue
                return True

        target_aliases = _get_target_tokens_and_aliases(norm_target, target_country)
        for alias in target_aliases:
            if re.search(rf"\b{re.escape(alias)}\b", norm_job_loc):
                return True

    return False
