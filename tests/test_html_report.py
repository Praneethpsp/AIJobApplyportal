import pytest
from app.html_report import generate_offline_html_dashboard


def test_generate_offline_html_dashboard():
    dashboard_data = {
        "total_jobs": 150,
        "eligible_count": 42,
        "insufficient_jd_count": 12,
        "ignored_count": 96,
        "applications_count": 15,
        "interviews_count": 5,
        "offers_count": 2,
    }

    candidate = {
        "name": "Praneeth Sharma",
        "email": "praneeth@example.com",
        "total_experience": 4.5,
        "skills": ["Python", "FastAPI", "PostgreSQL", "Docker", "AWS"],
    }

    matches = [
        {
            "id": 1,
            "title": "Senior Backend Engineer",
            "company": "Swiggy",
            "location": "Bangalore",
            "score": 92.5,
            "matched_skills": ["Python", "FastAPI", "PostgreSQL"],
            "missing_skills": ["Kubernetes"],
            "url": "https://swiggy.example/jobs/1",
        },
        {
            "id": 2,
            "title": "Platform Engineer",
            "company": "Razorpay",
            "location": "Bangalore",
            "score": 88.0,
            "matched_skills": ["Docker", "AWS"],
            "missing_skills": ["Go"],
            "url": "https://razorpay.example/jobs/2",
        },
    ]

    applications = [
        {
            "id": 1,
            "company": "Swiggy",
            "title": "Senior Backend Engineer",
            "status": "interview",
            "applied_at": "2026-11-10T10:00:00",
            "recruiter_name": "Priya Sharma",
            "notes": "Technical round scheduled",
        },
        {
            "id": 2,
            "company": "Razorpay",
            "title": "Platform Engineer",
            "status": "applied",
            "applied_at": "2026-11-12T10:00:00",
            "notes": "Applied on career site",
        },
    ]

    html = generate_offline_html_dashboard(
        dashboard_data=dashboard_data,
        candidate=candidate,
        matches=matches,
        applications=applications,
    )

    # 1. Output structure assertions
    assert "<!DOCTYPE html>" in html
    assert "AI Job Search Pipeline Dashboard" in html
    assert "Praneeth Sharma" in html
    assert "4.5 Years Verified Experience" in html

    # 2. KPI counts in HTML
    assert "150" in html  # total jobs
    assert "42" in html   # eligible count
    assert "12" in html   # insufficient jd count
    assert "96" in html   # ignored count

    # 3. Inline SVG Charts check
    assert "<svg" in html
    assert "</svg>" in html
    assert "Conversion Funnel" in html

    # 4. Standalone self-contained check (no external CSS/JS imports)
    assert '<link rel="stylesheet"' not in html
    assert '<script src="http' not in html

    # 5. Table rows populated
    assert "Senior Backend Engineer" in html
    assert "Swiggy" in html
    assert "Razorpay" in html
