# Evidence-Based Healing and Debugging

## Principle

A healer must distinguish **automation defects** from **application/environment defects**. The goal is not to make every test green at any cost.

## Diagnose before MCP

Start from existing evidence:
- exact failing command;
- Playwright error;
- stack trace;
- trace/screenshot if already produced;
- failing test/page object;
- recent relevant source changes.

If that evidence is sufficient, fix without MCP.

## When MCP adds value

Use live browser exploration when you need to answer questions such as:
- Does the intended element still exist?
- Did its accessible role/name change?
- Did the flow add a new intermediate page/modal?
- Is the page actually authenticated?
- Is a backend call failing?
- Is the application showing a genuine validation/product error?
- Is the failure browser/state/data-specific?

## Healing loop

1. Reproduce the relevant application state.
2. Snapshot the page.
3. Compare intended test semantics with live semantics.
4. Inspect console/network when runtime behavior is suspect.
5. Classify root cause.
6. Change only automation defects.
7. Prefer a durable semantic locator/flow repair.
8. Persist the smallest source change.
9. Run the affected test through the normal test runner.
10. Stop when validation passes or a genuine external/product blocker is established.

## Root-cause classes

### Locator drift

Example: accessible name changed from `Sign in` to `Log in`. Confirm that the same business control is intended before updating the locator.

### Flow drift

Example: a confirmation step or modal was added. Update the test only if this is intended product behavior.

### Timing/synchronization

Prefer Playwright auto-waiting and web-first assertions. Do not heal with arbitrary `waitForTimeout` unless the requirement explicitly concerns elapsed time and no event/state signal exists.

### Authentication/state

A login redirect or expired state is not a locator defect. Repair setup/storage-state handling rather than weakening assertions.

### Backend/application defect

If network/console/page evidence shows the application itself is failing, report it. Do not mock the failing backend or change expected results just to pass the test unless the user explicitly requests a virtualized test.

### Environment/configuration blocker

Wrong/placeholder URL, unavailable environment, missing credentials, or missing external service should be reported explicitly. Preserve valid migration/test code.

## Never do these

- change expected text to whatever the broken app currently displays without requirement evidence;
- replace a strong semantic locator with a brittle CSS chain merely because it works once;
- add sleeps as a generic flakiness cure;
- suppress assertions/errors to obtain green status;
- claim healing succeeded without executing relevant validation when execution is available.
