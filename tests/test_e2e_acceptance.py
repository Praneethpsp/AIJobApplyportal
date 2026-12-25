from app.matching import evaluate_match


def test_section_45_end_to_end_acceptance():
    """
    Automated Acceptance Test specified in Section 45 of PRODUCT_REQUIREMENTS.md.

    Candidate:
    - Total = 4 years
    - Java = 4 years
    - Spring Boot = 3 years
    - AWS = 2 years

    Jobs:
    A: Java, 3-5 years => ELIGIBLE
    B: Python, 3-5 years => IGNORE (no resume skill)
    C: Java, 5-8 years => IGNORE (candidate below minimum)
    D: Spring Boot, 2-4 years => ELIGIBLE
    E: Spring Boot, 4-6 years => IGNORE (candidate has 3 years)
    F: AWS, 2+ years => ELIGIBLE
    G: Kubernetes, 3-5 years => IGNORE

    Expected:
    Eligible = A, D, F
    Ignored = B, C, E, G
    """
    candidate = {
        "id": 1,
        "name": "Acceptance Candidate",
        "total_experience": 4.0,
        "skills": ["java", "spring boot", "aws"],
        "skill_experience": {
            "java": 4.0,
            "spring boot": 3.0,
            "aws": 2.0,
        },
        "source_text": "Java 4 years, Spring Boot 3 years, AWS 2 years. Total experience 4 years.",
    }

    jobs = {
        "A": {"title": "Job A", "description": "3-5 years experience with Java."},
        "B": {"title": "Job B", "description": "3-5 years experience with Python."},
        "C": {"title": "Job C", "description": "5-8 years experience with Java."},
        "D": {"title": "Job D", "description": "2-4 years of Spring Boot experience."},
        "E": {"title": "Job E", "description": "4-6 years of Spring Boot experience."},
        "F": {"title": "Job F", "description": "2+ years of AWS experience."},
        "G": {"title": "Job G", "description": "3-5 years experience with Kubernetes."},
    }

    results = {key: evaluate_match(candidate, j) for key, j in jobs.items()}

    # Assertions
    assert results["A"]["eligible"] is True, f"Job A failed: {results['A']['reasons']}"
    assert results["B"]["eligible"] is False, f"Job B should be ignored"
    assert results["C"]["eligible"] is False, f"Job C should be ignored"
    assert results["D"]["eligible"] is True, f"Job D failed: {results['D']['reasons']}"
    assert results["E"]["eligible"] is False, f"Job E should be ignored"
    assert results["F"]["eligible"] is True, f"Job F failed: {results['F']['reasons']}"
    assert results["G"]["eligible"] is False, f"Job G should be ignored"

    eligible_jobs = [k for k, r in results.items() if r["eligible"]]
    ignored_jobs = [k for k, r in results.items() if not r["eligible"]]

    assert eligible_jobs == ["A", "D", "F"]
    assert ignored_jobs == ["B", "C", "E", "G"]
