from types import SimpleNamespace

from app.database import get_conn
from app.salary_estimator import (
    _company_matches_benchmark,
    _get_reviews_cache,
    _company_reviews_cache_by_db,
    estimate_compensation,
    evaluate_ctc_gate,
    extract_stated_salary,
    extract_stated_upper_bound,
    parse_stated_range,
)


def _cand(exp: float = 4.5):
    return {
        "id": 1,
        "total_experience": exp,
        "skills": ["java", "spring boot", "aws"],
        "min_salary": 30.0,
        "strict_ctc_filter": True,
    }


def test_strict_company_matching_blocks_short_and_substring_collisions():
    for bogus in ("", "A", "IT", "TI", "HC", "RA", "V", "SA", "SS", "InCred Financial Services", "CredFlow AI", "INTELLICS GLOBAL SERVICES PRIVATE LIMITED", "Infosys BPM"):
        comp = estimate_compensation(
            {"title": "Software Engineer", "company": bogus, "description": "Backend role"},
            _cand(),
        )
        assert comp["is_unsure"] is True, f"Expected unsure for {bogus!r}, got {comp}"
        passes, _, _ = evaluate_ctc_gate(
            {"title": "Software Engineer", "company": bogus, "description": "Backend role"},
            _cand(),
            min_expected_lpa=30.0,
        )
        assert passes is True

    # Legitimate exact and whole-word variants still match
    assert _company_matches_benchmark("tata consultancy services", "tata consultancy services") is True
    assert _company_matches_benchmark("tcs", "tcs") is True
    assert _company_matches_benchmark("embedded sw developer wipro", "wipro") is True
    assert _company_matches_benchmark("infosys bpm", "infosys") is False


def test_poisoned_sqlite_cache_rows_are_ignored():
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO company_salary_reviews "
            "(company_key, company_name, role_category, reported_range_min, reported_range_max, probable_landing, source_sites, sample_notes) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("", "", "software", 11.0, 20.0, 15.0, "AmbitionBox & Glassdoor", "poisoned"),
        )
        conn.execute(
            "INSERT OR REPLACE INTO company_salary_reviews "
            "(company_key, company_name, role_category, reported_range_min, reported_range_max, probable_landing, source_sites, sample_notes) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("it", "IT", "software", 25.0, 46.0, 35.0, "AmbitionBox & Levels.fyi", "poisoned"),
        )
        conn.execute(
            "INSERT OR REPLACE INTO company_salary_reviews "
            "(company_key, company_name, role_category, reported_range_min, reported_range_max, probable_landing, source_sites, sample_notes) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("incred financial services", "InCred Financial Services", "software", 26.0, 48.0, 36.0, "AmbitionBox & Levels.fyi", "poisoned"),
        )
    _company_reviews_cache_by_db.clear()
    cache = _get_reviews_cache()
    assert "" not in cache
    assert "it" not in cache
    assert "incred financial services" not in cache


def test_parse_stated_range_decimals_single_usd_monthly_and_junk():
    assert parse_stated_range("Rs 3.5 - 4.5 Lakh") == (3.5, 4.5, "Lakh")
    assert parse_stated_range("20 to 35LPA") == (20.0, 35.0, "LPA")
    assert parse_stated_range("29.5 LPA") == (29.5, 29.5, "LPA")
    assert parse_stated_range("19.5 - 30.8 LPA") == (19.5, 30.8, "LPA")
    assert parse_stated_range("Compensation: 200,000.00 - 4,000,000.00 per year") == (2.0, 40.0, "LPA")
    assert parse_stated_range("Salary: From Rs. 1,000,000 per year") == (10.0, 10.0, "LPA")
    assert parse_stated_range("Rs. 20,000 - Rs. 40,000") == (2.4, 4.8, "LPA")
    assert parse_stated_range("$120k - $150k") == (120000.0, 150000.0, "USD")
    assert parse_stated_range("$10k - $15k") == (10000.0, 15000.0, "USD")
    assert parse_stated_range("15") is None
    assert parse_stated_range("100000") is None
    assert parse_stated_range("Tags: Hiring, System architecture, AWS") is None
    assert parse_stated_range("compensation packageCompetitive salary based on experience") is None
    assert extract_stated_upper_bound("29.5 LPA") == "₹29.5 LPA"
    assert extract_stated_salary("Competitive compensation packageCompetitive salary based on experience") == ""

    # Small USD contract must NOT blindly pass a 30 LPA floor
    usd_low_pass, _, _ = evaluate_ctc_gate(
        {"title": "Contractor", "company": "GlobalCo", "salary": "$10k - $15k", "description": ""},
        _cand(),
        min_expected_lpa=30.0,
    )
    assert usd_low_pass is False

    # Junk scraped salary text must be treated as undisclosed ("Not Sure"), not stated
    comp_junk = estimate_compensation(
        {"title": "Backend Engineer", "company": "Mystery Labs", "salary": "Tags: Hiring, AWS", "description": ""},
        _cand(),
    )
    assert comp_junk["is_stated"] is False
    assert comp_junk["is_unsure"] is True


def test_seniority_scaling_and_uncertainty_buffer():
    # Oracle Senior Platform SWE (14-26 * 1.22 = 17.1-31.7) clears 30 LPA
    passes_oracle, _, comp_oracle = evaluate_ctc_gate(
        {"title": "Senior Platform Software Engineer", "company": "Oracle", "description": "", "salary": ""},
        _cand(4.5),
        min_expected_lpa=30.0,
    )
    assert passes_oracle is True
    assert comp_oracle["expected_max_lakhs"] >= 30.0

    # Cisco SRE 5-8 years scales with JD experience floor
    passes_cisco, _, comp_cisco = evaluate_ctc_gate(
        {"title": "Software Engineer (SRE)", "company": "Cisco", "experience_text": "5-8 years", "description": "", "salary": ""},
        _cand(4.5),
        min_expected_lpa=30.0,
    )
    assert passes_cisco is True
    assert comp_cisco["expected_max_lakhs"] >= 28.0

    # Borderline curated benchmark (Oracle mid-level max 26 * 1.20 = 31.2 >= 30) is retained
    passes_border, reason_border, _ = evaluate_ctc_gate(
        {"title": "Software Engineer", "company": "Oracle", "description": "", "salary": ""},
        _cand(4.5),
        min_expected_lpa=30.0,
    )
    assert passes_border is True
    assert "Borderline" in reason_border

    # Clearly low band (TCS mid-level 6.5-12.5 * 1.20 = 15.0 < 20) still fails
    passes_tcs, _, _ = evaluate_ctc_gate(
        {"title": "Software Engineer", "company": "TCS", "description": "", "salary": ""},
        _cand(5.0),
        min_expected_lpa=20.0,
    )
    assert passes_tcs is False


def test_llm_salary_estimator_respects_confidence_and_opt_in(monkeypatch):
    calls = []

    def fake_low_conf(*args, **kwargs):
        calls.append(kwargs.get("task"))
        return SimpleNamespace(
            ok=True,
            provider="ollama",
            model="qwen3.5:9b-q4_K_M",
            cached=False,
            data={
                "estimated_min_lpa": 10.0,
                "estimated_max_lpa": 15.0,
                "probable_landing_lpa": 12.0,
                "confidence": "low",
                "probability_meets_target": 35.0,
                "reasoning": "Private company with insufficient public data.",
            },
        )

    monkeypatch.setattr("app.llm.is_llm_available", lambda: True)
    monkeypatch.setattr("app.llm.generate_structured_llm", fake_low_conf)

    # Disabled by default in bulk paths
    passes_default, _, comp_default = evaluate_ctc_gate(
        {"title": "Backend Engineer", "company": "Obscure Pvt Ltd", "description": "", "salary": ""},
        _cand(4.5),
        min_expected_lpa=30.0,
        use_llm=False,
    )
    assert passes_default is True
    assert comp_default["is_unsure"] is True
    assert calls == []

    # Enabled + low confidence -> still retained (never falsely rejected)
    passes_low, _, comp_low = evaluate_ctc_gate(
        {"title": "Backend Engineer", "company": "Obscure Pvt Ltd", "description": "", "salary": ""},
        _cand(4.5),
        min_expected_lpa=30.0,
        use_llm=True,
    )
    assert passes_low is True
    assert comp_low["is_unsure"] is True
    assert calls == ["salary"]

    # High confidence well below target -> rejects
    monkeypatch.setattr(
        "app.llm.generate_structured_llm",
        lambda *a, **kw: SimpleNamespace(
            ok=True,
            provider="gemini_free",
            model="gemini-helium",
            cached=True,
            data={
                "estimated_min_lpa": 8.0,
                "estimated_max_lpa": 14.0,
                "probable_landing_lpa": 11.0,
                "confidence": "high",
                "probability_meets_target": 5.0,
                "reasoning": "Consistent public reports cap band below 15 LPA.",
            },
        ),
    )
    passes_high_low, _, comp_high_low = evaluate_ctc_gate(
        {"title": "Backend Engineer", "company": "LowPay Services Corp", "description": "", "salary": ""},
        _cand(4.5),
        min_expected_lpa=30.0,
        use_llm=True,
    )
    assert passes_high_low is False
    assert comp_high_low["probability_meets_target"] == 5.0


def test_per_user_hide_below_lpa_hides_all_below_floor_and_keeps_no_estimate():
    from fastapi.testclient import TestClient
    from app.database import add_notification, exclude_match, get_search_config, save_candidate, save_search_config, upsert_application, upsert_job, upsert_match
    from app.main import app
    from app.salary_estimator import passes_hide_below_lpa

    # Zero/missing estimate is still retained
    assert passes_hide_below_lpa(
        {"title": "Role", "company": "Co"},
        None,
        30.0,
        comp={"is_stated": False, "is_unsure": True, "expected_max_lakhs": 0.0},
    ) is True

    c1 = save_candidate({"name": "Senior User", "email": "senior@example.com", "skills": ["Python"], "total_experience": 5.0}, is_new=True)
    c2 = save_candidate({"name": "Junior User", "email": "junior@example.com", "skills": ["Python"], "total_experience": 2.0}, is_new=True)
    save_search_config({"target_roles": ["Python Engineer"], "target_locations": ["Remote"], "hide_below_lpa": 30.0}, candidate_id=c1)
    save_search_config({"target_roles": ["Python Engineer"], "target_locations": ["Remote"], "hide_below_lpa": None}, candidate_id=c2)

    low_stated = upsert_job({"external_id": "hb-low-stated", "title": "Python Dev", "company": "LowCo", "salary": "8 - 12 LPA", "description": "Python 8 - 12 LPA"})
    low_bench = upsert_job({"external_id": "hb-low-bench", "title": "Software Engineer", "company": "TCS", "salary": "", "description": "Python backend"})
    bench_26 = upsert_job({"external_id": "hb-bench-26", "title": "Software Engineer", "company": "Oracle", "salary": "", "description": "Python backend"})
    low_baseline = upsert_job({"external_id": "hb-low-base", "title": "Python Engineer", "company": "Unknown Stealth Labs", "salary": "", "description": "Python backend"})
    high_baseline = upsert_job({"external_id": "hb-high-base", "title": "Staff Python Engineer", "company": "Unknown Stealth Labs", "salary": "", "description": "Python backend"})
    excl_low = upsert_job({"external_id": "hb-excl-low", "title": "Python Dev", "company": "LowExcl", "salary": "5 - 9 LPA", "description": "Python 5 - 9 LPA"})

    for cid in (c1, c2):
        upsert_match(cid, low_stated, {"eligible": False, "score": 0.0, "decision": "ignore"})
        upsert_match(cid, low_bench, {"eligible": False, "score": 0.0, "decision": "ignore"})
        upsert_match(cid, bench_26, {"eligible": True, "score": 80.0, "decision": "apply"})
        upsert_match(cid, low_baseline, {"eligible": True, "score": 82.0, "decision": "apply"})
        upsert_match(cid, high_baseline, {"eligible": True, "score": 85.0, "decision": "apply"})
        exclude_match(cid, excl_low, reason="Too low")

    upsert_application(low_stated, {"status": "applied", "notes": "Old application"}, candidate_id=c1)
    add_notification("Low Match", "Low pay", type_="match", job_id=low_stated, candidate_id=c1)
    add_notification("Digest", "Daily summary", type_="info", candidate_id=c1)

    with TestClient(app) as client:
        # User 1 (hide_below_lpa=30): strictly hides stated <30, Oracle max 26, AND baseline max 21; keeps Staff baseline 30.4
        assert {m["job_id"] for m in client.get(f"/api/matches?candidate_id={c1}").json()} == {high_baseline}
        assert client.get(f"/api/matches/ignored?candidate_id={c1}").json() == []
        assert client.get(f"/api/matches/excluded?candidate_id={c1}").json() == []
        assert {j["id"] for j in client.get(f"/api/jobs?candidate_id={c1}").json()} == {high_baseline}
        dash1 = client.get(f"/api/dashboard?candidate_id={c1}").json()
        assert dash1["total_jobs"] == 1
        assert dash1["eligible_count"] == 1
        assert dash1["ignored_count"] == 0
        assert dash1["applications_count"] == 0
        assert client.get(f"/api/applications?candidate_id={c1}").json() == []
        notifs1 = client.get(f"/api/notifications?candidate_id={c1}").json()
        assert [n["title"] for n in notifs1] == ["Digest"]

        # Override param still reveals hidden rows
        assert len(client.get(f"/api/matches/ignored?candidate_id={c1}&include_low_ctc=true").json()) == 2
        assert len(client.get(f"/api/matches/excluded?candidate_id={c1}&include_low_ctc=true").json()) == 1
        assert len(client.get(f"/api/applications?candidate_id={c1}&include_low_ctc=true").json()) == 1

        # Lowering floor to 20 reveals Oracle (26) and Python Engineer baseline (21) while still hiding TCS & stated 8-12
        save_search_config({"target_roles": ["Python Engineer"], "target_locations": ["Remote"], "hide_below_lpa": 20.0}, candidate_id=c1)
        assert {m["job_id"] for m in client.get(f"/api/matches?candidate_id={c1}").json()} == {bench_26, low_baseline, high_baseline}

        # User 2 (no hide floor): sees everything
        assert len(client.get(f"/api/matches/ignored?candidate_id={c2}").json()) == 2
        assert len(client.get(f"/api/matches/excluded?candidate_id={c2}").json()) == 1

        # Partial POST /api/search/config without hide_below_lpa preserves existing floor
        resp = client.post(f"/api/search/config?candidate_id={c1}", json={"target_roles": ["Backend Engineer"], "target_locations": ["Remote"]})
        assert resp.status_code == 200
        assert get_search_config(candidate_id=c1)["hide_below_lpa"] == 20.0

