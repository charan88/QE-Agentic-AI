# Framework Generation Skill  
**Purpose**: Generate a complete, ready‑to‑run Playwright test framework for the migrated test suite. This includes project scaffolding, configuration files, shared fixtures, utility modules, and any required npm scripts. The skill is invoked by the **FrameworkGenerationAgent** and must be deterministic, idempotent, and fully configurable via the global `config.yaml` and environment variables.

---  

## 1. Expected Input (LangGraph State)

| Key | Type | Description |
|-----|------|-------------|
| `migration_state` | `MigrationState` (pydantic) | Contains the list of `TestCase` objects classified as **MIGRATE** or **REBUILD**, plus any `Classification` metadata. |
| `config` | `Config` (pydantic) | Global configuration loaded from `config/config.yaml`. Relevant fields: `output_repo_path`, `playwright_version`, `node_version`, `npm_registry`, `test_runner` (e.g., `pytest-playwright` or `playwright-test`), `fixture_template_path`. |
| `env` | `dict` | Environment variables (e.g., `OPENROUTER_API_KEY`, `MAX_HEALING_RETRIES`). |
| `templates` | `dict[str, str]` | Rendered Jinja2 templates for files that are not static (e.g., `playwright.config.ts`, `package.json`). The agent may request additional templates from the **TemplateService** if missing. |

*All keys must be present; missing keys raise a `SkillInputError`.*

---  

## 2. Produced Output (LangGraph State)

| Key | Type | Description |
|-----|------|-------------|
| `framework_artifacts` | `list[FrameworkArtifact]` | Each artifact records `relative_path`, `absolute_path`, `type` (`config`, `fixture`, `script`, `utility`), and a SHA‑256 hash of the generated content. |
| `generation_status` | `GenerationStatus` (enum: `SUCCESS`, `PARTIAL`, `FAILURE`) | Overall status of the scaffolding step. |
| `generation_log` | `list[str]` | Human‑readable log entries for debugging and audit trails. |

---  

## 3. High‑Level Workflow  

1. **Validate Output Repository**  
   * Ensure `config.output_repo_path` exists and is empty or contains only a `.gitignore`.  
   * If the directory is non‑empty and not a clean migration target, set `generation_status = FAILURE` and abort with a clear error message.  

2. **Create Directory Layout**  
   ```
   <output_repo_path>/
   ├─ src/
   │   └─ tests/
   ├─ fixtures/
   ├─ utils/
   ├─ playwright.config.ts
   ├─ package.json
   ├─ tsconfig.json
   └─ .gitignore
   ```  

3. **Render Static Templates**  
   * Use Jinja2 to render the following files (templates live in `templates/`):  
     - `playwright.config.ts` – inject `baseURL`, `timeout`, `retries`, `testDir`, `outputDir`.  
     - `package.json` – set `name`, `version`, `scripts` (`test`, `lint`, `build`), `devDependencies` (`@playwright/test`, `typescript`, `eslint`, etc.).  
     - `tsconfig.json` – standard Playwright TypeScript config with `strict` mode enabled.  
     - `.gitignore` – include `node_modules/`, `dist/`, `playwright-report/`, `test-results/`.  

4. **Generate Shared Fixtures**  
   * Create `fixtures/playwright-fixture.ts` (or `.js` if the user prefers JavaScript).  
   * The fixture must expose a `test` object that extends `@playwright/test` with:  
     - `page` scoped per test.  
     - Optional `context` and `browser` fixtures for advanced scenarios.  
   * Insert any **Locator Intelligence** data (e.g., preferred selector strategies) passed via `migration_state.locator_intelligence`.  

5. **Create Utility Modules**  
   * `utils/locator-helper.ts` – functions to convert Selenium `By` strategies to Playwright selectors.  
   * `utils/logger.ts` – thin wrapper around `console` or a configurable logger (e.g., `pino`).  

6. **Populate Test Stubs**  
   * For each `TestCase` with classification **MIGRATE** or **REBUILD**, create a stub file under `src/tests/` named `<original_name>.spec.ts`.  
   * The stub contains:  
     ```ts
     import { test, expect } from '../fixtures/playwright-fixture';
     
     test('<original_test_name>', async ({ page }) => {
       // TODO: MigrationAgent will replace this body.
     });
     ```  
   * Record each stub as a `FrameworkArtifact` of type `script`.  

7. **Write Artifacts to Disk**  
   * For every rendered file, write atomically (write to a temp file then rename).  
   * Compute SHA‑256 hash and store in `framework_artifacts`.  

8. **Post‑Generation Validation**  
   * Run `npm install` in a subprocess **only if** the orchestrator has granted the *human‑approval* flag for dependency installation.  
   * Execute `npx playwright test --project=chromium --list` to ensure the test runner discovers the generated stubs.  
   * Capture any errors; on failure set `generation_status = PARTIAL` and populate `generation_log`.  

9. **Return State**  
   * Populate `framework_artifacts`, `generation_status`, and `generation_log` in the LangGraph state.  
   * Do **not** modify `validation_status`; that is the sole responsibility of the ValidationAgent.  

---  

## 4. Prompt Template (for LLM‑driven refinement)

```
You are a code‑generation specialist tasked with scaffolding a Playwright test framework.
Given the following configuration (in JSON) and a list of test case names, produce the exact file contents for each required artifact.

Configuration:
{{ config_json }}

Test Cases:
{% for tc in test_cases %}
- {{ tc.original_name }} ({{ tc.classification }})
{% endfor %}

Guidelines:
1. Use TypeScript. Do not emit any placeholder values other than those explicitly marked {{PLACEHOLDER}}.
2. All paths must be relative to the repository root.
3. Do not include any hard‑coded URLs; use the `baseURL` from the configuration.
4. Follow the project's linting rules (ESLint with @typescript-eslint recommended).
5. Return a JSON object where keys are file paths and values are the file contents.

Output JSON:
{
  "playwright.config.ts": "...",
  "package.json": "...",
  ...
}
```

The **FrameworkGenerationAgent** sends this prompt to the configured LLM (via OpenRouter) and validates the JSON response against a Pydantic schema (`GeneratedFrameworkFiles`). Any schema violation triggers a retry (up to `config.max_llm_retries`).  

---  

## 5. Error Handling & Logging  

| Situation | Action |
|-----------|--------|
| Missing template file | Log error, set `generation_status = FAILURE`, abort. |
| Write permission error | Log stack trace, abort with `SkillIOError`. |
| LLM returns malformed JSON | Retry up to `config.max_llm_retries`; on final failure, fall back to local Jinja2 rendering. |
| `npm install` exits with non‑zero code | Capture stdout/stderr, set `generation_status = PARTIAL`, add to `generation_log`. |
| Human‑approval gate not granted for dependency install | Skip `npm install`; set `generation_status = SUCCESS` but note in log that dependencies must be installed manually before validation. |

All log entries are appended to `generation_log` with timestamps (`YYYY-MM-DD HH:MM:SS`).  

---  

## 6. Idempotency Guarantees  

* The skill checks for existing files with matching SHA‑256 hashes. If a file already exists and matches the newly generated content, it is left untouched.  
* If a file exists but differs, it is overwritten **only** after confirming the orchestrator’s `force_overwrite` flag (default `false`).  

---  

## 7. Extensibility  

* To support alternative test runners (e.g., Jest, Mocha), add a new template under `templates/` and extend the `config.test_runner` enum.  
* For JavaScript output, set `config.language = "javascript"`; the Jinja2 templates will switch file extensions and adjust type annotations accordingly.  

---  

## 8. References  

* **Playwright Documentation** – https://playwright.dev/docs/intro  
* **LangGraph State Management** – https://langgraph.dev/docs/state  
* **OpenRouter API** – https://openrouter.ai/docs  

---  

*End of `framework_generation.md`*