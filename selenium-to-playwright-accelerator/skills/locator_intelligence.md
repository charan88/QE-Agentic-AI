# Locator Intelligence Skill  

**Purpose**  
Provide the LangGraph / LangChain agent with a deterministic, LLM‑driven workflow that enriches each migrated test case with verified Playwright locators. The skill uses Playwright MCP (Mobile/Browser Control Protocol) to inspect the live application, confirm that generated selectors locate the intended elements, and produce a structured result that downstream agents (validation, healing, behavioural‑equivalence) can consume.

---

## 1. Input Schema  

| Field | Type | Description |
|-------|------|-------------|
| `test_id` | `str` | Unique identifier of the Selenium test case (e.g., file path + method name). |
| `legacy_locators` | `list[LegacyLocator]` | Extracted Selenium locators. `LegacyLocator` fields: `type` (`id`, `xpath`, `css`, …), `value`, `description` (optional). |
| `generated_locators` | `list[GeneratedLocator]` | Playwright locators produced by the **Transformation Agent**. `GeneratedLocator` fields: `type` (`css`, `text`, `role`, …), `value`, `source_legacy_index` (int). |
| `target_url` | `str` | Base URL where the test will be executed (must be reachable by the MCP client). |
| `mcp_config` | `dict` | MCP connection settings (host, port, auth token). |
| `session_id` | `str` | Identifier for the MCP session; reuse if the same browser context is already open. |

*All fields are required unless otherwise noted.*

---

## 2. Output Schema  

```json
{
  "test_id": "string",
  "locator_intelligence": {
    "validated": [
      {
        "generated_index": 0,
        "status": "PASS",
        "evidence": {
          "screenshot_path": "string",
          "element_snapshot": "string"
        }
      }
    ],
    "failed": [
      {
        "generated_index": 1,
        "status": "FAIL",
        "reason": "string",
        "suggested_fix": {
          "type": "css|xpath|text|role",
          "value": "string"
        },
        "evidence": {
          "screenshot_path": "string",
          "error_log": "string"
        }
      }
    ],
    "summary": {
      "total": 0,
      "passed": 0,
      "failed": 0
    }
  },
  "metadata": {
    "timestamp": "ISO8601",
    "mcp_session_id": "string"
  }
}
```

The output must be **exactly** serializable to the `LocatorIntelligenceResult` Pydantic model defined in `core/migration_state.py`. No extra keys are permitted.

---

## 3. Prompt Template  

```
You are the Locator Intelligence Agent. Your job is to verify that each Playwright locator generated for Selenium test "{test_id}" correctly identifies the intended UI element on "{target_url}" using Playwright MCP.

Steps:
1. Open an MCP session using the supplied `mcp_config` and `session_id`. Re‑use the session if it already exists.
2. For each `generated_locator`:
   a. Translate the locator into a Playwright selector string (e.g., css: "button.submit").
   b. Use MCP to query the page for the selector.
   c. If exactly one element is returned, capture a screenshot (`screenshot_path`) and a DOM snapshot (`element_snapshot`). Mark the locator as **PASS**.
   d. If zero or multiple elements are returned, capture a screenshot and the MCP error output. Propose a **suggested_fix** by:
      - Trying alternative selector strategies (e.g., fallback to text, role, or a more specific CSS path).
      - If a fallback succeeds, return that as the suggested fix.
      - If no fallback works, set `suggested_fix` to `null` and explain why.
3. Populate the `validated` and `failed` arrays accordingly.
4. Return a JSON object that conforms to the Output Schema. Do **not** add any explanatory prose outside the JSON.

Constraints:
- Do not execute any JavaScript beyond what is required for selector evaluation.
- Limit each locator verification to a maximum of 5 seconds to avoid hanging tests.
- Respect the `max_healing_retries` configuration (the Healing Agent will enforce it later).
- All file paths must be relative to the project root and placed under `artifacts/locators/{test_id}/`.

If any MCP connection error occurs, raise an exception with a clear message; the orchestrator will trigger the Healing Agent.
```

---

## 4. Execution Flow (within the LangGraph node)

1. **Deserialize** the incoming state to the input schema.  
2. **Initialize** the MCP client (`playwright_mcp.Client`) with `mcp_config`.  
3. **Iterate** over `generated_locators` and apply the prompt logic via a **deterministic** LLM call (OpenRouter model `anthropic/claude-3.5-sonnet`).  
4. **Parse** the LLM response strictly as JSON; on parsing failure, log the raw response and raise a `LocatorIntelligenceParseError`.  
5. **Write** artifacts (screenshots, snapshots) to the filesystem under `artifacts/locators/{test_id}/`.  
6. **Update** the shared LangGraph state with the `LocatorIntelligenceResult`.  
7. **Return** control to the orchestrator; the next node is the **Validation Agent**.

---

## 5. Error Handling & Retries  

| Situation | Action |
|-----------|--------|
| MCP connection timeout | Raise `MCPConnectionError`; orchestrator will retry up to `max_healing_retries`. |
| Selector evaluation throws an exception | Capture exception text in `error_log`, mark locator as **FAIL**, and propose a fix if possible. |
| LLM returns malformed JSON | Log raw output to `artifacts/locators/{test_id}/llm_raw.txt`, raise `LocatorIntelligenceParseError`. |
| No screenshot directory exists | Create it automatically (`os.makedirs(..., exist_ok=True)`). |

All exceptions must inherit from `LocatorIntelligenceError` defined in `core/exceptions.py` so the orchestrator can classify them uniformly.

---

## 6. Human‑Approval Gate  

The skill **does not** modify any generated Playwright source code. It only produces validation evidence and optional `suggested_fix` objects. The Healing Agent is responsible for applying a fix, and it must request human approval before writing the fix to disk. Therefore, this skill never triggers the approval gate.

---

## 7. Integration Notes  

* **State Keys** – The node reads `state["locator_intelligence_input"]` and writes `state["locator_intelligence_result"]`.  
* **Dependencies** – `playwright`, `playwright-mcp`, `pydantic`, `langchain`, `langgraph`, `python-dotenv`.  
* **Configuration** – MCP host/port and auth token are supplied via `config/config.yaml` and can be overridden by environment variables (`MCP_HOST`, `MCP_PORT`, `MCP_TOKEN`).  
* **Testing** – Unit tests in `tests/test_locator_intelligence.py` mock the MCP client and verify JSON compliance, artifact creation, and error pathways.  

---

## 8. Sample Invocation (pseudo‑code)

```python
from agents.locator_intelligence_agent import LocatorIntelligenceAgent
from core.migration_state import LocatorIntelligenceInput

input_data = LocatorIntelligenceInput(
    test_id="login_test",
    legacy_locators=[...],
    generated_locators=[...],
    target_url="https://demo.example.com",
    mcp_config={"host": "localhost", "port": 9222, "token": "abc"},
    session_id="sess-001",
)

agent = LocatorIntelligenceAgent()
result = agent.run(input_data)   # returns LocatorIntelligenceResult
```

The returned `result` is then merged into the global LangGraph state for downstream validation.

---

*End of Locator Intelligence Skill*