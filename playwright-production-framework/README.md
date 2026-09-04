# Enterprise Playwright Framework

A strict TypeScript and Playwright test framework with typed environment configuration, reusable fixtures, page objects, API clients, deterministic test data, optional authentication, and an offline demo application.

## Requirements

- Node.js 20+
- npm 10+
- Playwright browsers

## Installation

```bash
npm install
npm run install:browsers
npm run typecheck
npm test
```

The default `local` environment uses the demo server at `http://127.0.0.1:4173`. Playwright starts it automatically for local test runs.

## Environment selection

Set `TEST_ENV` to `local`, `qa`, or `staging`:

```bash
TEST_ENV=local npm test
TEST_ENV=qa TEST_BASE_URL=https://qa.example.test npm test
TEST_ENV=staging STAGING_BASE_URL=https://staging.example.test npm test
```

Local configuration defaults to the offline demo server. QA and staging require an absolute URL through `TEST_BASE_URL`, `QA_BASE_URL`, or `STAGING_BASE_URL`. Environment URLs belong in configuration, never in tests.

Common environment variables:

| Variable | Description |
| --- | --- |
| `TEST_ENV` | `local`, `qa`, or `staging`; defaults to `local` |
| `LOCAL_BASE_URL` | Optional local URL override |
| `TEST_BASE_URL` | Generic non-local base URL |
| `QA_BASE_URL` | QA base URL |
| `STAGING_BASE_URL` | Staging base URL |
| `CI` | Enables CI retries, workers, and `forbidOnly` |

## Commands

```bash
npm run lint
npm run typecheck
npm test
npm run test:smoke
npm run test:regression
npm run report
npm run demo:server
```

Tests can be narrowed to a browser project:

```bash
npx playwright test --project=chromium
npx playwright test tests/examples/ui-demo.spec.ts
```

Reports are written to `playwright-report/`, JUnit output to `test-results/junit.xml`, and CI shards also produce `blob-report/`.

## Architecture

- `playwright.config.ts` — shared timeout, browser, reporting, web server, and environment settings.
- `src/config` — typed environment selection and validation.
- `src/fixtures` — Playwright fixtures exposing page objects, API clients, and test data.
- `src/pages` — focused page objects using accessible roles and test IDs.
- `src/api` — API request wrappers and domain clients.
- `src/data` — deterministic factories and test-data helpers.
- `src/auth` — optional generated storage state; inert without explicit credentials.
- `tests` — behavior-focused UI and API specifications.
- `scripts` — local-only support tools such as the demo server.

Keep abstractions close to the behavior they support. Prefer a small page object or domain client over generic wrappers that obscure assertions.

## Tags

Use Playwright annotations in the title or test options:

```ts
test('@smoke @regression displays the dashboard', async ({ dashboardPage }) => {
  // ...
});
```

- `@smoke` is the fast confidence suite.
- `@regression` is the broader suite.
- A test may have both tags.

## Authentication

Authentication is opt-in. The global setup does nothing unless `AUTH_USERNAME`, `AUTH_PASSWORD`, and `AUTH_LOGIN_URL` are all provided.

```bash
AUTH_USERNAME=ci-user \
AUTH_PASSWORD="$AUTH_PASSWORD" \
AUTH_LOGIN_URL=https://qa.example.test/login \
TEST_ENV=qa \
TEST_BASE_URL=https://qa.example.test \
npm test
```

Optional selectors are `AUTH_USERNAME_SELECTOR`, `AUTH_PASSWORD_SELECTOR`, and `AUTH_SUBMIT_SELECTOR`. `AUTH_POST_LOGIN_URL` can be used to wait for a specific destination. Generated state is stored at `auth/storage-state.json` by default and is ignored by Git.

For applications with non-form authentication, replace the opt-in setup with an application-specific flow or provision state through a secure CI step. Never commit credentials or generated state.

## Data management

Factories under `src/data` should produce isolated, deterministic records. Use the provided unique-data helper rather than timestamps or random values. Keep cleanup and ownership explicit: API-created records should be deleted when the system supports it, and shared environments should use a test-specific namespace.

Do not put secrets, customer data, or environment-specific identifiers in source control.

## CI and sharding

The GitHub Actions workflow installs dependencies with `npm ci`, caches npm and Playwright browser assets, runs type checking, executes smoke tests, and runs regression tests across shards. Set `TEST_BASE_URL` or the environment-specific URL as repository/environment secrets for QA or staging.

To shard locally:

```bash
npx playwright test --grep @regression --shard=1/2
npx playwright test --grep @regression --shard=2/2
```

CI uploads reports and test artifacts even when a test fails.

## Extending the framework

1. Add a typed environment value if a new deployment setting is needed.
2. Add a page object that exposes business actions and uses role/test-ID locators.
3. Add a domain API client for HTTP behavior rather than calling raw request methods in tests.
4. Extend `src/fixtures` only when the fixture has clear lifecycle or reuse value.
5. Add focused specs under `tests`, with meaningful tags and web-first assertions.
6. Keep tests independent, avoid `waitForTimeout`, and let Playwright assertions provide synchronization.

Use `npx playwright codegen` only as a locator discovery aid; review generated locators for accessibility, resilience, and intent before committing them.