import { expect, test } from '@playwright/test';
import { SearchPage } from '../pages/search.page';

test.describe('Search - migrated from sample_selenium_tests/test_search.java', () => {
  test('returns results for a query', async ({ page }) => {
    const search = new SearchPage(page);
    await search.open();
    await search.search('Playwright Migration');
    await search.expectResultContaining('Playwright');
  });

  test('shows a warning for an empty query', async ({ page }) => {
    const search = new SearchPage(page);
    await search.open();
    await search.submit.click();
    await expect(search.alert).toHaveText('Please enter a search term');
  });
});
