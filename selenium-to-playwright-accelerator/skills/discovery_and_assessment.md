# Discovery & Assessment Skill Instructions

## Overview
This skill provides domain-specific instructions and decision logic for discovering legacy Selenium/Java test repositories, extracting structured test metadata, assessing migration readiness, and classifying test assets into deterministically governed migration categories.

The source Selenium repository MUST ALWAYS be treated as STRICTLY READ-ONLY.

---

## 1. Repository Discovery Protocol

### 1.1 Source Code Scanning
- Scan all Java source files (`.java`), build descriptors (`pom.xml`, `build.gradle`), and test suite configurations (`testng.xml`, JUnit runner classes).
- Parse Abstract Syntax Trees (AST) or structured regex blocks to identify:
  - Page Object Model (POM) classes and legacy page elements (`@FindBy`, `By.id`, `By.xpath`, `By.cssSelector`).
  - Test suites, test classes, and test methods (`@Test`, `@BeforeMethod`, `@AfterMethod`, `@BeforeClass`, `@AfterClass`, `@DataProvider`).
  - Utility and framework base classes (Driver factories, Wait helpers, Reporting wrappers).
  - Test data fixtures, property files, and environment configurations.

### 1.2 Inventory & Relationship Graph Creation
- Build a map connecting:
  - Test Method -> Page Objects Used -> Locators Referenced -> Custom Framework Utilities -> External Dependencies.
- Identify shared page objects and helper methods to prevent duplicate transformation work.

---

## 2. Classification Taxonomy (RETAIN / MIGRATE / REBUILD / RETIRE)

Every discovered test case and component must be assigned exactly one classification based on explicit heuristics:

### 2.1 MIGRATE
**Criteria:**
- Well-structured Page Object Model (POM) pattern implementation.
- Standard assertions (e.g., TestNG `Assert.assertEquals`, JUnit `assertEquals`, Hamcrest).
- Standard locators (`By.id`, `By.cssSelector`, straightforward XPaths).
- Active, passing or stable test execution history without extreme flakiness.
**Action:** Direct automated transformation into Playwright / TypeScript Page Objects and Tests.

### 2.2 REBUILD
**Criteria:**
- Deep coupling to deprecated Java custom frameworks (e.g., heavily wrapped custom WebDriver extensions, legacy reflection-based dynamic page loaders).
- Anti-patterns such as inline hardcoded sleeps (`Thread.sleep`), dynamic runtime code generation, or tight coupling to legacy desktop wrappers.
- High flakiness index or missing POM structure (e.g., thousand-line monolith test scripts with inline driver actions).
**Action:** Flag for structural re-architecting. Generate Playwright test skeletons using modern fixtures and clean page objects rather than direct line-by-line translation.

### 2.3 RETAIN
**Criteria:**
- Active operational utility code or external integration tests that must remain in Java for enterprise runtime compliance.
- Tests targeting legacy Java-specific desktop/hybrid bridges not supported in Web Playwright.
**Action:** Keep in source repository unmodified; document interface boundaries.

### 2.4 RETIRE
**Criteria:**
- Disabled or ignored tests (`@Ignore`, `@Test(enabled = false)`).
- Deprecated or dead test methods with no active execution runner or stale target endpoints.
- Duplicate test scripts or commented-out legacy code blocks.
**Action:** Exclude from migration scope; document rationalization in assessment report.

---

## 3. Assessment & Readiness Evaluation Metrics

Calculate numerical scores (0.0 to 1.0) and structural health metrics for each test case:

### 3.1 Health & Complexity Indicators
1. **Locator Health Score:**
   - High (1.0): Test IDs, dynamic-resistant CSS attributes, accessible ARIA roles.
   - Low (0.0 - 0.4): Absolute XPaths (`/html/body/div[3]/table/tr[2]/td[1]`), dynamic generated IDs (`id="button-12948"`).
2. **Dependency Coupling Score:**
   - Evaluates reliance on custom internal jars, legacy database utilities, or external Java-only libraries.
3. **Flakiness Risk Index:**
   - Counts explicit `Thread.sleep()`, explicit driver timeouts, arbitrary wait loops, and dynamic alert handling.
4. **Overall Readiness Index:**
   - Weighted average: `0.4 * POM_Conformance + 0.3 * Locator_Health + 0.3 * (1 - Flakiness_Index)`.

---

## 4. Test Intent & Equivalence Context Extraction

Extract structured test intent to enable downstream behavioural equivalence verification:

1. **Pre-conditions:** Test Setup, login states, database state fixtures.
2. **Action Sequence:** Chronological list of user interactions (Navigations, Clicks, Text Inputs, Selects).
3. **Assertion Map:** Target elements, expected states, assertion types (Visibility, Text Match, Count, Attribute value).
4. **Post-conditions:** Cleanup, logout, state teardown.

---

## 5. Output Schema Expectation

The capability must produce structured output conforming to the system migration state schema:

```json
{
  "discovered_tests": [
    {
      "test_id": "TC_LOGIN_001",
      "name": "testValidUserLogin",
      "source_file_path": "src/test/java/com/example/tests/LoginTest.java",
      "class_name": "com.example.tests.LoginTest",
      "classification": "MIGRATE",
      "classification_reason": "Standard TestNG test utilizing clean POM structure and stable CSS selectors.",
      "readiness_score": 0.88,
      "page_objects_used": ["LoginPage", "DashboardPage"],
      "locators_count": 8,
      "fragile_locators_count": 1,
      "hardcoded_sleeps_count": 0,
      "extracted_intent": {
        "preconditions": ["Navigate to Base URL"],
        "actions": [
          "Enter username in #username",
          "Enter password in #password",
          "Click #login-btn"
        ],
        "assertions": [
          "Verify URL contains '/dashboard'",
          "Verify element .welcome-header is visible with text 'Welcome'"
        ]
      }
    }
  ],
  "summary": {
    "total_discovered": 1,
    "migrate_count": 1,
    "rebuild_count": 0,
    "retain_count": 0,
    "retire_count": 0,
    "average_readiness_score": 0.88
  }
}
```