import { mkdir } from 'node:fs/promises';
import { dirname } from 'node:path';
import { chromium } from '@playwright/test';
import { getEnvironmentConfig } from '../config/environment.js';

export function getStorageStatePath(): string {
  return (
    getEnvironmentConfig().auth?.storageStatePath ||
    process.env.AUTH_STORAGE_STATE_PATH ||
    'auth/storage-state.json'
  );
}

/**
 * Authentication is intentionally inert unless all three authentication
 * variables are supplied. This keeps local and example test runs offline.
 *
 * Supported variables:
 * AUTH_USERNAME, AUTH_PASSWORD, AUTH_LOGIN_URL
 * AUTH_USERNAME_SELECTOR, AUTH_PASSWORD_SELECTOR, AUTH_SUBMIT_SELECTOR
 * AUTH_POST_LOGIN_URL
 */
export default async function globalSetup(): Promise<void> {
  const environment = getEnvironmentConfig();
  const auth = environment.auth;

  if (!auth?.username || !auth.password || !auth.loginUrl) {
    return;
  }

  await mkdir(dirname(auth.storageStatePath), { recursive: true });

  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();

    await page.goto(auth.loginUrl, { waitUntil: 'domcontentloaded' });
    await page.locator(auth.usernameSelector).fill(auth.username);
    await page.locator(auth.passwordSelector).fill(auth.password);
    await page.locator(auth.submitSelector).click();

    if (auth.postLoginUrl) {
      await page.waitForURL(auth.postLoginUrl);
    } else {
      await page.waitForLoadState('domcontentloaded');
    }

    await page.context().storageState({ path: auth.storageStatePath });
  } finally {
    await browser.close();
  }
}