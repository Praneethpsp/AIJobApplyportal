"""Zero-token Career-Ops Job Intelligence Engine.

Implements deterministic, anti-bias role auditing inspired by career-ops:
- Two-Pass JD Requirement Matrix (Pass 1 JD importance before Pass 2 candidate evidence)
- 6-Point Role Clarity Check & Soft-Verb / 'Ask Before You Commit' trigger
- Trust Score & URL/Domain Validator
- Block G Posting Legitimacy (Freshness, Ghost Reposts, Agency Cross-Listings, India CTC/Bond red flags)
- Geo-Mismatch & Work-Authorization Audit
- Company Taxonomy & Compensation Reliability Split
- 1-to-5 Apply Band, Positioning Band & Evidence Confidence Classification
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from .employer_confirm import detect_ats_vendor, detect_via_channel
from .parsing import DEFAULT_SKILL_ALIASES, extract_skills, normalize_text
from .security import PostingGuard

_SHORTENER_DOMAINS = {
    "bit.ly", "tinyurl.com", "t.co", "lnkd.in", "rb.gy", "ow.ly", "goo.gl", "is.gd", "buff.ly",
}

_ATS_OR_AGGREGATOR_HOSTS = (
    "greenhouse.io", "lever.co", "ashbyhq.com", "myworkdayjobs.com", "smartrecruiters.com",
    "workable.com", "bamboohr.com", "teamtailor.com", "darwinbox.in", "darwinbox.com", "keka.com",
    "linkedin.com", "naukri.com", "indeed.com", "indeed.co.in", "instahyre.com", "cutshort.io",
    "hirist.tech", "shine.com", "foundit.in", "wellfound.com", "freshersworld.com", "timesjobs.com",
    "ambitionbox.com", "jooble.org", "remoteok.com", "arbeitnow.com",
)

_SCAM_OR_BOND_PATTERNS = [
    (re.compile(r"\b(?:training\s+fee|registration\s+fee|security\s+deposit|refundable\s+deposit|pay\s+for\s+training)\b", re.I), "Upfront fee / security deposit clause"),
    (re.compile(r"\b(?:service\s+agreement|training\s+bond|lock[-\s]?in\s+period|\d+[-\s]*years?\s+bond)\b", re.I), "Employment bond / lock-in clause"),
    (re.compile(r"\b(?:commission\s+only|100%\s+variable|unpaid\s+(?:internship|trial|probation))\b", re.I), "Commission-only or unpaid trial structure"),
    (re.compile(r"\b(?:pay\s+after\s+placement|fee\s+from\s+salary)\b", re.I), "Pay-after-placement / salary deduction"),
]

_LAYOFF_BUZZWORD_PATTERNS = [
    (re.compile(r"\b(?:rockstar|ninja|guru|10x\s+developer|wear\s+many\s+hats|fast[-\s]*paced\s+family)\b", re.I), "High-churn hype language ('rockstar/ninja/family')"),
    (re.compile(r"\b(?:24\s*[x/]\s*7|always\s+available|weekends?\s+(?:required|expected))\b", re.I), "Always-on / weekend expectation signal"),
    (re.compile(r"\b(?:evergreen\s+(?:role|requisition|pipeline)|building\s+talent\s+pool\s+for\s+future)\b", re.I), "Evergreen / pipeline requisition (no active headcount guarantee)"),
]

_CLARITY_DIMENSIONS = {
    "supervisor": (
        "Reporting Line",
        re.compile(r"\b(?:report(?:s|ing)?\s+(?:directly\s+)?to|managed\s+by|under\s+the\s+(?:vp|cto|director|head|engineering\s+manager|lead))\b", re.I),
    ),
    "scope": (
        "Ownership & Scope",
        re.compile(r"\b(?:own(?:s|ership)?\s+(?:end[-\s]to[-\s]end|the|our)|responsible\s+for|architect(?:ing)?|scale\s+the|end[-\s]to[-\s]end\s+(?:ownership|delivery|lifecycle))\b", re.I),
    ),
    "deliverables": (
        "Concrete Deliverables",
        re.compile(r"\b(?:deliver|ship|build\s+and\s+deploy|design\s+and\s+implement|migrate|build\s+(?:apis?|pipelines?|services?|platforms?|models?)|production\s+(?:systems?|services?))\b", re.I),
    ),
    "success": (
        "Success Criteria / Metrics",
        re.compile(r"\b(?:kpi|okr|slo|sla|latency|throughput|uptime|conversion|retention|within\s+(?:30|60|90)\s+days|measure(?:d)?\s+by|revenue\s+impact)\b", re.I),
    ),
    "coordination": (
        "Team Coordination",
        re.compile(r"\b(?:cross[-\s]functional|partner\s+with\s+(?:product|design|data|security|sales)|work\s+closely\s+with|stakeholders?|squad|pod)\b", re.I),
    ),
    "cadence": (
        "Work Rhythm & Process",
        re.compile(r"\b(?:agile|scrum|sprint|ci/cd|code\s+review|on[-\s]?call|incident|rfc|design\s+doc|weekly|release\s+cycle)\b", re.I),
    ),
}

_SOFT_VERBS_RE = re.compile(
    r"\b(?:leverage|synergize|spearhead|assist\s+with|help\s+with|support\s+(?:various|multiple)|participate\s+in|facilitate|champion|evangelize|liaise|drive\s+alignment)\b",
    re.I,
)

_GEO_RESTRICT_PATTERNS = [
    (re.compile(r"\b(?:us\s+citizens?\s+only|u\.s\.\s+person|itar|security\s+clearance\s+required|must\s+be\s+(?:a\s+)?us\s+citizen)\b", re.I), "blocked", "Requires US citizenship / security clearance."),
    (re.compile(r"\b(?:authorized\s+to\s+work\s+in\s+the\s+(?:united\s+states|us|u\.s\.|uk|eu|canada)\s+without\s+sponsorship|no\s+visa\s+sponsorship)\b", re.I), "warning", "Restricted local work authorization / no sponsorship clause found in JD."),
    (re.compile(r"\b(?:must\s+reside\s+in|candidates?\s+based\s+exclusively\s+in|only\s+(?:local|on[-\s]?site)\s+candidates\s+in)\b", re.I), "warning", "JD body specifies strict residency/local-only constraint."),
]

_CORPORATE_COMPANY_TOKENS = re.compile(r"[^a-z0-9]")

_BIG_TECH = {"amazon", "google", "microsoft", "meta", "apple", "netflix", "adobe", "salesforce", "oracle", "sap", "nvidia", "intel", "uber", "atlassian", "databricks", "snowflake", "stripe", "paypal", "ibm", "cisco"}
_INDIA_PRODUCT = {"flipkart", "razorpay", "cred", "phonepe", "swiggy", "zomato", "groww", "zerodha", "freshworks", "zoho", "browserstack", "postman", "chargebee", "meesho", "nykaa", "paytm", "juspay", "cashfree", "druva", "sarvam"}
_IT_SERVICES = {"tcs", "infosys", "wipro", "hcl", "cognizant", "accenture", "capgemini", "tech mahindra", "mphasis", "persistent", "ltimindtree", "l&t", "hexaware", "zensar", "genpact", "wns"}


def matches_negative_filter(text: str, patterns: list[str]) -> str | None:
    """
    Evaluate career-ops negative filter expressions against text:
    - `word:<term>`: strict whole-word boundary match
    - `stem:<prefix>`: word prefix match
    - `a + b`: AND-group requiring every `+`-separated token/clause to match
    - plain phrase: normalized word-boundary/substring match
    """
    if not text or not patterns:
        return None
    low = normalize_text(text)

    def _eval_atom(atom: str) -> bool:
        a = atom.strip().lower()
        if not a:
            return False
        if a.startswith("word:"):
            term = re.escape(a[5:].strip())
            return bool(term and re.search(rf"(?<![a-z0-9]){term}(?![a-z0-9])", low))
        if a.startswith("stem:"):
            pref = re.escape(a[5:].strip())
            return bool(pref and re.search(rf"(?<![a-z0-9]){pref}[a-z0-9_-]*", low))
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", low)) if len(a) <= 18 else (a in low)

    for raw in patterns:
        expr = str(raw or "").strip()
        if not expr:
            continue
        if " + " in expr:
            parts = [p.strip() for p in expr.split(" + ") if p.strip()]
            if parts and all(_eval_atom(p) for p in parts):
                return expr
        elif _eval_atom(expr):
            return expr
    return None


def parse_posting_age_days(posted_at: Any, now: datetime | None = None) -> int | None:
    """Parse ISO timestamps or relative labels ('Posted 5 Days Ago', '2 weeks ago') into integer age days."""
    if not posted_at:
        return None
    ref = now or datetime.now(timezone.utc)
    s = str(posted_at).strip()
    if not s:
        return None
    low = s.lower()

    if any(k in low for k in ("today", "just now", "just posted", "hours ago", "hour ago", "minutes ago")):
        return 0
    if "yesterday" in low:
        return 1
    m_days = re.search(r"(\d+)\+?\s*days?\s*ago", low)
    if m_days:
        return int(m_days.group(1))
    m_weeks = re.search(r"(\d+)\+?\s*weeks?\s*ago", low)
    if m_weeks:
        return int(m_weeks.group(1)) * 7
    m_months = re.search(r"(\d+)\+?\s*months?\s*ago", low)
    if m_months:
        return int(m_months.group(1)) * 30

    # Numeric Unix epoch timestamp in seconds (9-11 digits) or milliseconds (12-14 digits)
    if re.fullmatch(r"\d{9,14}(?:\.\d+)?", s):
        try:
            epoch_val = float(s)
            if epoch_val >= 1e12:
                epoch_val /= 1000.0
            dt = datetime.fromtimestamp(epoch_val, tz=timezone.utc)
            delta = ref - dt
            return max(0, int(delta.total_seconds() // 86400))
        except (ValueError, OSError, OverflowError):
            pass

    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = ref - dt
        return max(0, int(delta.total_seconds() // 86400))
    except Exception:
        return None


def is_within_max_job_age(
    item: dict[str, Any],
    max_age_days: int | None,
    now: datetime | None = None,
) -> bool:
    """Return True if a job/match record falls within the rolling retention window.

    Uses posted_at when available and falls back to discovery timestamp
    (job_created_at / created_at / job_fetched_at / fetched_at). Records with
    no parseable date are retained. Setting max_age_days to None or <= 0 disables
    filtering.
    """
    if max_age_days is None or max_age_days <= 0:
        return True
    ref = now or datetime.now(timezone.utc)
    age_days = parse_posting_age_days(item.get("posted_at"), now=ref)
    if age_days is None:
        fallback_ts = (
            item.get("job_created_at")
            or item.get("created_at")
            or item.get("job_fetched_at")
            or item.get("fetched_at")
        )
        age_days = parse_posting_age_days(fallback_ts, now=ref)
    if age_days is None:
        return True
    return age_days <= max_age_days


def evaluate_trust_signals(job: dict[str, Any]) -> dict[str, Any]:
    """Audit URL authenticity, domain alignment, hidden injection tampering, and scam/bond patterns."""
    score = 100
    flags: list[str] = []

    url = str(job.get("application_url") or job.get("url") or "").strip()
    company = str(job.get("company") or "").strip()
    desc = str(job.get("description") or "")

    if not url:
        score -= 35
        flags.append("No verified application or source URL attached")
    else:
        try:
            parsed = urlparse(url)
            host = (parsed.hostname or "").lower()
            if parsed.scheme != "https":
                score -= 10
                flags.append("Non-HTTPS posting URL")
            if host in _SHORTENER_DOMAINS:
                score -= 25
                flags.append(f"URL shortener domain detected ({host})")
            elif company and host and not any(host == d or host.endswith(f".{d}") for d in _ATS_OR_AGGREGATOR_HOSTS):
                comp_tok = _CORPORATE_COMPANY_TOKENS.sub("", company.lower())
                host_tok = _CORPORATE_COMPANY_TOKENS.sub("", host.split(".")[0])
                if len(comp_tok) >= 4 and comp_tok[:4] not in host_tok and host_tok[:4] not in comp_tok:
                    score -= 15
                    flags.append(f"Company '{company}' differs from domain '{host}' — verify official site")
        except Exception:
            score -= 20
            flags.append("Malformed job URL")

    guard = job.get("integrity_guard")
    if not guard and desc:
        _, guard = PostingGuard.sanitize(desc)
    if isinstance(guard, dict) and guard.get("tampering_detected"):
        score -= 30
        flags.append("PostingGuard detected hidden or prompt-injection markup")

    for pat, label in _SCAM_OR_BOND_PATTERNS:
        if pat.search(desc):
            score -= 30
            flags.append(label)

    score = max(0, min(100, score))
    level = "high" if score >= 80 else ("medium" if score >= 55 else "low")
    return {
        "trust_score": score,
        "trust_level": level,
        "trust_flags": list(dict.fromkeys(flags)),
    }


def analyze_role_clarity(description: str, title: str = "") -> dict[str, Any]:
    """
    Inspect the 6 dimensions of role definition (career-ops role-clarity.mjs):
    supervisor, scope, deliverables, success, coordination, cadence + soft-verb density.
    """
    text = f"{title or ''}\n{description or ''}".strip()
    present: list[str] = []
    missing: list[str] = []
    clarifying_questions: list[str] = []

    question_bank = {
        "supervisor": "Who does this role report to, and how is engineering leadership structured?",
        "scope": "What core systems or product areas does this engineer own end-to-end?",
        "deliverables": "What key technical deliverables are expected in the first 90 days?",
        "success": "What measurable KPIs, SLOs, or business outcomes define success at 6 months?",
        "coordination": "Which cross-functional partners (Product, Data, Infra, Design) does the role collaborate with daily?",
        "cadence": "What is the team's engineering cadence (release cycles, RFC reviews, on-call rotation)?",
    }

    for key, (_, pat) in _CLARITY_DIMENSIONS.items():
        if pat.search(text):
            present.append(key)
        else:
            missing.append(key)
            clarifying_questions.append(question_bank[key])

    soft_hits = _SOFT_VERBS_RE.findall(text)
    soft_count = len(soft_hits)
    clarity_score = len(present)
    ask_before_commit = len(missing) >= 3 or (soft_count >= 3 and clarity_score <= 3)

    return {
        "clarity_score": clarity_score,
        "clarity_max": 6,
        "present_dimensions": present,
        "missing_dimensions": missing,
        "soft_verb_count": soft_count,
        "ask_before_you_commit": ask_before_commit,
        "clarifying_questions": clarifying_questions[:4],
    }


def evaluate_legitimacy(
    job: dict[str, Any],
    trust_info: dict[str, Any] | None = None,
    clarity_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Block G Posting Legitimacy evaluation:
    Combines posting age/freshness, ghost repost count, SimHash agency mirror risk,
    role clarity gaps, and culture/hype red flags into an auditable tier.
    """
    desc = str(job.get("description") or "")
    trust = trust_info or evaluate_trust_signals(job)
    clarity = clarity_info or analyze_role_clarity(desc, str(job.get("title") or ""))

    score = int(trust["trust_score"])
    flags: list[str] = list(trust["trust_flags"])

    age_days = parse_posting_age_days(job.get("posted_at"))
    if age_days is not None:
        if age_days > 45:
            score -= 22
            flags.append(f"Stale listing ({age_days} days old) — confirm headcount is still open")
        elif age_days > 30:
            score -= 12
            flags.append(f"Aging listing ({age_days} days old)")

    raw = job.get("raw") if isinstance(job.get("raw"), dict) else {}
    repost_count = int(job.get("repost_count") or raw.get("repost_count") or 0)
    repost_span = int(job.get("repost_span_days") or raw.get("repost_span_days") or 0)
    cross_listed = int(job.get("cross_listed_count") or raw.get("cross_listed_count") or 0)
    agency_mirror = bool(job.get("agency_mirror_risk") or raw.get("agency_mirror_risk"))

    if repost_count >= 2 or repost_span >= 14:
        score -= 20
        flags.append(f"Recurring repost detected ({repost_count + 1} sightings over {repost_span}d) — potential ghost req")
    elif repost_count == 1:
        score -= 8
        flags.append("Posted multiple times across dates — verify urgency")

    if agency_mirror or cross_listed >= 2:
        score -= 15
        flags.append(f"Appears cross-listed ({cross_listed} near-identical JDs) — possible third-party staffing mirror")

    for pat, label in _LAYOFF_BUZZWORD_PATTERNS:
        if pat.search(desc):
            score -= 8
            flags.append(label)

    if clarity["ask_before_you_commit"]:
        score -= 10
        flags.append(f"Vague role definition ({clarity['clarity_score']}/6 clarity dimensions) — ask clarifying questions")

    if len(desc.strip()) < 220:
        score -= 10
        flags.append("Thin JD text — missing scope, team context, or concrete requirements")

    score = max(0, min(100, score))
    if score >= 75 and not any("fee" in f.lower() or "bond" in f.lower() for f in flags):
        tier = "High Confidence"
    elif score >= 50:
        tier = "Proceed with Caution"
    else:
        tier = "Suspicious"

    return {
        "legitimacy_score": score,
        "legitimacy_tier": tier,
        "legitimacy_flags": list(dict.fromkeys(flags)),
        "age_days": age_days,
    }


def audit_geo_and_work_auth(
    job: dict[str, Any],
    candidate: dict[str, Any] | None = None,
    search_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verify consistency between structured location tag and hidden JD residency/work-auth rules."""
    loc = str(job.get("location") or "")
    desc = str(job.get("description") or "")
    target_country = (
        (search_config or {}).get("target_country")
        or (candidate or {}).get("target_country")
        or (candidate or {}).get("preferences", {}).get("target_country")
        or "India"
    ).lower()

    geo_mismatch = False
    auth_status = "verified_ok"
    evidence = "Consistent geographic and work-authorization signals."

    if "india" in target_country:
        for pat, sev, msg in _GEO_RESTRICT_PATTERNS:
            m = pat.search(desc)
            if m:
                geo_mismatch = True
                auth_status = sev
                evidence = f"{msg} (Matched: '{m.group(0).strip()}')"
                break

    # Also detect contradictory structured "Remote" tag vs mandatory on-site JD body
    if "remote" in loc.lower() and re.search(r"\b(?:100%\s+on[-\s]?site|strictly\s+on[-\s]?site|5\s+days\s+(?:a\s+week\s+)?in[-\s]?office|no\s+remote)\b", desc, re.I):
        geo_mismatch = True
        if auth_status == "verified_ok":
            auth_status = "warning"
            evidence = "Listing says 'Remote' in header, but JD body enforces 5-day on-site attendance."

    return {
        "geo_mismatch": geo_mismatch,
        "work_auth_status": auth_status,
        "evidence": evidence,
    }


def extract_two_pass_requirements(
    title: str,
    description: str,
    candidate: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """
    Two-Pass JD Requirement Extraction (career-ops Block B):
    Pass 1: Extract concrete JD skill requirements and lock importance from JD wording BEFORE reading CV.
    Pass 2: Evaluate candidate's stated vs structural vs inferred evidence without elevating inferred claims.
    Returns up to 12 rows ordered by importance descending, unmet before met.
    """
    desc = description or ""
    low_desc = normalize_text(desc)
    low_title = normalize_text(title or "")
    jd_skills = extract_skills(desc)

    cand_skills_raw = list((candidate or {}).get("skills") or (candidate or {}).get("skills_json") or [])
    cand_skills_norm = {normalize_text(s) for s in cand_skills_raw}
    cand_skill_exp = {normalize_text(k): v for k, v in ((candidate or {}).get("skill_experience") or {}).items()}
    cand_text_low = normalize_text(str((candidate or {}).get("source_text") or ""))

    preferred_block = ""
    m_pref = re.search(r"(?:preferred|nice\s+to\s+have|good\s+to\s+have|bonus)\b[:\s]*([\s\S]{0,600})", low_desc)
    if m_pref:
        preferred_block = m_pref.group(1)

    imp_rank = {"critical": 4, "high": 3, "meaningful": 2, "preferred": 1}
    rows: list[dict[str, Any]] = []

    for skill in jd_skills:
        aliases = [normalize_text(a) for a in DEFAULT_SKILL_ALIASES.get(skill, [skill])]
        in_title = any(re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", low_title) for a in aliases)
        freq = sum(len(re.findall(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", low_desc)) for a in aliases)
        in_pref_only = bool(preferred_block) and any(a in preferred_block for a in aliases) and not in_title and freq <= 1

        if in_title or freq >= 3:
            importance = "critical"
        elif in_pref_only:
            importance = "preferred"
        elif freq == 2:
            importance = "high"
        else:
            importance = "meaningful"

        # Pass 2: Candidate Proof Evaluation (never alters Pass-1 Importance)
        in_skills = skill in cand_skills_norm or any(a in cand_skills_norm for a in aliases)
        has_exp = skill in cand_skill_exp or any(a in cand_skill_exp for a in aliases)
        in_source = bool(cand_text_low and any(re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", cand_text_low) for a in aliases))

        if in_skills and has_exp:
            status = "met"
            tier = "stated"
            yrs = cand_skill_exp.get(skill) or next((cand_skill_exp[a] for a in aliases if a in cand_skill_exp), "")
            ev = f"Stated skill + {yrs:g}y logged experience" if isinstance(yrs, (int, float)) else "Stated skill + verified tenure"
        elif in_skills or in_source:
            status = "met"
            tier = "stated" if in_skills else "structural"
            ev = "Explicitly listed on candidate profile/resume"
        else:
            status = "unmet"
            tier = "inferred"
            ev = "Not found in verified resume skills"

        rows.append({
            "requirement": skill,
            "importance": importance,
            "status": status,
            "evidence_tier": tier,
            "jd_mentions": freq,
            "evidence": ev,
        })

    rows.sort(key=lambda r: (-imp_rank.get(r["importance"], 0), 0 if r["status"] == "unmet" else 1, -r["jd_mentions"], r["requirement"]))
    return rows[:12]


def classify_company_stage(company: str, description: str = "") -> str:
    comp_l = normalize_text(company or "")
    desc_l = normalize_text(description[:1200] if description else "")
    if any(k in comp_l for k in _BIG_TECH):
        return "Big Tech / MNC"
    if any(k in comp_l for k in _INDIA_PRODUCT):
        return "Indian Product / Unicorn"
    if any(k in comp_l for k in _IT_SERVICES):
        return "IT Services / Consultancy"
    if re.search(r"\b(?:staffing|recruit(?:ing|ment)|consultanc(?:y|ies)|talent\s+partner|manpower)\b", f"{comp_l} {desc_l}"):
        return "Staffing / Agency"
    if re.search(r"\b(?:seed\s+stage|series\s+a|early[-\s]?stage|founding\s+engineer|employee\s*#\d)\b", desc_l):
        return "Early Startup"
    if re.search(r"\b(?:series\s+[b-f]|unicorn|backed\s+by|vc[-\s]backed)\b", desc_l):
        return "VC / Growth Startup"
    return "Mid-Market / Tech Enterprise"


def analyze_comp_reliability(
    job: dict[str, Any],
    comp_analysis: dict[str, Any] | None = None,
    target_country: str = "India",
) -> dict[str, Any]:
    """Classify company type, CTC fixed-vs-variable split risks, and HR verification questions."""
    company = str(job.get("company") or "")
    desc = str(job.get("description") or "")
    salary_raw = str(job.get("salary") or "")
    company_type = classify_company_stage(company, desc)

    has_stated_salary = bool(salary_raw.strip() or (comp_analysis or {}).get("salary_source") == "Stated in JD")
    mentions_variable = bool(re.search(r"\b(?:variable|esops?|rsu|performance\s+bonus|joining\s+bonus|retention\s+bonus|up\s+to\s+\d+%)\b", f"{salary_raw} {desc}", re.I))

    if company_type in {"Big Tech / MNC", "Indian Product / Unicorn"} and has_stated_salary:
        reliability = "High"
    elif company_type in {"IT Services / Consultancy", "Staffing / Agency"} and not has_stated_salary:
        reliability = "Low"
    elif has_stated_salary and not mentions_variable:
        reliability = "High"
    else:
        reliability = "Medium"

    hr_questions = [
        "What is the exact fixed base vs variable/ESOP split within the target CTC range?" if "india" in target_country.lower() else "What is the base salary vs equity/bonus split for this band?",
    ]
    if mentions_variable:
        hr_questions.append("How are performance bonuses / ESOP vesting cliffs structured over year 1?")
    if company_type in {"IT Services / Consultancy", "Staffing / Agency"}:
        hr_questions.append("Is this direct payroll employment or contract-to-hire under a client deployment?")

    note = "Stated compensation detected." if has_stated_salary else "Compensation unstated — verify band with recruiter before final loops."
    if "india" in target_country.lower() and mentions_variable:
        note = "JD mentions variable/bonus/ESOP components — confirm fixed in-hand base separate from total CTC."

    return {
        "company_type": company_type,
        "comp_reliability": reliability,
        "has_stated_salary": has_stated_salary,
        "mentions_variable_or_esop": mentions_variable,
        "comp_note": note,
        "hr_questions": hr_questions,
    }


def classify_apply_band(
    score_100: float,
    legitimacy: dict[str, Any] | None = None,
    two_pass_rows: list[dict[str, Any]] | None = None,
    archetype_aligned: bool = True,
    jd_status: str = "FULL_JD_AVAILABLE",
) -> dict[str, Any]:
    """
    Map 0-100 matching score to career-ops 1-5 scale, Selective Apply Verdict, Positioning Band,
    and Evidence Confidence.
    """
    score_5 = round(max(0.0, min(5.0, float(score_100) / 20.0)), 2)
    leg_tier = (legitimacy or {}).get("legitimacy_tier", "High Confidence")

    if score_100 >= 90 and leg_tier != "Suspicious":
        verdict = "strong_apply"
        verdict_label = "Strong Apply (Top Priority)"
    elif score_100 >= 80 and leg_tier != "Suspicious":
        verdict = "apply"
        verdict_label = "Apply (Above 4.0/5 Bar)"
    elif score_100 >= 60:
        verdict = "consider"
        verdict_label = "Consider (Below 4.0/5 Threshold)"
    else:
        verdict = "skip"
        verdict_label = "Skip / Low ROI"

    rows = two_pass_rows or []
    critical_unmet = sum(1 for r in rows if r["importance"] == "critical" and r["status"] == "unmet")
    if not archetype_aligned and score_100 < 60:
        band = "out_of_scope"
    elif critical_unmet >= 1 or (score_100 >= 65 and score_100 < 80):
        band = "challenge"
    elif score_100 >= 80:
        band = "target"
    else:
        band = "safety_net"

    stated_count = sum(1 for r in rows if r.get("status") == "met" and r.get("evidence_tier") == "stated")
    if jd_status == "FULL_JD_AVAILABLE" and stated_count >= 2:
        confidence = "High"
    elif stated_count >= 1 or jd_status == "FULL_JD_AVAILABLE":
        confidence = "Medium"
    else:
        confidence = "Low"

    return {
        "score_5": score_5,
        "apply_verdict": verdict,
        "apply_verdict_label": verdict_label,
        "positioning_band": band,
        "evidence_confidence": confidence,
    }


def analyze_job_intelligence(
    job: dict[str, Any],
    candidate: dict[str, Any] | None = None,
    search_config: dict[str, Any] | None = None,
    score_100: float = 0.0,
    comp_analysis: dict[str, Any] | None = None,
    archetype_aligned: bool = True,
) -> dict[str, Any]:
    """Compute complete Career-Ops intelligence dossier for a single job posting."""
    title = str(job.get("title") or "")
    desc = str(job.get("description") or "")
    url = str(job.get("application_url") or job.get("url") or "")
    source = str(job.get("source") or "")

    trust = evaluate_trust_signals(job)
    clarity = analyze_role_clarity(desc, title)
    legitimacy = evaluate_legitimacy(job, trust_info=trust, clarity_info=clarity)
    geo_auth = audit_geo_and_work_auth(job, candidate=candidate, search_config=search_config)
    two_pass = extract_two_pass_requirements(title, desc, candidate=candidate)
    target_country = (
        (search_config or {}).get("target_country")
        or (candidate or {}).get("target_country")
        or "India"
    )
    comp_rel = analyze_comp_reliability(job, comp_analysis=comp_analysis, target_country=target_country)
    band = classify_apply_band(
        score_100=score_100,
        legitimacy=legitimacy,
        two_pass_rows=two_pass,
        archetype_aligned=archetype_aligned,
        jd_status=str(job.get("jd_status") or "FULL_JD_AVAILABLE"),
    )

    return {
        **band,
        "trust_score": trust["trust_score"],
        "trust_level": trust["trust_level"],
        "trust_flags": trust["trust_flags"],
        "legitimacy_score": legitimacy["legitimacy_score"],
        "legitimacy_tier": legitimacy["legitimacy_tier"],
        "legitimacy_flags": legitimacy["legitimacy_flags"],
        "age_days": legitimacy["age_days"],
        "clarity_score": clarity["clarity_score"],
        "clarity_max": clarity["clarity_max"],
        "missing_clarity_dimensions": clarity["missing_dimensions"],
        "soft_verb_count": clarity["soft_verb_count"],
        "ask_before_you_commit": clarity["ask_before_you_commit"],
        "clarifying_questions": clarity["clarifying_questions"],
        "geo_mismatch": geo_auth["geo_mismatch"],
        "work_auth_status": geo_auth["work_auth_status"],
        "geo_auth_evidence": geo_auth["evidence"],
        "two_pass_requirements": two_pass,
        "company_type": comp_rel["company_type"],
        "comp_reliability": comp_rel["comp_reliability"],
        "comp_note": comp_rel["comp_note"],
        "hr_questions": comp_rel["hr_questions"],
        "ats_vendor": job.get("ats_vendor") or detect_ats_vendor(url, source),
        "via_channel": job.get("via_channel") or detect_via_channel(job),
        "repost_count": int(job.get("repost_count") or 0),
        "cross_listed_count": int(job.get("cross_listed_count") or 0),
    }
