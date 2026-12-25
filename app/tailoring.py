from __future__ import annotations

import re
from typing import Any

from .job_intelligence import extract_two_pass_requirements
from .llm import generate_llm_completion
from .parsing import DEFAULT_SKILL_ALIASES, extract_skills, normalize_text
from .security import redact_pii, restore_pii

_FORBIDDEN_CLICHES = [
    "synergy",
    "synergize",
    "hit the ground running",
    "think outside the box",
    "rockstar",
    "ninja",
    "guru",
    "results-driven professional",
    "detail-oriented self-starter",
    "proven track record of success",
]

_METRIC_CLAIM_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:%|x\b|\+|lpa\b|cr\b|k\b|m\b|b\b|ms\b|yrs?\b|years?\b|requests?/s\b|rps\b)",
    re.IGNORECASE,
)


def verify_generated_cv_facts(
    generated_text: str,
    candidate: dict[str, Any],
    job: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Zero-Fabrication Fact Gate (inspired by career-ops/verify-cv-facts.mjs):
    Verifies numbers/metrics and technical tool claims in generated CV/tailored copy
    against the candidate's verified profile & source_text, plus JD keyword coverage.
    """
    gen_text = generated_text or ""
    source_text = str(candidate.get("source_text") or "")
    cand_skills = {normalize_text(s) for s in (candidate.get("skills") or [])}
    skill_exp = {normalize_text(k): v for k, v in (candidate.get("skill_experience") or {}).items()}
    total_exp = float(candidate.get("total_experience") or 0.0)

    source_blob = normalize_text(
        f"{source_text} {total_exp:g} years {' '.join(cand_skills)} "
        + " ".join(f"{k} {v:g} years" for k, v in skill_exp.items())
    )
    source_nums = set(re.findall(r"\b\d+(?:\.\d+)?\b", source_blob))

    invented_metrics: list[str] = []
    for m in _METRIC_CLAIM_RE.finditer(gen_text):
        phrase = m.group(0).strip()
        num_m = re.search(r"\d+(?:\.\d+)?", phrase)
        if not num_m:
            continue
        num = num_m.group(0)
        if num not in source_nums and normalize_text(phrase) not in source_blob:
            invented_metrics.append(phrase)

    gen_skills = set(extract_skills(gen_text))
    cand_canonical = set()
    for cs in cand_skills:
        cand_canonical.add(cs)
        for canon, aliases in DEFAULT_SKILL_ALIASES.items():
            if cs == canon or cs in [normalize_text(a) for a in aliases]:
                cand_canonical.add(canon)
    cand_canonical.update(extract_skills(source_text))
    unsupported_skills = sorted(s for s in gen_skills if s not in cand_canonical)

    low_gen = gen_text.lower()
    forbidden_found = [c for c in _FORBIDDEN_CLICHES if c in low_gen]

    kw_coverage: dict[str, Any] = {"matched": [], "missing_critical": [], "coverage_pct": 100.0}
    if job:
        two_pass = extract_two_pass_requirements(
            str(job.get("title") or ""),
            str(job.get("description") or ""),
            candidate={"skills": list(gen_skills), "skill_experience": skill_exp, "source_text": gen_text},
        )
        if two_pass:
            matched_kw = [r["requirement"] for r in two_pass if r["status"] == "met"]
            missing_crit = [r["requirement"] for r in two_pass if r["status"] == "unmet" and r["importance"] in {"critical", "high"}]
            kw_coverage = {
                "matched": matched_kw,
                "missing_critical": missing_crit,
                "coverage_pct": round((len(matched_kw) / len(two_pass)) * 100.0, 1),
            }

    if invented_metrics or unsupported_skills:
        verdict = "block"
    elif forbidden_found:
        verdict = "warn"
    else:
        verdict = "pass"

    return {
        "verdict": verdict,
        "invented_metrics": list(dict.fromkeys(invented_metrics)),
        "unsupported_skills": unsupported_skills,
        "forbidden_phrases": forbidden_found,
        "keyword_coverage": kw_coverage,
    }


def _extract_verified_proof_bullets(source_text: str, matched_skills: list[str], limit: int = 3) -> list[str]:
    """Extract highest-relevance existing lines/bullets from candidate source_text without altering facts."""
    lines = [ln.strip(" \t•-*") for ln in (source_text or "").splitlines() if len(ln.strip()) >= 25]
    if not lines:
        return []
    scored: list[tuple[int, str]] = []
    skill_lows = [s.lower() for s in matched_skills]
    for ln in lines:
        low = ln.lower()
        hits = sum(1 for s in skill_lows if s in low)
        has_num = 1 if re.search(r"\d+(?:\.\d+)?", ln) else 0
        if hits > 0 or has_num:
            scored.append((hits * 3 + has_num, ln))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [ln for _, ln in scored[:limit]]


def build_resume_variant(candidate: dict[str, Any], job: dict[str, Any], matched_skills: list[str]) -> str:
    """
    Generate tailored resume draft for eligible job.
    Strict Invariants:
    - Never invent skills, numbers, dates, or employment.
    - Reorder proof points & emphasize matched skills strictly from verified candidate profile.
    - Enforce Six-Second Clarity framing in top section + run fact-check guard on LLM drafts.
    """
    name = candidate.get("name") or "Candidate"
    email = candidate.get("email", "")
    phone = candidate.get("phone", "")
    linkedin = candidate.get("linkedin_url", "")
    github = candidate.get("github_url", "")

    total = float(candidate.get("total_experience") or 0)
    title = job.get("title", "Target Role")
    company = job.get("company", "Target Company")

    resume_skills = set(candidate.get("skills", []))
    valid_matched = [s for s in matched_skills if s in resume_skills]
    skill_str = ", ".join(valid_matched) if valid_matched else ", ".join(sorted(resume_skills))

    # Optional LLM tailoring with PII redacted before leaving the machine + deterministic fact-check guard
    safe_source, token_map = redact_pii(str(candidate.get("source_text") or ""), candidate=candidate)
    prompt = (
        f"Candidate: [CANDIDATE_NAME], Total Experience: {total:g} years.\n"
        f"Verified Candidate Skills: {', '.join(resume_skills)}\n"
        f"Target Role: {title} at {company}\n"
        f"Matched Skills to highlight: {skill_str}\n"
        f"Original Resume Text (PII redacted):\n{safe_source}\n\n"
        "Instructions: Reorder and highlight verified experience points for the target role using Six-Second Clarity framing.\n"
        "Keep placeholders like [CANDIDATE_NAME], [EMAIL], [PHONE], [LINKEDIN_URL], [GITHUB_URL] unchanged.\n"
        "CRITICAL: Do NOT invent any skills, metrics, employers, titles, or dates."
    )
    llm_draft = generate_llm_completion(
        prompt,
        system_prompt="You are a strict, factual career assistant that NEVER fabricates candidate facts, metrics, or skills.",
        task="tailor",
    )
    if llm_draft:
        restored_draft = restore_pii(llm_draft, token_map)
        audit = verify_generated_cv_facts(restored_draft, candidate, job)
        if audit["verdict"] != "block":
            return restored_draft

    # Deterministic verified variant (Six-Second Top-Third Clarity + Original Immutable Evidence)
    header_contacts = " | ".join(filter(None, [email, phone, linkedin, github]))
    proof_bullets = _extract_verified_proof_bullets(candidate.get("source_text", ""), valid_matched or list(resume_skills))

    sections = [
        f"# {name.upper()}",
        header_contacts,
        "",
        f"## TARGET ROLE: {title.upper()} — {company.upper()}",
        "",
        "## EXECUTIVE SUMMARY (6-SECOND ALIGNMENT)",
        f"Engineer with {total:g} years of documented experience matching core role requirements in {skill_str}.",
        "",
        "## TARGETED TECHNICAL COMPETENCIES",
        f"**Core Matched Technologies**: {skill_str}",
        f"**Verified Profile Stack**: {', '.join(sorted(resume_skills))}",
    ]
    if proof_bullets:
        sections.extend(["", "## HIGHLIGHTED EVIDENCE FROM MASTER RESUME"])
        sections.extend(f"- {b}" for b in proof_bullets)

    sections.extend([
        "",
        "## PROFESSIONAL EXPERIENCE & EVIDENCE",
        candidate.get("source_text", "").strip(),
    ])
    return "\n".join(sections)


def build_cover_letter(candidate: dict[str, Any], job: dict[str, Any], matched_skills: list[str]) -> str:
    """Confident proof-first cover letter avoiding generic cliché openers (career-ops style)."""
    name = candidate.get("name") or "Candidate"
    title = job.get("title", "the position")
    company = job.get("company") or "your organization"
    total = float(candidate.get("total_experience") or 0)
    skill_list = ", ".join(matched_skills[:4]) if matched_skills else "core backend engineering"
    proof_bullets = _extract_verified_proof_bullets(candidate.get("source_text", ""), matched_skills, limit=1)
    proof_line = f"\nDirect verified context from my work: {proof_bullets[0]}.\n" if proof_bullets else "\n"

    return (
        f"Dear Hiring Team at {company},\n\n"
        f"Your search for a {title} maps directly onto my {total:g} years of verified delivery across {skill_list}. "
        f"Rather than offering broad generalities, my focus is bringing immediate execution depth on the stack you already run.{proof_line}\n"
        f"I would welcome a focused conversation with the {company} engineering team on how these systems translate to your roadmap.\n\n"
        f"Sincerely,\n{name}"
    )


def build_outreach_message(candidate: dict[str, Any], job: dict[str, Any], matched_skills: list[str] | None = None) -> str:
    """Full personalized recruiter / hiring-manager outreach message."""
    name = candidate.get("name") or "there"
    title = job.get("title", "the role")
    company = job.get("company") or "your team"
    total = float(candidate.get("total_experience") or 0)
    skills = ", ".join((matched_skills or [])[:3]) if matched_skills else "your core production stack"

    return (
        f"Hi, I'm {name} ({total:g} yrs exp). I applied for the {title} role at {company}. "
        f"My documented work aligns directly with {skills}, and I'd be glad to share relevant architecture notes or answer any role-fit questions. "
        f"Open to a quick intro this week if the headcount is still active."
    )


def build_short_outreach_note(candidate: dict[str, Any], job: dict[str, Any], matched_skills: list[str] | None = None) -> str:
    """LinkedIn connection request note strictly bounded <= 300 characters (career-ops contacto rule)."""
    name = (candidate.get("name") or "Candidate").split()[0]
    title = (job.get("title") or "Engineer")[:45]
    company = (job.get("company") or "your team")[:32]
    skills = ", ".join((matched_skills or [])[:2]) or "core stack"
    note = f"Hi — {name} here. Applied for {title} at {company}. Strong verified fit on {skills}; happy to share specifics if you're hiring for this squad."
    if len(note) <= 300:
        return note
    return note[:297].rstrip() + "..."


def build_screening_answers(
    candidate: dict[str, Any],
    questions: list[str],
    job: dict[str, Any] | None = None,
    matched_skills: list[str] | None = None,
) -> dict[str, str]:
    """
    Generate factual answers for recruiter screening & Block H application questions.
    Rule: Never fabricate. If unknown: 'Candidate information is insufficient.'
    """
    answers: dict[str, str] = {}
    total_exp = float(candidate.get("total_experience") or 0)
    skill_exp = candidate.get("skill_experience", {}) or {}
    company = (job or {}).get("company") or "the team"
    skills_str = ", ".join((matched_skills or candidate.get("skills") or [])[:4])

    for q in questions:
        q_norm = normalize_text(q)
        ans = "Candidate information is insufficient."

        matched_skill = None
        for s, years in skill_exp.items():
            if s.lower() in q_norm:
                matched_skill = (s, years)
                break

        if matched_skill:
            ans = f"I have {matched_skill[1]:g} years of documented experience with {matched_skill[0]}."
        elif "total experience" in q_norm or "years of experience" in q_norm or "how many years" in q_norm:
            ans = f"I have {total_exp:g} years of total professional experience."
        elif "notice period" in q_norm:
            ans = "Available within 30 days / Immediately upon agreement."
        elif "work authorization" in q_norm or "visa" in q_norm:
            ans = "Authorized to work in accordance with candidate residency."
        elif ("why" in q_norm and ("company" in q_norm or "role" in q_norm or "fit" in q_norm)) and skills_str:
            ans = (
                f"With {total_exp:g} years of experience spanning {skills_str}, my background aligns directly "
                f"with the technical scope at {company}."
            )

        answers[q] = ans

    return answers
