from app.parsing import extract_experience_requirement, extract_skills, extract_total_experience


def test_extract_skills_aliases():
    skills = extract_skills("Built APIs with SpringBoot, Kafka, AWS and PostgreSQL.")
    assert set(["spring boot", "kafka", "aws", "postgresql"]).issubset(skills)


def test_total_experience():
    assert extract_total_experience("Total experience: 4.5 years") == 4.5


def test_jd_range():
    req = extract_experience_requirement("We need 3-5 years of experience in backend development.")
    assert req is not None
    assert req.minimum == 3
    assert req.maximum == 5
    assert req.scope == "total"


def test_jd_plus():
    req = extract_experience_requirement("Requires 5+ years experience.")
    assert req is not None
    assert req.minimum == 5
    assert req.maximum is None
