from app.export import export_markdown_to_docx
from app.tailoring import (
    build_cover_letter,
    build_outreach_message,
    build_resume_variant,
    build_screening_answers,
)


def test_zero_fabrication_tailoring():
    candidate = {
        "name": "Jane Doe",
        "email": "jane@example.com",
        "total_experience": 4.0,
        "skills": ["java", "spring boot"],
        "skill_experience": {"java": 4.0, "spring boot": 3.0},
        "source_text": "Jane Doe. Total experience: 4 years. Java 4 years, Spring Boot 3 years.",
    }
    job = {
        "title": "Senior Java Architect",
        "company": "TechGlobal",
        "description": "3-5 years Java experience required.",
    }
    
    variant = build_resume_variant(candidate, job, ["java", "spring boot"])
    assert "JANE DOE" in variant
    assert "java" in variant.lower()
    assert "4 years" in variant
    
    # Cover letter
    cl = build_cover_letter(candidate, job, ["java", "spring boot"])
    assert "TechGlobal" in cl
    assert "Jane Doe" in cl
    
    # Outreach
    outreach = build_outreach_message(candidate, job, ["java"])
    assert "Jane Doe" in outreach
    assert "TechGlobal" in outreach
    
    # Screening answers
    questions = [
        "How many years of total experience do you have?",
        "How many years of Java experience do you have?",
        "What is your secret clearance level?",
    ]
    ans = build_screening_answers(candidate, questions)
    assert "4" in ans[questions[0]]
    assert "4" in ans[questions[1]]
    assert "Candidate information is insufficient." in ans[questions[2]]
    
    # DOCX export
    docx_data = export_markdown_to_docx(variant)
    assert len(docx_data) > 0
