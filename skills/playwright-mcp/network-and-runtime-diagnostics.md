# Network and Runtime Diagnostics

## Core diagnostics

Current Playwright MCP core tools can expose browser console messages and network requests. Use these when the UI symptom may be caused by JavaScript/runtime/API behavior.

## Diagnostic sequence

1. Reproduce the UI state.
2. Observe snapshot and URL.
3. Check console errors/warnings if relevant.
4. Inspect network requests for failed status, unexpected endpoint, or missing call.
5. Correlate evidence with the UI/test failure.

Do not dump huge logs into context. Filter to relevant errors/requests when the live tool supports filtering.

## Network mocking

When the network capability is enabled, route tools can mock matching requests and control network state.

Appropriate uses:
- deterministic negative/error-path testing;
- third-party dependency virtualization;
- offline behavior;
- reproducing a known response condition;
- isolating frontend behavior after the real integration issue is understood.

Inappropriate uses:
- hiding a real application/backend defect in an end-to-end test;
- replacing the system under test merely to make migration tests pass;
- changing production-like behavior without telling the user.

## Console evidence

Console exceptions can reveal application defects but are not automatically test failures. Interpret them in relation to the scenario.

## Service workers

Service workers can alter caching/network behavior. If debugging inconsistent request interception or stale application behavior, server configuration can block service workers when appropriate. Do not change this globally without understanding the application impact.

## Runtime code execution

Core MCP may expose `browser_run_code` and `browser_evaluate`. Use sparingly for observation or operations that normal tools cannot express. Do not use arbitrary evaluation to bypass normal user-facing interaction when the test is meant to validate that interaction.
