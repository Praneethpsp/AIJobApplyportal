import pytest
from app.upskill import calculate_skill_gap_heatmap, generate_learning_roadmap


@pytest.fixture
def mock_candidate():
    return {
        "name": "Praneeth",
        "skills": ["Python", "FastAPI", "PostgreSQL"],
        "total_experience": 3.0,
    }


@pytest.fixture
def mock_jobs():
    return [
        {
            "id": "1",
            "title": "Senior Backend Developer",
            "matched_skills": ["Python", "FastAPI"],
            "missing_skills": ["Docker", "Kubernetes", "AWS"],
        },
        {
            "id": "2",
            "title": "Cloud Platform Engineer",
            "matched_skills": ["Python"],
            "missing_skills": ["Docker", "Kubernetes", "Terraform"],
        },
        {
            "id": "3",
            "title": "Backend Services Lead",
            "matched_skills": ["FastAPI", "PostgreSQL"],
            "missing_skills": ["Docker", "Redis", "Kafka"],
        },
        {
            "id": "4",
            "title": "Full Stack Engineer",
            "matched_skills": ["Python"],
            "missing_skills": ["React", "TypeScript"],
        },
    ]


def test_calculate_skill_gap_heatmap(mock_candidate, mock_jobs):
    heatmap = calculate_skill_gap_heatmap(mock_candidate, mock_jobs)

    assert "total_jobs_analyzed" in heatmap
    assert heatmap["total_jobs_analyzed"] == 4
    assert "candidate_skills" in heatmap
    assert "skill_gaps" in heatmap

    gaps = heatmap["skill_gaps"]
    assert len(gaps) > 0

    # Docker appears in 3 out of 4 jobs (75%) -> should be top ranked
    top_gap = gaps[0]
    assert top_gap["skill"] == "Docker"
    assert top_gap["frequency"] == 3
    assert top_gap["demand_percentage"] == 75.0
    assert top_gap["priority"].upper() in ["CRITICAL", "HIGH"]
    assert top_gap["estimated_hours"]
    assert len(top_gap["recommended_resources"]) > 0


def test_generate_learning_roadmap(mock_candidate, mock_jobs):
    heatmap = calculate_skill_gap_heatmap(mock_candidate, mock_jobs)
    roadmap = generate_learning_roadmap(heatmap)

    assert "target_skills" in roadmap
    assert len(roadmap["target_skills"]) > 0
    assert "total_estimated_hours" in roadmap

    # Verify 4-week milestones
    assert "milestones" in roadmap
    assert len(roadmap["milestones"]) == 4

    week_1 = roadmap["milestones"][0]
    assert week_1["week"] == 1
    assert "focus_area" in week_1
    assert "weekly_hours" in week_1
    assert "hands_on_deliverable" in week_1
    assert len(week_1["learning_goals"]) > 0
