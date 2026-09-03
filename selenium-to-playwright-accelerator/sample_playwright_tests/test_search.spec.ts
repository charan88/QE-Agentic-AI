import { test, expect } from '@playwright/test';

/**
 * Migrated Test Suite: SearchFunctionalityTest
 * Source: com.example.selenium.tests.SearchFunctionalityTest (Selenium Java)
 * Target: Playwright TypeScript Spec
 */
test.describe('Search Functionality Suite (Migrated)', () => {
  test.beforeEach(async ({ page }) => {
    // Navigate to application base URL
    const baseUrl = process.env.BASE_URL || 'https://demo.playwright.dev/todomvc/';
    await page.goto(baseUrl);
    await page.waitForLoadState('domcontentloaded');
  });

  test('TC001_ExecuteSearchQueryAndVerifyResult', async ({ page }) => {
    // Legacy Selenium: driver.findElement(By.cssSelector(".new-todo")).sendKeys("Execute Migration Agent Check" + Keys.ENTER);
    const searchInput = page.getByPlaceholder('What needs to be done?');
    await expect(searchInput).toBeVisible();

    // Perform search / item entry
    const searchQuery = 'Execute Migration Agent Check';
    await searchInput.fill(searchQuery);
    await searchInput.press('Enter');

    // Assertion: Verify item appears in result list
    const resultItem = page.getByTestId('todo-title').filter({ hasText: searchQuery });
    await expect(resultItem).toBeVisible();
    await expect(resultItem).toHaveText(searchQuery);
  });

  test('TC002_FilterSearchResultsByStatus', async ({ page }) => {
    const searchInput = page.getByPlaceholder('What needs to be done?');

    // Add multiple query items
    await searchInput.fill('Active Task Item');
    await searchInput.press('Enter');

    await searchInput.fill('Completed Task Item');
    await searchInput.press('Enter');

    // Mark second item as completed
    const secondItem = page.getByTestId('todo-item').filter({ hasText: 'Completed Task Item' });
    await secondItem.getByRole('checkbox', { name: 'Toggle Todo' }).check();

    // Filter by 'Active'
    await page.getByRole('link', { name: 'Active' }).click();
    await expect(page.getByTestId('todo-title').filter({ hasText: 'Active Task Item' })).toBeVisible();
    await expect(page.getByTestId('todo-title').filter({ hasText: 'Completed Task Item' })).not.toBeVisible();

    // Filter by 'Completed'
    await page.getByRole('link', { name: 'Completed' }).click();
    await expect(page.getByTestId('todo-title').filter({ hasText: 'Completed Task Item' })).toBeVisible();
    await expect(page.getByTestId('todo-title').filter({ hasText: 'Active Task Item' })).not.toBeVisible();
  });

  test('TC003_ClearSearchResults', async ({ page }) => {
    const searchInput = page.getByPlaceholder('What needs to be done?');
    await searchInput.fill('Task to be cleared');
    await searchInput.press('Enter');

    const item = page.getByTestId('todo-item').filter({ hasText: 'Task to be cleared' });
    await item.getByRole('checkbox', { name: 'Toggle Todo' }).check();

    const clearButton = page.getByRole('button', { name: 'Clear completed' });
    await expect(clearButton).toBeVisible();
    await clearButton.click();

    await expect(item).not.toBeVisible();
  });
});