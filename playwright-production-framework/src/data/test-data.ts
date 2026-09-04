import {
  createTestUser,
  type TestUser,
  type UserFactoryOptions,
} from './user-factory.js';

export interface TestDataOptions extends UserFactoryOptions {
  seed?: string;
  workerIndex?: number;
}

export interface TestData {
  seed: string;
  user: TestUser;
  users: (count: number) => TestUser[];
}

function resolveSeed(seed?: string): string {
  const value = seed?.trim() || process.env.TEST_DATA_SEED?.trim() || 'playwright';
  if (!/^[a-zA-Z0-9._-]+$/.test(value)) {
    throw new Error(
      'TEST_DATA_SEED may contain only letters, numbers, dots, underscores, and hyphens.',
    );
  }

  return value;
}

/**
 * Builds a deterministic data set for one test worker. Supplying the same
 * seed and worker index produces the same values across local and CI runs.
 */
export function createTestData(options: TestDataOptions = {}): TestData {
  const seed = resolveSeed(options.seed);
  const workerIndex = options.workerIndex ?? 0;

  return {
    seed,
    user: createTestUser({ ...options, seed, workerIndex, sequence: 0 }),
    users: (count: number) =>
      Array.from({ length: count }, (_, sequence) =>
        createTestUser({ ...options, seed, workerIndex, sequence }),
      ),
  };
}

export function userData(
  options: TestDataOptions = {},
): TestUser {
  return createTestData(options).user;
}