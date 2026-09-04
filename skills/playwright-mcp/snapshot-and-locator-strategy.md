# Snapshot and Locator Strategy

## Snapshot first

Playwright MCP's primary interaction representation is the structured accessibility snapshot. Interactive nodes receive temporary refs such as `e5`.

A good live loop is:

1. navigate;
2. snapshot;
3. identify role/name/ref;
4. interact using the ref;
5. observe the returned/new snapshot;
6. verify outcome.

## Refs are runtime handles, not test locators

Never generate durable test code like:

```ts
await page.locator('e12').click();
```

A ref belongs to a particular MCP snapshot/browser state and may change after navigation or DOM updates.

Convert observed semantics into durable Playwright locators:

```ts
await page.getByRole('button', { name: 'Submit' }).click();
await page.getByLabel('Email').fill('user@example.com');
await page.getByPlaceholder('Search').fill('playwright');
```

When the testing capability provides `browser_generate_locator`, treat the generated locator as evidence/suggestion and check it against project conventions.

## Locator priority

Prefer, roughly:

1. role + accessible name;
2. label;
3. placeholder or other user-facing semantics;
4. intentional test ID;
5. stable text where appropriate;
6. carefully scoped CSS only when semantic contracts are unavailable.

Avoid brittle DOM chains, positional selectors, generated class names, and implementation-detail selectors unless there is no better application contract.

## Re-snapshot after state change

After navigation, modal opening, tab change, major form submission, dynamic content replacement, or other meaningful state change, do not assume old refs remain valid. Use the fresh state returned by the tool or request another snapshot.

## Snapshot vs screenshot

Use snapshot for:
- structure;
- accessible names/roles;
- text;
- deterministic interaction.

Use screenshot for:
- visual layout;
- overlapping/clipped content;
- canvas/chart appearance;
- visual bug evidence.

Do not use coordinate clicking just because a screenshot exists if a semantic ref is available.

## Accessibility signal

A missing element in an accessibility snapshot can indicate several possibilities: the element is not present, not yet rendered, hidden, inaccessible, inside an unsupported/custom surface, or the agent is in the wrong state. Investigate before rewriting a locator.
