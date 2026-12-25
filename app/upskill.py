from __future__ import annotations

import re
from typing import Any
from collections import Counter, defaultdict

# Curated knowledge base for common technical skill gaps
SKILL_KNOWLEDGE_BASE: dict[str, dict[str, Any]] = {
    "kubernetes": {
        "category": "Cloud & DevOps",
        "estimated_hours": "~25h",
        "study_direction": "Skip container basics if you already know Docker. Focus on Pod lifecycles, Deployments, Services, ConfigMaps, and Ingress routing before touching Helm.",
        "resources": [
            {"title": "Official Kubernetes Concepts Guide", "url": "https://kubernetes.io/docs/concepts/", "type": "Documentation"},
            {"title": "Kubernetes for Absolute Beginners – KodeKloud", "url": "https://kodekloud.com", "type": "Interactive Labs"},
            {"title": "The Kubernetes Book – Nigel Poulton", "url": "https://leanpub.com/the-kubernetes-book", "type": "Book"},
        ],
    },
    "docker": {
        "category": "Cloud & DevOps",
        "estimated_hours": "~12h",
        "study_direction": "Focus on multi-stage Dockerfiles, layer caching, volume mounts, Docker Compose service orchestration, and container security best practices.",
        "resources": [
            {"title": "Docker Getting Started Tutorial", "url": "https://docs.docker.com/get-started/", "type": "Documentation"},
            {"title": "Play with Docker Labs", "url": "https://labs.play-with-docker.com/", "type": "Interactive Labs"},
        ],
    },
    "aws": {
        "category": "Cloud & DevOps",
        "estimated_hours": "~35h",
        "study_direction": "Prioritize core compute and messaging: ECS/EKS, Lambda, SQS/SNS, S3, RDS, and IAM role trust relationships before studying peripheral services.",
        "resources": [
            {"title": "AWS Ramp-Up Guide: Developer", "url": "https://aws.amazon.com/training/ramp-up-guides/", "type": "Guide"},
            {"title": "Stephane Maarek AWS Solutions Architect Prep", "url": "https://www.udemy.com", "type": "Course"},
        ],
    },
    "kafka": {
        "category": "Event Streaming & Messaging",
        "estimated_hours": "~20h",
        "study_direction": "Understand distributed partition semantics, consumer group rebalancing, offset commits, idempotent producers, and schema registry integration.",
        "resources": [
            {"title": "Confluent Kafka Tutorials & Fundamentals", "url": "https://developer.confluent.io/learn-kafka/", "type": "Interactive Course"},
            {"title": "Kafka: The Definitive Guide (O'Reilly)", "url": "https://www.confluent.io/resources/kafka-the-definitive-guide/", "type": "Book"},
        ],
    },
    "system design": {
        "category": "Architecture",
        "estimated_hours": "~40h",
        "study_direction": "Practice designing distributed systems from requirements: back-of-the-envelope calculations, rate limiting, consistent hashing, caching strategies, and CAP theorem trade-offs.",
        "resources": [
            {"title": "System Design Primer (Donne Martin)", "url": "https://github.com/donnemartin/system-design-primer", "type": "Open Source Guide"},
            {"title": "Designing Data-Intensive Applications (Martin Kleppmann)", "url": "https://dataintensive.net/", "type": "Book"},
        ],
    },
    "redis": {
        "category": "Databases & Caching",
        "estimated_hours": "~10h",
        "study_direction": "Master in-memory data structures (Strings, Hashes, Sorted Sets), TTL expiration strategies, Redis pub/sub, distributed locking, and eviction policies.",
        "resources": [
            {"title": "Redis University Free Courses", "url": "https://university.redis.com/", "type": "Interactive Course"},
            {"title": "Redis Documentation", "url": "https://redis.io/docs/", "type": "Documentation"},
        ],
    },
    "graphql": {
        "category": "API & Frameworks",
        "estimated_hours": "~15h",
        "study_direction": "Learn schema design (types, queries, mutations), resolving the N+1 problem with DataLoader, federated schemas, and authentication/authorization patterns.",
        "resources": [
            {"title": "How to GraphQL – Fullstack Tutorial", "url": "https://www.howtographql.com/", "type": "Tutorial"},
            {"title": "Apollo GraphQL Docs", "url": "https://www.apollographql.com/docs/", "type": "Documentation"},
        ],
    },
    "terraform": {
        "category": "Cloud & DevOps",
        "estimated_hours": "~18h",
        "study_direction": "Focus on HCL syntax, state management (remote backend, locking with DynamoDB), modular reusable patterns, and terraform plan/apply lifecycle.",
        "resources": [
            {"title": "HashiCorp Learn Terraform", "url": "https://developer.hashicorp.com/terraform/tutorials", "type": "Tutorial"},
        ],
    },
    "python": {
        "category": "Languages",
        "estimated_hours": "~20h",
        "study_direction": "Leverage your existing OOP foundation (Java/C++): focus on Pythonic idioms (generators, list comprehensions, decorators, asyncio) and typing.",
        "resources": [
            {"title": "Official Python Documentation & Tutorial", "url": "https://docs.python.org/3/tutorial/", "type": "Documentation"},
            {"title": "Fluent Python by Luciano Ramalho", "url": "https://www.oreilly.com/library/view/fluent-python-2nd/9781492056348/", "type": "Book"},
        ],
    },
}


def calculate_skill_gap_heatmap(
    jobs: Any,
    candidate: Any = None,
    matches: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Analyzes all discovered jobs and matches to produce an aggregate skill gap heatmap.
    Weights gaps by role relevance and match score.
    Supports either (jobs, candidate) or (candidate, jobs) argument ordering.
    """
    if isinstance(jobs, dict) and isinstance(candidate, list):
        jobs, candidate = candidate, jobs

    jobs = jobs or []
    candidate_skills = set(s.lower() for s in (candidate.get("skills", []) if candidate else []))
    
    # Map job_id to match score
    match_score_map: dict[int, float] = {}
    if matches:
        for m in matches:
            jid = m.get("job_id")
            if jid:
                match_score_map[jid] = float(m.get("score", 50.0))

    frequency_counter: Counter[str] = Counter()
    weighted_counter: defaultdict[str, float] = defaultdict(float)
    jobs_per_skill: defaultdict[str, list[dict[str, str]]] = defaultdict(list)

    total_jobs = len(jobs)
    
    for job in jobs:
        jid = job.get("id")
        weight = match_score_map.get(jid, 50.0) / 100.0 if jid else 0.5
        # Enhance weight if job has application activity
        if job.get("application_status"):
            weight = max(weight, 0.9)

        # Missing skills on job card
        missing = job.get("missing_skills")
        if not missing and job.get("description"):
            # Check description for knowledge base skills not in candidate profile
            desc_lower = job.get("description", "").lower()
            missing = [k for k in SKILL_KNOWLEDGE_BASE.keys() if k in desc_lower and k not in candidate_skills]

        if missing:
            for skill in missing:
                s_clean = skill.strip().lower()
                if not s_clean or s_clean in candidate_skills:
                    continue
                frequency_counter[s_clean] += 1
                weighted_counter[s_clean] += weight
                jobs_per_skill[s_clean].append({
                    "company": job.get("company", ""),
                    "title": job.get("title", ""),
                })

    # Assemble heatmap records
    heatmap = []
    for skill, freq in frequency_counter.most_common(20):
        kb_entry = SKILL_KNOWLEDGE_BASE.get(skill, {
            "category": "Technical Skill",
            "estimated_hours": "~20h",
            "study_direction": f"Review official documentation and build a working mini-project with {skill.title()} to demonstrate production capability.",
            "resources": [
                {"title": f"Official {skill.title()} Documentation", "url": f"https://www.google.com/search?q={skill}+official+documentation", "type": "Documentation"},
            ],
        })

        w_score = round(weighted_counter[skill], 2)
        
        # Priority rules
        if freq >= 4 or w_score >= 3.0:
            priority = "Critical"
        elif freq >= 2 or w_score >= 1.5:
            priority = "High"
        elif freq >= 1:
            priority = "Medium"
        else:
            priority = "Low"

        demand_pct = round((freq / total_jobs) * 100, 1) if total_jobs else 0.0
        heatmap.append({
            "skill": skill.title() if len(skill) > 4 else skill.upper(),
            "category": kb_entry["category"],
            "frequency": freq,
            "demand_percentage": demand_pct,
            "weighted_score": w_score,
            "priority": priority,
            "estimated_hours": kb_entry["estimated_hours"],
            "study_direction": kb_entry["study_direction"],
            "resources": kb_entry["resources"],
            "recommended_resources": kb_entry["resources"],
            "sample_jobs": jobs_per_skill[skill][:3],
        })

    # Sort primarily by priority order then weighted score
    priority_order = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
    heatmap.sort(key=lambda x: (priority_order.get(x["priority"], 9), -x["weighted_score"]))

    priority_breakdown = {
        "Critical": sum(1 for h in heatmap if h["priority"] == "Critical"),
        "High": sum(1 for h in heatmap if h["priority"] == "High"),
        "Medium": sum(1 for h in heatmap if h["priority"] == "Medium"),
        "Low": sum(1 for h in heatmap if h["priority"] == "Low"),
    }

    summary = (
        f"Analyzed {total_jobs} jobs across the target market. Identified {len(heatmap)} distinct skill gaps. "
        f"{priority_breakdown['Critical']} critical gaps are recurring in high-scoring roles."
    )

    return {
        "total_jobs_analyzed": total_jobs,
        "total_gaps_identified": len(heatmap),
        "candidate_skills": list(candidate_skills),
        "heatmap": heatmap,
        "skill_gaps": heatmap,
        "summary": summary,
        "priority_breakdown": priority_breakdown,
    }


def generate_learning_roadmap(
    selected_skills: Any,
    candidate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Generates a 4-week structured milestone roadmap for selected skills.
    Accepts list of skill strings or heatmap dictionary.
    """
    cand_name = candidate.get("name", "Engineer") if candidate else "Engineer"
    if isinstance(selected_skills, dict):
        heatmap_list = selected_skills.get("heatmap") or selected_skills.get("skill_gaps") or []
        skills = [item.get("skill") for item in heatmap_list if isinstance(item, dict) and item.get("skill")]
    elif isinstance(selected_skills, (list, tuple, set)):
        skills = [s.strip() for s in selected_skills if isinstance(s, str) and s.strip()]
    else:
        skills = []

    if not skills:
        skills = ["Kubernetes", "AWS", "System Design"]

    weeks = [
        {
            "week": 1,
            "title": f"Foundational Mastery: {skills[0]}",
            "focus_area": f"Foundational Mastery: {skills[0]}",
            "hours": "15–20h",
            "weekly_hours": "15–20h",
            "goals": [
                f"Read official conceptual architecture and core components for {skills[0]}",
                f"Complete hands-on sandbox exercises / CLI tutorials",
                f"Identify integration points with existing candidate stack",
            ],
            "learning_goals": [
                f"Read official conceptual architecture and core components for {skills[0]}",
                f"Complete hands-on sandbox exercises / CLI tutorials",
                f"Identify integration points with existing candidate stack",
            ],
            "deliverable": f"Working sandbox environment deploying a microservice with {skills[0]}",
            "hands_on_deliverable": f"Working sandbox environment deploying a microservice with {skills[0]}",
        },
        {
            "week": 2,
            "title": f"Intermediate Integration: {skills[1] if len(skills) > 1 else 'Advanced Patterns'}",
            "focus_area": f"Intermediate Integration: {skills[1] if len(skills) > 1 else 'Advanced Patterns'}",
            "hours": "15–20h",
            "weekly_hours": "15–20h",
            "goals": [
                f"Study production error scenarios, observability, and scaling for {skills[1] if len(skills) > 1 else skills[0]}",
                "Implement automated CI/CD pipeline deployment",
                "Integrate metrics/alerting dashboards",
            ],
            "learning_goals": [
                f"Study production error scenarios, observability, and scaling for {skills[1] if len(skills) > 1 else skills[0]}",
                "Implement automated CI/CD pipeline deployment",
                "Integrate metrics/alerting dashboards",
            ],
            "deliverable": "Containerized service with automated testing and deployment manifests",
            "hands_on_deliverable": "Containerized service with automated testing and deployment manifests",
        },
        {
            "week": 3,
            "title": f"Advanced Architecture & Concurrency",
            "focus_area": "Advanced Architecture & Concurrency",
            "hours": "15h",
            "weekly_hours": "15h",
            "goals": [
                "Dive into high-throughput trade-offs, caching, and database partitioning",
                "Mock system design interviews focusing on scaling bottlenecks",
                "Draft STAR interview stories highlighting this architectural knowledge",
            ],
            "learning_goals": [
                "Dive into high-throughput trade-offs, caching, and database partitioning",
                "Mock system design interviews focusing on scaling bottlenecks",
                "Draft STAR interview stories highlighting this architectural knowledge",
            ],
            "deliverable": "Architecture design document covering SLA, scaling, and failure recovery",
            "hands_on_deliverable": "Architecture design document covering SLA, scaling, and failure recovery",
        },
        {
            "week": 4,
            "title": "Portfolio Capstone & Interview Synthesis",
            "focus_area": "Portfolio Capstone & Interview Synthesis",
            "hours": "10h",
            "weekly_hours": "10h",
            "goals": [
                "Publish a clean, documented GitHub repository featuring the completed architecture",
                "Update resume profile statement and technical skills section with verified competencies",
                "Re-run candidate matching against target job market",
            ],
            "learning_goals": [
                "Publish a clean, documented GitHub repository featuring the completed architecture",
                "Update resume profile statement and technical skills section with verified competencies",
                "Re-run candidate matching against target job market",
            ],
            "deliverable": "Public GitHub showcase repository + updated tailored resume variant",
            "hands_on_deliverable": "Public GitHub showcase repository + updated tailored resume variant",
        },
    ]

    return {
        "candidate_name": cand_name,
        "target_skills": skills,
        "total_duration": "4 Weeks (~60 Hours)",
        "total_estimated_hours": 60,
        "roadmap_milestones": weeks,
        "milestones": weeks,
    }
