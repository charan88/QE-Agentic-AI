
import json
from pathlib import Path

from langchain_core.prompts import PromptTemplate

from llm import get_llm
from state import QEState


SKILL_FILE = Path(
    "skills/requirements_interpretation.md"
)


def requirements_interpreter_agent(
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

    # Prefer Agent 1's improved requirement.
    # Fall back to the original requirement.
    requirement = (
        state.get("improved_requirement")
        or state["requirement"]
    )


    print(
        "\nAgent 2 input requirement:\n",
        requirement,
    )


    # =====================================================
    # BUILD PROMPT
    # =====================================================

    template = PromptTemplate(
        input_variables=[
            "skill",
            "requirement",
        ],
        template="""
{skill}

REQUIREMENT:

{requirement}

Generate JSON only.
""",
    )


    prompt = template.format(
        skill=skill,
        requirement=requirement,
    )


    # =====================================================
    # CALL LLM
    # =====================================================

    print(
        "Agent 2: Calling LLM..."
    )

    response = llm.invoke(
        prompt
    )

    print(
        "Agent 2: LLM response received."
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
        "agent2_runtime_model"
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

        interpretation = json.loads(
            content
        )

    except json.JSONDecodeError:

        interpretation = {
            "error": (
                "Invalid JSON response"
            ),
            "raw": response.content,
        }


    # =====================================================
    # UPDATE STATE
    # =====================================================

    state[
        "interpretation"
    ] = interpretation


    return state

