from app.tracker import calculate_funnel_metrics, validate_status


def test_status_validation():
    assert validate_status("applied") is True
    assert validate_status("interview_1") is True
    assert validate_status("invalid_xyz") is False


def test_funnel_metrics():
    apps = [
        {"status": "applied"},
        {"status": "interview_1"},
        {"status": "offer"},
        {"status": "saved"},
    ]
    metrics = calculate_funnel_metrics(total_discovered=100, eligible_count=20, applications=apps)
    assert metrics["funnel"]["discovered"] == 100
    assert metrics["funnel"]["eligible"] == 20
    assert metrics["funnel"]["applied"] == 3
    assert metrics["funnel"]["interviews"] == 2
    assert metrics["funnel"]["offers"] == 1
    assert metrics["rates"]["eligibility_rate"] == 20.0
