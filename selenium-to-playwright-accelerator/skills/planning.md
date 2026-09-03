# Skill: Migration Planning Capability

## Purpose
Provide specialized domain instructions and guidelines for analyzing evaluated legacy Selenium/Java test suites and generating a structured, deterministic Migration Plan for transition to Playwright/TypeScript.

## Core Responsibilities

### 1. Classification Enforcement
Classify every identified test asset into exactly one of the four mandatory migration buckets:
- **MIGRATE**: High-value, functional Selenium test cases with direct or near-direct equivalent actions in Playwright. Standard 1:1 or 1:N page object/test transformation.
- **REBUILD**: Test cases that rely heavily on obsolete frameworks, deprecated custom drivers, unmaintainable anti-patterns (e.g., Thread.sleep, excessive dynamic xpath logic), or fragile state setups. Must be redesigned from requirements using modern Playwright fixtures and auto-waiting practices.
- **RETAIN**: Legacy tests or utilities that must remain in the Java ecosystem (e.g., non-UI API integration harnesses, desktop automation wrappers, legacy backend validation tooling) or tests scheduled for sunsetting after system deprecation.
- **RETIRE**: Duplicate test coverage, dead code, flaky/quarantined tests with zero assertion value, or tests covering retired application features.

### 2. Dependency Sequencing & Wave Planning
Establish dependency-ordered migration waves:
1. **Wave 0 - Base Infrastructure & Core Utilities**: Config files, fixture definitions, network interceptors, authentication helpers, baseline assertions.
2. **Wave 1 - Page Object Models (POM) & Component Objects**: Mapping legacy Java Page Factory / Page Object classes to TypeScript Playwright Page Classes and Locator components.
3. **Wave 2 - Atomic & Independent Test Suites**: Smoke tests, standalone component UI tests with minimal cross-page navigation.
4. **Wave 3 - Complex End-to-End Workflows**: Multi-page checkout flows, complex stateful user journeys, multi-role access tests.

### 3. Risk & Effort Scoring Matrix
Assign risk and effort metrics to every asset:
- **Effort Score (1-5)**:
  - 1: Simple UI assertions, static locators, standard POM.
  - 3: Dynamic tables, iframe handling, shadow DOM, file uploads.
  - 5: Complex dynamic waits, native alert dialogues, multi-tab contexts, custom JS execution wrappers.
- **Risk Score (1-5)**:
  - Based on test criticality, historical flakiness, locator stability, and reliance on non-standard Java third-party libraries.

### 4. Playwright Target Architecture Guidance
Map Java/Selenium patterns to modern Playwright/TypeScript paradigms:
- **Java PageFactory / `@FindBy`** -> TypeScript Page Object with `readonly locator: Locator` properties initialized via `page.getByRole()`, `page.getByText()`, or user-facing locators.
- **Explicit Waits (`WebDriverWait`)** -> Native Playwright Auto-Waiting or targeted assertions (`expect(locator).toBeVisible()`).
- **TestNG / JUnit `@Test`** -> Playwright Test runner `test('test name', async ({ page }) => { ... })`.
- **Test Data Providers** -> JSON fixtures, parameterizes `test.describe` or environment-driven test data modules.

### 5. Equivalence Verification Strategy
Define the validation and equivalence roadmap for each planned test:
- Require structural action/assertion mapping logs.
- Mandate Playwright CLI compilation and lint checks (`npx tsc --noEmit`, ESLint/Playwright plugin).
- Require browser execution comparison against legacy test intent baseline.
- Flag unverified steps for live browser inspection via Playwright MCP integration.

## Output Schema Expectations
All planning outputs generated using this skill must conform to the system's `MigrationPlan` Pydantic state model, including:
- Categorized test inventory with classification status.
- Ranked migration order with explicitly declared prerequisites.
- Resource allocation and estimated transformation effort.
- Execution wave definitions and rollback/contingency notes.