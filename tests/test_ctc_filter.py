import pytest
from app.matching import evaluate_match
from app.salary_estimator import evaluate_ctc_gate, parse_stated_range
from app.sources.browser_assisted import browser_discovery
from app.sources.search_discovery import SearchDiscoverySource
from app.sources.base import SourceBlockedException
from app.database import init_db, save_search_config, get_search_config


@pytest.fixture(autouse=True)
def setup_db():
    init_db()


def sample_candidate():
    return {
        "id": 1,
        "name": "Jane Developer",
        "total_experience": 5.0,
        "skills": ["java", "spring boot", "aws", "microservices"],
        "skill_experience": {"java": 5.0, "spring boot": 4.0, "aws": 3.0},
        "target_locations": ["Remote", "Bangalore", "Hyderabad"],
        "min_salary": 20.0,
        "strict_ctc_filter": True,
    }


def test_parse_stated_range():
    assert parse_stated_range("₹18 - ₹28 Lakhs") == (18.0, 28.0, "Lakh")
    assert parse_stated_range("15 - 25 LPA") == (15.0, 25.0, "LPA")
    assert parse_stated_range("₹15,00,000 - ₹25,00,000") == (15.0, 25.0, "LPA")
    assert parse_stated_range("Invalid String") is None


def test_evaluate_ctc_gate_stated_pass():
    job = {
        "title": "Senior Java Engineer",
        "company": "Tech Corp",
        "description": "Looking for Java developer. Compensation: ₹22 - ₹35 Lakhs per annum. 5+ years exp.",
        "salary": "₹22 - ₹35 Lakhs",
    }
    passes, reason, comp = evaluate_ctc_gate(job, sample_candidate(), min_expected_lpa=20.0)
    assert passes is True
    assert "meets your expected minimum CTC" in reason
    assert comp["is_stated"] is True


def test_evaluate_ctc_gate_stated_fail():
    job = {
        "title": "Java Developer",
        "company": "Tech Corp",
        "description": "Looking for Java developer. Package: 8 - 14 LPA. 4+ years experience required.",
        "salary": "8 - 14 LPA",
    }
    passes, reason, comp = evaluate_ctc_gate(job, sample_candidate(), min_expected_lpa=20.0)
    assert passes is False
    assert "below your expected minimum CTC of 20 LPA" in reason
    assert comp["is_stated"] is True


def test_evaluate_ctc_gate_unstated_market_intelligence_pass():
    # Swiggy has verified benchmark of (24.0, 42.0, 32.0)
    job = {
        "title": "Backend Engineer",
        "company": "Swiggy",
        "description": "Swiggy is hiring a Backend Engineer with Java and AWS for our logistics team. Experience: 4-6 years.",
        "salary": "",
    }
    passes, reason, comp = evaluate_ctc_gate(job, sample_candidate(), min_expected_lpa=22.0)
    assert passes is True
    assert "meets your expected minimum CTC" in reason
    assert comp["expected_max_lakhs"] >= 22.0


def test_evaluate_ctc_gate_unstated_market_intelligence_fail():
    # TCS has verified benchmark of (6.5, 12.5, 8.5)
    job = {
        "title": "Software Engineer",
        "company": "TCS",
        "description": "TCS is hiring a Java developer with AWS knowledge. Required experience: 4-6 years.",
        "salary": "",
    }
    passes, reason, comp = evaluate_ctc_gate(job, sample_candidate(), min_expected_lpa=20.0)
    assert passes is False
    assert "below your expected minimum CTC of 20 LPA" in reason
    assert comp["expected_max_lakhs"] < 20.0


def test_evaluate_ctc_gate_unknown_company_not_sure_passes():
    # Unknown company with undisclosed salary should NOT be rejected
    # It must return passes=True, is_unsure=True, and label 'Not Sure (Undisclosed)'
    job = {
        "title": "Senior Backend Engineer",
        "company": "Stealth XYZ Ventures",
        "description": "Stealth XYZ Ventures is hiring a backend engineer. Tech stack: Java, AWS, Microservices.",
        "salary": "",
    }
    passes, reason, comp = evaluate_ctc_gate(job, sample_candidate(), min_expected_lpa=25.0)
    assert passes is True
    assert comp["is_unsure"] is True
    assert comp["is_verified"] is False
    assert comp["expected_range"] == "Not Sure (Undisclosed)"
    assert "CTC Not Disclosed" in reason
    assert "Retained for candidate review as 'Not Sure'" in reason


def test_evaluate_match_unknown_company_not_sure_passes_strict_ctc():
    candidate = sample_candidate()
    candidate["min_salary"] = 30.0  # High minimum salary
    job_unknown = {
        "title": "Senior Java AWS Engineer",
        "company": "Novelty Tech Innovations",
        "location": "Bangalore",
        "salary": "",
        "description": "Novelty Tech Innovations is hiring Java, Spring Boot, and AWS developers. Experience: 4-6 years.",
    }
    res = evaluate_match(candidate, job_unknown, min_salary=30.0, strict_ctc=True)
    assert res["eligible"] is True
    assert res["decision"] == "apply"
    assert any("CTC Not Disclosed" in r for r in res["reasons"])
    assert res["compensation_analysis"]["is_unsure"] is True
    assert res["compensation_analysis"]["expected_range"] == "Not Sure (Undisclosed)"


def test_evaluate_match_strict_ctc_rejection():
    candidate = sample_candidate()
    candidate["min_salary"] = 25.0  # expects 25 LPA
    job_underpaying = {
        "title": "Backend Developer",
        "company": "Tech Solutions",
        "location": "Bangalore",
        "salary": "12 - 16 LPA",
        "description": "We need Java, Spring Boot, and AWS. Experience: 4-6 years. Salary: 12 - 16 LPA.",
    }
    res = evaluate_match(candidate, job_underpaying, min_salary=25.0, strict_ctc=True)
    assert res["eligible"] is False
    assert res["decision"] == "ignore"
    assert any("CTC Gate Failed" in r for r in res["reasons"])


def test_evaluate_match_strict_ctc_success():
    candidate = sample_candidate()
    candidate["min_salary"] = 20.0
    job_good_package = {
        "title": "Lead Backend Engineer",
        "company": "Razorpay",
        "location": "Bangalore",
        "salary": "25 - 38 LPA",
        "description": "Razorpay is hiring for Java, Spring Boot, AWS microservices. Experience: 4-7 years. CTC: 25-38 LPA.",
    }
    res = evaluate_match(candidate, job_good_package, min_salary=20.0, strict_ctc=True)
    assert res["eligible"] is True
    assert res["decision"] == "apply"
    assert any("CTC Gate Passed" in r for r in res["reasons"])


def test_generate_search_urls_incorporates_ctc():
    config = {
        "target_roles": ["Backend Engineer"],
        "target_locations": ["Bangalore"],
        "min_salary": 25,
    }
    candidate = sample_candidate()
    urls = browser_discovery.generate_search_urls(config, candidate)

    assert "ctcFilter=25to100" in urls["naukri"]
    assert "25%20LPA" in urls["linkedin"]
    assert "+25+LPA" in urls["indeed"]
    assert "+25+LPA" in urls["google_jobs"]
    assert "25%20LPA" in urls["foundit"]


def test_search_discovery_dork_query_with_ctc():
    from app.sources.search_discovery import build_ats_discovery_queries

    config = {
        "target_roles": ["Java Developer"],
        "target_locations": ["Hyderabad"],
        "target_country": "India",
        "min_salary": 30,
        "strict_ctc_filter": True,
    }
    queries = build_ats_discovery_queries(config, max_queries=2)
    assert queries
    for q in queries:
        for forbidden in ("30", "lpa", "lakhs", "ctc"):
            assert forbidden not in q.lower()

    src = SearchDiscoverySource()
    with pytest.raises(SourceBlockedException, match="CONFIG_MISSING"):
        src.search(config)


def test_database_persistence_search_config_ctc():
    save_search_config({
        "target_roles": ["Python Engineer", "Backend"],
        "target_locations": ["Bangalore"],
        "min_salary": 28.5,
        "strict_ctc_filter": True,
    })
    loaded = get_search_config()
    assert loaded["min_salary"] == 28.5
    assert loaded["strict_ctc_filter"] == 1
