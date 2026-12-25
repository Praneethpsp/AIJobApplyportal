import pytest
from app.interview import generate_interview_prep, evaluate_mock_answer


@pytest.fixture
def sample_candidate():
    return {
        "name": "Praneeth",
        "email": "praneeth@example.com",
        "total_experience": 4.5,
        "skills": ["Python", "FastAPI", "PostgreSQL", "Docker", "AWS"],
        "skill_experience": {
            "Python": 4.0,
            "FastAPI": 3.0,
            "PostgreSQL": 3.5,
            "Docker": 2.5,
            "AWS": 2.0,
        },
        "projects": [
            {
                "title": "High-Throughput Ingestion Microservice",
                "description": "Engineered distributed streaming pipeline in FastAPI and PostgreSQL handling 5,000 req/sec with Docker containerization.",
                "skills": ["FastAPI", "PostgreSQL", "Docker"],
            }
        ],
        "work_experience": [
            {
                "company": "Tech Innovations Pvt Ltd",
                "role": "Senior Backend Developer",
                "duration": "3 years",
                "highlights": ["Reduced query latency by 45% using indexed PostgreSQL query plans."],
            }
        ],
    }


@pytest.fixture
def sample_job():
    return {
        "id": "job-101",
        "title": "Senior Backend Engineer",
        "company": "Razorpay",
        "location": "Bangalore",
        "description": "Looking for a Senior Backend Engineer proficient in Python, FastAPI, and Kubernetes to lead payments orchestration.",
        "matched_skills": ["Python", "FastAPI", "PostgreSQL", "AWS"],
        "missing_skills": ["Kubernetes"],
    }


def test_generate_interview_prep_structure(sample_job, sample_candidate):
    prep = generate_interview_prep(sample_job, sample_candidate)

    assert "role_title" in prep
    assert prep["role_title"] == "Senior Backend Engineer"
    assert "company" in prep
    assert prep["company"] == "Razorpay"

    # Verify 5-stage strategies
    assert "stage_strategies" in prep
    stages = prep["stage_strategies"]
    assert len(stages) == 5
    stage_names = [s["stage_name"] for s in stages]
    assert any("Recruiter" in name for name in stage_names)
    assert any("Technical" in name for name in stage_names)
    assert any("System Design" in name for name in stage_names)

    # Verify Grounded STAR stories
    assert "star_stories" in prep
    assert len(prep["star_stories"]) > 0
    star = prep["star_stories"][0]
    assert "situation" in star
    assert "task" in star
    assert "action" in star
    assert "result" in star
    # Authentic requirement: grounded in candidate projects or skills
    assert any(sk in star["action"] for sk in ["Python", "FastAPI", "PostgreSQL", "Docker", "AWS"])

    # Verify gap bridges
    assert "gap_bridges" in prep
    assert len(prep["gap_bridges"]) > 0
    gap = prep["gap_bridges"][0]
    assert "missing_skill" in gap
    assert "authentic_bridge_pitch" in gap

    # Verify reverse questions
    assert "reverse_questions" in prep
    assert len(prep["reverse_questions"]) >= 3

    # Verify markdown export
    assert "markdown_pack" in prep
    assert "# Interview Preparation Pack" in prep["markdown_pack"]


def test_evaluate_mock_answer_scoring():
    question = "Describe a time you solved a performance bottleneck in your backend service."
    answer = (
        "In our payments ingestion pipeline at Tech Innovations, we faced an issue where queries on our transaction "
        "history table were taking up to 1.8 seconds during peak hours. My task was to reduce p99 latency to under 200ms. "
        "I analyzed the PostgreSQL query execution plans, identified full table scans due to missing composite indexes, "
        "and restructured our connection pooling using FastAPI async sessions. As a result, query latency dropped by 45%, "
        "averaging 110ms, and throughput increased to 5,000 requests per second."
    )

    eval_result = evaluate_mock_answer(
        question=question,
        answer=answer,
        matched_skills=["Python", "FastAPI", "PostgreSQL"],
    )

    assert eval_result["score"] >= 80
    assert eval_result["word_count"] > 60
    assert "rubric_checks" in eval_result
    assert eval_result["rubric_checks"]["situation_task_clarity"] is True
    assert eval_result["rubric_checks"]["action_candidate_ownership"] is True
    assert eval_result["rubric_checks"]["quantifiable_results"] is True
    assert len(eval_result["strengths"]) > 0


def test_evaluate_mock_answer_brief_warning():
    question = "Tell me about your Python experience."
    answer = "I have used Python for a few years."

    eval_result = evaluate_mock_answer(
        question=question,
        answer=answer,
        matched_skills=["Python"],
    )

    assert eval_result["score"] < 60
    assert eval_result["word_count"] < 30
    assert any("too brief" in imp.lower() for imp in eval_result["improvements"])
