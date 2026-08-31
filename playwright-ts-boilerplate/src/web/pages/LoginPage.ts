import { expect } from '@playwright/test';
import { BasePage } from './BasePage';
import { ENV } from '@utils/env';

/**
 * Page Object Model for the login page.
 */
export class LoginPage extends BasePage {
  // Selectors
  private emailInput = this.page.locator('#email');
  private passwordInput = this.page.locator('#password');
  private loginButton = this.page.locator('button[type="submit"]');
  private errorMessage = this.page.locator('.error');

  /**
   * Navigate to the login page.
   */
  async goto(): Promise<void> {
    await this.navigate('/login');
  }

  /**
   * Perform login using provided credentials.
   */
  async login(email: string, password: string): Promise<void> {
    await this.emailInput.fill(email);
    await this.passwordInput.fill(password);
    await this.loginButton.click();
  }

  /**
   * Verify successful navigation after login.
   */
  async expectLoggedIn(): Promise<void> {
    await expect(this.page).toHaveURL(/\/dashboard/);
  }

  /**
   * Verify error message is displayed.
   */
  async expectLoginFailed(): Promise<void> {
    await expect(this.errorMessage).toBeVisible();
  }
}
