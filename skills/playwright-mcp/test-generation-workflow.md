# Live Exploration to Durable Playwright Test

## Objective

Use MCP to understand the real application, then persist maintainable `@playwright/test` code in the project's established architecture.

## Workflow

### 1. Inspect the project first

For an existing automation project, inspect real files before browser exploration:
- Playwright config;
- fixtures;
- page objects/helpers;
- naming conventions;
- existing tests;
- environment/base URL conventions.

Do not generate a second competing architecture.

### 2. Establish target and preconditions

Identify:
- URL/environment;
- user role/auth state;
- required test data;
- business scenario;
- expected outcome.

If a required environment or credential is unavailable, state the blocker rather than inventing it.

### 3. Explore with MCP

Navigate and use snapshots to perform the scenario. Capture:
- accessible element semantics;
- navigation transitions;
- dialogs/popups/tabs;
- success/error states;
- relevant console/network behavior;
- required data/state.

### 4. Model the test, not the recording

Remove exploratory noise. Encode the smallest meaningful business flow.

Bad approach:
- mechanically reproduce every click/snapshot;
- preserve runtime refs;
- add arbitrary waits observed during exploration.

Good approach:
- use stable locators;
- use web-first assertions;
- reuse fixtures/page objects when they improve maintainability;
- keep setup explicit and deterministic.

### 5. Persist source on the real workspace

Use the Generic Agent's `workspace_*` tools, not Deep Agents scratch files and not terminal redirection.

### 6. Validate

Run the project's relevant finite validation:
- TypeScript typecheck/build if configured;
- affected Playwright test or focused suite;
- broader suite only when appropriate.

If validation fails, diagnose actual evidence, repair minimally, and rerun within the Generic Agent's bounded validation discipline.

## Assertions

Prefer observable business outcomes:

```ts
await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible();
await expect(page.getByText('Order submitted')).toBeVisible();
```

Avoid assertions that merely confirm an implementation detail unless that detail is the test requirement.

## Page objects

Use POM only when consistent with the project or when repeated domain interactions justify it. Do not create one page object per page mechanically. The imported `playwright-pom` skill should govern detailed architecture decisions.

## API/network dependencies

Do not automatically mock APIs. Use the real integration when that is the test objective. Use MCP network mocking only when controlled dependency behavior is intentional.
