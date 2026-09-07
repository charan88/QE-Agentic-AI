# ParaBank Autonomous QE Framework

Production-grade Playwright + TypeScript QE automation framework for the ParaBank demo application (https://parabank.parasoft.com/parabank). Covers UI, API, and cross-layer (E2E) tests using Page Object Model, fixtures, factories, and a custom XML parser tuned to ParaBank's SOAP-style responses.

## Framework Purpose

- Exercise the full ParaBank customer lifecycle: register, login, view accounts, open new accounts, transfer funds, pay bills, find transactions, update contact info, request a loan, and log out.
- Verify the same flows at the API layer (REST/SOAP endpoints) and validate UI <-> API consistency through E2E tests.
- Serve as a maintainable template for any future QA engineers: clean POM structure, typed services, factories for dynamic data, and a single command to run everything.

## Architecture (text diagram)

```
+--------------------------- TESTS LAYER ----------------------------+
|  tests/ui  (01..10)  |  tests/api (01..09)  |  tests/e2e (01..03)  |
+--------------------------------------------------------------------+
                              |
                              v
+--------------------------- FIXTURES -------------------------------+
|  testFixtures  ->  registeredCustomer  ->  authedCustomer           |
|  apiClient (from request fixture)                                    |
+--------------------------------------------------------------------+
        |                        |                        |
        v                        v                        v
+----------------+    +-------------------+    +-------------------+
|  src/pages/    |    |  src/services/    |    |  src/components/  |
|  (POM)         |    |  ApiClient        |    |  Navbar           |
+----------------+    +-------------------+    +-------------------+
                              |
                              v
+------------------------- UTIL / DATA ------------------------------+
|  config/env     utils/logger   utils/random   utils/xml           |
|  utils/assert   data/customer  data/payee    types/{api,ui}        |
+--------------------------------------------------------------------+
                              |
                              v
+--------------------- EXTERNAL: ParaBank ----------------------------+
|  https://parabank.parasoft.com/parabank                             |
+--------------------------------------------------------------------+
```

## Prerequisites

- Node.js 18+ (CI uses 20)
- npm 9+
- Windows / macOS / Linux

## Installation

```bash
cd "D:\QE Accelerator\parabank-autonomous-qe"
npm ci
npx playwright install chromium
```

Optionally copy `.env.example` to `.env` and tweak:

```bash
cp .env.example .env   # macOS / Linux
copy .env.example .env # Windows
```

## Environment Variables

| Var | Default | Purpose |
|-----|---------|---------|
| `BASE_URL` | `https://parabank.parasoft.com/parabank` | UI base URL |
| `API_BASE_URL` | `https://parabank.parasoft.com/parabank/services/bank` | API base URL |
| `USERNAME_DEFAULT` | `john` | Demo customer username |
| `PASSWORD_DEFAULT` | `demo` | Demo customer password |
| `HEADLESS` | `true` | Set to `false` for headed runs |
| `RETRIES` | `0` | Local retry count (CI uses 1) |

## Commands

| Command | Purpose |
|---------|---------|
| `npm run typecheck` | TypeScript only, no tests |
| `npm run lint` | ESLint over src + tests |
| `npm test` | Run all Playwright tests |
| `npm run test:api` | API suite only |
| `npm run test:ui` | UI suite only |
| `npm run test:e2e` | E2E cross-layer suite only |
| `npm run test:smoke` | Two smoke UI specs (registration + login) |
| `npm run report` | Open last HTML report |

## Test Categories

- **UI** (`tests/ui/01..10`) - Page Object-driven browser tests; all use role/label/ID-based selectors, web-first assertions, and unique dynamic data where mutations occur.
- **API** (`tests/api/01..09`) - Hit the JSON endpoints, parse XML into typed objects, assert semantic bodies (status code alone is insufficient; 400 carries an error message).
- **E2E** (`tests/e2e/01..03`) - Cross-layer flows. UI creates data, API verifies (or vice versa). All run in `serial` mode to share session state.

## Test Data Strategy

- **Demo customer** (`john` / `demo`, customer 12212) is the read-only seed for read-only / negative tests.
- **Mutating tests** (registration, account creation, transfers, billpay, loan, contact update) generate unique usernames, payee names, addresses, and amounts via `src/utils/random.ts` so reruns do not collide.
- Factories (`src/data/customer.ts`, `src/data/payee.ts`) compose the random helpers into typed objects.

## Reporting

- `playwright-report/` - HTML report (always generated). Run `npm run report` to open.
- `test-results/` - Per-test artifacts (traces, screenshots, videos) for failures.
- CI uploads both as artifacts even on failure.

## CI

The included workflow at `.github/workflows/ci.yml` runs on push / PR to `main` / `master`:

1. `npm ci`
2. `npx playwright install --with-deps chromium`
3. `npm run typecheck`
4. `npm run test:api`
5. `npm run test:ui`
6. `npm run test:e2e`
7. Uploads `test-results/` and `playwright-report/` on any outcome.

## ParaBank Demo Limitations

- **No real money.** All balances and transactions are simulated.
- **Demo data resets.** The shared ParaBank instance may reset at any time; tests that rely on persistent state (e.g. specific balances, an always-existing account id) include a discovery step (fetch current accounts) before asserting.
- **Known demo customer.** The customer `john` / `demo` is pre-seeded (id `12212`) and is used for read-only checks and for E2E flows that need a stable starting point.
- **400 == "not found" / "invalid".** ParaBank returns HTTP 400 with a plain-text body for errors. The framework asserts on the body content, not just the status.
- **JSESSIONID is appended** to many internal URLs. Playwright's `baseURL` handles this transparently.
- **Test data is shared across users of the public demo.** Unique usernames / payee names keep tests independent of other concurrent runs.

## Layout

```
parabank-autonomous-qe/
  src/
    config/        env, endpoints
    data/          CustomerFactory, PayeeFactory
    pages/         POMs
    components/    Navbar
    fixtures/      test fixtures and seeding helpers
    services/      ApiClient, ApiResponse
    types/         api, ui typed models
    utils/         logger, random, xml, assert
  tests/
    ui/            10 UI specs
    api/            9 API specs
    e2e/            3 E2E specs
  playwright.config.ts
  tsconfig.json
  package.json
```
