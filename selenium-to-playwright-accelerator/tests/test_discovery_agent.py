"""Smoke tests for migration inputs."""
from pathlib import Path


def test_sample_sources_are_present() -> None:
    root = Path(__file__).parents[1]
    assert len(list((root / "sample_selenium_tests").glob("*.java"))) == 2
