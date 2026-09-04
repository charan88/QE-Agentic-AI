import { existsSync } from 'node:fs';
import { defineConfig, devices } from '@playwright/test';
import { getEnvironmentConfig } from './src/config/environment.js';

const environment = getEnvironmentConfig();
const isCI = Boolean(process.env.CI);
const configuredStorageState = environment.auth?.storageStatePath;
const storageState =
  configuredStorageState && existsSync(configuredStorageState)
    ? configuredStorageState
    : undefined;

export default defineConfig({
  testDir: './tests',
  outputDir: 'test-results',
  fullyParallel: true,
  forbidOnly: isCI,
  retries: isCI ? 2 : 0,
  workers: isCI ? 2 : undefined,
  timeout: 30_000,
  expect: {
    timeout: 5_000
  },
  use: {
    baseURL: environment.baseURL,
    actionTimeout: 10_000,
    navigationTimeout: 20_000,
    testIdAttribute: 'data-testid',
    screenshot: 'only-on-failure',
    trace: 'on-first-retry',
    video: 'retain-on-failure',
    ...(storageState ? { storageState } : {})
  },
  reporter: [
    ['list'],
    ['html', { outputFolder: 'playwright-report', open: 'never' }],
    ['junit', { outputFile: 'test-results/junit.xml' }],
    ...(isCI ? [['blob', { outputDir: 'blob-report' }] as const] : [])
  ],
  globalSetup: './global-setup.ts',
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'], channel: 'chromium' }
    },
    {
      name: 'firefox',
      use: { ...devices['Desktop Firefox'] }
    },
    {
      name: 'webkit',
      use: { ...devices['Desktop Safari'] }
    }
  ],
  webServer:
    environment.name === 'local'
      ? {
          command: 'npm run demo:server',
          url: environment.baseURL,
          reuseExistingServer: !isCI,
          timeout: 30_000,
          stdout: 'pipe',
          stderr: 'pipe'
        }
      : undefined
});