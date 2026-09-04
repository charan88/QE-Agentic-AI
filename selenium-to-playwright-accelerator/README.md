# Selenium-to-Playwright Migration Accelerator

This repository contains the Python migration utilities and a runnable Playwright TypeScript output for the two sample Selenium tests.

## Migrated suite

- `sample_selenium_tests/test_login.java` -> `tests/login.spec.ts`
- `sample_selenium_tests/test_search.java` -> `tests/search.spec.ts`
- Shared page objects: `pages/login.page.ts` and `pages/search.page.ts`
- Browser configuration: `playwright.config.ts`
- TypeScript configuration: `tsconfig.json`

The migrated tests preserve the original login scenarios and search scenarios while using Playwright locators, auto-waiting, and web-first assertions. The application URLs remain configurable because the search sample's `example.com/search` endpoint is an application placeholder.

## Run the Playwright suite

Prerequisites: Node.js 18+ and an approved, locally installed Playwright dependency.

```powershell
npm install
npx playwright install chromium
npm run typecheck
npm test
```

Do not run the install commands in restricted environments without approval. Useful configuration variables are:

```text
BASE_URL=https://the-internet.herokuapp.com
SEARCH_BASE_URL=https://example.com
TEST_USERNAME=tomsmith
TEST_PASSWORD=SuperSecretPassword!
HEADLESS=true

`BASE_URL` is used by the login suite. `SEARCH_BASE_URL` is the origin for the
legacy search URL (`/search`); the Selenium sample points to `example.com`,
which is a placeholder and must be replaced with the real application endpoint
when that application is available.
```

To run only the login migration:

```powershell
npx playwright test tests/login.spec.ts
```

## Python utilities

The Python accelerator uses a flat package layout. Its source repository is read-only by convention and generated Playwright files are kept separately.

```powershell
python -m compileall -q agents core orchestration services utils cli.py migration_state.py locator_utils.py
python -m pytest -q
python cli.py --phase validate --config config/config.yaml
```

No Selenium dependency is required for the migrated Playwright project. Selenium Java files under `sample_selenium_tests` are retained as migration input and are not executed by Playwright.

## Layout

```text
pages/                  Page objects for migrated tests
tests/*.spec.ts         Playwright migration tests
tests/test_*.py         Installation-independent Python smoke tests
sample_selenium_tests/  Read-only migration inputs
agents/, services/      Python migration accelerator components
core/, orchestration/   Shared models and orchestration
```
