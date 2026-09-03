import os
import json
import hashlib
from datetime import datetime
from typing import Dict, List, Optional, Any
from pathlib import Path
from pydantic import BaseModel, Field

from migration_state import (
    TestCase,
    Classification,
    ValidationResult,
    Evidence,
    MigrationPlan,
)
from playwright_cli_runner import PlaywrightCLIRunner


class GeneratedFile(BaseModel):
    file_path: str = Field(..., description="Relative path of generated file")
    content: str = Field(..., description="File content")
    file_type: str = Field(..., description="Type: fixture, page_object, config, util, test")
    checksum: Optional[str] = Field(None, description="SHA256 checksum for deduplication")


class FrameworkConfig(BaseModel):
    project_name: str = Field(default="migrated-playwright-project", description="Project name")
    output_dir: str = Field(default="./output", description="Output directory for generated files")
    language: str = Field(default="typescript", description="Target language")
    test_framework: str = Field(default="playwright", description="Test framework")
    include_page_objects: bool = Field(default=True, description="Generate page object pattern")
    include_fixtures: bool = Field(default=True, description="Generate test fixtures")
    include_utilities: bool = Field(default=True, description="Generate utility modules")
    base_url: Optional[str] = Field(None, description="Base URL for tests")
    headless: bool = Field(default=True, description="Run tests headless")


class FrameworkGenerationState(BaseModel):
    test_case: Optional[TestCase] = None
    migration_plan: Optional[MigrationPlan] = None
    framework_config: FrameworkConfig = Field(default_factory=FrameworkConfig)
    generated_files: List[GeneratedFile] = Field(default_factory=list)
    generated_at: Optional[str] = Field(None, description="ISO-8601 timestamp")
    errors: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    status: str = Field(default="initialized", description="Current generation status")


class FrameworkGenerationAgent:
    """
    Agent responsible for generating Playwright test framework files,
    fixtures, page objects, and configuration for the output repository.
    """

    def __init__(
        self,
        output_dir: str = "./output",
        project_name: str = "migrated-playwright-project",
        base_url: Optional[str] = None,
        include_page_objects: bool = True,
        include_fixtures: bool = True,
        include_utilities: bool = True,
    ):
        self.output_dir = Path(output_dir)
        self.project_name = project_name
        self.base_url = base_url or os.getenv("PLAYWRIGHT_BASE_URL", "http://localhost:3000")
        self.include_page_objects = include_page_objects
        self.include_fixtures = include_fixtures
        self.include_utilities = include_utilities
        self.cli_runner = PlaywrightCLIRunner()

    def generate_framework(self, state: FrameworkGenerationState) -> FrameworkGenerationState:
        """
        Main entry point for framework generation.
        Orchestrates the generation of all framework components.
        """
        state.status = "generating"
        state.generated_at = datetime.utcnow().isoformat() + "Z"

        try:
            self._ensure_output_directory()

            self._generate_package_json(state)
            self._generate_playwright_config(state)
            self._generate_test_config(state)

            if self.include_fixtures:
                self._generate_fixtures(state)

            if self.include_page_objects:
                self._generate_page_objects(state)

            if self.include_utilities:
                self._generate_utilities(state)

            self._generate_readme(state)
            self._generate_gitignore(state)

            state.status = "completed"
        except Exception as e:
            state.errors.append(str(e))
            state.status = "failed"

        return state

    def _ensure_output_directory(self) -> None:
        """Create the output directory structure."""
        directories = [
            self.output_dir / "src" / "tests",
            self.output_dir / "src" / "page-objects",
            self.output_dir / "src" / "fixtures",
            self.output_dir / "src" / "utils",
            self.output_dir / "src" / "config",
        ]
        for directory in directories:
            directory.mkdir(parents=True, exist_ok=True)

    def _generate_package_json(self, state: FrameworkGenerationState) -> None:
        """Generate package.json for the Playwright project."""
        package_json = {
            "name": self.project_name,
            "version": "1.0.0",
            "description": "Migrated Playwright test suite from Selenium",
            "main": "index.js",
            "scripts": {
                "test": "playwright test",
                "test:headed": "playwright test --headed",
                "test:debug": "playwright test --debug",
                "test:ui": "playwright test --ui",
                "test:report": "playwright show-report",
                "lint": "eslint src --ext .ts",
                "lint:fix": "eslint src --ext .ts --fix",
                "build": "tsc --noEmit",
            },
            "devDependencies": {
                "@playwright/test": "^1.40.0",
                "@types/node": "^20.10.0",
                "@typescript-eslint/eslint-plugin": "^6.15.0",
                "@typescript-eslint/parser": "^6.15.0",
                "eslint": "^8.56.0",
                "typescript": "^5.3.0",
            },
            "dependencies": {
                "dotenv": "^16.3.1",
            },
        }

        content = json.dumps(package_json, indent=2)
        generated_file = GeneratedFile(
            file_path="package.json",
            content=content,
            file_type="config",
            checksum=self._compute_checksum(content),
        )
        state.generated_files.append(generated_file)

    def _generate_playwright_config(self, state: FrameworkGenerationState) -> None:
        """Generate Playwright configuration file."""
        config_ts = f'''import {{ defineConfig, devices }} from '@playwright/test';

export default defineConfig({{
  testDir: './src/tests',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  workers: process.env.CI ? 1 : undefined,
  reporter: [
    ['html'],
    ['json', {{ outputFile: 'test-results/results.json' }}],
  ],
  use: {{
    baseURL: '{self.base_url}',
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
  }},
  projects: [
    {{
      name: 'chromium',
      use: {{ ...devices['Desktop Chrome'] }},
    }},
    {{
      name: 'firefox',
      use: {{ ...devices['Desktop Firefox'] }},
    }},
    {{
      name: 'webkit',
      use: {{ ...devices['Desktop Safari'] }},
    }},
    {{
      name: 'Mobile Chrome',
      use: {{ ...devices['Pixel 5'] }},
    }},
    {{
      name: 'Mobile Safari',
      use: {{ ...devices['iPhone 12'] }},
    }},
  ],
  webServer: {{
    command: 'npm run start',
    url: '{self.base_url}',
    reuseExistingServer: !process.env.CI,
  }},
}});
'''

        generated_file = GeneratedFile(
            file_path="playwright.config.ts",
            content=config_ts,
            file_type="config",
            checksum=self._compute_checksum(config_ts),
        )
        state.generated_files.append(generated_file)

    def _generate_test_config(self, state: FrameworkGenerationState) -> None:
        """Generate test environment configuration."""
        config_content = f'''export const config = {{
  baseUrl: '{self.base_url}',
  timeout: 30000,
  slowTimeout: 60000,
  retries: {{
    onPass: 0,
    onFail: 2,
  }},
  viewport: {{
    width: 1280,
    height: 720,
  }},
  navigationTimeout: 30000,
  actionTimeout: 10000,
}};

export const environments = {{
  dev: {{ baseUrl: 'http://localhost:3000' }},
  staging: {{ baseUrl: 'https://staging.example.com' }},
  prod: {{ baseUrl: 'https://example.com' }},
}};
'''

        generated_file = GeneratedFile(
            file_path="src/config/test.config.ts",
            content=config_content,
            file_type="config",
            checksum=self._compute_checksum(config_content),
        )
        state.generated_files.append(generated_file)

    def _generate_fixtures(self, state: FrameworkGenerationState) -> None:
        """Generate Playwright test fixtures."""
        fixtures_content = '''import { test as base, Page, BrowserContext } from '@playwright/test';
import { config } from '../config/test.config';

export interface TestFixtures {
  page: Page;
  baseUrl: string;
  takeScreenshot: (name: string) => Promise<void>;
}

export interface WorkerFixtures {
  browserContext: BrowserContext;
}

export const test = base.extend<TestFixtures>({
  baseUrl: async ({}, use) => {
    await use(config.baseUrl);
  },

  takeScreenshot: async ({ page }, use) => {
    await use(async (name: string) => {
      const timestamp = new Date().toISOString().replace(/[:.]/g, '-');
      await page.screenshot({ 
        path: `test-results/screenshots/${name}-${timestamp}.png`,
        fullPage: true 
      });
    });
  },
});

export { expect } from '@playwright/test';
'''

        generated_file = GeneratedFile(
            file_path="src/fixtures/test.fixtures.ts",
            content=fixtures_content,
            file_type="fixture",
            checksum=self._compute_checksum(fixtures_content),
        )
        state.generated_files.append(generated_file)

        api_fixtures = '''import { Page, request, APIRequestContext } from '@playwright/test';

export interface ApiFixtures {
  apiRequest: APIRequestContext;
  apiResponse: any;
}

export const apiTest = request.newContext({
  baseURL: process.env.API_BASE_URL || 'http://localhost:3000/api',
  extraHTTPHeaders: {
    'Content-Type': 'application/json',
  },
});

export async function createApiClient(token?: string): Promise<APIRequestContext> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
  };
  
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }

  return request.newContext({
    baseURL: process.env.API_BASE_URL || 'http://localhost:3000/api',
    extraHTTPHeaders: headers,
  });
}
'''

        generated_file = GeneratedFile(
            file_path="src/fixtures/api.fixtures.ts",
            content=api_fixtures,
            file_type="fixture",
            checksum=self._compute_checksum(api_fixtures),
        )
        state.generated_files.append(generated_file)

    def _generate_page_objects(self, state: FrameworkGenerationState) -> None:
        """Generate base page object and utilities."""
        base_page_object = '''import { Page, Locator, expect } from '@playwright/test';

export abstract class BasePage {
  protected page: Page;
  protected readonly baseUrl: string;

  constructor(page: Page, baseUrl?: string) {
    this.page = page;
    this.baseUrl = baseUrl || '';
  }

  async navigate(path: string = ''): Promise<void> {
    const url = `${this.baseUrl}${path}`;
    await this.page.goto(url, { waitUntil: 'networkidle' });
  }

  async waitForSelector(selector: string, timeout: number = 30000): Promise<Locator> {
    return this.page.locator(selector).first();
  }

  async click(selector: string, options?: any): Promise<void> {
    await this.page.click(selector, options);
  }

  async fill(selector: string, value: string): Promise<void> {
    await this.page.fill(selector, value);
  }

  async getText(selector: string): Promise<string> {
    return this.page.locator(selector).first().textContent() || '';
  }

  async isVisible(selector: string): Promise<boolean> {
    return this.page.locator(selector).first().isVisible();
  }

  async waitForNavigation(callback: () => Promise<void>): Promise<void> {
    await Promise.all([
      this.page.waitForNavigation(),
      callback(),
    ]);
  }

  protected async safeClick(selector: string, options?: any): Promise<boolean> {
    try {
      await this.click(selector, options);
      return true;
    } catch (error) {
      console.error(`Failed to click selector: ${selector}`, error);
      return false;
    }
  }

  protected async safeFill(selector: string, value: string): Promise<boolean> {
    try {
      await this.fill(selector, value);
      return true;
    } catch (error) {
      console.error(`Failed to fill selector: ${selector}`, error);
      return false;
    }
  }
}

export class PageManager {
  private pages: Map<string, BasePage> = new Map();

  constructor(page: Page, baseUrl?: string) {
    this.page = page;
    this.baseUrl = baseUrl || '';
  }

  private page: Page;
  private baseUrl: string;

  registerPage<T extends BasePage>(name: string, pageClass: new (page: Page) => T): void {
    this.pages.set(name, new pageClass(this.page));
  }

  getPage<T extends BasePage>(name: string): T {
    const page = this.pages.get(name);
    if (!page) {
      throw new Error(`Page not registered: ${name}`);
    }
    return page as T;
  }
}
'''

        generated_file = GeneratedFile(
            file_path="src/page-objects/base.page.ts",
            content=base_page_object,
            file_type="page_object",
            checksum=self._compute_checksum(base_page_object),
        )
        state.generated_files.append(generated_file)

    def _generate_utilities(self, state: FrameworkGenerationState) -> None:
        """Generate utility modules."""
        wait_utils = '''import { Page, Locator, expect } from '@playwright/test';

export async function waitForElement(
  page: Page,
  selector: string,
  options?: { state?: 'attached' | 'detached' | 'visible' | 'hidden'; timeout?: number }
): Promise<Locator> {
  const locator = page.locator(selector);
  await locator.waitFor(options);
  return locator;
}

export async function waitForElement消失了(
  page: Page,
  selector: string,
  timeout: number = 30000
): Promise<void> {
  await expect(page.locator(selector)).toBeHidden({ timeout });
}

export async function waitForUrl(page: Page, urlPattern: string | RegExp, timeout: number = 30000): Promise<void> {
  await page.waitForURL(urlPattern, { timeout });
}

export async function waitForNetworkIdle(page: Page, timeout: number = 30000): Promise<void> {
  await page.waitForLoadState('networkidle', { timeout });
}

export async function retryOperation<T>(
  operation: () => Promise<T>,
  maxRetries: number = 3,
  delayMs: number = 1000
): Promise<T> {
  let lastError: Error;
  
  for (let attempt = 0; attempt < maxRetries; attempt++) {
    try {
      return await operation();
    } catch (error) {
      lastError = error as Error;
      if (attempt < maxRetries - 1) {
        await new Promise(resolve => setTimeout(resolve, delayMs));
      }
    }
  }
  
  throw lastError!;
}

export async function waitForElementClickable(
  page: Page,
  selector: string,
  timeout: number = 30000
): Promise<Locator> {
  const locator = page.locator(selector);
  await locator.click({ timeout, trial: true });
  return locator;
}
'''

        generated_file = GeneratedFile(
            file_path="src/utils/wait.utils.ts",
            content=wait_utils,
            file_type="util",
            checksum=self._compute_checksum(wait_utils),
        )
        state.generated_files.append(generated_file)

        assertion_utils = '''import { Page, Locator, expect } from '@playwright/test';

export class CustomAssertions {
  static async toHaveText(locator: Locator, expected: string | RegExp, timeout: number = 30000): Promise<void> {
    await expect(locator).toHaveText(expected, { timeout });
  }

  static async toBeVisible(locator: Locator, timeout: number = 30000): Promise<void> {
    await expect(locator).toBeVisible({ timeout });
  }

  static async toBeHidden(locator: Locator, timeout: number = 30000): Promise<void> {
    await expect(locator).toBeHidden({ timeout });
  }

  static async toContainText(page: Page, text: string, timeout: number = 30000): Promise<void> {
    await expect(page.getByText(text)).toBeVisible({ timeout });
  }

  static async toHaveUrl(page: Page, url: string | RegExp, timeout: number = 30000): Promise<void> {
    await expect(page).toHaveURL(url, { timeout });
  }

  static async toHaveTitle(page: Page, title: string | RegExp, timeout: number = 30000): Promise<void> {
    await expect(page).toHaveTitle(title, { timeout });
  }

  static async toBeChecked(locator: Locator, timeout: number = 30000): Promise<void> {
    await expect(locator).toBeChecked({ timeout });
  }

  static async toBeEnabled(locator: Locator, timeout: number = 30000): Promise<void> {
    await expect(locator).toBeEnabled({ timeout });
  }

  static async toBeDisabled(locator: Locator, timeout: number = 30000): Promise<void> {
    await expect(locator).toBeDisabled({ timeout });
  }

  static async toHaveValue(locator: Locator, value: string, timeout: number = 30000): Promise<void> {
    await expect(locator).toHaveValue(value, { timeout });
  }

  static async toHaveCount(locator: Locator, count: number, timeout: number = 30000): Promise<void> {
    await expect(locator).toHaveCount(count, { timeout });
  }
}

export async function assertPageTitle(page: Page, expectedTitle: string | RegExp): Promise<boolean> {
  try {
    await expect(page).toHaveTitle(expectedTitle);
    return true;
  } catch (error) {
    console.error('Page title assertion failed:', error);
    return false;
  }
}

export async function assertElementExists(page: Page, selector: string): Promise<boolean> {
  const count = await page.locator(selector).count();
  return count > 0;
}

export async function assertAllElementsVisible(page: Page, selectors: string[]): Promise<boolean> {
  for (const selector of selectors) {
    const isVisible = await page.locator(selector).first().isVisible();
    if (!isVisible) {
      return false;
    }
  }
  return true;
}
'''

        generated_file = GeneratedFile(
            file_path="src/utils/assertion.utils.ts",
            content=assertion_utils,
            file_type="util",
            checksum=self._compute_checksum(assertion_utils),
        )
        state.generated_files.append(generated_file)

    def _generate_readme(self, state: FrameworkGenerationState) -> None:
        """Generate project README."""
        readme_content = f'''# {self.project_name}

Migrated Playwright test suite generated from Selenium source code.

## Project Structure

```
{self.project_name}/
├── package.json
├── playwright.config.ts
├── src/
│   ├── tests/           # Test files
│   ├── page-objects/    # Page object models
│   ├── fixtures/        # Test fixtures
│   ├── utils/           # Utility functions
│   └── config/          # Configuration files
└── test-results/        # Test execution artifacts
```

## Prerequisites

- Node.js >= 18.x
- npm >= 9.x
- Playwright browsers installed

## Installation

```bash
npm install
npx playwright install
```

## Running Tests

```bash
# Run all tests
npm test

# Run tests in headed mode
npm run test:headed

# Run with UI mode
npm run test:ui

# Debug tests
npm run test:debug
```

## Viewing Reports

```bash
npm run test:report
```

## Migration Notes

- Framework generated automatically from Selenium source
- Page objects follow the standard Playwright patterns
- Fixtures provide typed test context
- Utilities include wait helpers and custom assertions
'''

        generated_file = GeneratedFile(
            file_path="README.md",
            content=readme_content,
            file_type="documentation",
            checksum=self._compute_checksum(readme_content),
        )
        state.generated_files.append(generated_file)

    def _generate_gitignore(self, state: FrameworkGenerationState) -> None:
        """Generate .gitignore for the project."""
        gitignore_content = '''# Dependencies
node_modules/
package-lock.json

# Build outputs
dist/
build/

# Test results
test-results/
playwright-report/
playwright/.cache/

# Environment
.env
.env.local
.env.*.local

# IDE
.vscode/
.idea/
*.swp
*.swo

# OS
.DS_Store
Thumbs.db

# Logs
*.log
npm-debug.log*

# Coverage
coverage/
.nyc_output/

# Temporary files
tmp/
temp/
'''

        generated_file = GeneratedFile(
            file_path=".gitignore",
            content=gitignore_content,
            file_type="configuration",
            checksum=self._compute_checksum(gitignore_content),
        )
        state.generated_files.append(generated_file)

    def _compute_checksum(self, content: str) -> str:
        """Compute SHA256 checksum for content deduplication."""
        return hashlib.sha256(content.encode()).hexdigest()

    def write_files_to_disk(self, state: FrameworkGenerationState) -> FrameworkGenerationState:
        """Write all generated files to the output directory."""
        for generated_file in state.generated_files:
            file_path = self.output_dir / generated_file.file_path
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(generated_file.content, encoding='utf-8')
        
        return state

    def generate_test_from_selenium(
        self,
        selenium_code: str,
        test_name: str,
        description: str = ""
    ) -> str:
        """
        Generate a Playwright test file from Selenium code.
        This is a template generator - actual transformation
        is handled by the transformation_agent.
        """
        test_template = f'''import {{ test, expect }} from '@playwright/test';

/**
 * Migrated from Selenium
 * Original description: {description}
 */
test('{test_name}', async ({{ page }}) => {{
  // TODO: Review and finalize migrated implementation
  // Original Selenium code needs review for:
  // - Locator strategies
  // - Wait conditions
  // - Assertion patterns
  
  // Placeholder for migrated test logic
  throw new Error('Test migration requires review');
}});
'''
        return test_template


def create_framework_agent(
    output_dir: str = "./output",
    project_name: str = "migrated-playwright-project",
    base_url: Optional[str] = None,
) -> FrameworkGenerationAgent:
    """
    Factory function to create a configured FrameworkGenerationAgent.
    """
    return FrameworkGenerationAgent(
        output_dir=output_dir,
        project_name=project_name,
        base_url=base_url,
    )


if __name__ == "__main__":
    import sys
    
    output = sys.argv[1] if len(sys.argv) > 1 else "./output"
    name = sys.argv[2] if len(sys.argv) > 2 else "migrated-playwright-project"
    url = sys.argv[3] if len(sys.argv) > 3 else None

    agent = create_framework_agent(output_dir=output, project_name=name, base_url=url)
    state = FrameworkGenerationState(
        framework_config=FrameworkConfig(
            output_dir=output,
            project_name=name,
            base_url=url,
        )
    )
    
    result_state = agent.generate_framework(state)
    agent.write_files_to_disk(result_state)
    
    print(f"Generated {len(result_state.generated_files)} files in {output}")
    if result_state.errors:
        print(f"Errors: {result_state.errors}")
    if result_state.warnings:
        print(f"Warnings: {result_state.warnings}")