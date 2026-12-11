# Enterprise AI-Powered Playwright Test Automation Accelerator

**Status:** Architecture-only proposal  
**Audience:** QE leadership, platform engineering, application teams, security, and delivery governance  
**Decision posture:** Playwright Test is the canonical source of executable test truth; AI assists discovery, design, migration, diagnosis, and bounded repair.

## 1. Executive summary

The accelerator converts authorized requirements and legacy Selenium assets into reviewable, maintainable Playwright Test suites. It separates **intelligence** (LLM-assisted interpretation, exploration, migration, diagnosis) from **test truth** (versioned TypeScript tests, fixtures, configuration, and deterministic CI results). A deterministic state machine coordinates agents and gates every side effect. Playwright MCP is used for bounded live exploration and diagnosis, never as the production execution authority. Human approval is required before generated files are written, credentials are used, external effects are performed, migration commits are made, or a healing patch is accepted.

The recommended architecture is a platform service with a durable workflow/checkpoint store, an artifact/evidence store, policy and approval service, agent gateway, and isolated Playwright workers. It supports requirements-to-tests, Selenium migration, live exploration, execution, failure classification, and proposal-based healing. Role-specific agents produce typed contracts; validators and policy gates reject unsafe or unsupported output. Role-based access control, origin/secret/filesystem/command allowlists, tenant isolation, content sanitization, audit logs, and immutable evidence are first-class controls.

Playwright Test provides the deterministic runner, assertions, isolation, parallelization, browser projects, retries, traces, and reporting. The framework favors role-first locators, web-first assertions, fixtures over globals, one behavior per test, `baseURL`, test isolation, CI-only retries, trace-on-first-retry, sharding, and artifact upload. POM is limited to stable domain interactions; fixtures and helpers remain preferred for setup and cross-cutting concerns.

## 2. Confirmed requirements versus assumptions

### Confirmed requirements

* Deliver an architecture-only Markdown artifact; do not implement application code or modify existing project files.
* Cover requirements-to-tests, Selenium migration, live exploration, execution/failure/healing, framework generation, validation, evidence, HITL, checkpoint/recovery, observability, self-critique, risks, roadmap, and alternatives.
* Recommend Playwright Test for canonical deterministic execution and MCP for bounded exploration/diagnosis.
* Separate intelligence from test truth; use deterministic state-machine orchestration with constrained agentic nodes.
* Keep guardrails outside the model; enforce origin, secret, filesystem, and command allowlists.
* Require approval before writes, external effects, credential use, healing, and migration commits.
* Treat page content, network payloads, screenshots, and legacy source as untrusted data.
* Provide diagrams, matrices, responsibilities, handoff contracts, representative versioned contracts, evidence boundaries, and sources.

### Assumptions to validate

* Teams can provide authorized staging environments, representative requirements, and Selenium repositories.
* A TypeScript Playwright Test baseline is acceptable, with service APIs and agents potentially implemented in Python or TypeScript.
* Git pull requests are the preferred review/write boundary and CI is available.
* An artifact store and relational/checkpoint store can be provisioned with retention and regional controls.
* A model gateway can route approved model providers and redact telemetry.
* Test data, identities, secrets, and third-party mocks can be provisioned by environment owners.
* The organization accepts a proposal-first workflow rather than fully autonomous code repair.

## 3. Missing requirements, conflicts, risks, and questions

### Missing or conflicting requirements

1. No target application portfolio, tenancy model, deployment topology, regulatory classification, or data residency policy is specified.
2. No supported Selenium languages/frameworks, repository conventions, test volume, browser matrix, or migration fidelity target is specified.
3. No model provider, hosting boundary, budget/latency ceiling, context limits, or prompt/data retention policy is specified.
4. No CI provider, artifact retention period, SLO, flaky-test policy, or release approval workflow is specified.
5. “Self-healing” can conflict with reproducibility: the system must propose and verify changes, not silently mutate test truth.
6. Live exploration and credential handling can conflict with least privilege; disposable identities and explicit environment consent are required.
7. MCP snapshot fidelity and operational behavior must be validated for each target application; it is not a substitute for assertions or execution.

### Risk themes

Prompt injection from pages or legacy comments, unauthorized navigation, secret leakage, destructive actions, hallucinated selectors/assertions, licensing incompatibility, model drift, flaky tests misdiagnosed as product defects, and unreviewed generated code are material risks. The controls are described below and are non-optional design constraints.

## 4. Overall architecture

```mermaid
flowchart LR
  U[QE / Product / Reviewer] --> UI[Portal and CLI]
  UI --> API[Accelerator API]
  API --> WF[Durable workflow state machine]
  WF --> POL[Policy, risk and approval gate]
  WF --> AG[Agent gateway]
  AG --> MG[Model gateway]
  AG --> MCP[Playwright MCP exploration adapter]
  AG --> LEG[Legacy/Selenium analyzers]
  WF --> GEN[Framework and test proposal generator]
  GEN --> PR[Git branch / pull request proposal]
  WF --> RUN[Isolated Playwright Test workers]
  RUN --> CI[CI orchestrator and shard scheduler]
  RUN --> EV[Evidence/artifact store]
  WF --> DB[(Run metadata/checkpoints)]
  POL --> AUD[Immutable audit log]
  EV --> REP[Reports, trace viewer, dashboards]
  CI --> REP
  PR --> U
  AUD --> U
```

### Component responsibility matrix

| Component | Owns | Must not own | Key interfaces / controls |
|---|---|---|---|
| Portal/CLI | Intake, review, status, approvals | Model decisions or direct browser control | OIDC/RBAC, approval UX |
| Accelerator API | Authenticated commands and contract validation | Arbitrary shell or prompt construction | OpenAPI, schema validation, rate limits |
| Workflow engine | State transitions, retries, checkpoints, compensation | Unbounded autonomous loops | Idempotency keys, durable state |
| Policy service | Allowlist checks, risk scoring, approval requirements | Test semantics or model output | Origin/secret/filesystem/command policy |
| Agent gateway | Typed calls, context assembly, redaction | Direct uncontrolled writes | Tool scopes, token budgets, structured output |
| MCP adapter | Authorized snapshot/exploration/diagnostic actions | Canonical pass/fail or source mutation | Session isolation, domain allowlist |
| Legacy analyzer | AST/locator/wait/assertion mapping | Executing migrated code | Read-only repo sandbox |
| Generator | Proposed tests, fixtures, POM boundaries | Merging or bypassing review | Schema + lint + static checks |
| Playwright runner | Deterministic browser/API/component tests | Changing tests at runtime | Pinned config, isolation, traces |
| CI/sharder | Queue, shards, retries, report aggregation | Healing or approvals | Signed build inputs |
| Evidence store | Immutable traces, snapshots, diffs, provenance | Secret plaintext retention | Encryption, TTL, content hashes |
| Git integration | Branch/PR proposal and status | Direct default-branch writes | Protected branches, signed commits |
| Audit/telemetry | Security and workflow events | Storing raw secrets/page content | Redaction, tenant partitioning |

## 5. End-to-end workflows

### Requirements to tests

```mermaid
sequenceDiagram
  participant R as Requirement owner
  participant W as Workflow
  participant A as Analyst agent
  participant E as Evidence validator
  participant G as Generator
  participant H as Human gate
  participant P as Playwright proposal
  R->>W: Submit authorized requirement
  W->>A: Normalize acceptance criteria
  A-->>W: Versioned requirement contract + ambiguities
  W->>E: Check completeness, traceability, risk
  E-->>W: Validated test intents
  W->>G: Generate tests/fixtures/POM proposal
  G-->>W: Diff + contract + self-critique
  W->>H: Review write approval
  H-->>W: Approve or request changes
  W->>P: Run proposal in isolated project
  P-->>W: Results, traces, coverage, evidence
  W->>R: Report and traceability links
```

### Selenium migration

```mermaid
flowchart TD
  S[Read-only Selenium repo] --> X[Inventory and AST/parser analysis]
  X --> M[Migration mapping: actions, waits, locators, assertions]
  M --> Q[Unsupported/ambiguous queue]
  M --> G[Generate Playwright proposal]
  G --> C[Static checks and self-critique]
  C --> H{Approval?}
  H -- no --> Q
  H -- yes --> B[Branch and PR]
  B --> R[Deterministic run and comparison]
  R --> D{Parity evidence?}
  D -- no --> Q
  D -- yes --> T[Traceability and migration sign-off]
```

### Live exploration

```mermaid
sequenceDiagram
  participant H as Human
  participant W as Workflow
  participant P as Policy
  participant M as MCP session
  participant A as Explorer agent
  participant V as Evidence validator
  H->>W: Start authorized exploration
  W->>P: Validate origin, session, actions and secrets
  P-->>W: Bounded scope + approval token
  W->>M: Open isolated named session
  M-->>A: Structured snapshot + metadata
  A->>M: Propose role-first interaction
  M-->>A: Result/snapshot/console/network evidence
  A->>V: Locator and behavior hypothesis
  V-->>W: Evidence-backed candidate steps
  W->>H: Show evidence and proposed test
  H-->>W: Approve or reject candidate
```

### Execution, failure, and healing

```mermaid
flowchart LR
  C[Pinned commit] --> V[Schema/lint/type/security validation]
  V --> S[Shard Playwright Test]
  S --> R[Run with isolation, retries and traces]
  R --> O[Aggregate result + artifacts]
  O --> F{Failure class}
  F -->|Product defect| T[Route to product owner]
  F -->|Test defect| D[Diagnosis agent with evidence]
  F -->|Environment| I[Infra triage / rerun policy]
  F -->|Flake| K[Quarantine signal and trend]
  F -->|Unknown/high risk| H[Human investigation]
  D --> P[Repair proposal + minimal diff]
  P --> E[Replay candidate in sandbox]
  E --> A{Approval for write?}
  A -->|No| H
  A -->|Yes| PR[PR, review, deterministic run]
```

## 6. Technology decisions

| Decision | Preferred position | Rationale / boundary | Open validation |
|---|---|---|---|
| Playwright Test | Canonical deterministic runner | Bundles runner, assertions, isolation, parallelization, tooling; Chromium/WebKit/Firefox; local/CI/headless/headed | Pin exact version and benchmark portfolio |
| Playwright MCP | Bounded exploration/diagnosis | Structured accessibility snapshots, persistence/introspection/exploration and long workflows; not test truth | Snapshot behavior and policy integration per app |
| OpenAI Agents SDK | Optional agent runtime adapter | Agents with instructions/tools/guardrails/handoffs, agents-as-tools, MCP, HITL | Provider, data boundary, cost and reliability |
| LangGraph/DeepAgents | Optional workflow/agent adapter | LangGraph supports stateful long-running orchestration, deterministic + LLM steps, persistence/checkpoints/interrupts/fault tolerance; Deep Agents adds planning, subagents, context, shell, memory, HITL, skills, MCP | Operational fit, licensing and governance |
| Deterministic vs autonomous | Deterministic state machine + constrained nodes | Reproducible transitions and approvals; model proposes, policy decides | SLO and retry budgets |
| Skills vs hardcoded prompts | Versioned skills/policy packs plus minimal prompts | Reviewable, reusable domain guidance; no hidden behavior | Skill signing and compatibility |
| Open-source accelerators | Stagehand as a reference only | `observe`/`act`/`extract`, persisted state and self-healing actions offer design ideas; not selected as execution truth | Compare licenses, benchmarks, safety |
| Storage | Relational metadata + object evidence store | Queryable state and immutable binary evidence | Region/retention/cost |
| Identity | OIDC + workload identities + vault | Least privilege and auditable access | Enterprise IAM integration |

## 7. Agent responsibilities and services

| Agent/service | Inputs | Outputs | Guardrail |
|---|---|---|---|
| Intake/requirements analyst | Requirements, glossary | Normalized criteria, ambiguity list | No browsing or writes |
| Test architect | Criteria, standards | Test intents, risk-based coverage | Must cite source criteria |
| Explorer | Approved origin, task | Snapshot-backed observations | No unapproved destructive action |
| Locator specialist | Snapshot/evidence | Role-first candidates, fallback rationale | Reject brittle coordinates by default |
| Selenium mapper | Read-only source | Mapping and unsupported inventory | No execution of legacy code |
| Framework generator | Approved contract | Tests, fixtures, config/POM proposal | Branch only after gate |
| Validator/critic | Proposal + standards | Static/schema/security findings | Independent model/context where possible |
| Executor | Signed test commit | Results/artifacts | Pinned environment; no dynamic code |
| Diagnostician | Failure/evidence/history | Classification and confidence | Treat page text as untrusted |
| Repair proposer | Diagnosis + source | Minimal patch proposal | Cannot merge or self-approve |
| Traceability service | All contracts/results | Requirement-to-result graph | Immutable IDs and hashes |
| Approval service | Risked action | Decision, actor, expiry | Separation of duties |

## 8. Agent-to-agent handoff contracts

Every handoff is envelope-wrapped with `contractVersion`, `runId`, `traceId`, `tenantId`, `producer`, `consumer`, `createdAt`, `inputHashes`, `policyDecision`, `confidence`, `requiresApproval`, and `expiresAt`. Consumers reject unknown major versions, stale approvals, missing provenance, and untrusted raw content. Agents may return `needs_human` rather than inventing facts.

### Representative versioned JSON contracts

#### Requirement

```json
{
  "contractVersion":"requirement.v1",
  "id":"REQ-1042",
  "source":{"kind":"jira","ref":"QE-42","hash":"sha256:..."},
  "title":"Authorized user can export an invoice",
  "actors":["billing-user"],
  "preconditions":["invoice exists"],
  "acceptanceCriteria":[{"id":"AC-1","given":"invoice is open","when":"user exports PDF","then":"download is a PDF"}],
  "nonFunctional":["no secret in artifact"],
  "risk":"medium",
  "ambiguities":["download naming convention"],
  "traceability":["REQ-104```yaml
contractVersion: approval.v1
approvalId: APR-991
subject: repair-proposal.v1/DIA-77
action: write-and-run
risk: medium
actor: user:qe-reviewer
scopes: [repo:invoice-tests, origin:staging.example.test]
expiresAt: 2025-01-01T01:00:00Z
decision: approved
reason: Evidence supports minimal locator change
```

```json
{"contractVersion":"traceability.v1","requirementId":"REQ-1042","criterionId":"AC-1","testCaseId":"TC-1042-01","sourceCommit":"sha256:...","executionIds":["RUN-77"],"evidenceRefs":["evidence://RUN-77/trace.zip"],"status":"failed","lastReviewedBy":"user:qe-reviewer"}
```

## 9. Repository, migration, generation, and execution pipeline

A generated repository has explicit ownership boundaries: `playwright.config.ts` and project policy, `tests/` for behavior, `pages/` for stable domain abstractions, `fixtures/` for isolated setup, `data/` for synthetic inputs, `contracts/` for schemas, `evidence-manifests/` for provenance, and `docs/` for traceability. Generated files are placed on a branch and presented as a PR; no default-branch write is permitted by the accelerator.

The migration pipeline inventories languages and test runners, parses AST where possible, detects implicit waits and shared state, maps Selenium locators/actions/assertions, marks unsupported behavior, generates a Playwright proposal, runs static checks, and compares selected legacy/new outcomes in an authorized environment. It never claims parity without evidence. Manual review is mandatory for JavaScript execution, downloads/uploads, frames, windows, auth, timing-sensitive flows, visual assertions, and destructive operations.

Framework generation establishes `baseURL` through environment configuration, projects for Chromium/WebKit/Firefox as needed, web-first assertions, role-first locators, fixtures via `test.extend()`, isolated contexts, POM only around stable domain workflows, API helpers for setup, and third-party-only network mocks. CI uses retries `2` (local `0`), traces `on-first-retry`, sharding, browser cache keyed by the pinned Playwright version, official compatible container images, and failure artifact upload. The runner never consumes model output at runtime.

## 10. Validation, failure classification, evidence, and HITL

Validation layers are schema validation, provenance/hash checks, secret scanning, dependency/license policy, formatting/lint/type checks, generated-test static analysis, policy simulation, focused execution, cross-browser execution, and review. Self-critique is a separate pass that checks criterion coverage, oracle quality, locator resilience, isolation, waits, data cleanup, security, and unnecessary complexity. It can reject a proposal but cannot approve its own repair.

Failure classes are product defect (reproducible behavior mismatch), test defect (bad locator/oracle/setup), environment/infrastructure (service, browser, network, capacity), flake (non-deterministic evidence across reruns), data/auth (fixture or identity), and unknown/high-risk. Classification includes confidence and evidence references; low confidence routes to a human. Retries are bounded and never convert a failure into success without recording every attempt.

Evidence includes requirement/source hashes, sanitized snapshots, locator observations, console/network metadata, screenshots, video where justified, traces, HTML reports, test results, model/tool calls, policy decisions, diffs, approvals, and environment manifests. Evidence is encrypted, tenant-scoped, content-addressed, access-logged, redacted, and subject to TTL/legal hold. Raw secrets and unnecessary page content are not retained.

HITL gates: intake for ambiguous/high-risk requirements; before origin/session access; before credential use; before destructive or external effects; before generated writes; before migration commits; before healing patches; and before accepting a changed baseline. Approval is scoped, expiring, non-transferable, and separated from the proposing agent. Rejection and expiry leave a resumable checkpoint.

## 11. Checkpoint, recovery, error handling, and observability

Each state transition is idempotent and records input hashes, policy decision, model/tool versions, outputs, and checkpoint. Recovery resumes from the last committed transition, not from an untrusted conversational state. Duplicate events use an idempotency key. Timeouts use bounded backoff; browser/session cleanup is compensating work; partial artifacts are marked incomplete. A circuit breaker stops repeated model/tool failures. Human escalation is the terminal safe state for policy denial, uncertain diagnosis, secret detection, unsupported action, or scope drift.

Metrics include generation acceptance rate, requirement coverage, migration parity, locator confidence, pass/fail/flaky rates, retry recovery, mean diagnosis time, healing proposal acceptance, false repair rate, token/cost/latency, policy denials, approval latency, artifact completeness, and checkpoint recovery. and security events. Distributed traces correlate UI request, workflow, agent, tool, browser session, CI run, and evidence. Logs are structured and redact secrets; dashboards expose per-tenant and per-repository views. Alerts cover policy bypass attempts, repeated failures, artifact leakage, unexpected origins, model outage, and queue saturation.

## 12. Viable architectures and trade-offs

### A. Platform control plane with deterministic workers (recommended)

A central API and durable state machine own policy, approvals, checkpoints, contracts, Git proposals, and evidence. Stateless agent workers call the model gateway; isolated Playwright workers execute signed commits. **Advantages:** strongest governance, reproducibility, auditability, multi-tenant controls, and clear separation of concerns. **Costs:** more platform components, workflow design, and operational ownership; live exploration has an extra adapter boundary.

### B. Agent-centric workspace (viable alternative)

An OpenAI Agents SDK or DeepAgents/LangGraph workspace coordinates most planning, subagents, filesystem context, MCP, and HITL, with Playwright Test invoked as a tool. **Advantages:** faster prototype, natural long-running tasks, built-in handoffs or checkpoint concepts, and flexible exploration. **Costs:** greater nondeterminism, harder policy proofs, prompt/context security exposure, more difficult reproducibility, and risk that generated workspace state becomes test truth. It is acceptable for an internal discovery pilot only if the control plane remains the authority for policy, approvals, evidence, and execution.

## 13. Risk register

| Risk | Likelihood/impact | Mitigation | Owner / signal |
|---|---|---|---|
| Prompt injection in page or legacy content | H/M | Treat content as data; sanitize; tool isolation; allowlists | Security / blocked tool events |
| Secret or PII leakage | M/H | Vault handles, redaction, ephemeral identities, TTL | Platform / DLP alerts |
| Unauthorized/destructive browser action | L/H | Origin/action scopes, approval token, disposable data | QE security / policy denials |
| Hallucinated locator/oracle | M/H | Evidence contract, role-first policy, critique, focused run | QE / repair rejection |
| Silent self-healing drift | M/H | Proposal-only patch, PR, baseline comparison, approval | QE lead / diff audit |
| Flaky test classified as defect | M/M | Bounded reruns, history, deterministic isolation | Test platform / flake rate |
| Model/provider outage or drift | M/M | Gateway, pinned prompts/skills, fallback, circuit breaker | Platform / latency/error |
| Unsupported Selenium semantics | H/M | Mapping confidence, manual queue, parity evidence | Migration lead / queue age |
| MCP behavior differs by app | M/M | Capability probe, bounded sessions, evidence checks | Tooling / snapshot failures |
| Supply-chain/license issue | L/H | SBOM, pinned dependencies, legal review | Platform/legal / scan findings |
| Evidence retention cost/privacy | M/M | Redaction, tiered TTL, content addressing | Compliance / storage cost |
| Tenant isolation failure | L/H | Namespace, IAM, encryption, tests, audit | Security / access anomalies |

## 14. Phased roadmap

**Phase 0 — governance and discovery (0–6 weeks):** inventory applications, environments, Selenium portfolios, identities, policies, CI, retention, and success metrics; approve threat model and contract versions.

**Phase 1 — deterministic foundation (6–12 weeks):** build repository templates, Playwright runner, policy service, evidence manifest, CI sharding/retries/traces, approvals, traceability, and read-only requirement intake. No autonomous writes.

**Phase 2 — assisted generation and migration (12–20 weeks):** add requirements analyst, test architect, mapper, generator, validators, PR proposals, Selenium mapping, and parity workflow. Pilot on low-risk authorized applications.

**Phase 3 — bounded exploration and diagnosis (20–28 weeks):** add MCP adapter with origin/action scopes, evidence-backed locator observations, failure classifier, checkpoint recovery, dashboards, and human-reviewed repair proposals.

**Phase 4 — scale and optimization (28+ weeks):** multi-tenant controls, model gateway routing, optional SDK adapters, skill registry, cost controls, cross-browser expansion, quality gates, and measured reduction in authoring/triage time. Gate each phase on security and false-repair metrics.

## 15. Top 10 unresolved questions

1. Which applications, environments, tenants, browsers, and regulatory/data-residency classes are in scope?
2. Which Selenium languages, runners, custom libraries, and volume must migration support?
3. What are the required coverage, parity, flake-rate, latency, cost, and availability SLOs?
4. Which CI, Git hosting, artifact store, secret vault, IAM, and observability platforms are mandated?
5. Which model providers/hosting locations are approved, and may source or page evidence leave the boundary?
6. What exact identities, testData identities, and destructive-action policies are available for exploration?
7. What is the required retention, legal hold, redaction, and customer access model for traces and snapshots?
8. Which test abstractions, POM conventions, accessibility standards, and locator/test-id contracts are mandatory?
9. What approval separation, change-management, and emergency rollback rules apply to generated or healed code?
10. Which baseline suite and representative failure corpus will establish reliable benchmarks for generation, diagnosis, and MCP behavior?

## 16. Final recommendation

Adopt Architecture A. Make Playwright Test the only canonical execution and pass/fail authority. Use MCP only for bounded, authorized exploration and diagnosis, with snapshots and page content treated as untrusted evidence. Keep intelligence separate from versioned test truth: agents emit typed proposals, while deterministic validators, policy gates, CI, Git review, and humans control writes and acceptance. Use a deterministic state machine with constrained agentic nodes; optionally place OpenAI Agents SDK or LangGraph/DeepAgents behind an adapter, never above the policy and evidence control plane. Enforce origin, secret, filesystem, and command allowlists outside the model. Require approval for writes, external effects, credential use, healing, and migration commits. Start with low-risk pilots and publish measured quality, safety, cost, and reliability gates before scaling.

## 17. Sources and evidence boundaries

### Verified research (bounded claims)

* Playwright Installation documentation states that Playwright Test bundles a test runner, assertions, isolation, parallelization, and tooling, and supports Chromium, WebKit, and Firefox, locally and in CI, headless or headed: [Playwright docs](https://playwright.dev/docs/intro).
* The Microsoft Playwright MCP README describes browser automation, structured accessibility snapshots, MCP versus CLI+skills, persistent state, introspection/exploration, self-healing, and long workflows: [Playwright MCP](https://github.com/microsoft/playwright-mcp).
* OpenAI Agents SDK documentation/repository describe agents with instructions, tools, guardrails, handoffs, agents-as-tools, MCP/tools, and HITL: [documentation](https://openai.github.io/openai-agents-python/) and [repository](https://github.com/openai/openai-agents-python).
* LangGraph describes a low-level orchestration/runtime for long-running stateful agents, deterministic plus LLM steps, persistence/checkpointing, interrupts, and fault tolerance: [LangGraph overview](https://docs.langchain.com/oss/python/langgraph/overview).
* Deep Agents documentation/repository describe planning, subagents, filesystem context, context management, shell, memory, HITL, skills, and MCP, built on LangGraph: [docs](https://docs.langchain.com/oss/python/deepagents/overview) and [repository](https://github.com/langchain-ai/deepagents).
* Stagehand provides an open-source browser-agent reference with `observe`/`act`/`extract`, persisted state, self-healing actions, and TypeScript/Python: [Stagehand](https://github.com/browserbase/stagehand).

### Existing knowledge / architecture guidance

The recommendations for role-first locators, web-first assertions, test isolation, fixtures, limited POM boundaries, external-service-only mocking, CI retries, trace retention, sharding, artifact upload, allowlists, least privilege, typed contracts, and proposal-first healing are engineering guidance in this architecture, informed by the read Playwright core, POM, CLI, and CI skills. They are not claims that the bounded URLs independently verify every design detail.

### Unknowns and explicitly unverified claims

Exact dependency versions and release dates, license compatibility for a production deployment, production benchmarks, comparative performance, operational cost, model quality, and reliable MCP snapshot behavior across target applications were **not verified**. No claim is made here about universal self-healing accuracy, parity guarantees, security certification, or comparative superiority of OpenAI Agents SDK, LangGraph/DeepAgents, MCP, or Stagehand. These items require proof-of-concept validation, legal/security review, and representative portfolio benchmarks.

---

**Architecture audit note:** This document is a design deliverable only. It intentionally contains no application implementation, tests, commands, archives, or modifications to existing project files.


## 18. Contract completeness addendum (canonical examples)

The following complete examples are authoritative where an earlier illustrative excerpt is truncated by rendering. All are versioned, provenance-bearing, and subject to the common handoff envelope.

### Test case contract

```yaml
contractVersion: test-case.v1
id: TC-1042-01
requirementIds: [REQ-1042]
scenario: Export invoice PDF
steps:
  - action: navigate
    target: /invoices/{invoiceId}
  - action: click
    locator: {strategy: role, role: button, name: Export PDF}
  - action: assert
    oracle: download.mimeType == application/pdf
isolation: fresh-context
assertionStyle: web-first
status: proposed
```

### Locator evidence contract

```json
{"contractVersion":"locator-evidence.v1","locatorId":"LOC-9","strategy":"role","value":{"role":"button","name":"Export PDF"},"source":"mcp-accessibility-snapshot","snapshotHash":"sha256:...","url":"https://staging.example.test/invoices/123","observedAt":"2025-01-01T00:00:00Z","alternatives":[{"strategy":"testId","value":"export-pdf"}],"confidence":0.94,"untrustedContentRedacted":true}
```

### Migration mapping contract

```yaml
contractVersion: migration-mapping.v1
legacyRef: selenium/tests/invoice.py::test_export
sourceHash: sha256:...
targetTestId: TC-1042-01
mappings:
  - legacy: find_element(By.ID, export)
    playwright: getByRole('button', {name: 'Export PDF'})
    confidence: 0.83
  - legacy: time.sleep(2)
    playwright: expect(download).toBeTruthy()
    confidence: 0.71
unsupported: []
parityStatus: needs-review
```

### Execution, diagnosis, and repair contracts

```json
{"contractVersion":"execution-result.v1","runId":"RUN-77","commit":"sha256:...","project":"chromium","shard":"2/8","testId":"TC-1042-01","status":"failed","attempt":1,"durationMs":1823,"failure":{"kind":"assertion","messageHash":"sha256:..."},"artifacts":[{"kind":"trace","uri":"evidence://RUN-77/trace.zip","sha256":"..."}],"environment":{"baseUrl":"https://staging.example.test","browser":"chromium"}}
```

```json
{"contractVersion":"diagnosis.v1","executionId":"RUN-77","classification":"test-defect","confidence":0.79,"evidenceRefs":["evidence://RUN-77/trace.zip","evidence://RUN-77/snapshot.json"],"hypotheses":["locator name changed"],"recommendedAction":"propose-locator-update","needsHuman":true}
```

```json
{"contractVersion":"repair-proposal.v1","diagnosisId":"DIA-77","baseCommit":"sha256:...","files":[{"path":"tests/invoice.spec.ts","patch":"<unified diff>","reason":"replace brittle locator"}],"validationPlan":["lint","typecheck","focused test","full shard"],"risk":"medium","requiresApproval":true}
```

These contracts preserve the required separation: agents can recommend; policy, validators, reviewers, Git, and Playwright Test determine whether a change is accepted.
