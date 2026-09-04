# Choosing Playwright MCP, Playwright CLI, or @playwright/test

## Playwright MCP

Best when an LLM/agent needs an iterative live-browser loop:
- explore an unknown application;
- inspect structured page state;
- discover locators;
- debug a failure interactively;
- reason across browser state/network/console;
- support test healing with live evidence;
- reuse configured persistent/authenticated state.

MCP is a protocol/server integration and requires an enabled MCP server.

## Playwright CLI

Best for command-oriented browser automation when the CLI is installed and the workflow benefits from shell/agent commands and sessions. The CLI and MCP share underlying Playwright browser tooling concepts, but they are different invocation surfaces.

Do not assume CLI installation because the MCP skill exists.

## @playwright/test

Best for the durable automation product:
- committed test files;
- fixtures;
- assertions;
- projects/browser matrices;
- retries/timeouts;
- reporters;
- CI execution;
- repeatable regression suites.

## Combined workflow

A strong QE coding-agent flow can be:

```text
requirements/source test
        ↓
inspect existing project
        ↓
Playwright MCP live exploration (only if needed)
        ↓
discover semantics/behavior
        ↓
write/repair @playwright/test code
        ↓
typecheck/build
        ↓
run Playwright tests
        ↓
if runtime evidence is insufficient, use MCP/trace diagnostics
        ↓
minimal repair + retest
```

MCP should improve evidence, not become a hidden runtime dependency of every test.
