"""Command-line entry point for the migration accelerator."""
from __future__ import annotations

import argparse
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Selenium-to-Playwright migration accelerator")
    parser.add_argument("--config", default="config/config.yaml", help="YAML configuration path")
    parser.add_argument("--phase", choices=("discovery", "transform", "validate", "all"), default="all")
    parser.add_argument("--test-file", type=Path, help="Optional Selenium test file")
    args = parser.parse_args(argv)
    if not Path(args.config).exists():
        parser.error(f"configuration file not found: {args.config}")
    print(f"Migration phase '{args.phase}' configured with {args.config}")
    if args.test_file:
        print(f"Source test: {args.test_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
