import { expect, Expect } from '@playwright/test';

/** Re-export Playwright's expect for framework-wide use. */
export { expect };

/**
 * Parse a currency string like "$1,234.56", "-$2300.00", "$0.00", "1234.56"
 * into a number.
 */
export function parseCurrency(raw: string): number {
  if (!raw || typeof raw !== 'string') return 0;
  // Strip currency symbols, whitespace, commas
  const cleaned = raw.replace(/[$,\s]/g, '').trim();
  // Handle parentheses for negatives: (1234.56) → -1234.56
  const negative = cleaned.startsWith('(') && cleaned.endsWith(')');
  const numStr = negative ? cleaned.slice(1, -1) : cleaned;
  const val = parseFloat(numStr);
  if (isNaN(val)) return 0;
  return negative ? -val : val;
}

/** Assert that parsed currency matches expected within a tolerance. */
export function assertCurrency(
  expect: Expect,
  actualRaw: string,
  expected: number,
  tolerance = 0.01
): void {
  const actual = parseCurrency(actualRaw);
  expect(Math.abs(actual - expected)).toBeLessThanOrEqual(tolerance);
}
