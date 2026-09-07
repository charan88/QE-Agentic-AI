import * as dotenv from 'dotenv';
import * as path from 'path';

let loaded = false;

function ensureLoaded(): void {
  if (loaded) return;
  dotenv.config({ path: path.resolve(process.cwd(), '.env') });
  loaded = true;
}

export interface AppConfig {
  baseUrl: string;
  apiBaseUrl: string;
  usernameDefault: string;
  passwordDefault: string;
  headless: boolean;
  retries: number;
}

export function loadEnv(): AppConfig {
  ensureLoaded();
  const headlessRaw = (process.env.HEADLESS ?? 'true').toLowerCase();
  const retriesRaw = process.env.RETRIES ?? '0';
  return {
    baseUrl: process.env.BASE_URL || 'https://parabank.parasoft.com/parabank',
    apiBaseUrl:
      process.env.API_BASE_URL ||
      'https://parabank.parasoft.com/parabank/services/bank',
    usernameDefault: process.env.USERNAME_DEFAULT || 'john',
    passwordDefault: process.env.PASSWORD_DEFAULT || 'demo',
    headless: headlessRaw === 'true' || headlessRaw === '1',
    retries: Number(retriesRaw) || 0
  };
}

export const config: AppConfig = loadEnv();
