import pytest
from app.location import location_matches, normalize_location_string


def test_location_matches_allowed():
    configured = ["Remote", "Bangalore", "Hyderabad", "Pune"]
    country = "India"

    # Bangalore variants
    assert location_matches("Bangalore, India", configured, country) is True
    assert location_matches("Bengaluru, Karnataka, India", configured, country) is True
    assert location_matches("blr", configured, country) is True

    # Hyderabad variants
    assert location_matches("Hyderabad, India", configured, country) is True
    assert location_matches("Hyderabad, Telangana", configured, country) is True
    assert location_matches("Secunderabad", configured, country) is True

    # Pune variants
    assert location_matches("Pune, Maharashtra, India", configured, country) is True
    assert location_matches("Pune, India", configured, country) is True

    # Remote India variants
    assert location_matches("Remote - India", configured, country) is True
    assert location_matches("Remote, India", configured, country) is True
    assert location_matches("Remote", configured, country) is True
    assert location_matches("Work From Home - India", configured, country) is True


def test_location_matches_rejected():
    configured = ["Remote", "Bangalore", "Hyderabad", "Pune"]
    country = "India"

    # Other Indian cities not in allowlist
    assert location_matches("Noida, India", configured, country) is False
    assert location_matches("Noida, Uttar Pradesh", configured, country) is False
    assert location_matches("Mumbai, India", configured, country) is False
    assert location_matches("Mumbai, Maharashtra", configured, country) is False
    assert location_matches("Gurgaon, Haryana", configured, country) is False
    assert location_matches("Chennai, Tamil Nadu", configured, country) is False

    # Foreign cities
    assert location_matches("Toronto, Canada", configured, country) is False
    assert location_matches("Toronto", configured, country) is False
    assert location_matches("New York, USA", configured, country) is False
    assert location_matches("San Francisco, CA, USA", configured, country) is False
    assert location_matches("London, UK", configured, country) is False
    assert location_matches("Berlin, Germany", configured, country) is False
    assert location_matches("Hanoi, Vietnam", configured, country) is False
    assert location_matches("Stockholm, Sweden", configured, country) is False

    # Foreign countries
    assert location_matches("USA", configured, country) is False
    assert location_matches("United States", configured, country) is False
    assert location_matches("Canada", configured, country) is False

    # Remote foreign
    assert location_matches("Remote - USA", configured, country) is False
    assert location_matches("Remote (US)", configured, country) is False
    assert location_matches("Remote, UK", configured, country) is False
    assert location_matches("Remote EMEA", configured, country) is False


def test_normalization_resilience():
    configured = ["Bangalore", "Hyderabad"]
    country = "India"

    # Case insensitivity
    assert location_matches("BANGALORE, INDIA", configured, country) is True
    assert location_matches("hyderabad, india", configured, country) is True

    # Whitespace and punctuation
    assert location_matches("  Bangalore  /  India  ", configured, country) is True
    assert location_matches("Hyderabad - India (Telangana)", configured, country) is True
