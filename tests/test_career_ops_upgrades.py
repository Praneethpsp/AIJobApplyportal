from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.analytics import calculate_funnel_analytics, calculate_outcome_calibration
from app.deduplication import compute_simhash, detect_cross_listings_and_reposts, simhash_similarity
from app.employer_confirm import confirm_at_employer, detect_ats_vendor, detect_via_channel, extract_origin_url
from app.interview import evaluate_mock_answer, generate_interview_prep
from app.job_intelligence import (
    analyze_comp_reliability,
    analyze_role_clarity,
    audit_geo_and_work_auth,
    evaluate_legitimacy,
    evaluate_trust_signals,
    extract_two_pass_requirements,
    matches_negative_filter,
)
from app.main import app
from app.matching import evaluate_match
from app.parsing import extract_employment_intervals, extract_experience_details, extract_experience_requirement
from app.security import PostingGuard
from app.sources.career_pages import CompanyCareerSource, _parse_ashby_compensation
from app.tailoring import build_short_outreach_note, verify_generated_cv_facts


def _base_candidate() -> dict:
    return {
        "id": 1,
        "name": "Praneeth Engineer",
        "email": "praneeth@example.com",
        "total_experience": 4.0,
        "skills": ["python", "fastapi", "postgresql", "docker"],
        "skill_experience": {"python": 4.0, "fastapi": 3.0, "postgresql": 4.0, "docker": 2.0},
        "target_roles": ["Backend Engineer", "Python Engineer"],
        "target_locations": ["Remote", "Bangalore"],
        "source_text": (
            "Praneeth Engineer - Backend Engineer (4 years experience).\n"
            "- Built FastAPI & Python microservices handling 500 req/s with PostgreSQL and Docker.\n"
            "- Reduced API p95 latency by 35% through indexing and query tuning (Jan 2022 - Present)."
        ),
    }


def test_section_aware_experience_ignores_preferred_and_company_history():
    jd = """
    About Us: Our company has been serving enterprise clients for over 20 years.
    We plan to double capacity over the next 3 years.

    Required Qualifications:
    - 3-5 years of hands-on experience in backend engineering with Python and FastAPI.

    Preferred Qualifications:
    - 8+ years of distributed architecture experience is a huge plus.
    """
    details = extract_experience_details(jd)
    req = details["effective"]
    assert req is not None
    assert details["source_section"] == "required"
    assert req.scope == "total"
    assert req.minimum == 3.0
    assert req.maximum == 5.0

    # Degree substitute picks lowest honest bar
    sub_jd = "Minimum: Bachelor's with 6+ years OR Master's with 3+ years of software experience."
    sub_req = extract_experience_requirement(sub_jd)
    assert sub_req is not None
    assert sub_req.minimum == 3.0


def test_dynamic_present_interval_does_not_hardcode_past_date():
    now = datetime.now(timezone.utc)
    expected_now = now.year + (now.month - 1) / 12.0
    intervals = extract_employment_intervals("Backend Dev | Jan 2023 - Present")
    assert len(intervals) >= 1
    assert abs(intervals[0][1] - expected_now) < 0.02


def test_posting_guard_catches_greek_homoglyphs_and_hidden_urls():
    # Greek Alpha 'Α' + Cyrillic mixed inside Latin token + deceptive href
    html_payload = (
        '<p>Python Role with FastAPI</p>'
        '<a href="https://evil-phish.example.com/steal">https://boards.greenhouse.io/trusted</a>'
        '<p>Apply to P\u03b1y\u043eron team.</p>'
    )
    cleaned, findings = PostingGuard.sanitize(html_payload, is_html=True)
    assert findings["tampering_detected"] is True
    assert findings["hidden_urls"] == ["https://evil-phish.example.com/steal"]
    assert len(findings["mixed_script_flags"]) >= 1
    assert "evil-phish" not in cleaned or findings["verdict"] == "tamper_detected"


def test_employer_confirm_resolves_origin_and_mock_boards():
    job_with_origin = {
        "title": "Backend Engineer",
        "company": "Razorpay",
        "source": "linkedin",
        "url": "https://www.linkedin.com/jobs/view/999999",
        "description": "Apply directly on https://boards.greenhouse.io/razorpay/jobs/123456 today.",
    }
    res = confirm_at_employer(job_with_origin)
    assert res["verdict"] == "found"
    assert res["match_type"] == "origin"
    assert res["ats_vendor"] == "Greenhouse"

    def fake_get(url: str):
        if "greenhouse.io/v1/boards/acme/jobs" in url:
            return 200, {
                "jobs": [
                    {"title": "Senior Python Backend Engineer", "absolute_url": "https://boards.greenhouse.io/acme/jobs/777"}
                ]
            }
        return 404, None

    res2 = confirm_at_employer(
        {
            "title": "Senior Python Backend Engineer",
            "company": "Acme Technologies Pvt Ltd",
            "source": "naukri",
            "url": "https://www.naukri.com/job-listings-12345",
            "description": "Python FastAPI role.",
        },
        http_get=fake_get,
    )
    assert res2["verdict"] == "found"
    assert res2["employer_url"] == "https://boards.greenhouse.io/acme/jobs/777"
    assert res2["ats_vendor"] == "Greenhouse"

    # Stale aggregator detection when board responds without the role
    res3 = confirm_at_employer(
        {
            "title": "Staff Rust Compiler Engineer",
            "company": "Acme Technologies",
            "source": "indeed",
            "url": "https://in.indeed.com/viewjob?jk=abc",
            "description": "Old mirror.",
        },
        http_get=fake_get,
    )
    assert res3["verdict"] == "board_without_role"
    assert res3["live_status"] == "stale_aggregator_suspect"
    assert detect_ats_vendor("https://acme.keka.com/careers/jobdetails/123") == "Keka"
    assert detect_via_channel({"application_url": "https://boards.greenhouse.io/stripe/jobs/1", "source": "company_careers"}) == "Direct Employer ATS"
    assert extract_origin_url("Apply at https://jobs.ashbyhq.com/linear/abc-123.") == "https://jobs.ashbyhq.com/linear/abc-123"


def test_ashby_compensation_parser_annualizes():
    ashby_job = {
        "compensation": {
            "compensationTiers": [
                {
                    "components": [
                        {"compensationType": "EquityPercentage", "summary": "0.1%"},
                        {"compensationType": "Salary", "interval": "1 MONTH", "minValue": 200000, "maxValue": 250000, "currencyCode": "INR"},
                    ]
                }
            ]
        }
    }
    sal = _parse_ashby_compensation(ashby_job)
    assert "INR" in sal and "2,400,000" in sal and "3,000,000" in sal
    src = CompanyCareerSource()
    assert src._title_matches_roles("Staff AI Engineer", ["software engineer"]) is True


def test_simhash_cross_listing_and_repost_detection():
    long_jd = (
        "About the Role: We are building high-throughput distributed financial ledger microservices using Python, FastAPI, "
        "PostgreSQL, Apache Kafka, Redis, and Kubernetes in Bangalore. You will own API reliability, CI/CD release "
        "pipelines, monitoring SLOs, distributed tracing, automated regression gates, schema migrations, and database "
        "performance tuning across multi-region active-active clusters. "
        "Responsibilities: Design and implement low-latency REST and gRPC services, partner closely with Product, "
        "Security, and Data Platform teams across bi-weekly sprints, participate in on-call rotations and RFC architecture "
        "reviews, mentor junior engineers through code reviews, and continuously reduce p95 tail latencies while "
        "maintaining 99.99% transactional ledger correctness and idempotent settlement guarantees. "
        "Requirements: 3 to 5 years of production backend engineering experience in Python and FastAPI, deep understanding "
        "of relational indexing in PostgreSQL, containerization with Docker, and strong troubleshooting methodology."
    )
    h1 = compute_simhash(long_jd)
    h2 = compute_simhash(long_jd.replace("Bangalore", "Bengaluru") + " Apply now.")
    assert h1 and h2
    assert simhash_similarity(h1, h2) >= 0.92

    now = datetime.now(timezone.utc)
    jobs = [
        {
            "id": 1,
            "title": "Senior Python Engineer",
            "company": "Stripe",
            "source": "company_careers",
            "url": "https://boards.greenhouse.io/stripe/jobs/101",
            "posted_at": (now - timedelta(days=20)).isoformat(),
            "description": long_jd,
        },
        {
            "id": 2,
            "title": "Senior Python Engineer",
            "company": "Stripe",
            "source": "company_careers",
            "url": "https://boards.greenhouse.io/stripe/jobs/102",
            "posted_at": (now - timedelta(days=1)).isoformat(),
            "description": long_jd,
        },
        {
            "id": 3,
            "title": "Python Backend Developer",
            "company": "Vague Staffing Consultancy",
            "source": "naukri",
            "url": "https://www.naukri.com/job-listings-999",
            "posted_at": now.isoformat(),
            "description": long_jd,
        },
    ]
    intel = detect_cross_listings_and_reposts(jobs)
    assert intel["1"]["is_chronic_repost"] is True
    assert intel["1"]["repost_count"] == 1
    assert intel["3"]["agency_mirror_risk"] is True
    assert intel["3"]["cross_listed_count"] >= 2


def test_job_intelligence_and_precision_gates():
    cand = _base_candidate()
    # Pre-gates: Negative filter (`word:`, `stem:`, `+`) & Dealbreaker & Age & Blacklist
    assert matches_negative_filter("Junior PHP & WordPress Developer", ["php + wordpress"]) is not None
    assert matches_negative_filter("Internal Platform Architect", ["word:intern"]) is None
    assert matches_negative_filter("Software Intern (Backend)", ["word:intern"]) == "word:intern"

    cfg = {
        "excluded_companies": ["BadAgency"],
        "excluded_keywords": ["word:intern", "php + wordpress"],
        "dealbreakers": ["training bond", "security deposit"],
        "max_posting_age_days": 30,
    }
    bad_job = {
        "title": "Backend Engineer",
        "company": "Acme Corp",
        "location": "Bangalore, India",
        "description": "Python FastAPI PostgreSQL. 3-5 years experience. Requires a 2-year training bond.",
        "posted_at": datetime.now(timezone.utc).isoformat(),
    }
    res_bad = evaluate_match(cand, bad_job, search_config=cfg)
    assert res_bad["eligible"] is False
    assert "Dealbreaker Gate Failed" in res_bad["reasons"][0]

    # Clarity + Trust + Legitimacy + Geo mismatch + Two-Pass on subtle tricky JD
    tricky_job = {
        "title": "Python FastAPI Engineer",
        "company": "Mystery Labs",
        "location": "Remote - India",
        "url": "https://bit.ly/3xFake",
        "posted_at": (datetime.now(timezone.utc) - timedelta(days=50)).isoformat(),
        "description": (
            "We leverage synergy and spearhead initiatives with FastAPI and Python across various teams. "
            "Must have 3-5 years experience in Python, FastAPI, Kubernetes, and Kafka. "
            "Note: US citizens only / no visa sponsorship."
        ),
    }
    trust = evaluate_trust_signals(tricky_job)
    assert trust["trust_score"] < 80
    clarity = analyze_role_clarity(tricky_job["description"], tricky_job["title"])
    assert clarity["ask_before_you_commit"] is True
    assert len(clarity["clarifying_questions"]) >= 2
    leg = evaluate_legitimacy(tricky_job, trust, clarity)
    assert leg["legitimacy_tier"] in {"Proceed with Caution", "Suspicious"}
    geo = audit_geo_and_work_auth(tricky_job, cand, {"target_country": "India"})
    assert geo["geo_mismatch"] is True
    assert geo["work_auth_status"] == "blocked"
    two_pass = extract_two_pass_requirements(tricky_job["title"], tricky_job["description"], cand)
    assert any(r["requirement"] == "python" and r["status"] == "met" for r in two_pass)
    assert any(r["requirement"] == "kafka" and r["status"] == "unmet" for r in two_pass)
    comp_rel = analyze_comp_reliability({"company": "Razorpay", "salary": "35 LPA including 15% variable & ESOPs", "description": "variable bonus"})
    assert comp_rel["comp_reliability"] == "High"
    assert "fixed in-hand" in comp_rel["comp_note"].lower()

    # High quality direct job scores cleanly in Apply >= 80 band
    good_job = {
        "title": "Backend Engineer - Python & FastAPI",
        "company": "Razorpay",
        "location": "Bangalore, India",
        "work_mode": "hybrid",
        "url": "https://boards.greenhouse.io/razorpay/jobs/555",
        "application_url": "https://boards.greenhouse.io/razorpay/jobs/555",
        "source": "company_careers",
        "posted_at": datetime.now(timezone.utc).isoformat(),
        "description": (
            "Reporting to VP Engineering, you will own end-to-end payment ledger microservices in Python, FastAPI, "
            "PostgreSQL, and Docker. Deliver low-latency APIs measured by <50ms p95 SLOs while partnering cross-functionally "
            "with Product and Security squads on bi-weekly CI/CD sprints. Required: 3-5 years of experience."
        ),
    }
    good_res = evaluate_match(cand, good_job, search_config={"work_modes": ["hybrid"], "target_locations": ["Bangalore"], "target_country": "India"})
    assert good_res["eligible"] is True
    assert good_res["score"] >= 80.0
    assert good_res["intelligence"]["apply_verdict"] in {"apply", "strong_apply"}
    assert good_res["intelligence"]["clarity_score"] >= 5


def test_tailoring_fact_gate_short_outreach_and_starr_interview():
    cand = _base_candidate()
    job = {
        "title": "Backend Engineer",
        "company": "Razorpay",
        "description": "3-5 years experience with Python, FastAPI, PostgreSQL, Docker, and Kubernetes.",
    }
    honest_cv = "Praneeth Engineer built FastAPI & Python microservices handling 500 req/s and cut latency by 35%."
    audit_ok = verify_generated_cv_facts(honest_cv, cand, job)
    assert audit_ok["verdict"] == "pass"

    fabricated_cv = honest_cv + " Scaled Rust engines by 99.9% saving $12M."
    audit_bad = verify_generated_cv_facts(fabricated_cv, cand, job)
    assert audit_bad["verdict"] == "block"
    assert len(audit_bad["invented_metrics"]) >= 1
    assert "rust" in audit_bad["unsupported_skills"]

    short_note = build_short_outreach_note(cand, job, ["python", "fastapi"])
    assert len(short_note) <= 300

    prep = generate_interview_prep(job, cand)
    assert all("reflection" in s for s in prep["star_answers"])
    eval_r = evaluate_mock_answer(
        "Tell me about latency",
        "When peak load hit our FastAPI service, I investigated slow SQL logs, indexed PostgreSQL queries, and reduced latency by 35%. My key takeaway was adding automated query-plan regression checks.",
    )
    assert eval_r["rubric_checks"]["reflection_and_learning"] is True


def test_analytics_calibration_vendor_yield_and_api_endpoints():
    # Build 12 decided applications across >=80 and <80 bands to test statistical separating verdict
    all_matches = []
    apps = []
    jobs = []
    for i in range(1, 7):
        jid = i
        jobs.append({"id": jid, "title": "Python Backend", "company": f"Co{i}", "url": f"https://boards.greenhouse.io/co{i}/jobs/{i}", "source": "company_careers"})
        all_matches.append({"job_id": jid, "eligible": 1, "score": 91.0, "missing_skills": ["kafka"], "source": "company_careers"})
        apps.append({"job_id": jid, "status": "interview_1" if i <= 5 else "rejected", "score_at_apply": 91.0, "source": "company_careers"})
    for i in range(7, 13):
        jid = i
        jobs.append({"id": jid, "title": "Java Dev", "company": f"WorkdayCo{i}", "url": f"https://wd5.myworkdayjobs.com/co{i}/job/{i}", "source": "linkedin"})
        all_matches.append({"job_id": jid, "eligible": 1, "score": 68.0, "missing_skills": ["java"], "source": "linkedin"})
        apps.append({"job_id": jid, "status": "rejected", "blocker_reason": "Wrong stack", "score_at_apply": 68.0, "source": "linkedin"})
    # Plus 2 in-flight pending apps excluded from decided_rate denominator
    apps.append({"job_id": 13, "status": "applied", "score_at_apply": 85.0, "source": "company_careers"})
    apps.append({"job_id": 14, "status": "recruiter_viewed", "score_at_apply": 85.0, "source": "company_careers"})

    cal = calculate_outcome_calibration(all_matches, apps)
    assert cal["decided_total"] == 12
    assert cal["in_flight_total"] == 2
    assert cal["verdict"] == "separating"
    assert cal["recommended_min_score"] >= 80.0

    funnel = calculate_funnel_analytics(jobs, all_matches, apps)
    assert any(v["vendor"] == "Workday" and v["monoculture_alert"] for v in funnel["vendor_analysis"])
    assert funnel["blocker_analysis"][0]["blocker"] == "Wrong stack"

    # End-to-end API contract verification
    with TestClient(app) as client:
        res_cand = client.post(
            "/api/candidate/resume",
            files={"file": ("cv.txt", b"Praneeth\nTotal experience: 4 years\nPython 4 years\nFastAPI 3 years\npraneeth@example.com", "text/plain")},
        )
        assert res_cand.status_code == 200
        cfg_res = client.post(
            "/api/search/config",
            json={
                "target_roles": ["Backend Engineer"],
                "target_locations": ["Remote", "Bangalore"],
                "excluded_keywords": ["word:intern"],
                "dealbreakers": ["bond"],
                "custom_portals": ["https://boards.greenhouse.io/razorpay"],
                "max_posting_age_days": 30,
            },
        )
        assert cfg_res.status_code == 200
        j_res = client.post(
            "/api/jobs",
            json={
                "title": "Backend Engineer - FastAPI",
                "company": "Razorpay",
                "location": "Bangalore, India",
                "url": "https://www.linkedin.com/jobs/view/777777",
                "source": "linkedin",
                "description": "3-5 years with Python and FastAPI. Apply also at https://boards.greenhouse.io/razorpay/jobs/444.",
            },
        )
        assert j_res.status_code == 200
        jid = j_res.json()["job_id"]
        client.post("/api/match/run?verify_availability=false")
        conf = client.post(f"/api/jobs/{jid}/confirm-employer")
        assert conf.status_code == 200
        assert conf.json()["verdict"] == "found"
        assert conf.json()["ats_vendor"] == "Greenhouse"

        tailor = client.get(f"/api/tailor/{jid}")
        assert tailor.status_code == 200
        assert tailor.json()["fact_check"]["verdict"] == "pass"
        assert len(tailor.json()["short_outreach"]) <= 300

        cal_ep = client.get("/api/analytics/calibration")
        assert cal_ep.status_code == 200
        assert "calibration" in cal_ep.json()
