import { test, expect } from '@playwright/test';
import { LoginPage } from '../pages/login.page';

const validUsername = process.env.TEST_USERNAME ?? 'tomsmith';
const validPassword = process.env.TEST_PASSWORD ?? 'SuperSecretPassword!';

test.describe('Authentication - migrated from sample_selenium_tests/test_login.java', () => {
  test('logs in with valid credentials', async ({ page }) => {
    const login = new LoginPage(page);
    await login.open();
    await login.login(validUsername, validPassword);
    await expect(page).toHaveURL(/\/secure/);
    await login.expectFlash(/You logged into a secure area!/i);
    await expect(login.logout).toBeVisible();
  });

  test('shows an error for invalid credentials', async ({ page }) => {
    const login = new LoginPage(page);
    await login.open();
    await login.login('invalid_user', 'invalid_password');
    await login.expectFlash(/Your username is invalid!/i);
  });

  test('logs out after authentication', async ({ page }) => {
    const login = new LoginPage(page);
    await login.open();
    await login.login(validUsername, validPassword);
    await expect(login.logout).toBeVisible();
    await login.logout.click();
    await expect(page).toHaveURL(/\/login/);
    await login.expectFlash(/You logged out of the secure area!/i);
  });
});
