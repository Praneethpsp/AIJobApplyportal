import pytest
from app.deduplication import slugify, generate_canonical_job_key, deduplicate_jobs


def test_slugify_latin_folding_and_cleaning():
    assert slugify("Résumé & Curriculum-Vitæ!") == "resume-curriculum-vitae"
    assert slugify("  Bengaluru /   Bangalore  ") == "bengaluru-bangalore"
    assert slugify("Café Müller") == "cafe-muller"
    assert slugify("100% Remote (India)") == "100-remote-india"


def test_generate_canonical_job_key_determinism():
    key1 = generate_canonical_job_key("Google India Pvt Ltd", "Senior Software Engineer", "Bengaluru")
    key2 = generate_canonical_job_key("Google LLC", "Senior Software Engineer", "Bangalore")
    # Bangalore and Bengaluru normalize to bangalore, Google LLC/Pvt Ltd normalize to google
    assert key1 == key2
    assert key1.startswith("google_senior-software-engineer_")


def test_generate_canonical_job_key_empty_fallback():
    key = generate_canonical_job_key("", "", "")
    assert key.startswith("unknown_unknown_")


def test_deduplicate_jobs_canonical_collapsing():
    jobs = [
        {
            "id": 1,
            "title": "Backend Engineer",
            "company": "Amazon India Pvt Ltd",
            "location": "Hyderabad",
            "source": "naukri",
            "description": "Looking for Java and AWS engineer.",
        },
        {
            "id": 2,
            "title": "Backend Engineer",
            "company": "Amazon Inc",
            "location": "Hyderabad",
            "source": "linkedin",
            "description": "Looking for Java and AWS engineer with extended JD.",
        },
        {
            "id": 3,
            "title": "Frontend Engineer",
            "company": "Amazon Inc",
            "location": "Hyderabad",
            "source": "indeed",
            "description": "React and TypeScript role.",
        },
    ]

    deduped, dup_count = deduplicate_jobs(jobs)
    # The two Backend Engineer jobs at Amazon in Hyderabad should collapse to 1
    assert len(deduped) == 2
    assert dup_count == 1
    titles = [j["title"] for j in deduped]
    assert "Backend Engineer" in titles
    assert "Frontend Engineer" in titles
    backend_job = next(j for j in deduped if j["title"] == "Backend Engineer")
    assert "all_sources" in backend_job
    assert "naukri" in backend_job["all_sources"]
    assert "linkedin" in backend_job["all_sources"]
