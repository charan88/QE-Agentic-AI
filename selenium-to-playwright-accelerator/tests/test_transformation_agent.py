from pathlib import Path


def test_page_objects_use_typescript() -> None:
    root = Path(__file__).parents[1]
    assert all(path.suffix == '.ts' for path in (root / 'pages').glob('*.ts'))
