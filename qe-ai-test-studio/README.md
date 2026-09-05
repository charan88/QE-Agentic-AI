# QE AI Test Automation Studio

QE AI Test Automation Studio is an offline-first workspace for designing, generating, executing, and evaluating browser test automation. It combines a local FastAPI service, a lightweight frontend, local persistence, Playwright-based execution, and optional AI orchestration that remains disabled unless explicitly enabled.

The application is designed to be useful without network access or provider credentials. Local projects, test cases, workflows, evaluations, and runtime metadata are stored on the local filesystem or in SQLite. AI-assisted behavior is an optional enhancement, not a runtime requirement.

## Product architecture

The system is organized into the following boundaries:

- **Frontend**: A browser-based interface served from `frontend/`. It communicates with the FastAPI API and can be served independently during development.
- **Backend API**: A FastAPI application in `backend/` that validates requests, coordinates workflows, persists local data, and exposes health and product APIs.
- **Local persistence**: SQLite through SQLAlchemy and `aiosqlite`. The default database is `./data/qe_studio.db`.
- **Workflow orchestration**: Deterministic application workflows can run without an AI provider. LangGraph is available as an optional orchestration integration.
- **Browser execution**: Playwright runs browser tests and produces execution artifacts such as traces, screenshots, videos, and reports.
- **Knowledge and retrieval**: Ingested project documents can be indexed and retrieved locally. Retrieval context may be supplied to an optional model, but basic operation does not require one.
- **Optional AI**: LangChain adapters and provider integrations are only used when both online operation and a configured provider are explicitly enabled.
- **Observability**: Local logs, workflow state, execution results, and optional LangSmith tracing provide visibility without requiring a hosted service.

A typical request flow is:

1. The frontend sends a request to the API.
2. FastAPI validates the request and applies application and security policy.
3. The backend loads local project, knowledge, and workflow state.
4. A deterministic workflow or optional AI-assisted workflow performs the requested operation.
5. Results are persisted locally and returned to the frontend.
6. Browser actions, if requested, are executed by Playwright and their artifacts are recorded.

See [docs/architecture.md](docs/architecture.md) for the detailed architecture reference.

## Offline-first behavior

The default configuration is intentionally offline:

```text
OFFLINE_MODE=true
AI_ENABLED=false
AI_PROVIDER=local
```

In this mode:

- No model provider is contacted.
- No API key is required.
- Local persistence and deterministic workflows continue to function.
- Missing optional AI packages or provider credentials do not prevent the API from starting.
- AI-assisted features should report an unavailable or disabled capability rather than fail the entire application.
- Playwright can run against local or reachable test targets, subject to the target environment and browser installation.

To enable online AI deliberately, set `OFFLINE_MODE=false`, set `AI_ENABLED=true`, select a supported provider, and provide the required credentials. Use the narrowest allowed network and data scope for the environment. Never commit credentials or place them in frontend source code.

## Requirements

- Python 3.10 or newer
- Node.js 18.18 or newer
- npm
- Chromium or another browser installed through Playwright when UI execution is required

Python dependencies are declared in `requirements.txt` and `pyproject.toml`. Node and Playwright dependencies are declared in `package.json`.

## Environment setup

Create a local environment file:

```bash
cp env.example .env
```

On Windows PowerShell:

```powershell
Copy-Item env.example .env
```

Review `.env` before starting the application. The example keeps AI disabled and uses a local SQLite database. Important settings include:

- `HOST` and `PORT`: API bind address and port.
- `API_PREFIX`: API route prefix, normally `/api`.
- `DATABASE_URL`: SQLAlchemy database URL.
- `DATA_DIR`: Local data and runtime-artifact directory.
- `CORS_ORIGINS`: Explicit browser origins allowed to call the API.
- `OFFLINE_MODE`: Prevents network AI calls when `true`.
- `AI_ENABLED`: Enables optional AI only when set to `true`.
- `AI_PROVIDER`, `AI_MODEL`, and provider credentials: Optional AI adapter configuration.
- `LANGSMITH_TRACING` and related settings: Optional hosted tracing configuration.

Keep `.env`, database files, provider keys, browser artifacts, and generated reports out of version control.

## Backend installation and startup

Create and activate a virtual environment:

```bash
python -m venv .venv
```

Linux/macOS:

```bash
source .venv/bin/activate
```

Windows PowerShell:

```powershell
.venv\Scripts\Activate.ps1
```

Install the core runtime and development dependencies:

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Alternatively, install the package with development extras:

```bash
pip install -e ".[dev]"
```

Install optional AI integrations only when needed:

```bash
pip install -e ".[ai]"
```

Start the API from the repository root:

```bash
uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload
```

If the project exposes the configured application entry point, this is also available:

```bash
qe-studio
```

The API is normally available at:

- `http://127.0.0.1:8000`
- `http://127.0.0.1:8000/docs` for Swagger UI
- `http://127.0.0.1:8000/redoc` for ReDoc

Use the configured `API_PREFIX` when calling application routes. For example:

```bash
curl http://127.0.0.1:8000/api/health
```

If a health route differs in a particular deployment, use the OpenAPI document at `/openapi.json` as the authoritative API contract.

## Frontend startup

The included npm script serves the static frontend on port 5173:

```bash
npm install
npm run frontend
```

Open:

```text
http://127.0.0.1:5173
```

When the frontend is served separately from the API, ensure `CORS_ORIGINS` includes the frontend origin. The backend can also serve or be reverse-proxied with the frontend in a deployment-specific arrangement.

## Playwright setup and tests

Install JavaScript dependencies:

```bash
npm install
```

Install Chromium:

```bash
npm run playwright:install
```

On Linux CI or a new machine, install browser system dependencies when permitted:

```bash
npm run playwright:install:deps
```

Run the UI test suite:

```bash
npm run test:ui
```

Run headed or debug sessions:

```bash
npm run test:ui:headed
npm run test:ui:debug
```

List discovered tests without executing them:

```bash
npm run check
```

The Playwright configuration should target the running frontend and, where required, the running backend. Start those services before executing tests unless the configuration starts them automatically.

## Python tests and quality checks

Run the Python test suite:

```bash
pytest
```

Run common static and formatting checks:

```bash
ruff check .
black --check .
mypy backend
```

The exact mypy scope can be adjusted if additional packages are added. Tests should cover offline startup, API validation, persistence, deterministic workflows, optional-AI fallback behavior, and browser-facing contracts.

## Responsibilities of the AI and automation components

### LangChain

LangChain provides composable model, prompt, parser, tool, and retriever abstractions. In this product it is an adapter layer for optional provider-backed capabilities. It should not own application authorization, persistence, browser security, or the source of truth for workflow state.

### LangGraph

LangGraph models multi-step, stateful workflows as explicit graphs. It is appropriate for flows such as requirement analysis, test design, generation, review, execution, and evaluation. Graph state and transitions must remain bounded, inspectable, and resumable. Deterministic fallback paths should remain available when AI is disabled.

### Deep Agents

“Deep Agents” refers to an agent pattern in which a capable model can plan, delegate, use tools, maintain task context, and complete multi-step work. In this application, such agents are optional orchestration behavior constrained by explicit tool permissions, budgets, timeouts, project boundaries, and approval points. An agent must not receive unrestricted shell, filesystem, browser, or network access.

### RAG

Retrieval-augmented generation (RAG) combines retrieved project knowledge with a model request. Documents, requirements, page information, previous test results, and approved reusable assets can provide grounded context. Retrieval is not authorization: documents must still be filtered by project and access policy, and generated results must be validated before execution.

### LangSmith

LangSmith is optional observability for LangChain and LangGraph runs. It can capture traces, prompts, tool calls, latency, token usage, and errors when explicitly configured. It is disabled by default in offline mode. Sensitive data should be redacted or excluded before transmission, and local logs must remain useful when LangSmith is unavailable.

### Reusable skills

Reusable skills are versioned, bounded capabilities such as test planning, locator review, API contract analysis, fixture generation, accessibility checks, or result triage. A skill should declare its inputs, outputs, tools, permissions, timeout, and validation rules. Skills make agent behavior repeatable and reviewable; they are not arbitrary code execution.

### Playwright

Playwright is the browser automation and test execution engine. It creates browser contexts, navigates pages, interacts with controls, asserts behavior, and emits test evidence. Execution should use isolated contexts, controlled targets, stable fixtures, and configurable timeouts. Playwright artifacts are local runtime outputs unless a deployment explicitly exports them.

### Playwright MCP

Playwright MCP is a control and interaction protocol for an AI or external orchestration client to inspect and drive a browser through Playwright-backed tools. It is a control plane, not a replacement for the Playwright test runner. MCP access must be authenticated and constrained to approved browser sessions, origins, tools, and budgets. Normal CI regression tests should continue to use Playwright directly; MCP is most useful for interactive exploration, diagnosis, and supervised agent workflows.

## Security and data handling

- Treat `.env`, API keys, database files, uploaded documents, traces, screenshots, and generated scripts as sensitive.
- Keep CORS origins explicit and avoid wildcard origins when credentials or browser sessions are involved.
- Validate uploaded content, filenames, size, type, and project ownership.
- Do not execute generated code or browser actions without policy checks and, where appropriate, user approval.
- Restrict network access for optional providers and test targets.
- Redact secrets and personal data from logs, prompts, traces, and reports.
- Use isolated browser contexts and separate test data from production data.
- Apply timeouts, retries, rate limits, and bounded output sizes to all external or agent operations.

## License

This project is released under the MIT license as declared in `pyproject.toml`.