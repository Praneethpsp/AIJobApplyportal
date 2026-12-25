from app.deduplication import canonicalize_url, deduplicate_jobs, generate_dedup_key


def test_canonicalize_url():
    url1 = "https://www.linkedin.com/jobs/view/12345/?utm_source=feed&ref=email"
    url2 = "https://www.linkedin.com/jobs/view/12345"
    assert canonicalize_url(url1) == canonicalize_url(url2)


def test_deduplicate_jobs():
    jobs = [
        {"external_id": "job-1", "company": "Acme", "title": "Java Dev", "location": "Remote", "description": "Java Spring Boot"},
        {"external_id": "job-1", "company": "Acme", "title": "Java Dev", "location": "Remote", "description": "Java Spring Boot"},
        {"external_id": "job-2", "company": "Acme Corp", "title": "Java Dev", "location": "Remote", "description": "Java Spring Boot"},
    ]
    unique, dups = deduplicate_jobs(jobs)
    assert dups >= 1
    assert len(unique) <= 2
