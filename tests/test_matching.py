from app.matching import evaluate_match


def sample_candidate():
    return {
        "id": 1,
        "name": "Alex Candidate",
        "total_experience": 4.0,
        "skills": ["java", "spring boot", "aws"],
        "skill_experience": {"java": 4.0, "spring boot": 3.0, "aws": 2.0},
        "target_locations": ["Remote", "Hyderabad"],
        "source_text": "Experienced software engineer with Java, Spring Boot, and AWS.",
    }


def test_rule_1_exact_skill_match():
    candidate = sample_candidate()
    job = {"description": "Looking for a software engineer with Java and 3-5 years experience."}
    result = evaluate_match(candidate, job)
    assert result["eligible"] is True
    assert "java" in result["matched_skills"]


def test_rule_2_alias_skill_match():
    candidate = sample_candidate()
    job = {"description": "Backend role requiring SpringBoot and Amazon Web Services. Experience: 3-5 years."}
    result = evaluate_match(candidate, job)
    assert result["eligible"] is True
    assert "spring boot" in result["matched_skills"]
    assert "aws" in result["matched_skills"]


def test_rule_3_zero_skill_match_means_ignore():
    candidate = sample_candidate()
    job = {"description": "Requires Python, Django, and PostgreSQL. 3-5 years experience."}
    result = evaluate_match(candidate, job)
    assert result["eligible"] is False
    assert result["decision"] == "ignore"
    assert "No skill explicitly present" in result["reasons"][0]


def test_rule_4_one_skill_match_passes_skill_gate():
    candidate = sample_candidate()
    job = {"description": "Requires Python and Java with 3-5 years experience."}
    result = evaluate_match(candidate, job)
    assert result["eligible"] is True
    assert "java" in result["matched_skills"]


def test_rule_5_candidate_within_range_passes():
    candidate = sample_candidate()
    job = {"description": "3-5 years experience in Java."}
    result = evaluate_match(candidate, job)
    assert result["eligible"] is True


def test_rule_6_candidate_below_range_fails():
    candidate = sample_candidate()
    job = {"description": "5-8 years experience in Java."}
    result = evaluate_match(candidate, job)
    assert result["eligible"] is False
    assert "below" in result["reasons"][0]


def test_rule_7_candidate_above_range_fails():
    candidate = sample_candidate()  # 4 years
    job = {"description": "1-3 years experience in Java."}
    result = evaluate_match(candidate, job)
    assert result["eligible"] is False
    assert "above" in result["reasons"][0]


def test_rule_8_skill_specific_experience_passes():
    candidate = sample_candidate()  # Spring Boot = 3 years
    job = {"description": "2-4 years of Spring Boot experience."}
    result = evaluate_match(candidate, job)
    assert result["eligible"] is True


def test_rule_9_skill_specific_experience_does_not_fallback_to_total():
    candidate = sample_candidate()  # Total = 4 years, Spring Boot = 3 years
    job = {"description": "4-6 years of Spring Boot experience."}
    result = evaluate_match(candidate, job)
    assert result["eligible"] is False
    assert "spring boot" in result["reasons"][0].lower()


def test_rule_10_missing_numeric_experience_fails_when_required():
    candidate = sample_candidate()
    job = {"description": "Software engineer with solid Java background."}
    result = evaluate_match(candidate, job, require_experience=True)
    assert result["eligible"] is False
    assert "experience" in result["reasons"][0].lower()


def test_rule_11_plus_experience_requirement():
    candidate = sample_candidate()  # 4 years total, AWS = 2 years
    job = {"description": "AWS with 2+ years of experience."}
    result = evaluate_match(candidate, job)
    assert result["eligible"] is True


def test_rule_12_exact_boundary_minimum():
    candidate = sample_candidate()  # 4 years
    job = {"description": "4-6 years experience with Java."}
    result = evaluate_match(candidate, job)
    assert result["eligible"] is True


def test_rule_13_exact_boundary_maximum():
    candidate = sample_candidate()  # 4 years
    job = {"description": "2-4 years experience with Java."}
    result = evaluate_match(candidate, job)
    assert result["eligible"] is True


def test_rule_14_ranking_occurs_only_after_eligibility():
    candidate = sample_candidate()
    ignored_job = {"description": "Python developer with 5-8 years experience."}
    eligible_job = {"description": "Java developer with 3-5 years experience."}
    
    res_ign = evaluate_match(candidate, ignored_job)
    res_elig = evaluate_match(candidate, eligible_job)
    
    assert res_ign["eligible"] is False
    assert res_ign["score"] == 0.0
    assert res_elig["eligible"] is True
    assert res_elig["score"] > 0.0


def test_user_experience_range_filtering_scenarios():
    """
    Verify exact user requirement:
    Candidate with 4 years experience:
    - 3-8 years: YES (eligible)
    - 5+ years: NO (failed)
    - 8-10 years: NO (failed)
    - less than 5 years: YES (eligible)
    """
    candidate = {
        "id": 1,
        "name": "User 4 Yrs",
        "total_experience": 4.0,
        "skills": ["python"],
        "target_locations": ["Remote"],
    }

    # 1. 3-8 years -> YES
    job_3_8 = {
        "description": "Looking for a Python Developer. Experience: 3-8 years.",
        "experience_text": "3-8 years",
        "location": "Remote",
    }
    res_3_8 = evaluate_match(candidate, job_3_8, require_experience=True)
    assert res_3_8["eligible"] is True, f"Expected 3-8 to pass for 4 yrs candidate: {res_3_8['reasons']}"
    assert "3-8" in res_3_8["reasons"][1]

    # 2. 5+ years -> NO
    job_5_plus = {
        "description": "Python Architect role. Requires 5+ years of experience.",
        "experience_text": "5+ years",
        "location": "Remote",
    }
    res_5_plus = evaluate_match(candidate, job_5_plus, require_experience=True)
    assert res_5_plus["eligible"] is False, f"Expected 5+ to fail for 4 yrs candidate: {res_5_plus['reasons']}"
    assert "below the required minimum of 5" in res_5_plus["reasons"][0]

    # 3. 8-10 years -> NO
    job_8_10 = {
        "description": "Senior Lead Python Engineer. 8-10 years experience required.",
        "experience_text": "8-10 years",
        "location": "Remote",
    }
    res_8_10 = evaluate_match(candidate, job_8_10, require_experience=True)
    assert res_8_10["eligible"] is False, f"Expected 8-10 to fail for 4 yrs candidate: {res_8_10['reasons']}"
    assert "below the required minimum of 8" in res_8_10["reasons"][0]

    # 4. less than 5 years -> YES
    job_less_than_5 = {
        "description": "Python Software Engineer. Experience: less than 5 years required.",
        "experience_text": "less than 5 years",
        "location": "Remote",
    }
    res_less_5 = evaluate_match(candidate, job_less_than_5, require_experience=True)
    assert res_less_5["eligible"] is True, f"Expected less than 5 to pass for 4 yrs candidate: {res_less_5['reasons']}"
    assert "0-5" in res_less_5["reasons"][1]

    # Extra: Candidate with 6 years against "less than 5 years" should FAIL
    cand_6_yrs = {**candidate, "total_experience": 6.0}
    res_6_against_less_5 = evaluate_match(cand_6_yrs, job_less_than_5, require_experience=True)
    assert res_6_against_less_5["eligible"] is False
    assert "above the maximum of 5" in res_6_against_less_5["reasons"][0]

