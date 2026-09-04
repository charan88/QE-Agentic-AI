import { getEnvironmentConfig } from './src/config/environment.js';
import createStorageState from './src/auth/storage-state.js';

export default async function globalSetup(): Promise<void> {
  const environment = getEnvironmentConfig();

  if (!environment.auth) {
    return;
  }

  await createStorageState();
}