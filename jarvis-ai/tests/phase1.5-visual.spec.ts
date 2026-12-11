import { expect, test, type Page } from '@playwright/test';

function captureConsoleErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on('console', (message) => {
    if (message.type() !== 'error') return;
    const text = message.text();
    if (!/favicon\.ico/i.test(text)) errors.push(text);
  });
  return errors;
}

async function bootCommandCenter(page: Page) {
  await page.goto('/');
  await page.getByRole('button', { name: 'SKIP INTRO' }).click();
  await expect(page.getByText('JARVIS', { exact: true }).first()).toBeVisible();
  await expect(page.getByLabel('Holographic AI core, idle state')).toBeVisible();
}

async function assertNoConsoleErrors(errors: string[]) {
  expect(errors, `Unexpected browser console errors:\n${errors.join('\n')}`).toEqual([]);
}

test('visual baseline: idle at 1920x1080', async ({ page }) => {
  const errors = captureConsoleErrors(page);
  await page.setViewportSize({ width: 1920, height: 1080 });
  await bootCommandCenter(page);
  await page.screenshot({ path: 'test-results/phase1.5-idle-1920x1080.png', fullPage: true });
  await assertNoConsoleErrors(errors);
});

test('visual baseline: idle at 1366x768', async ({ page }) => {
  const errors = captureConsoleErrors(page);
  await page.setViewportSize({ width: 1366, height: 768 });
  await bootCommandCenter(page);
  await page.screenshot({ path: 'test-results/phase1.5-idle-1366x768.png', fullPage: true });
  await assertNoConsoleErrors(errors);
});

test('visual baseline: mobile at 390x844', async ({ page }) => {
  const errors = captureConsoleErrors(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await bootCommandCenter(page);
  await page.screenshot({ path: 'test-results/phase1.5-mobile-390x844.png', fullPage: true });
  await assertNoConsoleErrors(errors);
});

test('visual states: THINKING and EXECUTING', async ({ page }) => {
  const errors = captureConsoleErrors(page);
  await page.setViewportSize({ width: 1366, height: 768 });
  await bootCommandCenter(page);

  await page.getByRole('button', { name: 'THINKING', exact: true }).click();
  await expect(page.getByText('THINKING', { exact: true }).first()).toBeVisible();
  await expect(page.getByLabel('Holographic AI core, thinking state')).toBeVisible();
  await page.screenshot({ path: 'test-results/phase1.5-thinking-1366x768.png', fullPage: true });

  await page.getByRole('button', { name: 'EXECUTING', exact: true }).click();
  await expect(page.getByText('EXECUTING', { exact: true }).first()).toBeVisible();
  await expect(page.getByLabel('Holographic AI core, executing state')).toBeVisible();
  await page.screenshot({ path: 'test-results/phase1.5-executing-1366x768.png', fullPage: true });
  await assertNoConsoleErrors(errors);
});

test('visual mode: presentation', async ({ page }) => {
  const errors = captureConsoleErrors(page);
  await page.setViewportSize({ width: 1366, height: 768 });
  await bootCommandCenter(page);

  const presentationButton = page.getByRole('button', { name: 'Presentation mode' });
  await expect(presentationButton).toBeVisible();
  await presentationButton.click();
  await expect(presentationButton).toContainText('EXIT');
  await page.screenshot({ path: 'test-results/phase1.5-presentation-1366x768.png', fullPage: true });
  await assertNoConsoleErrors(errors);
});

