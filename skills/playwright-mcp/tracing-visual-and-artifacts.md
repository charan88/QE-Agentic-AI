# Tracing, Visual Evidence, and Artifacts

## Screenshots

Screenshots are best for:
- visual layout defects;
- clipped/overlapping elements;
- canvas/chart content;
- bug evidence;
- documenting the state seen during diagnosis.

For normal element targeting, use accessibility snapshots instead.

## Tracing

When the devtools capability is enabled, Playwright MCP can start/stop traces. Traces can capture DOM snapshots, screenshots, network activity, console messages, and timing around actions.

Use traces when:
- a failure is intermittent;
- navigation/action sequencing is unclear;
- network and DOM state need correlation;
- ordinary snapshot/error evidence is insufficient.

Do not start tracing for every trivial interaction.

## Video

Video can help with long or visually complex failures. It is heavier evidence than snapshots/traces and should be enabled deliberately.

## PDF

PDF export is useful for rendered documents, invoices, dashboards, and archival evidence when the PDF capability is enabled. It is not a normal UI assertion mechanism.

## Output handling

- Respect the MCP server's configured output directory.
- Do not write artifacts into protected Generic Agent internal state.
- Avoid exposing secrets in screenshots/traces/video.
- Treat artifacts from authenticated applications as potentially sensitive.
- In committed automation, prefer Playwright Test's configured artifact/reporting behavior for repeatable CI evidence.
