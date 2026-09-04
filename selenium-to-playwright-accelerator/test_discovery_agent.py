"""Compatibility smoke test for the discovery module."""
from pathlib import Path


def test_sample_selenium_sources_exist() -> None:
    root = Path(__file__).parent
    assert (root / "sample_selenium_tests" / "test_login.java").is_file()
    assert (root / "sample_selenium_tests" / "test_search.java").is_file()
