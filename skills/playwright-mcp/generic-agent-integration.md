# Integration with the QE Generic Agent

## Current architecture assumption

The QE Generic Agent has a generic MCP layer with tools equivalent to:

- `mcp_list_servers`
- `mcp_list_tools`
- `mcp_call_tool`

The agent conditionally exposes MCP when the user mentions MCP or an enabled MCP alias. This skill should remain **knowledge/instructions**, not hardcoded Playwright-specific Python routing.

## Correct invocation pattern

### Discover

Use the Generic Agent MCP tools to discover the configured server and its actual tool schemas.

Conceptually:

```text
mcp_list_servers
    ↓
choose configured Playwright server
    ↓
mcp_list_tools(server_name="...")
    ↓
inspect actual browser_* names + schemas
```

### Execute

Call:

```text
mcp_call_tool(
  server_name=<discovered server>,
  tool_name=<exact discovered tool>,
  arguments=<exact schema-compatible args>
)
```

Do not expose browser tool names as new Python tools solely for this skill.

## Why discovery matters

Playwright MCP capabilities can be gated/configured, and versions evolve. A server may expose core only or additional testing/storage/network/devtools/vision/PDF tools. The live server is authoritative.

## MCP exposure caveat

If the Generic Agent only decides MCP exposure from the *current* prompt, a follow-up such as "continue" in an ongoing MCP task may fail to expose MCP. A robust implementation should preserve MCP need for the active thread or consider recent task context, while keeping MCP hidden for unrelated coding tasks.

## Tool/output context discipline

MCP snapshots and logs can be large. Keep the parent model context bounded:
- request only relevant snapshots/logs;
- avoid repeated full snapshots when the previous tool already returned current state;
- filter console/network output where possible;
- persist durable project knowledge in source/tests, not in endless browser transcripts.

## Filesystem separation

MCP controls the browser. Real project code must still be created/edited through `workspace_*` tools. Deep Agents scratch files are not project files.

## Validation separation

MCP success is exploratory/runtime evidence. Durable completion still uses `run_command` for the project's actual typecheck/test/build under the existing human-approval and bounded-validation policy.
