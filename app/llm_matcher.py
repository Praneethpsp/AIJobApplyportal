"""Evidence-backed semantic job matching powered by Gemini Free Tier + Ollama fallback.

Strict Screening Invariants:
- Runs ONLY after deterministic deduplication and Python hard gates (`evaluate_match`).
- NEVER modifies `eligible`, `matched_skills`, `experience`, `ctc`, `location`, or `dealbreakers`.
- NEVER treats an inferred skill as a resume-confirmed skill.
- Requires explicit resume and JD evidence snippets for every claimed fit point.
- Unclear requirements set `manual_review_needed=True` instead of silently passing.
"""

from __future__ import annotations

import re
from typing import Any

from .llm import LLMResult, generate_structured_llm
from .security import redact_pii, sanitize_job_description

_SEMANTIC_MATCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "semantic_fit_score": {"type": "number"},
        "recommendation": {"type": "string", "enum": ["strong_apply", "apply", "manual_review", "skip"]},
        "domain_alignment": {"type": "string"},
        "summary": {"type": "string"},
        "evidence_points": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "skill_or_requirement": {"type": "string"},
                    "resume_evidence": {"type": "string"},
                    "jd_evidence": {"type": "string"},
                },
                "required": ["skill_or_requirement", "resume_evidence", "jd_evidence"],
            },
        },
        "gaps_and_risks": {
            "type": "array",
            "items": {"type": "string"},
        },
        "unclear_requirements": {
            "type": "array",
            "items": {"type": "string"},
        },
        "manual_review_needed": {"type": "boolean"},
    },
    "required": [
        "semantic_fit_score",
        "recommendation",
        "domain_alignment",
        "summary",
        "evidence_points",
        "gaps_and_risks",
        "manual_review_needed",
    ],
}

_REQUIRED_KEYS = [
    "semantic_fit_score",
    "recommendation",
    "domain_alignment",
    "summary",
    "evidence_points",
    "gaps_and_risks",
    "manual_review_needed",
]


def _clamp_score(value: Any) -> float:
    try:
        return round(max(0.0, min(100.0, float(value))), 1)
    except (ValueError, TypeError):
        return 0.0


def _quote_grounded_in_text(quote: str, corpus: str) -> bool:
    """Deterministic overlap check confirming an AI-cited snippet is grounded in source text."""
    q_tokens = [t for t in re.findall(r"[a-z0-9+#.]{2,}", quote.lower()) if t not in {"the", "and", "with", "for", "from", "that", "this", "have", "has", "using", "into"}]
    if not q_tokens:
        return False
    c_low = corpus.lower()
    if quote.lower().strip() in c_low:
        return True
    c_tokens = set(re.findall(r"[a-z0-9+#.]{2,}", c_low))
    hits = sum(1 for t in q_tokens if t in c_tokens)
    return (hits / len(q_tokens)) >= 0.45


def analyze_semantic_match(
    candidate: dict[str, Any],
    job: dict[str, Any],
    deterministic_match: dict[str, Any] | None = None,
    *,
    deep: bool = False,
) -> dict[str, Any]:
    """
    Produce an evidence-grounded semantic match analysis for a job without overriding
    any deterministic gate decision. Uses Gemini Helium Free Tier (`HIGH`, or `XHIGH`
    when `deep=True`) and falls back to local Ollama (`qwen3.5:9b-q4_K_M`).
    Scrubs PII and sanitizes JD text for prompt injection before inference/caching.
    """
    det = deterministic_match or {}
    det_eligible = bool(det.get("eligible", False))
    det_matched = list(det.get("matched_skills") or [])
    det_missing = list(det.get("missing_skills") or [])
    det_reasons = list(det.get("reasons") or [])

    raw_resume_text = str(candidate.get("source_text") or "")[:4500]
    safe_resume_text, _ = redact_pii(raw_resume_text, candidate=candidate)
    cand_skills = ", ".join(candidate.get("skills") or [])
    cand_exp = candidate.get("total_experience", 0)

    raw_jd_text = str(job.get("description") or "")[:6500]
    cleaned_jd, guard_findings = sanitize_job_description(raw_jd_text)
    safe_jd_text, _ = redact_pii(cleaned_jd)
    title = str(job.get("title") or "Untitled Role")
    company = str(job.get("company") or "Unknown Company")
    location = str(job.get("location") or "")

    system_prompt = (
        "You are a strict, evidence-based technical recruiter auditing job fit for a candidate. "
        "NEVER invent skills, projects, metrics, employers, or experience not explicitly written in the resume. "
        "NEVER treat an inferred/adjacent skill as resume-confirmed. "
        "NEVER override deterministic eligibility rules. "
        "For every item in evidence_points, quote or closely ground BOTH resume_evidence AND jd_evidence. "
        "If requirements are vague or missing, list them in unclear_requirements and set manual_review_needed=true."
    )
    prompt = (
        f"CANDIDATE VERIFIED PROFILE (PII REDACTED)\n"
        f"- Total Experience: {cand_exp} years\n"
        f"- Resume-Confirmed Skills: {cand_skills}\n"
        f"- Resume Text:\n{safe_resume_text}\n\n"
        f"TARGET JOB\n"
        f"- Title: {title}\n"
        f"- Company: {company}\n"
        f"- Location: {location}\n"
        f"- Stated Salary: {job.get('salary') or 'Not disclosed'}\n"
        f"- Experience Text: {job.get('experience_text') or 'Not parsed'}\n"
        f"- Deterministic Gate Eligible: {det_eligible}\n"
        f"- Deterministic Matched Skills: {', '.join(det_matched) or 'None'}\n"
        f"- Deterministic Missing Skills: {', '.join(det_missing) or 'None'}\n"
        f"- Deterministic Gate Notes: {' | '.join(det_reasons[:6])}\n"
        f"- Job Description:\n{safe_jd_text}\n\n"
        "Return strict JSON matching the schema. semantic_fit_score is 0-100 reflecting true role/domain "
        "alignment (e.g. Java/Spring Boot backend, distributed systems, SQL Server, Kafka, payroll/workforce, AML, data conversion). "
        "Never recommend 'strong_apply' or 'apply' if Deterministic Gate Eligible is false—use 'manual_review' or 'skip'."
    )

    thinking = "xhigh" if deep else "high"
    res: LLMResult = generate_structured_llm(
        prompt,
        task="match",
        system_prompt=system_prompt,
        json_schema=_SEMANTIC_MATCH_SCHEMA,
        required_keys=_REQUIRED_KEYS,
        thinking_level=thinking,
        jd_text=f"{title}|{company}|{safe_jd_text}",
        profile_text=f"{cand_exp}|{cand_skills}|{safe_resume_text}",
    )

    if not res.ok or not res.data:
        return {
            "available": False,
            "error": res.error or "llm_unavailable",
            "provider": res.provider,
            "model": res.model,
            "deterministic_eligible": det_eligible,
            "analysis": None,
        }

    data = dict(res.data)
    data["semantic_fit_score"] = _clamp_score(data.get("semantic_fit_score"))
    rec = str(data.get("recommendation") or "manual_review").lower()
    # Enforce hard-gate authority: LLM can never promote a gate-failed job into apply/strong_apply
    if not det_eligible and rec in ("strong_apply", "apply"):
        rec = "manual_review" if data.get("manual_review_needed") else "skip"
        data["manual_review_needed"] = True if rec == "manual_review" else bool(data.get("manual_review_needed"))
    data["recommendation"] = rec
    data.setdefault("unclear_requirements", [])

    # Ground-check every evidence point deterministically against actual resume & JD text
    resume_corpus = f"{safe_resume_text} {cand_skills}"
    jd_corpus = f"{title} {company} {safe_jd_text}"
    cleaned_evidence = []
    for pt in data.get("evidence_points") or []:
        if not isinstance(pt, dict):
            continue
        r_ev = str(pt.get("resume_evidence") or "").strip()
        j_ev = str(pt.get("jd_evidence") or "").strip()
        req = str(pt.get("skill_or_requirement") or "").strip()
        if req and r_ev and j_ev:
            r_ok = _quote_grounded_in_text(r_ev, resume_corpus)
            j_ok = _quote_grounded_in_text(j_ev, jd_corpus)
            cleaned_evidence.append({
                "skill_or_requirement": req,
                "resume_evidence": r_ev,
                "jd_evidence": j_ev,
                "verified": bool(r_ok and j_ok),
            })
    data["evidence_points"] = cleaned_evidence
    if guard_findings.get("tampering_detected"):
        data["gaps_and_risks"] = [
            "PostingGuard flagged suspicious/prompt-injection content in this JD — verify manually before applying.",
            *list(data.get("gaps_and_risks") or []),
        ]

    return {
        "available": True,
        "provider": res.provider,
        "model": res.model,
        "thinking_level": res.thinking_level,
        "cached": res.cached,
        "fallback_used": res.fallback_used,
        "pii_redacted": True,
        "deterministic_eligible": det_eligible,
        "analysis": data,
    }


def enrich_matches_batch(
    candidate: dict[str, Any],
    items: list[dict[str, Any]],
    *,
    max_batch: int = 5,
    deep: bool = False,
) -> list[dict[str, Any]]:
    """Sequentially analyze a bounded batch (1..10) of jobs to protect M4 16 GB RAM and free-tier quota."""
    limit = max(1, min(10, int(max_batch)))
    results: list[dict[str, Any]] = []
    for item in items[:limit]:
        job_id = item.get("job_id") or item.get("id")
        analysis = analyze_semantic_match(candidate, item, deterministic_match=item, deep=deep)
        results.append({
            "job_id": job_id,
            "title": item.get("title"),
            "company": item.get("company"),
            **analysis,
        })
    return results
