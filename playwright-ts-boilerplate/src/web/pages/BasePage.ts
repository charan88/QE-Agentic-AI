import { Page } from '@playwright/test';

/**
 * Base page that all page objects extend.
 * Provides common utilities like navigation and element helpers.
 */
export class BasePage {
  protected readonly page: Page;

  constructor(page: Page) {
    this.page = page;
  }

  /**
   * Navigate to a relative URL based on the base URL defined in ENV.
   */
  async navigate(path: string): Promise<void> {
    await this.page.goto(path);
  }
}
