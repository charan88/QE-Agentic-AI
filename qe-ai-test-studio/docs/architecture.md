# Production Architecture Reference

QE AI Test Automation Studio is an offline-first application composed of a local API, a browser frontend, local persistence, optional AI orchestration, and Playwright execution. The design separates product state from model state and separates browser control from browser test execution.

## System boundaries

```text
Browser frontend
      |
      | HTTP/JSON
      v
FastAPI application
      |
      +--> application services and policy checks
      +--> local persistence (SQLite / filesystem)
      +--> knowledge ingestion and retrieval
      +--> deterministic workflows
      +--> optional LangGraph and LangChain adapters
      |
      +--> Playwright execution workers
      |       +--> browser contexts
      |       +--> test results and artifacts
      |
      +--> optional LangSmith tracing
```

The frontend is an untrusted client. The API is the policy and validation boundary. Database and filesystem access belongs behind backend services rather than frontend code. Model providers and MCP clients are external integrations and must not be treated as trusted components.

## Request flow

1. A user action or test client sends an HTTP request to the FastAPI application.
2. The API validates authentication context, request shape, project scope, content limits, and allowed operations.
3. An application service loads the relevant project, test, workflow, or knowledge records.
4. The service selects a deterministic implementation or an optional AI-assisted workflow according to configuration and policy.
5. Long-running work is represented by explicit workflow or execution state rather than an unbounded request.
6. Results, errors, status transitions, and artifact references are persisted locally.
7. The API returns a stable response or an execution identifier that can be polled or streamed by the frontend.
8. Logs and optional traces record operational details without becoming the source of truth.

Every request should have a correlation or execution identifier. Request handlers should enforce timeouts and return actionable errors without exposing provider credentials, stack traces, or internal filesystem paths.

## Offline and optional-AI modes

Offline mode is the default safety boundary:

```text
OFFLINE_MODE=true
AI_ENABLED=false
```

When offline mode is active, provider adapters must not make network calls. The backend should continue to support local CRUD operations, deterministic test generation where implemented, knowledge management, validation, and Playwright execution against permitted targets.

AI capability checks should occur before constructing or invoking provider clients. Missing optional packages, missing credentials, provider timeouts, and provider errors should degrade to a clear disabled or unavailable result. They should not prevent application startup or corrupt persisted workflow state.

Online AI requires an explicit configuration transition, a configured provider, and an approved data policy. Configuration should be loaded server-side only. Provider keys must never be returned to the frontend or included in generated artifacts.

## Workflow orchestration

A workflow is a stateful sequence of bounded steps with explicit inputs, outputs, status, and failure behavior. Typical stages include:

1. Requirement or specification intake.
2. Knowledge retrieval and context assembly.
3. Test design and risk analysis.
4. Test or Playwright code generation.
5. Static validation and policy review.
6. Human approval where execution or data mutation is consequential.
7. Browser execution.
8. Result evaluation and evidence collection.
9. Persistence, reporting, and optional trace export.

LangGraph is an optional implementation for workflows that benefit from graph state, branching, checkpoints, retries, or human-in-the-loop pauses. It must not replace application-level authorization or persistence rules. Graph nodes should call narrow application services and tools, not arbitrary shell commands.

A deterministic workflow path should exist for operations that do not require a model. Workflow transitions should be idempotent where possible, and retries should distinguish transient provider or browser failures from invalid input and policy failures. Checkpoint data should be bounded and should not contain secrets.

## Knowledge ingestion and retrieval

Knowledge sources may include requirements, product documentation, API contracts, page descriptions, approved examples, test results, and reusable skills. Ingestion should follow this pipeline:

1. Identify the project and source owner.
2. Validate filename, MIME type, size, encoding, and supported format.
3. Store the source or a safe normalized representation in the project data boundary.
4. Extract text and metadata.
5. Normalize, chunk, and assign stable source references.
6. Index chunks using the available local retrieval implementation.
7. Record ingestion status, version, checksum, and failure details.
8. Enforce project scope and access policy during retrieval.

Retrieval should return source references alongside content so generated tests and decisions can be reviewed. Ranking is a relevance aid, not a permission check. A request must never retrieve another project’s content merely because it is semantically similar.

A local lexical or deterministic retrieval path keeps the product useful offline. An embedding or hosted vector service may be added as an optional integration, but it must preserve project isolation and have a defined fallback.

## Evaluation

Evaluation covers both generated artifacts and executed behavior:

- **Static checks**: syntax, schema validity, unsupported APIs, unsafe operations, and style.
- **Requirement coverage**: mapping test steps and assertions to requirements or retrieved evidence.
- **Browser results**: pass/fail, assertion details, console and network signals, timing, and artifact references.
- **Reliability signals**: retries, flaky behavior, timeout frequency, and locator stability.
- **Human review**: approval, rejection, annotations, and an audit trail for consequential changes.

Model-generated content is untrusted until validated. Evaluation results should preserve the input version, workflow version, browser and application context, and evidence used for the decision.

## Reusable skills

A reusable skill is a versioned capability with a narrow contract:

- name and version;
- purpose and supported inputs;
- structured output schema;
- allowed tools and data scopes;
- timeout, token, and retry budgets;
- validation and approval requirements;
- deterministic fallback behavior;
- audit metadata.

Examples include test-case design, locator quality review, accessibility inspection, API contract analysis, fixture creation, and failure triage. Skills should be composable through workflows but should not silently acquire additional tools or permissions. A skill may request browser inspection or retrieval context only through approved interfaces.

Deep-agent behavior can use skills to plan and delegate work, but planning does not grant authority. Every delegated action still passes through the same API, project, filesystem, network, and browser policy boundaries.

## Playwright execution versus Playwright MCP

### Playwright execution

Playwright is the execution engine for repeatable browser automation. The backend or test runner:

- creates an isolated browser context;
- navigates to an approved target;
- performs actions and assertions;
- captures traces, screenshots, videos, and logs when configured;
- returns structured test results;
- cleans up the context and records artifacts.

This path is appropriate for CI, regression suites, scheduled runs, and reproducible evaluation. It should use versioned test code, controlled fixtures, stable environment configuration, and bounded concurrency.

### Playwright MCP control

Playwright MCP exposes browser capabilities as tools to an external client, commonly an interactive AI workflow. It can support supervised exploration, diagnosis, locator discovery, and guided reproduction. It is a control protocol, not a test lifecycle or a substitute for assertions and CI reporting.

MCP sessions require explicit authentication, project and origin restrictions, tool allowlists, action budgets, idle timeouts, and audit logging. They must not expose arbitrary local files, unrestricted shell access, browser profiles containing personal credentials, or production mutation capabilities by default. MCP observations and actions should be converted into reviewed test artifacts before they become regression coverage.

The distinction is operationally important:

| Concern | Playwright execution | Playwright MCP control |
| --- | --- | --- |
| Primary purpose | Repeatable test execution | Interactive browser control |
| Caller | Test runner or backend worker | Approved agent or operator |
| Output | Assertions, results, artifacts | Tool observations and actions |
| Determinism | High and versioned | Exploratory and session-dependent |
| Typical use | CI and regression | Diagnosis, exploration, supervised generation |
| Required controls | Target isolation and test policy | Authentication, tool and origin policy, budgets, audit |

## Security boundaries

The primary security boundaries are:

1. **Frontend to API**: The frontend cannot be trusted to enforce authorization, project scope, or capability restrictions.
2. **API to persistence**: Database and filesystem operations use validated identifiers and controlled paths. User-supplied paths must never be used directly.
3. **API to models**: Prompt content, retrieved documents, and tool results are treated as potentially sensitive. Credentials remain server-side, and outbound calls are disabled in offline mode.
4. **Workflow to tools**: Tools have explicit schemas, scopes, budgets, and timeouts. Generated code is not automatically executable.
5. **Backend to browser**: Playwright runs in isolated contexts against approved origins. Browser sessions must not reuse personal profiles.
6. **Backend to MCP**: MCP is an external control surface requiring authentication, authorization, auditing, and revocation.
7. **Runtime to artifacts**: Reports, traces, uploads, screenshots, and logs may contain secrets or personal data and require controlled retention.

CORS should use explicit configured origins. Uploads require size and type validation. Logs, prompts, traces, and reports should redact credentials and minimize personal data. Production deployments should add TLS termination, authentication, authorization, secret management, backups, and retention controls appropriate to the environment.

## Observability

Local observability must work without hosted services. Recommended signals include:

- structured application logs with timestamp, level, component, correlation ID, project ID, and execution ID;
- workflow transition and duration records;
- browser execution status, retry, timeout, and artifact metadata;
- ingestion and retrieval counts, latency, and source identifiers;
- provider availability, latency, retry, and error categories without logging secrets;
- evaluation outcomes and human approval events.

LangSmith is optional tracing for LangChain and LangGraph runs. If enabled, it should receive only approved, redacted data and should be governed by the same environment and retention policy as other telemetry. A LangSmith outage must not block local workflows. Tracing configuration belongs in environment settings, not frontend code.

## Configuration and deployment

`env.example` documents the supported local configuration. Copy it to `.env` for development and keep the resulting file untracked. Defaults should remain offline and local.

For development:

- run the FastAPI API on `127.0.0.1:8000`;
- serve the frontend on `127.0.0.1:5173` when using the static development server;
- allow only those explicit origins in CORS;
- store SQLite and runtime artifacts beneath the configured local data directory.

For production, place the API behind an appropriate process manager or container runtime, use a managed or carefully backed-up database where needed, configure secure secret injection, restrict outbound network access, and separate browser workers from the API process when concurrency or isolation requires it. Browser binaries and generated artifacts should use controlled volumes with retention policies.

## Failure and recovery principles

- A disabled optional integration is a normal capability state, not an application crash.
- Provider failures should preserve workflow state and expose retryable status where safe.
- Browser failures should retain evidence and clean up contexts.
- Interrupted workflows should resume from a validated checkpoint or fail with an actionable recovery state.
- Persistence failures should not be hidden behind successful API responses.
- Partial results must identify their scope and version so they cannot be mistaken for complete evaluations.
- Configuration changes affecting online AI, browser targets, or credentials should be observable and auditable.