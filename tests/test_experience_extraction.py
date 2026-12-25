from datetime import datetime, timezone

from app.parsing import (
    extract_total_experience,
    extract_employment_intervals,
    calculate_merged_intervals_years,
    extract_skills,
    extract_skill_experience,
    extract_contact_info,
    extract_education,
    build_candidate_profile,
)


def test_experience_from_employment_date_ranges():
    # Resume with multiple jobs and month-year format
    resume_text = """
    John Doe
    Software Engineer
    john.doe@example.com

    WORK EXPERIENCE
    Senior Backend Engineer | Alpha Corp
    Jan 2022 - Dec 2024
    - Built Java Spring Boot microservices

    Backend Developer | Beta Solutions
    Jan 2020 - Dec 2021
    - Developed REST APIs with Python and PostgreSQL
    """
    exp = extract_total_experience(resume_text)
    # 2020-2021 (2.0y) + 2022-2024 (3.0y) = ~5.0 years
    assert 4.8 <= exp <= 5.2


def test_experience_with_overlapping_employment_dates():
    # Overlapping dates should be merged without double-counting
    resume_text = """
    Jane Smith
    Full Stack Developer
    jane.smith@example.com

    EXPERIENCE
    Tech Lead (Consultant) | Startup A
    June 2021 - June 2023
    - Led frontend team using React

    Senior Developer | Enterprise B
    January 2022 - December 2023
    - Developed backend systems with Java
    """
    # June 2021 (2021.41) to Dec 2023 (2023.91) -> ~2.5 years (not 2 + 2 = 4 years)
    intervals = extract_employment_intervals(resume_text)
    merged_years = calculate_merged_intervals_years(intervals)
    assert 2.4 <= merged_years <= 2.8


def test_experience_with_present_current_dates():
    # Role ongoing till present (fixed 2026.66 in test parsing environment)
    resume_text = """
    Alex Taylor
    Backend Engineer
    alex@example.com

    EXPERIENCE
    Software Engineer | Tech Global
    March 2023 - Present
    - Developed microservices in Go and AWS
    """
    exp = extract_total_experience(resume_text)
    # March 2023 to Sep 2026 = ~3.5 years
    assert exp >= 3.4


def test_candidate_profile_calculates_non_zero_experience():
    resume_text = """
    David Miller
    david.miller@example.com | +1 555 123 4567

    EXPERIENCE
    Acme Systems — Software Engineer
    01/2021 - 12/2024
    - Implemented high-performance Java APIs

    SKILLS
    Java, Spring Boot, Docker, SQL
    """
    profile = build_candidate_profile(resume_text)
    assert profile["total_experience"] >= 3.9
    assert profile["name"] == "David Miller"
    assert "java" in profile["skills"]


def test_glued_pdf_text_and_education_section_not_double_counted():
    resume_text = """
    P S PRANEETH
    +91 63032 32367 | praneethpsp10@gmail.com | linkedin.com/in/ps-praneeth
    Summary
    Senior backend engineer with4.5 yearsin Java 17 and Spring Boot 3, building scalable microservices on
    Kafka, Redis and Microsoft SQL Serverdeployed onKubernetes (GKE).
    Technical Skills
    Languages & Frontend:Java 17 (primary), SQL, TypeScript, React.js
    Work Experience
    Acme Corp Noida, India
    Software Engineer III Jan 2026 – Present
    • Mentored engineers with 10+ years of experience; migrated 2016 - 2019 archive logs.
    Software Engineer II Jan 2024 – Dec 2025
    • Led Java 11 to 17 upgrade.
    Software Engineer I Jul 2022 – Dec 2023
    • Built payroll pipelines inJava, Spring Boot,andReact.js.
    Education
    Vellore Institute of Technology (VIT), Vellore 2018 – 2022
    B.Tech in Information Technology | CGPA: 8.93 / 10.00
    Honours & Recognition
    • Fast-track progression: promoted twice in 3.5 years (SDE I to SDE III).
    """
    profile = build_candidate_profile(resume_text)
    assert profile["total_experience"] == 4.5
    assert profile["phone"] == "+91 63032 32367"
    assert profile["portfolio_url"] == ""
    assert profile["skill_experience"].get("java") == 4.5
    assert {"java", "spring boot", "react", "kubernetes", "kafka", "redis", "typescript"}.issubset(profile["skills"])
    assert len(profile["education"]) == 1
    assert profile["education"][0]["institution"] == "Vellore Institute of Technology (VIT), Vellore"
    assert profile["education"][0]["year"] == "2018 - 2022"

    # Verify intervals exclude Education (2018-2022), archive bullet (2016-2019), and deduplicate Jan 2026 - Present
    intervals = extract_employment_intervals(resume_text, current_year=2026, current_month=12)
    assert len(intervals) == 3
    assert calculate_merged_intervals_years(intervals, inclusive_months=True) == 4.5

    # Even without the explicit Summary mention, fallback date-interval calculation yields 4.5 (not 8.3)
    without_summary = resume_text.replace("with4.5 yearsin", "working with")
    assert extract_total_experience(without_summary) == 4.5


def test_glued_explicit_experience_and_alternative_formats():
    assert extract_total_experience("Full-Stack Engineer with4+ yearsof experience designing SaaS.") == 4.0
    assert extract_total_experience("Experience: 4 years 6 months in backend engineering") == 4.5
    assert extract_total_experience("Summary\n4.5+ years' experience building APIs.") == 4.5
    assert extract_total_experience("Summary\nBackend engineer, 4.5 YoE") == 4.5


def test_experience_ignores_noise_sections_and_bullets():
    resume_text = """
    Alex Dev
    Summary
    Backend engineer focused on distributed systems and master data workflows.
    Work Experience
    Acme Corp
    Software Engineer Jan 2022 - Dec 2024
    • Collaborated with principals having 12+ years of experience.
    • Migrated legacy 2015 - 2018 records.
    Education
    National Institute of Technology 2017 - 2021
    B.Tech Computer Science
    Honours & Recognition
    • Promoted in 2 years for impact.
    """
    assert extract_total_experience(resume_text) == 3.0
    edu = extract_education(resume_text)
    assert len(edu) == 1
    assert "National Institute of Technology" in edu[0]["institution"]
    assert edu[0]["year"] == "2017 - 2021"


def test_short_years_future_clamp_and_contiguous_merge():
    now = datetime.now(timezone.utc)
    text = """
    Work Experience
    Role A | Jan '22 - Dec '23
    Role B | Jan 2024 - Dec 2024
    """
    assert extract_total_experience(text) == 3.0

    future_text = f"""
    Work Experience
    Role C | Jan {now.year} - Dec {now.year + 3}
    """
    intervals = extract_employment_intervals(future_text, current_year=now.year, current_month=now.month)
    assert len(intervals) == 1
    expected_now = now.year + (now.month - 1) / 12.0
    assert abs(intervals[0][1] - expected_now) < 0.02


def test_contact_portfolio_and_skill_experience_boundaries():
    text = """
    Jane Doe
    +91 98765 43210 | jane@gmail.com | https://janedoe.dev | github.com/janedoe
    Skills
    Python: 5+ years, Docker (2 years), happy 3 years
    """
    contact = extract_contact_info(text)
    assert contact["phone"] == "+91 98765 43210"
    assert contact["portfolio_url"] == "https://janedoe.dev"
    assert contact["github_url"] == "github.com/janedoe"

    skills = extract_skills("Built services inJava, onKubernetes, andReact.js with Python.")
    assert {"java", "kubernetes", "react", "python"}.issubset(skills)

    skill_exp = extract_skill_experience(text, ["python", "docker"])
    assert skill_exp["python"] == 5.0
    assert skill_exp["docker"] == 2.0


def test_glued_education_year_range_repaired():
    text = """
    Education
    Vellore Institute of Technology (VIT)- Vellore2018 – 2022
    Bachelor of Technology in Information Technology
    """
    edu = extract_education(text)
    assert len(edu) == 1
    assert edu[0]["year"] == "2018 - 2022"
    assert "Vellore2018" not in edu[0]["institution"]
