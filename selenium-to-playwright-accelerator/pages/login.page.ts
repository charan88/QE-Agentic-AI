import { expect, Locator, Page } from '@playwright/test';

export class LoginPage {
  readonly username: Locator;
  readonly password: Locator;
  readonly submit: Locator;
  readonly flash: Locator;
  readonly logout: Locator;

  constructor(private readonly page: Page) {
    this.username = page.locator('#username');
    this.password = page.locator('#password');
    this.submit = page.locator('button[type="submit"]');
    this.flash = page.locator('#flash');
    this.logout = page.locator('a[href="/logout"]');
  }

  async open(): Promise<void> { await this.page.goto('/login'); }

  async login(username: string, password: string): Promise<void> {
    await this.username.fill(username);
    await this.password.fill(password);
    await this.submit.click();
  }

  async expectFlash(text: string | RegExp): Promise<void> {
    await expect(this.flash).toBeVisible();
    await expect(this.flash).toContainText(text);
  }
}
