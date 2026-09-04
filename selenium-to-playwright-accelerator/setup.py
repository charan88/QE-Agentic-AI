from setuptools import setup

# Packaging is configured in pyproject.toml. This compatibility shim intentionally
# does not install Selenium: the migrated output uses Playwright/TypeScript.
setup()
