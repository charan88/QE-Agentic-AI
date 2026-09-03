# Transformation Skill – Selenium (Java) → Playwright (TypeScript)

## Purpose
Provide deterministic, reproducible guidance for the **Transformation Agent** to convert Selenium‑based Java test code into Playwright‑based TypeScript while preserving test intent, assertions, and locator semantics.

## Scope
- Handles **UI interaction** (click, sendKeys, select, hover, drag‑and‑drop, etc.).
- Handles **assertions** (JUnit/TestNG `assert*`, `verify*`, `softAssert`, `expect` patterns).
- Handles **setup/teardown** (`@Before`, `@After`, `@BeforeClass`, `@AfterClass`).
- Handles **page‑object pattern** (Java classes extending a base page, fields annotated with `@FindBy`).
- Leaves **non‑UI logic** (business calculations, DB calls) untouched; they are copied verbatim into a utility module.

## Input Schema (`SeleniumTestCase`)
```json
{
  "file_path": "string",               // absolute path to the Java source file
  "class_name": "string",
  "package": "string",
  "imports": ["string"],
  "methods": [
    {
      "name": "string",
      "annotations": ["string"],      // e.g., @Test, @Before
      "body": "string"                // raw Java source of the method
    }
  ],
  "page_objects": [
    {
      "class_name": "string",
      "locators": [
        {
          "field_name": "string",
          "strategy": "string",       // id, css, xpath, name, etc.
          "value": "string"
        }
      ]
    }
  ]
}
```

## Output Schema (`PlaywrightTestCase`)
```json
{
  "file_path": "string",               // target .ts file location in the output repo
  "module_name": "string",             // derived from original package/class
  "imports": ["string"],
  "fixtures": ["string"],              // e.g., test.use({ baseURL })
  "test_cases": [
    {
      "name": "string",
      "annotations": [],               // retained for documentation only
      "body": "string"                 // TypeScript source of the test
    }
  ],
  "page_objects": [
    {
      "class_name": "string",
      "locators": [
        {
          "field_name": "string",
          "selector": "string"         // Playwright selector string
        }
      ]
    }
  ],
  "metadata": {
    "original_file": "string",
    "transformation_timestamp": "ISO8601"
  }
}
```

## Transformation Steps

1. **Parse Java AST**  
   - Use `javalang` or `javaparser` to build a syntax tree.  
   - Identify test methods (`@Test`), lifecycle hooks (`@Before*`, `@After*`), and page‑object classes.

2. **Map Imports**  
   - Replace Selenium imports (`org.openqa.selenium.*`, `org.openqa.selenium.support.*`) with Playwright imports (`@playwright/test`).  
   - Preserve any third‑party utility imports; copy them verbatim to a `utils/` folder.

3. **Convert Locators**  
   - For each `@FindBy` (or `By.*`) entry, translate the strategy to a Playwright selector:  
     | Selenium strategy | Playwright selector |
     |-------------------|--------------------|
     | `id`              | `#value`           |
     | `name`            | `[name="value"]`   |
     | `css`             | `value`            |
     | `xpath`           | `xpath=...`        |
     | `className`       | `.value`           |
   - Store the mapping in the `page_objects` section for later MCP validation.

4. **Rewrite Interaction Calls**  
   - `driver.findElement(...).click()` → `await page.click(selector)`  
   - `driver.findElement(...).sendKeys("text")` → `await page.fill(selector, "text")` (or `type` if incremental)  
   - `new SelectElement(...).selectByVisibleText("opt")` → `await page.selectOption(selector, { label: "opt" })`  
   - `Actions` → Playwright’s `page.hover`, `page.dragTo`, etc.  
   - Preserve explicit waits (`Thread.sleep`, `WebDriverWait`) by converting to `await page.waitForTimeout(ms)` or appropriate Playwright waiting APIs (`waitForSelector`, `waitForLoadState`).

5. **Translate Assertions**  
   - `assertEquals(a, b)` → `expect(a).toBe(b)`  
   - `assertTrue(condition)` → `expect(condition).toBeTruthy()`  
   - `assertFalse(condition)` → `expect(condition).toBeFalsy()`  
   - For element‑state assertions (`isDisplayed`, `isEnabled`) use Playwright’s `expect(page.locator(selector)).toBeVisible()` etc.

6. **Lifecycle Hooks**  
   - `@BeforeClass` / `@AfterClass` → `test.beforeAll` / `test.afterAll`  
   - `@Before` / `@After` → `test.beforeEach` / `test.afterEach`  
   - Insert the generated hooks at the top of the test file.

7. **Page‑Object Generation**  
   - Create a TypeScript class per original page object.  
   - Export a constructor accepting `page: Page`.  
   - Convert each locator field to a getter returning `page.locator("<selector>")`.  
   - Move interaction methods unchanged except for locator usage (replace field access with the getter).

8. **Preserve Comments & Documentation**  
   - Copy Javadoc blocks as TypeScript comment blocks (`/** ... */`).  
   - Keep `@author`, `@since` metadata for traceability.

9. **Formatting & Linting**  
   - Run `prettier` with the Playwright preset on the generated `.ts` files.  
   - Ensure `eslint` passes with the Playwright plugin configuration.

10. **Emit Structured Output**  
    - Populate the `PlaywrightTestCase` JSON schema with file paths, imports, generated test bodies, and locator mapping.  
    - Attach a `metadata.transformation_timestamp`.

## Edge‑Case Handling

| Edge case | Strategy |
|-----------|----------|
| **Dynamic locators built at runtime** (e.g., `String xpath = "//div[" + i + "]"` ) | Emit a comment `// TODO: Verify dynamic selector conversion` and keep the original Java string in a helper function. |
| **Custom Selenium extensions** (e.g., `FluentWait`, custom `WebElement` wrappers) | Copy the wrapper class verbatim to `utils/` and reference it from the generated test. |
| **Multiple driver instances** | Generate separate `Page` objects (`const pageA = await context.newPage()`) and map each driver variable accordingly. |
| **TestNG data providers** | Convert to Playwright’s `test.describe.parallel` with parameterized fixtures; include a comment linking back to the original provider. |
| **Hard‑coded thread sleeps** | Replace with explicit Playwright waits where possible; otherwise retain `await page.waitForTimeout(ms)`. |
| **Unsupported Selenium APIs** (e.g., `Robot`, `Alert` handling) | Insert a `// TODO: Manual migration required – Alert handling` placeholder and copy the Java code to a utility file. |

## Validation Hooks (used by Validation Agent)

- After transformation, the agent must emit a **Locator Mapping** list (`field_name → selector`).  
- The **Locator Intelligence Agent** will query Playwright MCP with each selector; any selector that returns *no match* must be flagged for healing.  
- The **Behavioural Equivalence Agent** receives the structured intent (extracted from the Java AST) and the generated Playwright intent; it will compare them before execution.

## Idempotency & Determinism

- The transformation must be **pure**: given identical input `SeleniumTestCase`, the output `PlaywrightTestCase` must be byte‑for‑byte identical across runs.  
- Use deterministic ordering for imports, methods, and locator entries (alphabetical).  
- Do **not** embed timestamps or random IDs inside the generated source; only the `metadata.transformation_timestamp` field may contain a runtime value.

## Example (excerpt)

**Java (input)**
```java
@FindBy(id = "login")
private WebElement loginBtn;

@Test
public void shouldLogin() {
    driver.findElement(By.id("username")).sendKeys("admin");
    driver.findElement(By.id("password")).sendKeys("secret");
    loginBtn.click();
    assertTrue(driver.findElement(By.id("welcome")).isDisplayed());
}
```

**Generated TypeScript (output)**
```ts
import { test, expect, Page } from '@playwright/test';

class LoginPage {
  readonly page: Page;
  constructor(page: Page) { this.page = page; }

  get loginBtn() { return this.page.locator('#login'); }
}

test('shouldLogin', async ({ page }) => {
  const loginPage = new LoginPage(page);
  await page.fill('#username', 'admin');
  await page.fill('#password', 'secret');
  await loginPage.loginBtn.click();
  await expect(page.locator('#welcome')).toBeVisible();
});
```

**Locator Mapping (metadata)**
```json
{
  "loginBtn": "#login",
  "username": "#username",
  "password": "#password",
  "welcome": "#welcome"
}
```

---

*End of transformation skill definition.*