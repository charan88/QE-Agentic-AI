# Selenium-to-Playwright Migration Accelerator

An enterprise-grade, agentic AI migration engine designed to automatically assess, transform, validate, and heal legacy Selenium (Java/Python/C#) test suites into modern, idiomatic Playwright (TypeScript) automation frameworks.

Powered by **LangGraph**, **LangChain**, **OpenRouter LLM Integration**, and the **Playwright Model Context Protocol (MCP)**, this accelerator guarantees deterministic compilation, strict validation, human-in-the-loop governance, and behavioural equivalence verification without altering the legacy source repository.

---

## Key Capabilities

- **Read-Only Source Guarantee**: The original Selenium repository is treated as strictly read-only. All generated Playwright projects, configuration files, and transformed tests are written into a completely isolated output directory.
- **4-Tier Portfolio Classification**: Categorizes legacy test assets into `RETAIN`, `MIGRATE`, `REBUILD`, or `RETIRE` based on test health, flake rates, dependency complexity, and modern automation compatibility.
- **Playwright MCP Integration**: Uses the Playwright Model Context Protocol (MCP) server for live-browser element inspection, real-time selector validation, and accessibility tree verification.
- **Strict Validation & Healing Loop**:
  - Deterministic compilation, linting, and execution via Playwright CLI/Test.
  - Failures trigger Evidence Collection (DOM snapshots, console logs, trace files) $\rightarrow$ Root Cause Analysis (RCA) $\rightarrow$ Healing Recommendations.
  - **Human-in-the-Loop Approval Gate**: Requires explicit human approval before any healing code modifications are applied.
  - **Authoritative Validation Rule**: The Healing Agent cannot declare success. Only the Validation Agent can mark a test as `PASS`.
- **Behavioural Equivalence Engine**: Evaluates equivalence by comparing structured legacy intent/actions/assertions against generated Playwright intent/actions/assertions and live execution observations—not solely by LLM consensus.
- **Configurable LLM Backends**: Uses OpenRouter to seamlessly switch between Anthropic Claude 3.5 Sonnet, OpenAI GPT-4o, or local/open-source models.

---

## Architecture & Workflow

```text
               +-------------------------------------------------------+
               |              Selenium Repository (READ-ONLY)         |
               +-------------------------------------------------------+
                                           |
                                           v
                        +-------------------------------------+
                        |     Discovery & Assessment Agent    |
                        | (Classify: RETAIN/MIGRATE/REBUILD)  |
                        +-------------------------------------+
                                           |
                                           v
                        +-------------------------------------+
                        |      Planning & Mapping Agent       |
                        +-------------------------------------+
                                           |
                                           v
                        +-------------------------------------+
                        |     Transformation Agent            |
                        |   (Java/Selenium -> TS/Playwright)  |
                        +-------------------------------------+
                                           |
                                           v
                        +-------------------------------------+
                        |   Playwright Framework Generator    |
                        +-------------------------------------+
                                           |
                                           v
+-----------------------------------------------------------------------------------+
| VALIDATION & HEALING LOOP                                                         |
|                                                                                   |
|    +--------------------+                                                         |
|    |  Compile & Lint    |                                                         |
|    +--------------------+                                                         |
|              |                                                                    |
|              v                                                                    |
|    +--------------------+       PASS       +---------------------------------+    |
|    | Playwright Test Exec| ---------------> | Equivalence Verification Agent  |    |
|    +--------------------+                  +---------------------------------+    |
|              |                                             |                      |
|         FAIL |                                             v                      |
|              v                                     [ FINAL PASS / FAIL ]          |
|    +--------------------+                                                         |
|    | Evidence Collection|                                                         |
|    |      & RCA         |                                                         |
|    +--------------------+                                                         |
|              |                                                                    |
|              v                                                                    |
|    +--------------------+                                                         |
|    | Healing Recommender|                                                         |
|    +--------------------+                                                         |
|              |                                                                    |
|              v                                                                    |
|    +--------------------+                                                         |
|    | HUMAN APPROVAL GATE| (Required before applying code changes)                 |
|    +--------------------+                                                         |
|              | Approved                                                           |
|              v                                                                    |
|    +--------------------+                                                         |
|    |   Controlled Fix   | ---> (Loop back to Compile & Lint, max retries applied) |
|    +--------------------+                                                         |
+-----------------------------------------------------------------------------------+
```

---

## Directory Structure

```text
selenium-to-playwright-accelerator/
├── config/
│   └── config.yaml              # App configuration (paths, retries, thresholds)
├── core/
│   └── migration_state.py       # Pydantic schemas for LangGraph shared state
├── agents/
│   ├── discovery_agent.py       # Source repo analysis & portfolio classification
│   ├── assessment_agent.py      # Flakiness, locator, & dependency assessment
│   ├── planning_agent.py        # Transformation sequence & timeline planner
│   ├── transformation_agent.py  # Code translator (Java/Selenium -> TS/Playwright)
│   ├── locator_intelligence.py  # Playwright MCP integration for live DOM validation
│   ├── framework_generator.py   # Generates standard Playwright TS directory structure
│   ├── validation_agent.py      # Compiler/test executor & authoritative validator
│   ├── healing_agent.py         # RCA and repair recommendation engine
│   └── equivalence_agent.py     # Intent, action, and outcome verification
├── orchestration/
│   └── orchestrator.py          # LangGraph state machine graph setup & runner
├── utils/
│   ├── mcp_client.py            # Model Context Protocol client for Playwright
│   ├── cli_runner.py            # Subprocess runner for npx playwright test / tsc
│   └── logger.py                # Structured logging utility
├── .env.example                 # Environment variables template
├── .gitignore
├── pyproject.toml               # Python project dependencies & package spec
└── README.md                    # Project documentation
```

---

## Getting Started

### Prerequisites

- **Python**: `^3.11`
- **Node.js**: `^18.0.0` or `^20.0.0`
- **npm** / **npx**
- **OpenRouter API Key** (or direct OpenAI/Anthropic keys)

### Installation

1. **Clone the Accelerator Repository**:
   ```bash
   git clone https://github.com/your-org/selenium-to-playwright-accelerator.git
   cd selenium-to-playwright-accelerator
   ```

2. **Set Up Python Virtual Environment**:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install --upgrade pip
   pip install -e .
   ```

3. **Install Node.js & Playwright Dependencies**:
   ```bash
   npm install -g @playwright/test typescript
   npx playwright install --with-deps chromium
   ```

4. **Environment Setup**:
   Copy `.env.example` to `.env` and fill in your API credentials and path configurations:
   ```bash
   cp .env.example .env
   ```

---

## Configuration

Configuration is managed via environment variables (`.env`) and `config/config.yaml`.

### Example `.env`

```env
OPENROUTER_API_KEY=sk-or-v1-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
LLM_MODEL=anthropic/claude-3.5-sonnet
SELENIUM_REPO_PATH=/abs/path/to/legacy-selenium-repo
OUTPUT_REPO_PATH=/abs/path/to/generated-playwright-repo
MAX_HEALING_RETRIES=3
HUMAN_APPROVAL_REQUIRED=true
PLAYWRIGHT_MCP_ENABLED=true
```

### Example `config/config.yaml`

```yaml
llm:
  provider: "openrouter"
  model: "anthropic/claude-3.5-sonnet"
  temperature: 0.1

migration:
  source_language: "java"
  target_language: "typescript"
  classification_rules:
    min_locators_valid: 0.7
    retire_unused_days: 180

healing:
  max_retries: 3
  require_human_approval: true
  auto_apply_high_confidence: false

playwright:
  timeout_ms: 30000
  headless: true
  browser: "chromium"
```

---

## Usage

### Run the Full Migration Workflow

Execute the LangGraph orchestrator against your target legacy repository:

```bash
python -m orchestration.orchestrator --config config/config.yaml
```

### Run Specific Migration Steps

You can target specific phases using CLI flags:

- **Assessment & Discovery Only**:
  ```bash
  python -m orchestration.orchestrator --phase discovery
  ```
- **Transform Specific Test Suite**:
  ```bash
  python -m orchestration.orchestrator --phase transform --test-file LoginPageTest.java
  ```
- **Validate & Heal Output Repo**:
  ```bash
  python -m orchestration.orchestrator --phase validate
  ```

---

## Human-in-the-Loop Approval Gate

When a transformed test fails execution during validation:

1. The **Evidence Collection Agent** gathers traces, execution logs, and DOM snapshots.
2. The **Healing Agent** analyzes the root cause and generates a proposed code fix.
3. If `HUMAN_APPROVAL_REQUIRED=true`, execution pauses and prints the proposed repair:

```text
================================================================================
[HUMAN APPROVAL REQUIRED] Healing Recommendation
--------------------------------------------------------------------------------
Test File: tests/e2e/login.spec.ts
Error: Locator Timeout Error - Element '#submit-btn-legacy' not found
Proposed Fix:
  - Replace: page.locator('#submit-btn-legacy')
  + With:    page.getByRole('button', { name: 'Sign In' })

Confidence Score: 0.94
Reasoning: Live MCP DOM inspection confirmed '#submit-btn-legacy' was replaced by an accessible button.

Do you approve this fix? [y/N]:
================================================================================
```

4. Upon approval (`y`), the fix is applied and control is returned to the **Validation Agent** for authoritative re-testing.

---

## Behavioural Equivalence Standard

The Migration Accelerator verifies that transformed tests match legacy intent through a tri-part comparison:

1. **Intent Matching**: Maps legacy `@Test` / `@Given-When-Then` semantic goals to Playwright test goals.
2. **Action Sequence Matrix**: Verifies that every click, input, navigation, and frame interaction in Selenium has an equivalent step in Playwright.
3. **Execution Observation Matching**: Compares DOM network calls, console events, and final state assertions from actual test execution runs.

Any discrepancies or unverified assertions are logged in `migration-report.json`.

---

## Verification & Testing

To run the unit and integration tests for the accelerator itself:

```bash
pytest tests/
```

---

## License

This project is licensed under the Apache 2.0 License. See `LICENSE` for details.