
import json
from pathlib import Path

from llm import get_llm
from state import QEState


# =========================================================
# SKILL FILE
# =========================================================

SKILL_FILE = Path(
    "skills/requirements_validation.md"
)


# =========================================================
# REQUIREMENTS VALIDATION AGENT
# =========================================================

def requirements_validation_agent(
    state: QEState,
    provider=None,
) -> QEState:

    # =====================================================
    # GET LLM
    # =====================================================

    llm = get_llm(
        provider=(
            state.get("llm_provider")
            or provider
        ),
        model=state.get("llm_model"),
    )


    # =====================================================
    # LOAD SKILL
    # =====================================================

    skill = SKILL_FILE.read_text(
        encoding="utf-8"
    )


    # =====================================================
    # GET REQUIREMENT
    # =====================================================

    requirement = state[
        "requirement"
    ]


    # =====================================================
    # BUILD PROMPT
    # =====================================================

    prompt = f"""
{skill}

BUSINESS REQUIREMENT:

{requirement}

Return only valid JSON.
"""


    # =====================================================
    # CALL LLM
    # =====================================================

    print(
        "Agent 1: Calling LLM..."
    )

    response = llm.invoke(
        prompt
    )

    print(
        "Agent 1: LLM response received."
    )


    # =====================================================
    # CAPTURE RUNTIME MODEL
    # =====================================================

    response_metadata = (
        getattr(
            response,
            "response_metadata",
            {},
        )
        or {}
    )


    runtime_model = (
        response_metadata.get(
            "model_name"
        )
        or response_metadata.get(
            "model"
        )
        or state.get(
            "llm_model"
        )
        or "Unknown"
    )


    state[
        "agent1_runtime_model"
    ] = runtime_model


    # =====================================================
    # GET RESPONSE CONTENT
    # =====================================================

    content = (
        response.content
        if isinstance(
            response.content,
            str,
        )
        else str(
            response.content
        )
    )

    content = content.strip()


    # =====================================================
    # REMOVE MARKDOWN CODE FENCES
    # =====================================================

    if content.startswith(
        "```json"
    ):
        content = content[
            len("```json"):
        ]

    elif content.startswith(
        "```"
    ):
        content = content[
            len("```"):
        ]


    if content.endswith(
        "```"
    ):
        content = content[
            :-3
        ]


    content = content.strip()


    # =====================================================
    # PARSE JSON
    # =====================================================

    try:

        validation_result = (
            json.loads(
                content
            )
        )

    except json.JSONDecodeError:

        validation_result = {
            "overall_status": "ERROR",
            "error": (
                "Invalid JSON response"
            ),
            "raw_response": (
                response.content
            ),
        }


    # =====================================================
    # STORE VALIDATION RESULT
    # =====================================================

    state[
        "validation_result"
    ] = validation_result


    # =====================================================
    # STORE IMPROVED REQUIREMENT
    # =====================================================

    improved_requirement = (
        validation_result.get(
            "improved_requirement"
        )
        if isinstance(
            validation_result,
            dict,
        )
        else None
    )


    state[
        "improved_requirement"
    ] = (
        improved_requirement
        or requirement
    )


    # =====================================================
    # PRESERVE LLM CONFIGURATION
    # =====================================================

    if provider and not state.get(
        "llm_provider"
    ):
        state[
            "llm_provider"
        ] = provider


    return state