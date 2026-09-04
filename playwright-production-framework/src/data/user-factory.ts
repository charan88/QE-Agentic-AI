import { createHash } from 'node:crypto';

export interface TestUser {
  id: string;
  username: string;
  email: string;
  displayName: string;
  name: string;
  password: string;
}

export interface UserFactoryOptions {
  seed?: string;
  workerIndex?: number;
  sequence?: number;
}

function stableIdentifier(seed: string, workerIndex: number, sequence: number): string {
  const input = `${seed}:${workerIndex}:${sequence}`;
  return createHash('sha256').update(input).digest('hex').slice(0, 12);
}

export function createTestUser(options: UserFactoryOptions = {}): TestUser {
  const seed = options.seed?.trim() || 'playwright';
  const workerIndex = options.workerIndex ?? 0;
  const sequence = options.sequence ?? 0;
  const identifier = stableIdentifier(seed, workerIndex, sequence);
  const shortIdentifier = identifier.slice(0, 8);
  const displayName = `Playwright User ${shortIdentifier}`;

  return {
    id: identifier,
    username: `pw_${shortIdentifier}`,
    email: `pw_${shortIdentifier}@example.test`,
    displayName,
    name: displayName,
    password: `Pw-${identifier}-!`,
  };
}

export function createTestUsers(count: number, options: UserFactoryOptions = {}): TestUser[] {
  if (!Number.isInteger(count) || count < 0) {
    throw new RangeError('count must be a non-negative integer');
  }

  return Array.from({ length: count }, (_, sequence) =>
    createTestUser({ ...options, sequence: options.sequence ?? sequence }),
  );
}
