from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from ..config import PROJECT_ROOT
from ..ingestion_core.http_client import Tier1HttpClient
from ..parsing import extract_experience_requirement, extract_skills, format_experience_requirement
from ..portal_config import get_portal_config, resolve_portal_credentials
from ..telemetry import RunStatus
from .base import JobSource, NormalizedJob, SourceBlockedException, SourceMode

logger = logging.getLogger(__name__)

ATS_SEED_PATH = PROJECT_ROOT / "config" / "ats_companies.json"

_SERPER_ENDPOINT = "https://google.serper.dev/search"
_BRAVE_ENDPOINT = "https://api.search.brave.com/res/v1/web/search"
_GOOGLE_CSE_ENDPOINT = "https://www.googleapis.com/customsearch/v1"

_ATS_SITE_CLAUSE = "site:boards.greenhouse.io OR site:jobs.lever.co OR site:jobs.ashbyhq.com"
_RESERVED_ATS_SLUGS = {
    "embed", "v1", "v0", "api", "jobs", "job", "search", "apply", "careers", "boards",
    "posting-api", "postings", "static", "assets", "about", "privacy", "terms",
}
_VALID_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,80}$")

# Protocol ISO country mapping for Search API geo parameters (zero hardcoded default country)
_COUNTRY_TO_ISO: dict[str, str] = {
    "india": "in",
    "in": "in",
    "bharat": "in",
    "united states": "us",
    "usa": "us",
    "us": "us",
    "u.s.": "us",
    "united kingdom": "gb",
    "uk": "gb",
    "gb": "gb",
    "great britain": "gb",
    "germany": "de",
    "de": "de",
    "canada": "ca",
    "ca": "ca",
    "australia": "au",
    "au": "au",
    "singapore": "sg",
    "sg": "sg",
    "france": "fr",
    "fr": "fr",
    "netherlands": "nl",
    "nl": "nl",
    "ireland": "ie",
    "ie": "ie",
    "japan": "jp",
    "jp": "jp",
    "sweden": "se",
    "se": "se",
    "poland": "pl",
    "pl": "pl",
    "spain": "es",
    "es": "es",
    "brazil": "br",
    "br": "br",
    "united arab emirates": "ae",
    "uae": "ae",
    "ae": "ae",
}
_APAC_ISO_CODES = {"in", "sg", "au", "jp", "nz", "ph", "id", "my", "vn", "tw", "kr"}

_REMOTE_LOC_TOKENS = ("remote", "work from home", "wfh", "anywhere", "worldwide", "global")
_LOC_SNIPPET_RE = re.compile(
    r"\b((?:remote|hybrid)\s*[-–—,/|:]\s*[A-Za-z][A-Za-z ,/]+?)(?=\s*(?:\.|•|\||·|;|\n|$))",
    re.IGNORECASE,
)


def resolve_country_codes(target_country: str) -> tuple[str | None, str | None]:
    """Return `(gl_lower, brave_upper)` ISO codes for a configured target country, or `(None, None)`."""
    raw = str(target_country or "").strip().lower()
    if not raw:
        return None, None
    iso = _COUNTRY_TO_ISO.get(raw)
    if iso:
        return iso, iso.upper()
    if re.fullmatch(r"[a-z]{2}", raw):
        return raw, raw.upper()
    return None, None


def infer_search_provider(creds: dict[str, Any]) -> str:
    """Resolve active search provider from credentials dict (defaulting to recommended `serper`)."""
    explicit = str(creds.get("provider") or "").strip().lower()
    if explicit in {"serper", "brave", "searxng", "google_cse"}:
        return explicit
    if str(creds.get("serper_api_key") or "").strip():
        return "serper"
    if str(creds.get("brave_search_api_key") or "").strip():
        return "brave"
    if str(creds.get("searxng_base_url") or "").strip():
        return "searxng"
    if str(creds.get("google_cse_api_key") or "").strip() and str(creds.get("google_cse_cx") or "").strip():
        return "google_cse"
    return "serper"


def build_ats_discovery_queries(
    search_config: dict[str, Any],
    *,
    max_queries: int = 3,
) -> list[str]:
    """
    Build targeted ATS discovery queries strictly from the active user's `search_configs`.
    NEVER injects salary/CTC keywords (`33 LPA`, `Lakhs`, `CTC`, etc.) into search queries.
    """
    roles = [str(r).strip() for r in (search_config.get("target_roles") or []) if str(r).strip()]
    locations = [str(l).strip() for l in (search_config.get("target_locations") or []) if str(l).strip()]
    country = str(search_config.get("target_country") or "").strip()
    work_modes = {str(m).strip().lower().replace("_", "-") for m in (search_config.get("work_modes") or []) if str(m).strip()}
    gl, _ = resolve_country_codes(country)

    # Chunk roles (up to 3 per query) to keep Search API boolean strings concise and high-recall
    role_chunks: list[str] = []
    if roles:
        for i in range(0, min(len(roles), 9), 3):
            chunk = roles[i : i + 3]
            quoted = " OR ".join(f'"{r}"' for r in chunk)
            role_chunks.append(f"({quoted})" if len(chunk) > 1 else quoted)
    else:
        role_chunks.append('"software engineer"')

    remote_requested = ("remote" in work_modes) or any(
        any(tok in loc.lower() for tok in _REMOTE_LOC_TOKENS) for loc in locations
    )
    city_locs = [
        loc for loc in locations
        if not any(tok in loc.lower() for tok in _REMOTE_LOC_TOKENS)
    ]
    strict_remote_only = bool(work_modes) and work_modes == {"remote"}

    location_clauses: list[str] = []
    if remote_requested:
        if country:
            region_terms = [f'"{country}"']
            if gl in _APAC_ISO_CODES:
                region_terms.append('"APAC"')
            region_clause = f"({' OR '.join(region_terms)})" if len(region_terms) > 1 else region_terms[0]
            location_clauses.append(f'("Remote" AND {region_clause})')
        else:
            location_clauses.append('"Remote"')

    if not strict_remote_only and city_locs:
        city_terms = " OR ".join(f'"{c}"' for c in city_locs[:4])
        location_clauses.append(f"({city_terms})" if len(city_locs[:4]) > 1 else city_terms)
    elif not location_clauses and country:
        location_clauses.append(f'"{country}"')

    cap = max(1, int(max_queries))
    queries: list[str] = []
    seen: set[str] = set()

    if not location_clauses:
        for rq in role_chunks:
            q = f"{_ATS_SITE_CLAUSE} {rq}"
            if q not in seen:
                seen.add(q)
                queries.append(q)
            if len(queries) >= cap:
                return queries
        return queries

    # Interleave role chunks and location clauses (remote first, then cities) up to max_queries
    for rq in role_chunks:
        for loc_clause in location_clauses:
            q = f"{_ATS_SITE_CLAUSE} {rq} {loc_clause}"
            if q not in seen:
                seen.add(q)
                queries.append(q)
            if len(queries) >= cap:
                return queries
    return queries


def extract_ats_slug(url: str) -> tuple[str, str] | None:
    """Extract `(provider, slug)` from Greenhouse, Lever, or Ashby job board URLs."""
    try:
        parsed = urlparse(str(url or "").strip())
    except Exception:
        return None
    host = (parsed.hostname or "").lower()
    parts = [p.strip() for p in parsed.path.split("/") if p.strip()]
    if not parts:
        return None

    provider: str | None = None
    if host in {"boards.greenhouse.io", "job-boards.greenhouse.io", "boards.eu.greenhouse.io"}:
        provider = "greenhouse"
    elif host in {"jobs.lever.co", "jobs.eu.lever.co"}:
        provider = "lever"
    elif host == "jobs.ashbyhq.com":
        provider = "ashby"

    if not provider:
        return None
    slug = parts[0].lower()
    if slug in _RESERVED_ATS_SLUGS or not _VALID_SLUG_RE.match(slug):
        return None
    return provider, slug


def merge_discovered_ats_slugs(
    discovered: dict[str, list[str]],
    *,
    ats_path: Path | None = None,
    write_file: bool = False,
) -> dict[str, list[str]]:
    """
    Diff discovered ATS slugs against `config/ats_companies.json`.
    Returns ONLY genuinely new slugs per provider. When `write_file=True`, safely appends
    them without duplicating or removing existing user/seed entries.
    """
    target = ats_path or ATS_SEED_PATH
    data: dict[str, Any] = {"schema_version": "1.0.0", "greenhouse": [], "ashby": [], "lever": []}
    if target.exists():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception as exc:
            logger.warning("Could not parse ATS seed file %s: %s", target, exc)
            return {}

    new_added: dict[str, list[str]] = {}
    changed = False
    for provider in ("greenhouse", "lever", "ashby"):
        existing_list = [str(s).strip() for s in (data.get(provider) or []) if str(s).strip()]
        existing_lower = {s.lower() for s in existing_list}
        additions: list[str] = []
        for raw_slug in discovered.get(provider) or []:
            slug = str(raw_slug or "").strip().lower()
            if not slug or slug in _RESERVED_ATS_SLUGS or not _VALID_SLUG_RE.match(slug):
                continue
            if slug in existing_lower:
                continue
            existing_lower.add(slug)
            existing_list.append(slug)
            additions.append(slug)
            changed = True
        if additions:
            data[provider] = existing_list
            new_added[provider] = sorted(additions)

    if write_file and changed:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        tmp.replace(target)

    return new_added


def _infer_company_and_title(raw_title: str, ats_pair: tuple[str, str] | None, url: str) -> tuple[str, str]:
    clean = " ".join(str(raw_title or "").split()).strip()
    # Greenhouse HTML titles often look like "Job Application for <Title> at <Company>"
    m_gh = re.match(r"^Job Application for\s+(.+?)\s+at\s+(.+)$", clean, re.IGNORECASE)
    if m_gh:
        return m_gh.group(1).strip(), m_gh.group(2).strip()

    # Pattern "<Title> at <Company>"
    m_at = re.match(r"^(.+?)\s+at\s+([^|–—-]+?)(?:\s*[|–—-].*)?$", clean, re.IGNORECASE)
    if m_at and len(m_at.group(1)) >= 4 and len(m_at.group(2)) <= 60:
        return m_at.group(1).strip(), m_at.group(2).strip()

    # Pattern "<Company> - <Title>" or "<Title> | <Company>"
    parts = [p.strip() for p in re.split(r"\s+[|–—]\s+|\s+-\s+", clean) if p.strip()]
    slug_guess = ats_pair[1].replace("-", " ").replace("_", " ").title() if ats_pair else ""
    if len(parts) >= 2:
        if slug_guess and slug_guess.lower() in parts[0].lower():
            return parts[1], parts[0]
        if slug_guess and slug_guess.lower() in parts[-1].lower():
            return " - ".join(parts[:-1]), parts[-1]
        # Strip trailing ATS branding like "Greenhouse", "Lever", "Ashby"
        if parts[-1].lower() in {"greenhouse", "lever", "ashby", "ashbyhq"}:
            return parts[0], slug_guess
        return parts[0], parts[1] if not slug_guess else slug_guess

    if slug_guess:
        return clean, slug_guess
    host = (urlparse(url).hostname or "").replace("www.", "")
    return clean, host.split(".")[0].title() if host else ""


def _infer_location_and_work_mode(title: str, snippet: str, configured_locations: list[str]) -> tuple[str, str]:
    combined = f"{title} {snippet}"
    m = _LOC_SNIPPET_RE.search(snippet or "")
    if m:
        loc = m.group(1).strip(" ,.;|-–—")
        low = loc.lower()
        mode = "remote" if "remote" in low else ("hybrid" if "hybrid" in low else "any")
        return loc, mode

    low_all = combined.lower()
    if any(tok in low_all for tok in ("remote - ", "remote,", "remote in ", "work from home", "wfh", "worldwide", "anywhere")):
        for cfg_loc in configured_locations:
            c = str(cfg_loc or "").strip()
            if c and c.lower() not in _REMOTE_LOC_TOKENS and re.search(rf"\b{re.escape(c.lower())}\b", low_all):
                return f"Remote - {c}", "remote"
        return "Remote", "remote"

    for cfg_loc in configured_locations:
        c = str(cfg_loc or "").strip()
        if c and c.lower() not in _REMOTE_LOC_TOKENS and re.search(rf"\b{re.escape(c.lower())}\b", low_all):
            return c, "hybrid" if "hybrid" in low_all else "any"

    if re.search(r"\bremote\b", low_all):
        return "Remote", "remote"
    return "", "any"


def parse_provider_items(provider: str, payload: Any) -> list[dict[str, Any]]:
    """Normalize provider JSON payloads into uniform `{title, url, snippet, posted_at}` dicts."""
    if not isinstance(payload, dict):
        raise ValueError(f"{provider}: expected JSON object payload")

    items: list[dict[str, Any]] = []
    if provider == "serper":
        organic = payload.get("organic")
        if organic is None:
            if "searchParameters" in payload:
                return []
            raise ValueError("serper: missing 'organic' list in response")
        if not isinstance(organic, list):
            raise ValueError("serper: 'organic' field is not a list")
        for row in organic:
            if not isinstance(row, dict):
                continue
            url = str(row.get("link") or "").strip()
            title = str(row.get("title") or "").strip()
            if url and title:
                items.append({
                    "title": title,
                    "url": url,
                    "snippet": str(row.get("snippet") or "").strip(),
                    "posted_at": row.get("date") or None,
                })
        return items

    if provider == "brave":
        web = payload.get("web")
        if web is None:
            # Brave may omit `web` when there are 0 matches while returning `query`
            if "query" in payload:
                return []
            raise ValueError("brave: missing 'web' object in response")
        results = web.get("results") if isinstance(web, dict) else None
        if not isinstance(results, list):
            raise ValueError("brave: missing 'web.results' list in response")
        for row in results:
            if not isinstance(row, dict):
                continue
            url = str(row.get("url") or "").strip()
            title = str(row.get("title") or "").strip()
            if url and title:
                items.append({
                    "title": title,
                    "url": url,
                    "snippet": str(row.get("description") or "").strip(),
                    "posted_at": row.get("page_age") or row.get("age") or None,
                })
        return items

    if provider == "searxng":
        results = payload.get("results")
        if not isinstance(results, list):
            raise ValueError("searxng: missing 'results' list in response")
        for row in results:
            if not isinstance(row, dict):
                continue
            url = str(row.get("url") or "").strip()
            title = str(row.get("title") or "").strip()
            if url and title:
                items.append({
                    "title": title,
                    "url": url,
                    "snippet": str(row.get("content") or "").strip(),
                    "posted_at": row.get("publishedDate") or None,
                })
        return items

    if provider == "google_cse":
        raw_items = payload.get("items")
        if raw_items is None:
            if "searchInformation" in payload:
                return []
            raise ValueError("google_cse: missing 'items' list in response")
        if not isinstance(raw_items, list):
            raise ValueError("google_cse: 'items' field is not a list")
        for row in raw_items:
            if not isinstance(row, dict):
                continue
            url = str(row.get("link") or "").strip()
            title = str(row.get("title") or "").strip()
            if url and title:
                items.append({
                    "title": title,
                    "url": url,
                    "snippet": str(row.get("snippet") or "").strip(),
                    "posted_at": None,
                })
        return items

    raise ValueError(f"Unsupported search provider '{provider}'")


class SearchDiscoverySource(JobSource):
    """
    Tier 1 Pluggable Search API ATS Discovery Connector.
    Replaces blocked raw Google HTML scraping with JSON adapters configured per user in
    Settings -> Integrations (Serper.dev, Brave Search API, self-hosted SearXNG, or
    legacy Google Custom Search JSON API).
    Also extracts newly discovered Greenhouse/Lever/Ashby company slugs for the
    self-growing ATS seed loop.
    """

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        ats_seed_path: Path | None = None,
    ) -> None:
        self._transport = transport
        self._ats_seed_path = ats_seed_path or ATS_SEED_PATH
        self.last_fetch_metadata: dict[str, Any] = {}

    def source_name(self) -> str:
        return "search_discovery"

    def display_name(self) -> str:
        return "Web Search Discovery"

    def mode(self) -> str:
        return SourceMode.API

    def is_enabled(self) -> bool:
        return True

    def _resolve_creds(self, search_config: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        if isinstance(search_config.get("resolved_credentials"), dict) and search_config["resolved_credentials"]:
            return dict(search_config["resolved_credentials"]), []
        raw_cid = search_config.get("candidate_id")
        cand_id = int(raw_cid) if raw_cid is not None else None
        resolved = resolve_portal_credentials(cand_id, self.source_name())
        if not resolved.configured:
            return {}, resolved.missing_fields
        return resolved.all_values(), []

    def _execute_provider_query(
        self,
        *,
        client: Tier1HttpClient,
        provider: str,
        creds: dict[str, Any],
        query: str,
        gl: str | None,
        brave_country: str | None,
        respect_cooldown: bool,
    ) -> tuple[Any, str]:
        if provider == "serper":
            key = str(creds.get("serper_api_key") or "").strip()
            if not key:
                raise SourceBlockedException("CONFIG_MISSING: Serper API Key is not configured.", mode=SourceMode.DISABLED)
            body: dict[str, Any] = {"q": query, "num": 20, "hl": "en"}
            if gl:
                body["gl"] = gl
            res = client.post(
                _SERPER_ENDPOINT,
                json_body=body,
                headers={"X-API-KEY": key},
                accept_json=True,
                respect_cooldown=respect_cooldown,
            )
            return res, _SERPER_ENDPOINT

        if provider == "brave":
            key = str(creds.get("brave_search_api_key") or "").strip()
            if not key:
                raise SourceBlockedException("CONFIG_MISSING: Brave Search API Key is not configured.", mode=SourceMode.DISABLED)
            params: dict[str, Any] = {"q": query, "count": 20, "text_decorations": "false"}
            if brave_country:
                params["country"] = brave_country
            res = client.get(
                _BRAVE_ENDPOINT,
                params=params,
                headers={"X-Subscription-Token": key},
                accept_json=True,
                respect_cooldown=respect_cooldown,
            )
            return res, _BRAVE_ENDPOINT

        if provider == "searxng":
            base = str(creds.get("searxng_base_url") or "").strip().rstrip("/")
            if not base:
                raise SourceBlockedException("CONFIG_MISSING: SearXNG Base URL is not configured.", mode=SourceMode.DISABLED)
            endpoint = f"{base}/search"
            res = client.get(
                endpoint,
                params={"q": query, "format": "json", "language": "en"},
                accept_json=True,
                respect_cooldown=respect_cooldown,
            )
            return res, endpoint

        if provider == "google_cse":
            key = str(creds.get("google_cse_api_key") or "").strip()
            cx = str(creds.get("google_cse_cx") or "").strip()
            if not (key and cx):
                raise SourceBlockedException("CONFIG_MISSING: Google CSE API Key or CX is not configured.", mode=SourceMode.DISABLED)
            params = {"key": key, "cx": cx, "q": query, "num": 10}
            if gl:
                params["gl"] = gl
            res = client.get(
                _GOOGLE_CSE_ENDPOINT,
                params=params,
                accept_json=True,
                respect_cooldown=respect_cooldown,
            )
            return res, _GOOGLE_CSE_ENDPOINT

        raise RuntimeError(f"Unsupported search_discovery provider '{provider}'")

    def search(self, search_config: dict[str, Any]) -> list[NormalizedJob]:
        creds, missing = self._resolve_creds(search_config)
        if not creds:
            missing_str = ", ".join(missing) if missing else "Search API credentials"
            raise SourceBlockedException(
                message=f"CONFIG_MISSING: Setup required in Settings -> Integrations ({missing_str}).",
                mode=SourceMode.DISABLED,
            )

        pcfg = get_portal_config(self.source_name())
        max_queries = max(1, int(pcfg.max_pages if pcfg else 3))
        delay_min = int(pcfg.delay_min_ms if pcfg else 800)
        delay_max = int(pcfg.delay_max_ms if pcfg else 1800)
        cooldown_mins = int(pcfg.cooldown_minutes_on_429 if pcfg else 30)
        respect_cooldown = not bool(search_config.get("ignore_cooldown"))
        dry_run = bool(search_config.get("dry_run", False))

        provider = infer_search_provider(creds)
        country = str(search_config.get("target_country") or "").strip()
        gl, brave_country = resolve_country_codes(country)
        configured_locs = [str(l).strip() for l in (search_config.get("target_locations") or []) if str(l).strip()]
        queries = build_ats_discovery_queries(search_config, max_queries=max_queries)

        client = Tier1HttpClient(
            site_id=self.source_name(),
            delay_min_ms=delay_min,
            delay_max_ms=delay_max,
            max_retries=2,
            timeout=15.0,
            cooldown_minutes_on_429=cooldown_mins,
            transport=self._transport,
        )

        jobs: list[NormalizedJob] = []
        seen_urls: set[str] = set()
        discovered_slugs: dict[str, set[str]] = {"greenhouse": set(), "lever": set(), "ashby": set()}
        pages_fetched = 0
        last_status: int | None = None
        last_endpoint = ""
        partial_error = ""

        for query in queries:
            res, endpoint = self._execute_provider_query(
                client=client,
                provider=provider,
                creds=creds,
                query=query,
                gl=gl,
                brave_country=brave_country,
                respect_cooldown=respect_cooldown,
            )
            pages_fetched += 1
            last_status = res.http_status
            last_endpoint = res.final_url or endpoint

            if not res.ok:
                if not jobs:
                    if res.status == RunStatus.RATE_LIMITED_COOLDOWN:
                        raise SourceBlockedException(
                            message=f"Search discovery ({provider}) rate limited (HTTP {res.http_status or 429}): {res.error_message}",
                            mode=SourceMode.BLOCKED,
                            url=last_endpoint,
                        )
                    if res.status in {RunStatus.AUTH_REQUIRED, RunStatus.WAF_CHALLENGE, RunStatus.CSR_EMPTY_SHELL}:
                        raise SourceBlockedException(
                            message=f"Search discovery ({provider}) {res.status.value} (HTTP {res.http_status}): {res.error_message}",
                            mode=SourceMode.BLOCKED,
                            url=last_endpoint,
                        )
                    raise RuntimeError(
                        f"Search discovery ({provider}) API error (HTTP {res.http_status or '-'}, {res.error_code}): {res.error_message}"
                    )
                partial_error = f"Halted on query {pages_fetched} ({res.status.value}, HTTP {res.http_status}): {res.error_message}"
                logger.warning("search_discovery %s", partial_error)
                break

            try:
                rows = parse_provider_items(provider, res.json_data)
            except ValueError as exc:
                if not jobs:
                    raise RuntimeError(f"search_discovery schema drift: {exc}") from exc
                partial_error = f"Schema drift on query {pages_fetched}: {exc}"
                logger.warning("search_discovery %s", partial_error)
                break

            for row in rows:
                url = row["url"]
                norm_url = url.split("?")[0].rstrip("/").lower()
                if norm_url in seen_urls:
                    continue
                seen_urls.add(norm_url)

                ats_pair = extract_ats_slug(url)
                if ats_pair:
                    discovered_slugs[ats_pair[0]].add(ats_pair[1])

                job_title, company = _infer_company_and_title(row["title"], ats_pair, url)
                snippet = row["snippet"]
                loc_str, work_mode = _infer_location_and_work_mode(job_title, snippet, configured_locs)
                desc = f"{job_title} at {company}. {snippet}".strip()
                extracted_skills = sorted(set(extract_skills(f"{job_title} {snippet}")))
                exp_req = extract_experience_requirement(snippet)
                exp_text = format_experience_requirement(exp_req) if exp_req else ""

                jobs.append(
                    NormalizedJob(
                        title=job_title,
                        company=company,
                        location=loc_str,
                        work_mode=work_mode,
                        employment_type="full-time",
                        url=url,
                        application_url=url,
                        source=self.source_name(),
                        external_id=f"search-{provider}-{hashlib.sha256(norm_url.encode('utf-8')).hexdigest()[:12]}",
                        posted_at=row.get("posted_at"),
                        experience_text=exp_text,
                        description=desc,
                        salary="",
                        skills=extracted_skills,
                        raw_data={
                            "provider": provider,
                            "query": query,
                            "ats_provider": ats_pair[0] if ats_pair else None,
                            "ats_slug": ats_pair[1] if ats_pair else None,
                            "needs_full_jd": True,
                        },
                    )
                )

        discovered_sorted = {k: sorted(v) for k, v in discovered_slugs.items() if v}
        new_ats_slugs = merge_discovered_ats_slugs(
            discovered_sorted,
            ats_path=self._ats_seed_path,
            write_file=bool(discovered_sorted and not dry_run),
        )

        self.last_fetch_metadata = {
            "provider": provider,
            "pages_fetched": pages_fetched,
            "http_status": last_status,
            "queries_executed": queries,
            "gl": gl,
            "country_code": brave_country,
            "discovered_ats_slugs": discovered_sorted,
            "new_ats_slugs_added": new_ats_slugs,
            "ats_file_updated": bool(new_ats_slugs and not dry_run),
            "partial_error": partial_error,
            "target_endpoint_or_url": last_endpoint,
        }
        return jobs

    def fetch_job(self, external_id_or_url: str) -> NormalizedJob | None:
        return None

    def health_check(self) -> tuple[bool, str]:
        return True, "Search discovery API adapters ready (configure provider in Settings -> Integrations)"
