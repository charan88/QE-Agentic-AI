from pathlib import Path


def test_migrated_specs_are_present() -> None:
    root = Path(__file__).parents[1]
    assert (root / 'tests' / 'login.spec.ts').exists()
    assert (root / 'tests' / 'search.spec.ts').exists()
