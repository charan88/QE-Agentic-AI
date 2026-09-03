import { test, expect } from '@playwright/test';

/**
 * Migrated Playwright Test: Login Functionality
 * Original Source: Selenium/Java TestLogin.java
 * Classification: MIGRATE
 */

test.describe('Authentication - Login Suite', () => {
  test.beforeEach(async ({ page }) => {
    const baseUrl = process.env.BASE_URL || 'https://the-internet.herokuapp.com';
    await page.goto(`${baseUrl}/login`);
  });

  test('should log in successfully with valid credentials', async ({ page }) => {
    const username = process.env.TEST_USERNAME || 'tomsmith';
    const password = process.env.TEST_PASSWORD || 'SuperSecretPassword!';

    await page.locator('#username').fill(username);
    await page.locator('#password').fill(password);
    await page.locator('button[type="submit"]').click();

    await expect(page).toHaveURL(/.*secure/);

    const flashMessage = page.locator('#flash');
    await expect(flashMessage).toBeVisible();
    await expect(flashMessage).toContainText(/You logged into a secure area!/i);
  });

  test('should display error message with invalid credentials', async ({ page }) => {
    await page.locator('#username').fill('invalid_user');
    await page.locator('#password').fill('invalid_password');
    await page.locator('button[type="submit"]').click();

    const flashMessage = page.locator('#flash');
    await expect(flashMessage).toBeVisible();
    await expect(flashMessage).toContainText(/Your username is invalid!/i);
  });

  test('should log out successfully after authentication', async ({ page }) => {
    const username = process.env.TEST_USERNAME || 'tomsmith';
    const password = process.env.TEST_PASSWORD || 'SuperSecretPassword!';

    await page.locator('#username').fill(username);
    await page.locator('#password').fill(password);
    await page.locator('button[type="submit"]').click();

    const logoutButton = page.locator('a[href="/logout"]');
    await expect(logoutButton).toBeVisible();
    await logoutButton.click();

    await expect(page).toHaveURL(/.*login/);
    const flashMessage = page.locator('#flash');
    await expect(flashMessage).toContainText(/You logged out of the secure area!/i);
  });
});