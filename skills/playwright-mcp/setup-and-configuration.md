# Playwright MCP Setup and Configuration

## Purpose

Use this reference when configuring, troubleshooting, or choosing a Playwright MCP runtime mode. For normal browser use, discover the already-enabled server instead of reinstalling it.

## Baseline

Microsoft's Playwright MCP server is published as `@playwright/mcp`. Current official getting-started documentation requires a modern Node.js runtime and an MCP-capable client. A typical stdio configuration launches `npx @playwright/mcp@latest`.

The Generic Agent should **not install or alter MCP configuration just because this skill is selected**. Configuration/install is a separate machine mutation and follows the user's approval/policy.

## Transports

### stdio

Typical local-agent mode. The MCP client launches the server process and communicates over stdio.

### standalone HTTP

The server can be started with a port and connected through an MCP HTTP endpoint. This is useful for worker/IDE/container scenarios where the browser/server lifecycle should be separate from the client.

Do not assume transport. The Generic Agent should use its configured MCP registry.

## Browser modes

Playwright MCP can launch/select supported browser engines/channels depending on configuration. Common choices include Chromium/Chrome, Firefox, WebKit, and Edge.

Use the browser required by the test objective. Do not switch browsers merely to work around a product/test defect.

## Headed vs headless

Headed mode is useful for interactive debugging and user observation. Headless mode is useful for unattended/CI-like execution. The mode does not change the fundamental snapshot-first interaction model.

## Profile/state modes

### Persistent profile

Useful when state should survive across MCP sessions. Cookies and local storage can persist. Treat the profile as sensitive test/runtime state.

### Isolated mode

Use when deterministic clean-session behavior matters. Initial storage state may be loaded when configured.

### Existing-browser/extension mode

Useful for SSO, MFA, installed browser extensions, or an already authenticated user session. This increases the importance of user authorization: the agent may be operating inside a real logged-in browser context.

### CDP / remote browser

Playwright MCP can connect to supported running Chromium-based browsers/endpoints. Treat remote endpoints and headers as sensitive configuration.

## Advanced configuration

Configuration may control:

- browser/launch/context options;
- device and viewport;
- proxy;
- action/navigation/expect timeouts;
- initial scripts/page setup;
- test-id attribute;
- capabilities;
- network origin rules;
- output directory/mode;
- session/video persistence;
- secrets masking;
- filesystem access;
- code-generation language.

Never guess which options are active. When config introspection is exposed, inspect it; otherwise use the configured MCP server and observed behavior.

## Recommended QE configurations

### Exploratory test design

Core + testing; add storage if authenticated state must be saved/restored.

### Debugging/healing

Core + devtools; add network/storage when the failure involves API/session behavior.

### Authenticated enterprise application

Prefer an authorized persistent/isolated storage-state strategy. Use extension/existing-browser mode when SSO/MFA makes isolated login impractical and the user permits reuse of the real session.

### CI-like deterministic exploration

Prefer isolated/headless operation with explicit state and minimal capabilities.

## Source basis

Based on Microsoft Playwright MCP installation/configuration documentation and the official `microsoft/playwright-mcp` repository, researched September 2026.
