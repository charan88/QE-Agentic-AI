# Playwright MCP Tool Capabilities

## Critical rule

**Live discovery wins.** The exact tool set depends on Playwright MCP version and enabled capabilities. In the QE Generic Agent, call `mcp_list_tools` and use the exact returned schemas. The names below describe current official capability groups and are not permission to invent calls.

## Core

Current official documentation includes core tools for:

- navigation/back/forward/reload/close;
- accessibility snapshots;
- click, hover, drag, select;
- typing/keyboard/form fill;
- screenshots;
- Playwright code execution and JavaScript evaluation;
- waiting;
- dialogs;
- file upload;
- console messages;
- network request listing;
- tabs;
- viewport resize.

Typical names include `browser_navigate`, `browser_snapshot`, `browser_click`, `browser_type`, `browser_fill_form`, `browser_take_screenshot`, `browser_console_messages`, `browser_network_requests`, `browser_tabs`, and `browser_run_code`.

## Testing capability

When enabled, current documentation exposes verification and locator-generation tools such as:

- `browser_verify_element_visible`
- `browser_verify_text_visible`
- `browser_verify_list_visible`
- `browser_verify_value`
- `browser_generate_locator`

Use these to gather explicit evidence during exploration. Durable automated tests should still be persisted in project source and executed with the project's test runner.

## Network capability

May expose route mocking, route listing/removal, and online/offline state. Typical current tools:

- `browser_route`
- `browser_route_list`
- `browser_unroute`
- `browser_network_state_set`

Mock only when aligned to the test objective.

## Storage capability

May expose cookie, localStorage, sessionStorage, save-state, and restore-state tools. Use for controlled auth/session workflows. Never print sensitive state unnecessarily.

## Devtools capability

May expose tracing, video, chapter markers, and resume/debug functionality. Use for complex runtime diagnosis where ordinary snapshots/console/network evidence are insufficient.

## Vision capability

Coordinate-based mouse interaction. This requires vision-capable reasoning and should be a fallback for content not represented semantically, such as some canvas/custom visual surfaces. Prefer accessibility refs otherwise.

## PDF capability

Can export the rendered page as PDF. This is an artifact feature, not a normal assertion mechanism.

## Config capability

Some current versions/configurations can expose resolved MCP configuration. Useful when debugging capability/profile/timeouts, but do not expose secrets.

## Capability minimization

Enable only what is needed. Smaller tool surfaces reduce model/tool-schema context, ambiguity, and accidental calls. The Generic Agent already conditionally exposes MCP; the MCP server should likewise expose a task-appropriate capability set.
