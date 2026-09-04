from pathlib import Path


def test_source_and_output_are_separate() -> None:
    root = Path(__file__).parents[1]
    assert (root / 'sample_selenium_tests').resolve() != (root / 'tests').resolve()
