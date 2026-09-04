import { test as base, expect } from '@playwright/test';
import { ApiClient } from '../api/api-client.js';
import { DemoClient } from '../api/demo-client.js';
import { createTestData, type TestData } from '../data/test-data.js';
import { DemoPage } from '../pages/demo-page.js';
import { getEnvironmentConfig } from '../config/environment.js';

export interface TestFixtures {
  demoPage: DemoPage;
  apiClient: ApiClient;
  demoClient: DemoClient;
  testData: TestData;
}

export const test = base.extend<TestFixtures>({
  demoPage: async ({ page }, use) => {
    await use(new DemoPage(page));
  },

  apiClient: async ({ request }, use) => {
    await use(new ApiClient(request, getEnvironmentConfig()));
  },

  demoClient: async ({ apiClient }, use) => {
    await use(new DemoClient(apiClient));
  },

  testData: async ({}, use, testInfo) => {
    const testSeed = testInfo.testId.replace(/[^a-zA-Z0-9._-]/g, '-');

    await use(
      createTestData({
        seed: testSeed,
        workerIndex: testInfo.workerIndex,
      }),
    );
  },
});

export { expect };