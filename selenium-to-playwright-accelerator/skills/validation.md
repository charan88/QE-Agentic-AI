# Validation Skill (skills/validation.md)

## Overview
The **Validation Skill** defines the deterministic workflow that the `validation_agent` must execute for every migrated test case. It enforces the **Generate → Compile/Lint → Execute → Validate → PASS/FAIL** pipeline, collects evidence on failure, and produces a structured `ValidationResult` that can only be set to `PASS` by this skill.

## Responsibilities
1. **Generate** – Ensure the Playwright test file exists in the output repository (produced by the `transformation_agent` or `framework_generation_agent`).  
2. **Compile/Lint** – Run `npm ci` (or `pnpm install`) followed by `npx playwright test --list` to verify TypeScript compilation and linting.  
3. **Execute** – Run the test with `npx playwright test <test_path> --reporter=json` capturing stdout, stderr, exit code, and generated JSON report.  
4. **Validate** – Compare the execution outcome against the expected behavior defined in the source Selenium test (see `BehaviouralEquivalenceAgent`).  
5. **Set Final Status** – Populate `ValidationResult.status` (`PASS` or `FAIL`). Only this skill may set `PASS`.  

If any step fails, the skill must:
- Record detailed **Evidence** (logs, screenshots, error messages).  
- Trigger the **Healing** sub‑workflow by emitting a `validation_failed` event with the evidence payload.  

## Input Schema (Pydantic)
```json
{
  "test_id": "str",                     // Unique identifier from MigrationState
  "selenium_test_path": "str",          // Original Java file location (read‑only)
  "playwright_test_path": "str",        // Generated TypeScript file location
  "expected_intent": "list[dict]"       // Structured actions/assertions extracted from Selenium test
}
```

## Output Schema (Pydantic)
```json
{
  "test_id": "str",
  "status": "enum[PASS, FAIL]",
  "compile_output": "str",              // stdout + stderr from compile step
  "execution_output": "str",            // raw Playwright JSON report
  "evidence": {
    "logs": "list[str]",
    "screenshots": "list[str]",
    "error_message": "str | null"
  },
  "behavioural_equivalence": {
    "matched_actions": "int",
    "total_expected": "int",
    "unverified_gaps": "list[dict]"    // each dict: {action, reason}
  }
}
```

## Prompt Template (LLM‑assisted validation)
The LLM is used **only** to interpret the Playwright JSON report and map it to the structured `expected_intent`. It must never decide PASS/FAIL.

```
You are a validation assistant.  
Given:
- The expected Selenium intent as a list of actions/assertions (JSON).  
- The Playwright execution JSON report (as provided).  

Produce a JSON object:
{
  "matched_actions": <int>,
  "total_expected": <int>,
  "unverified_gaps": [
    {"action": <action description>, "reason": <why not observed>}
  ]
}
```

The agent must parse the LLM response, compute `matched_actions / total_expected`. If the ratio is 1.0 **and** compile & execution succeeded, set `status` to `PASS`; otherwise `FAIL`.

## Detailed Workflow Steps

| Step | Command | Success Criteria | Failure Handling |
|------|---------|------------------|------------------|
| **Compile/Lint** | `npm ci && npx playwright test --list` | Exit code `0`; no TypeScript errors. | Capture stdout/stderr → `evidence.logs`. Emit `validation_failed`. |
| **Execute** | `npx playwright test <playwright_test_path> --reporter=json` | Exit code `0`; JSON report generated. | Capture logs, error output, screenshots (if any). Emit `validation_failed`. |
| **LLM Mapping** | Call OpenRouter LLM with the Prompt Template. | Returns well‑formed JSON matching schema. | If parsing fails, treat as failure, record raw LLM output in `evidence.logs`. |
| **Equivalence Check** | Compare `matched_actions` to `total_expected`. | Equality (`matched_actions == total_expected`). | If mismatch, set `status: FAIL` and include `unverified_gaps`. |
| **Finalization** | Populate `ValidationResult` and store in shared state. | `status` set to `PASS` **only** here. | No further action; Healing Agent will be invoked via event. |

## Evidence Collection
- **Logs**: Concatenated stdout/stderr from compile and execute steps.  
- **Screenshots**: Paths to any screenshots saved by Playwright (`page.screenshot`).  
- **Error Message**: First line of the error stack or LLM parsing error.  

All evidence files must be stored under `output/evidence/<test_id>/`.

## Interaction with Other Agents
- **Healing Agent**: Triggered by emitting `validation_failed` with the full `ValidationResult` (status `FAIL`). The Healing Agent may propose a repair but must **not** modify `status`.  
- **BehaviouralEquivalenceAgent**: Supplies `expected_intent`. The Validation Skill must not call this agent directly; it receives the intent via the input schema.  
- **Human Approval Gate**: The Validation Skill never requires human input. Human approval is enforced **only** in the Healing Agent before any code modification.

## Configuration Hooks
- `validation.compile_timeout_seconds` – Max time for compile step.  
- `validation.execution_timeout_seconds` – Max time for test execution.  
- `validation.llm.model` – OpenRouter model identifier.  
- `validation.llm.temperature` – Temperature for deterministic output (default `0`).  

All values are read from `config/config.yaml` or environment variables prefixed with `VALIDATION_`.

## Idempotency & Resumability
- The skill checks for existing compiled artifacts (`node_modules/.cache`) and skips recompilation if they are up‑to‑date (based on file timestamps).  
- Execution results are cached under `output/cache/<test_id>.json`. If present and `force_rerun` flag is false, the cached result is reused.  

## Error Codes (optional)
| Code | Meaning |
|------|---------|
| `V001` | Compilation error |
| `V002` | Execution runtime error |
| `V003` | LLM mapping failure |
| `V004` | Behavioural mismatch |

These codes are included in `evidence.error_message` for downstream analysis.

---

*End of Validation Skill documentation.*