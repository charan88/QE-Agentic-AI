---
name: playwright-mcp
description: Use Microsoft Playwright MCP for agent-driven browser exploration, deterministic accessibility-snapshot interaction, locator discovery, test generation support, runtime debugging, network/storage inspection, and evidence-based healing of Playwright tests. Use when a task requires interacting with a live web application through an enabled Playwright MCP server; do not use merely because Playwright source code is being edited.
---

# Playwright MCP

Use this skill when the task needs a **live browser controlled through Microsoft Playwright MCP**. The MCP server is a runtime exploration/debugging capability; it is not a replacement for `@playwright/test`, project source files, or normal test execution.

## Core decision rule

Use Playwright MCP when live browser evidence materially improves the task, for example:

- explore an unfamiliar application before generating tests;
- discover page structure and robust locators from accessibility snapshots;
- reproduce a UI failure in the browser;
- inspect console/network behavior associated with a failure;
- validate an interaction flow before encoding it as Playwright test code;
- support evidence-based healing when an existing locator or flow no longer matches the application;
- interact with authenticated browser state when the configured MCP profile/session permits it.

Do **not** invoke MCP for ordinary source-code edits, static code review, TypeScript compilation, unit tests, or when the required evidence already exists in project files/test output.

## Generic Agent integration

The Generic Agent exposes MCP through generic tools rather than hardcoded `browser_*` functions:

1. Call `mcp_list_servers` when the relevant server/alias is not already known.
2. Select the enabled Playwright MCP server. Do not invent a server name.
3. Call `mcp_list_tools` for that server before first use in the current task or whenever capability availability is uncertain.
4. Invoke discovered Playwright tools through `mcp_call_tool` using the exact live tool name and schema returned by discovery.
5. Never invent a Playwright MCP tool or argument because it appears in this skill. Server versions and enabled capabilities can differ.

If Playwright MCP is not enabled/configured, report that blocker. Do not silently substitute terminal browser automation or install/configure software unless the user has authorized that action.

## Default interaction loop

Prefer the accessibility-snapshot loop:

1. Navigate to the required URL.
2. Read the returned accessibility snapshot or request `browser_snapshot`.
3. Identify the target by accessible role/name and its current `ref`.
4. Interact using the current ref.
5. Observe the new snapshot/state after the action.
6. Verify the intended business outcome.
7. Generate/persist test code only after the live behavior is understood.

Refs are ephemeral handles for the current browser state. Never hardcode snapshot refs such as `e12` into generated Playwright tests. Convert observed elements into durable Playwright locators such as role, label, placeholder, text, or test-id locators.

## Evidence hierarchy

For normal DOM interaction and semantic state:

1. Accessibility snapshot / returned structured state.
2. Testing-capability verification tools, when enabled.
3. Console/network evidence when diagnosing runtime behavior.
4. Screenshot for visual layout, canvas/chart content, or bug evidence.
5. Coordinate/vision tools only when semantic targeting is unavailable and vision capability is intentionally enabled.

Do not use screenshots as the primary element-targeting mechanism when accessibility refs are available.

## Test-generation behavior

MCP exploration and durable test creation are separate phases.

During exploration:
- use live refs and browser tools;
- capture expected visible state and business outcomes;
- discover stable locator semantics;
- identify navigation, authentication, popups, downloads, dialogs, and network dependencies.

When writing tests:
- use `@playwright/test` and the project's established architecture;
- prefer web-first assertions;
- prefer user-facing locators (`getByRole`, `getByLabel`, `getByPlaceholder`, etc.);
- use test IDs when they are an intentional application contract;
- avoid arbitrary sleeps;
- preserve the user's business scenario rather than blindly reproducing every exploratory action;
- keep assertions focused on observable outcomes.

If the testing capability exposes `browser_generate_locator`, use it as evidence/suggestion, then ensure the locator fits the project's conventions before persisting it.

## Healing behavior

When asked to heal a failing Playwright UI test:

1. Read the failing test/page object and the actual test/trace error first.
2. Use MCP only if live application evidence is needed.
3. Navigate to the same relevant state as the failing test.
4. Snapshot and inspect the intended target/outcome.
5. Determine the root cause: changed locator, changed flow, auth/state problem, application defect, data issue, environment issue, or timing/assertion issue.
6. Modify source only when evidence shows the automation is wrong.
7. Make the smallest durable repair.
8. Run the project's real validator/test through the normal execution tool.
9. Never change assertions merely to make a genuine product defect pass.

See `references/healing-and-debugging.md`.

## Authentication and state

Do not request or expose credentials unnecessarily. Prefer configured browser state, isolated storage state, or extension mode when appropriate and authorized. Treat saved storage state as sensitive because it may contain reusable authentication material.

See `references/authentication-and-state.md`.

## Network and storage

Core MCP includes network request and console inspection. Additional network/storage capabilities may expose route mocking, offline state, cookies, local/session storage, and storage-state tools. Discover live tools first.

Use route mocking deliberately. Do not mock the application merely to hide a real backend/application failure. Mock when the test objective specifically requires controlled dependency behavior or an unavailable third party is intentionally virtualized.

See `references/network-and-runtime-diagnostics.md`.

## Tracing and visual evidence

Use screenshots for visual evidence, not as a substitute for semantic snapshots. When the devtools capability is enabled, tracing/video can provide stronger debugging evidence. Persist output only in approved/project output locations.

See `references/tracing-visual-and-artifacts.md`.

## Configuration and capability awareness

Playwright MCP capabilities are configurable. Core browser automation is available by default; optional groups may include network, storage, testing, vision, PDF, devtools, and config depending on server version/configuration. Always trust live `mcp_list_tools` results over this document.

See:
- `references/setup-and-configuration.md`
- `references/tool-capabilities.md`
- `references/security-and-guardrails.md`

## MCP vs CLI vs Playwright Test

- **Playwright MCP:** live agent/browser reasoning, exploration, debugging, stateful interaction.
- **Playwright CLI:** command-oriented browser automation and agent workflows when the CLI is installed and explicitly appropriate.
- **@playwright/test:** durable executable automated test suite, assertions, fixtures, projects, retries, reporters, CI.

Use the smallest capability that solves the task. See `references/mcp-vs-cli-vs-test.md`.

## Completion criteria

Do not claim success solely because an MCP interaction worked. For coding/test tasks, completion requires the appropriate durable evidence, normally:

- source files persisted on the real workspace;
- TypeScript/build validation when relevant;
- the affected Playwright test executed when the target environment is available;
- remaining external blockers stated explicitly.

## References

Read only the reference needed for the current task:

- `references/setup-and-configuration.md` — installation concepts, transports, browsers, profiles, config.
- `references/tool-capabilities.md` — current capability groups and tool-selection guidance.
- `references/snapshot-and-locator-strategy.md` — accessibility snapshots, refs, durable locator conversion.
- `references/test-generation-workflow.md` — explore → model scenario → write durable Playwright test → validate.
- `references/healing-and-debugging.md` — evidence-based diagnosis and minimal repair.
- `references/authentication-and-state.md` — persistent/isolated/extension modes and storage state.
- `references/network-and-runtime-diagnostics.md` — network, console, mocking, offline/runtime diagnosis.
- `references/tracing-visual-and-artifacts.md` — screenshots, traces, video, PDFs/output.
- `references/security-and-guardrails.md` — secrets, origin/file boundaries, destructive actions, untrusted content.
- `references/mcp-vs-cli-vs-test.md` — choosing MCP, CLI, or `@playwright/test`.
- `references/generic-agent-integration.md` — mapping this skill to the QE Generic Agent's generic MCP tool layer.
