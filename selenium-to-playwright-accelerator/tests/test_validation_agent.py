import json
from pathlib import Path


def test_package_manifest_is_valid_json() -> None:
    manifest = json.loads((Path(__file__).parents[1] / 'package.json').read_text())
    assert '@playwright/test' in manifest['devDependencies']
    assert 'selenium' not in manifest.get('dependencies', {})
