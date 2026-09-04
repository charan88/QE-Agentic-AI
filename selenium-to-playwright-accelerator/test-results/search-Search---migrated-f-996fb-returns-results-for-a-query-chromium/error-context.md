# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: search.spec.ts >> Search - migrated from sample_selenium_tests/test_search.java >> returns results for a query
- Location: tests\search.spec.ts:5:7

# Error details

```
Test timeout of 30000ms exceeded.
```

```
Error: locator.fill: Test timeout of 30000ms exceeded.
Call log:
  - waiting for locator('#search-input')

```

# Page snapshot

```yaml
- generic [ref=e2]:
  - heading "Example Domain" [level=1] [ref=e3]
  - paragraph [ref=e4]: This domain is for use in documentation examples without needing permission. Avoid use in operations.
  - paragraph [ref=e5]:
    - link "Learn more" [ref=e6] [cursor=pointer]:
      - /url: https://iana.org/domains/example
```

# Test source

```ts
  1  | import { expect, Locator, Page } from '@playwright/test';
  2  | 
  3  | export class SearchPage {
  4  |   readonly input: Locator;
  5  |   readonly submit: Locator;
  6  |   readonly results: Locator;
  7  |   readonly alert: Locator;
  8  | 
  9  |   constructor(private readonly page: Page) {
  10 |     this.input = page.locator('#search-input');
  11 |     this.submit = page.locator('button[type="submit"], #search-button').first();
  12 |     this.results = page.locator('.search-results');
  13 |     this.alert = page.locator('#alert-message');
  14 |   }
  15 | 
  16 |   async open(): Promise<void> {
  17 |     const searchBaseUrl = process.env.SEARCH_BASE_URL ?? 'https://example.com';
  18 |     await this.page.goto(new URL('/search', searchBaseUrl).toString());
  19 |   }
  20 | 
  21 | 
  22 |   async search(term: string): Promise<void> {
> 23 |     await this.input.fill(term);
     |                      ^ Error: locator.fill: Test timeout of 30000ms exceeded.
  24 |     await this.submit.click();
  25 |   }
  26 | 
  27 |   async expectResultContaining(term: string): Promise<void> {
  28 |     await expect(this.results).toBeVisible();
  29 |     await expect(this.results.locator('.result-item').first().locator('h3')).toContainText(term);
  30 |   }
  31 | }
  32 | 
```