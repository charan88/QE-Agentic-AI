import { expect, Locator, Page } from '@playwright/test';

export class SearchPage {
  readonly input: Locator;
  readonly submit: Locator;
  readonly results: Locator;
  readonly alert: Locator;

  constructor(private readonly page: Page) {
    this.input = page.locator('#search-input');
    this.submit = page.locator('button[type="submit"], #search-button').first();
    this.results = page.locator('.search-results');
    this.alert = page.locator('#alert-message');
  }

  async open(): Promise<void> {
    const searchBaseUrl = process.env.SEARCH_BASE_URL ?? 'https://example.com';
    await this.page.goto(new URL('/search', searchBaseUrl).toString());
  }


  async search(term: string): Promise<void> {
    await this.input.fill(term);
    await this.submit.click();
  }

  async expectResultContaining(term: string): Promise<void> {
    await expect(this.results).toBeVisible();
    await expect(this.results.locator('.result-item').first().locator('h3')).toContainText(term);
  }
}
