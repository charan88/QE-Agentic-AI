import { expect } from '@playwright/test';
import { test } from '../../src/fixtures/test-fixtures.js';

test.describe('offline demo UI @smoke @regression', () => {
  test('greets a user through the demo page', async ({
    demoPage,
    testData,
  }) => {
    await demoPage.goto();

    await demoPage.expectLoaded();
    await demoPage.expectApiStatus('online');

    await demoPage.submitName(testData.user.displayName);

    await demoPage.expectGreeting(testData.user.displayName);
    await expect(demoPage['greeting']).toBeVisible();
  });
});