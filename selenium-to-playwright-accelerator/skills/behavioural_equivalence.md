# Behavioural Equivalence Skill  
*Reusable domain instructions for the **behavioural_equivalence_agent**.*

---

## Purpose
Determine whether a migrated Playwright test exhibits the **same observable behaviour** as its source Selenium/Java counterpart.  
The skill must:

1. **Extract structured intent** (actions, assertions, navigation steps) from both test versions.  
2. **Compare** the two intent structures **deterministically** (no LLM‑only reasoning).  
3. **Optionally execute** both tests to collect runtime evidence (logs, screenshots, exit codes).  
4. Produce a **BehaviouralEquivalenceResult** that records:
   * `equivalent: bool` – true only if intent matches **and** runtime evidence confirms parity.  
   * `unverified_gaps: List[Gap]` – any intent element that could not be verified.  
   * `evidence: List[Evidence]` – links to logs, screenshots, or diff artifacts.  

The result is consumed by the **validation_agent**; only it may set the final PASS/FAIL status.

---

## Expected Input (LangGraph State)

| Key | Type | Description |
|-----|------|-------------|
| `selenium_test` | `TestCase` (pydantic) | Parsed Selenium test case (Java source). |
| `playwright_test` | `TestCase` (pydantic) | Generated Playwright test case (TypeScript source). |
| `execution_context` | `ExecutionContext` (optional) | Contains runtime configuration (browser, base URL, credentials). |
| `previous_validation` | `ValidationResult` (optional) | Result of the compile/execute step; used to decide if execution evidence is available. |

*All keys are guaranteed to exist in the shared `MigrationState` schema defined in `core/migration_state.py`.*

---

## Output (LangGraph State)

| Key | Type | Description |
|-----|------|-------------|
| `behavioural_equivalence` | `BehaviouralEquivalenceResult` (pydantic) | Structured outcome of the equivalence analysis. |
| `validation_status` | `Literal["PASS", "FAIL"]` (optional) | Set **only** by the validation_agent after consuming this result. |

---

## Pydantic Schemas (reference)

```python
class IntentStep(BaseModel):
    type: Literal["navigate", "click", "input", "assert", "wait", "custom"]
    target: str                     # e.g., CSS selector, XPath, or logical name
    value: Optional[str] = None     # text to input, expected value for asserts, etc.
    description: Optional[str] = None

class TestCase(BaseModel):
    name: str
    source_path: str
    language: Literal["java", "typescript"]
    intent: List[IntentStep]        # Ordered list of extracted steps
    raw_source: str

class Evidence(BaseModel):
    kind: Literal["log", "screenshot", "diff"]
    path: str                       # filesystem path or URL
    description: Optional[str] = None

class Gap(BaseModel):
    selenium_step: IntentStep
    reason: str                     # why verification is missing (e.g., dynamic data)

class BehaviouralEquivalenceResult(BaseModel):
    equivalent: bool
    unverified_gaps: List[Gap] = []
    evidence: List[Evidence] = []
    summary: Optional[str] = None
```

---

## Step‑by‑Step Procedure

1. **Parse Intent**  
   * Use the `services/code_transformer` utilities to **extract** the ordered `IntentStep` list from `selenium_test.raw_source` and `playwright_test.raw_source`.  
   * Normalise selectors (e.g., convert Selenium `By.id("foo")` and Playwright `#foo` to a canonical form).  
   * Store the intent lists back into the respective `TestCase.intent` fields if they are not already populated.

2. **Deterministic Structural Comparison**  
   * Align the two intent sequences using a **greedy matching algorithm** based on `type` and `target`.  
   * For each matched pair, verify that:
     - `type` is identical.  
     - `target` canonical forms are equal.  
     - `value` (if present) is equal **or** can be proven equal via a simple substitution map (e.g., environment variables).  
   * Record any mismatches as **structural gaps**.

3. **Runtime Evidence (optional but preferred)**  
   * If `previous_validation.status == "PASS"` and the test suite can be executed, run **both** the Selenium and Playwright tests in isolation using the same `execution_context`.  
   * Capture:
     - Exit code.  
     - Standard output / error logs.  
     - Screenshots at each `IntentStep` (via Playwright MCP for Playwright; via Selenium WebDriver for Selenium).  
   * Store artifacts in a temporary `evidence/` folder and create `Evidence` objects.

4. **Behavioural Comparison**  
   * Compare **observable outcomes**:
     - Final exit codes must match.  
     - For each `assert` step, the observed values (extracted from logs or screenshots) must be equal.  
   * If any observable mismatch exists, set `equivalent = False` and add a descriptive `Gap`.

5. **Populate Result**  
   * `equivalent = True` **only if**:
     - No structural gaps remain **and**  
     - All observable outcomes match (or are unavailable but flagged as unverified).  
   * Populate `unverified_gaps` with any steps that could not be executed (e.g., flaky network calls).  
   * Attach all collected `Evidence` items.  
   * Generate a concise `summary` string for human review.

6. **Return to Graph**  
   * Place the `BehaviouralEquivalenceResult` into `state["behavioural_equivalence"]`.  
   * Do **not** modify `state["validation_status"]`; the downstream validation_agent will decide PASS/FAIL based on `equivalent` and any healing actions.

---

## Human‑Readable Reporting (optional helper)

The skill may emit a markdown report (saved to `reports/behavioural_equivalence/<test_name>.md`) summarising:

* Intent alignment table.  
* List of verified equivalence points.  
* Unverified gaps with suggested manual review.  
* Links to evidence artifacts.

The report is **informational only** and does not affect the state machine.

---

## Error Handling & Edge Cases

| Situation | Action |
|-----------|--------|
| Parsing fails for either source | Raise `SkillError` with a clear message; the orchestrator will trigger the healing_agent. |
| Execution environment unavailable | Skip runtime evidence, rely solely on structural comparison, and mark any missing observations as `unverified_gaps`. |
| Large test (> 500 steps) | Truncate detailed evidence after the first 100 mismatches, but still report overall equivalence status. |
| Non‑deterministic Selenium behaviour (e.g., random data) | Detect via repeated runs (max 3) and, if variance observed, add a `Gap` with reason *“non‑deterministic source”*. |

All exceptions must be caught and transformed into a `SkillError` containing `evidence: List[Evidence]` where possible.

---

## Configuration Hooks

* `behavioural_equivalence.max_runtime_attempts` – max times to re‑run flaky tests (default 3).  
* `behavioural_equivalence.evidence_dir` – directory path for storing artifacts (default `./evidence`).  
* `behavioural_equivalence.selector_normalisation` – toggle to enable canonical selector mapping (default True).

Values are read from `config/config.yaml` and injected via the LangGraph context.

---

## Dependencies

* `langchain`, `langgraph` – orchestration.  
* `pydantic` – schema definitions.  
* `playwright` (including MCP) – runtime inspection of Playwright tests.  
* `selenium` – optional runtime execution of legacy tests (only for evidence collection).  
* Internal utilities: `services/code_transformer`, `services/evidence_collector`.

---

## Summary

The **Behavioural Equivalence Skill** provides a deterministic, evidence‑backed comparison between legacy Selenium tests and their Playwright counterparts. It outputs a structured result that the **validation_agent** uses to decide final PASS/FAIL, while respecting the accelerator’s strict separation of concerns and human‑in‑the‑loop healing policy.  

---  

*End of file*