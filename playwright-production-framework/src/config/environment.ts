import { resolve } from 'node:path';

export type EnvironmentName = 'local' | 'qa' | 'staging';

export interface AuthConfig {
  storageStatePath: string;
  username?: string;
  password?: string;
  loginUrl?: string;
  usernameSelector: string;
  passwordSelector: string;
  submitSelector: string;
  postLoginUrl?: string;
}

export interface EnvironmentConfig {
  name: EnvironmentName;
  baseURL: string;
  auth?: AuthConfig;
}

const VALID_ENVIRONMENTS: readonly EnvironmentName[] = ['local', 'qa', 'staging'];

function environmentName(): EnvironmentName {
  const value = process.env.TEST_ENV?.trim().toLowerCase() || 'local';

  if (!VALID_ENVIRONMENTS.includes(value as EnvironmentName)) {
    throw new Error(
      `Invalid TEST_ENV "${value}". Expected one of: ${VALID_ENVIRONMENTS.join(', ')}.`,
    );
  }

  return value as EnvironmentName;
}

function requiredUrl(value: string | undefined, variableName: string): string {
  if (!value) {
    throw new Error(
      `${variableName} is required when TEST_ENV is "${environmentName()}".`,
    );
  }

  let parsed: URL;
  try {
    parsed = new URL(value);
  } catch {
    throw new Error(`${variableName} must be a valid absolute URL.`);
  }

  if (!['http:', 'https:'].includes(parsed.protocol)) {
    throw new Error(`${variableName} must use http or https.`);
  }

  return parsed.toString().replace(/\/$/, '');
}

function optionalString(value: string | undefined): string | undefined {
  const trimmed = value?.trim();
  return trimmed || undefined;
}

export function getEnvironmentConfig(): EnvironmentConfig {
  const name = environmentName();

  const baseURL =
    name === 'local'
      ? requiredUrl(
          process.env.LOCAL_BASE_URL || 'http://127.0.0.1:4173',
          'LOCAL_BASE_URL',
        )
      : requiredUrl(
          process.env.TEST_BASE_URL ||
            (name === 'qa' ? process.env.QA_BASE_URL : process.env.STAGING_BASE_URL),
          'TEST_BASE_URL, QA_BASE_URL, or STAGING_BASE_URL',
        );

  const username = optionalString(process.env.AUTH_USERNAME);
  const password = optionalString(process.env.AUTH_PASSWORD);
  const loginUrl = optionalString(process.env.AUTH_LOGIN_URL);
  const hasPartialCredentials = Boolean(username || password || loginUrl);

  if (hasPartialCredentials && !(username && password && loginUrl)) {
    throw new Error(
      'Authentication requires AUTH_USERNAME, AUTH_PASSWORD, and AUTH_LOGIN_URL together.',
    );
  }

  const auth: AuthConfig = {
    storageStatePath: resolve(
      process.env.AUTH_STORAGE_STATE_PATH || 'auth/storage-state.json',
    ),
    username,
    password,
    loginUrl,
    usernameSelector:
      process.env.AUTH_USERNAME_SELECTOR?.trim() || '[name="username"]',
    passwordSelector:
      process.env.AUTH_PASSWORD_SELECTOR?.trim() || '[name="password"]',
    submitSelector:
      process.env.AUTH_SUBMIT_SELECTOR?.trim() || 'button[type="submit"]',
    postLoginUrl: optionalString(process.env.AUTH_POST_LOGIN_URL),
  };

  return {
    name,
    baseURL,
    auth: username && password && loginUrl ? auth : undefined,
  };
}