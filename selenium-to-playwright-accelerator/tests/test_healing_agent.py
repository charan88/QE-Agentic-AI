from pathlib import Path


def test_playwright_configuration_is_present() -> None:
    assert (Path(__file__).parents[1] / 'playwright.config.ts').is_file()
