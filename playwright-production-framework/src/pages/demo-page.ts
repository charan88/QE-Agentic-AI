import { expect, type Locator, type Page } from '@playwright/test';

export class DemoPage {
  private readonly nameInput: Locator;
  private readonly submitButton: Locator;
  private readonly greeting: Locator;
  private readonly status: Locator;

  public constructor(private readonly page: Page) {
    this.nameInput = page.getByRole('textbox', { name: /name/i });
    this.submitButton = page.getByRole('button', { name: /greet|submit/i });
    this.greeting = page.getByTestId('greeting');
    this.status = page.getByTestId('api-status');
  }

  public async goto(): Promise<void> {
    await this.page.goto('/');
  }

  public async submitName(name: string): Promise<void> {
    await this.nameInput.fill(name);
    await this.submitButton.click();
  }

  public async expectGreeting(name: string): Promise<void> {
    await expect(this.greeting).toHaveText(new RegExp(`Hello,\\s*${escapeRegExp(name)}`));
  }

  public async expectApiStatus(status: string): Promise<void> {
    await expect(this.status).toHaveText(status);
  }

  public async expectLoaded(): Promise<void> {
    await expect(
      this.page.getByRole('heading', { name: /playwright demo/i }),
    ).toBeVisible();
  }
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}