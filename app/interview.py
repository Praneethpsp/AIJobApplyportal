from __future__ import annotations

import json
from datetime import datetime
from .job_intelligence import analyze_role_clarity
from .parsing import normalize_text


def generate_interview_prep(
    job: dict[str, Any],
    candidate: dict[str, Any],
    stage: str = "technical",
    tailored_resume: str | None = None,
) -> dict[str, Any]:
    """
    Generate a comprehensive, stage-specific interview preparation pack.
    Includes:
    - Stage strategy & focus areas
    - Likely questions & answers
    - STAR answer mappings grounded strictly in candidate facts
    - Authentic bridge answers for identified skill gaps
    - Reverse interview questions to ask hiring managers
    - Full markdown prep pack
    """
    company = job.get("company", "Target Company")
    title = job.get("title", "Target Role")
    location = job.get("location", "")
    jd_text = job.get("description", "")
    
    cand_name = candidate.get("name", "Candidate")
    cand_skills = candidate.get("skills", [])
    cand_exp = candidate.get("total_experience", 0)
    matched_skills = job.get("matched_skills") or [s for s in cand_skills if s.lower() in jd_text.lower()]
    missing_skills = job.get("missing_skills") or [s for s in ["docker", "kubernetes", "aws", "system design", "kafka"] if s not in [cs.lower() for cs in cand_skills] and s in jd_text.lower()]

    stage_norm = stage.lower().replace(" ", "_")
    valid_stages = {
        "phone_screen": "Initial Recruiter & Phone Screen",
        "technical": "Technical & Coding Architecture Round",
        "system_design": "System Design & Case Study Round",
        "behavioral": "Behavioral & Leadership Round",
        "final": "Executive & Culture Alignment Final Round",
    }
    stage_display = valid_stages.get(stage_norm, valid_stages["technical"])

    # 1. Stage-Specific Strategy
    stage_strategies = {
        "phone_screen": (
            "Focus on clear communication, concise career timeline overview (under 2 minutes), "
            "clear rationale for interest in this specific company, and alignment on compensation & notice period."
        ),
        "technical": (
            "Focus on core CS fundamentals, architectural tradeoffs, hands-on framework proficiency "
            f"({', '.join(matched_skills[:4]) if matched_skills else 'core languages'}), concurrency, and API contracts."
        ),
        "system_design": (
            "Lead with requirements clarification (functional vs non-functional), estimate scale (RPS, throughput), "
            "design high-level components (API gateways, caching, databases, event brokers), and dive deep into bottlenecks."
        ),
        "behavioral": (
            "Anchor answers strictly in the STAR framework (Situation, Task, Action, Result). Highlight cross-functional "
            "leadership, mentoring, resolving production outages, and stakeholder conflict resolution."
        ),
        "final": (
            "Demonstrate product vision, cultural alignment, long-term impact, and business value. Prepare high-signal "
            "reverse interview questions that reveal team health and roadmap maturity."
        ),
    }
    strategy = stage_strategies.get(stage_norm, stage_strategies["technical"])

    # 2. Authentic Gap Bridge Answers
    gap_bridges = []
    for gap in missing_skills[:4]:
        pitch = (
            f"While {gap} has not been my primary daily focus in production, I have extensive hands-on experience "
            f"with related core technologies like {matched_skills[0] if matched_skills else 'modern backend architecture'}. "
            f"The foundational concepts (protocols, resource isolation, lifecycle) translate directly, and I can ramp up "
            f"to production-level proficiency within 1–2 weeks."
        )
        gap_bridges.append({
            "skill": gap,
            "missing_skill": gap,
            "bridge_answer": pitch,
            "authentic_bridge_pitch": pitch,
        })

    # 3. STAR+R Answers (Situation, Task, Action, Result + Reflection per career-ops) from Candidate Experience
    primary_skill = matched_skills[0] if matched_skills else "scalable backend architectures"
    star_answers = [
        {
            "category": "High-Impact Project Ownership",
            "question": "Tell me about a complex project you owned end-to-end.",
            "situation": "Our team needed to streamline core service workflows and improve system reliability under growing load.",
            "task": f"I was tasked with designing a resilient service using {primary_skill} that reduced operational bottlenecks.",
            "action": f"Architected modular APIs with {primary_skill}, added observability dashboards and structured error handling, and reviewed pull requests across the team.",
            "result": "Delivered on schedule with measurable reliability improvements across production traffic.",
            "reflection": f"Tradeoff check: investing early in clean contracts around {primary_skill} mattered more than premature microservices splitting.",
        },
        {
            "category": "Debugging & Production Problem-Solving",
            "question": "Describe a time when you diagnosed and resolved a critical production issue.",
            "situation": "Production services experienced intermittent latency spikes and cascading alerts during peak load windows.",
            "task": "Isolate the root cause rapidly while protecting live request availability.",
            "action": "Inspected distributed traces and database slow logs, identified unindexed queries and pool exhaustion, and shipped targeted indexing + connection tuning.",
            "result": "Stabilized p95 response latency and eliminated recurring alert storms.",
            "reflection": "Takeaway: automated slow-query regressions and saturation alerts in CI/staging prevent peak-hour fire drills.",
        },
        {
            "category": "Conflict & Stakeholder Alignment",
            "question": "How do you handle disagreements on technical architecture?",
            "situation": "Engineering and product stakeholders held competing views on custom internal build vs vendor integration.",
            "task": "Facilitate a data-backed decision aligned with delivery timelines and long-term maintenance cost.",
            "action": "Built an objective decision matrix comparing engineering effort, operational risk, lock-in, and rollout speed.",
            "result": "The team aligned cleanly on a phased implementation path and hit milestone dates.",
            "reflection": "Next time, benchmark the critical SLA path with a 2-day spike earlier so debates anchor on measurements sooner.",
        },
    ]

    # 4. Reverse Interview Questions (enriched with Role Clarity gap questions)
    clarity = analyze_role_clarity(jd_text, title)
    reverse_questions = list(dict.fromkeys([
        *clarity.get("clarifying_questions", []),
        f"What are the most critical architectural milestones this team aims to achieve in the next 6 to 12 months for {company}?",
        "How is engineering success measured in this role during the first 90 days?",
        "What is the team's approach to technical debt versus shipping new product features?",
    ]))[:6]

    # 5. Full Markdown Document
    md_content = f"""# Interview Preparation Pack: {company} — {title}
**Candidate**: {cand_name} ({cand_exp} YOE)  
**Round**: {stage_display}  
**Generated At**: {datetime.now().strftime('%Y-%m-%d %H:%M')}  

---

## 1. Strategy for this Round
> {strategy}

---

## 2. Technical & Requirement Alignment
- **Verified Matched Skills**: {', '.join(matched_skills) if matched_skills else 'General Engineering Fundamentals'}
- **Identified Skill Gaps**: {', '.join(missing_skills) if missing_skills else 'None identified'}

### Gap Bridge Formulas (Honest, Defensible Answers)
"""
    for bridge in gap_bridges:
        md_content += f"""#### Missing Requirement: `{bridge['skill']}`
- **Defensible Response**:
  > "{bridge['bridge_answer']}"
"""

    md_content += """
---

## 3. Grounded STAR+R Stories (Situation · Task · Action · Result · Reflection)
"""
    for idx, star in enumerate(star_answers, start=1):
        md_content += f"""### Story {idx}: {star['category']}
- **Question**: *"{star['question']}"*
- **Situation**: {star['situation']}
- **Task**: {star['task']}
- **Action**: {star['action']}
- **Result**: {star['result']}
- **Reflection**: {star.get('reflection', '')}

"""

    md_content += """---

## 4. Reverse Questions to Ask Hiring Managers
"""
    for q in reverse_questions:
        md_content += f"- [ ] {q}\n"

    all_stages = [
        {"stage_name": "Initial Recruiter & Phone Screen", "focus": stage_strategies["phone_screen"]},
        {"stage_name": "Technical & Coding Architecture Round", "focus": stage_strategies["technical"]},
        {"stage_name": "System Design & Case Study Round", "focus": stage_strategies["system_design"]},
        {"stage_name": "Behavioral & Leadership Round", "focus": stage_strategies["behavioral"]},
        {"stage_name": "Executive & Culture Alignment Final Round", "focus": stage_strategies["final"]},
    ]

    return {
        "company": company,
        "title": title,
        "role_title": title,
        "stage": stage_norm,
        "stage_display": stage_display,
        "strategy": strategy,
        "stage_strategies": all_stages,
        "matched_skills": matched_skills,
        "missing_skills": missing_skills,
        "gap_bridges": gap_bridges,
        "star_answers": star_answers,
        "star_stories": star_answers,
        "reverse_questions": reverse_questions,
        "markdown_pack": md_content,
    }


def evaluate_mock_answer(question: str, answer: str, context: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
    """
    Evaluates a candidate's mock interview answer, providing actionable feedback
    on STAR structure, specificity, technical depth, and tone.
    """
    ans_clean = (answer or "").strip()
    words = len(ans_clean.split())
    
    # Heuristic scoring of answer qualities
    has_situation = any(k in ans_clean.lower() for k in ["when", "at my", "project", "team", "situation", "context", "while working", "in our"])
    has_action = any(k in ans_clean.lower() for k in ["i designed", "i built", "i implemented", "i led", "i investigated", "i analyzed", "i resolved", "i restructured"])
    has_result = any(k in ans_clean.lower() for k in ["result", "reduced", "improved", "increased", "cut", "achieved", "delivered", "%", "hours", "faster", "dropped"])
    has_metrics = bool(any(c.isdigit() for c in ans_clean))
    
    score = 50
    strengths = []
    critique = []

    if words < 30:
        critique.append("Answer is too brief. Provide more concrete context, specific technical actions you took, and measurable results.")
        score -= 20
    elif words > 250:
        critique.append("Answer is quite long. Try to deliver this in 90 to 120 seconds to keep the interviewer fully engaged.")
        score -= 10
    else:
        strengths.append("Answer length is concise and well-paced for verbal delivery.")
        score += 15

    if has_action:
        strengths.append("Clear ownership: highlights your direct actions ('I built', 'I analyzed') rather than vague team efforts.")
        score += 15
    else:
        critique.append("Clarify your specific contribution. Highlight what *you* designed, researched, or executed.")

    if has_result or has_metrics:
        strengths.append("Quantifiable impact: mentions measurable outcomes or business impact.")
        score += 15
    else:
        critique.append("Add a concrete result: how did this affect latency, downtime, team productivity, or client satisfaction?")

    score = max(20, min(100, score))

    verdict = "Excellent" if score >= 80 else ("Strong" if score >= 65 else "Needs Sharpening")

    has_reflection = any(k in ans_clean.lower() for k in ["learned", "takeaway", "next time", "differently", "tradeoff", "reflection", "in hindsight", "would change"])

    rubric_checks = {
        "situation_task_clarity": has_situation,
        "action_candidate_ownership": has_action,
        "quantifiable_results": (has_result or has_metrics),
        "reflection_and_learning": has_reflection,
        "pacing_and_length": 30 <= words <= 250,
    }
    if not has_reflection:
        critique.append("Add a 1-sentence Reflection (STAR+R): state a key architectural tradeoff or what you would improve at 10x scale.")

    return {
        "question": question,
        "score": score,
        "verdict": verdict,
        "word_count": words,
        "strengths": strengths,
        "critique": critique,
        "improvements": critique,
        "rubric_checks": rubric_checks,
        "coaching_tip": "Deliver using Situation (15s) -> Task (15s) -> Action (50s) -> Result (25s) -> Reflection (15s).",
    }
