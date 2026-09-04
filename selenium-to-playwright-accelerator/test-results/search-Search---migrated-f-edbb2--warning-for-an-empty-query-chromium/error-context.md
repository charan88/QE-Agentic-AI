# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: search.spec.ts >> Search - migrated from sample_selenium_tests/test_search.java >> shows a warning for an empty query
- Location: tests\search.spec.ts:12:7

# Error details

```
Test timeout of 30000ms exceeded.
```

```
Error: locator.click: Test timeout of 30000ms exceeded.
Call log:
  - waiting for locator('button[type="submit"], #search-button').first()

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
  1  | import { expect, test } from '@playwright/test';
  2  | import { SearchPage } from '../pages/search.page';
  3  | 
  4  | test.describe('Search - migrated from sample_selenium_tests/test_search.java', () => {
  5  |   test('returns results for a query', async ({ page }) => {
  6  |     const search = new SearchPage(page);
  7  |     await search.open();
  8  |     await search.search('Playwright Migration');
  9  |     await search.expectResultContaining('Playwright');
  10 |   });
  11 | 
  12 |   test('shows a warning for an empty query', async ({ page }) => {
  13 |     const search = new SearchPage(page);
  14 |     await search.open();
> 15 |     await search.submit.click();
     |                         ^ Error: locator.click: Test timeout of 30000ms exceeded.
  16 |     await expect(search.alert).toHaveText('Please enter a search term');
  17 |   });
  18 | });
  19 | 
```