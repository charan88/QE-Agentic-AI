
from typing import (
    Any,
    Dict,
    List,
    TypedDict,
)


class QEState(
    TypedDict,
    total=False,
):

    # =====================================================
    # INPUT
    # =====================================================

    requirement: str


    # =====================================================
    # SHARED LLM CONFIGURATION
    # =====================================================

    llm_provider: str
    llm_model: str


    # =====================================================
    # RUNTIME LLM INFORMATION
    # =====================================================

    runtime_model: str

    agent1_runtime_model: str
    agent2_runtime_model: str
    agent3_runtime_model: str
    agent4_runtime_model: str
    agent5_runtime_model: str


    # =====================================================
    # AGENT 1 - REQUIREMENT VALIDATION
    # =====================================================

    validation_result: Dict[
        str,
        Any,
    ]

    improved_requirement: str


    # =====================================================
    # AGENT 2 - REQUIREMENT INTERPRETATION
    # =====================================================

    interpretation: Dict[
        str,
        Any,
    ]

    # Kept for compatibility with the original
    # LangGraph workflow/state design.
    interpreted_test_cases: List[
        Dict[
            str,
            Any,
        ]
    ]


    # =====================================================
    # AGENT 3 - TEST CASE PRIORITIZATION
    # =====================================================

    prioritized_test_cases: List[
        Dict[
            str,
            Any,
        ]
    ]


    # =====================================================
    # AGENT 4 - SYNTHETIC TEST DATA
    # =====================================================

    synthetic_test_data: List[
        Dict[
            str,
            Any,
        ]
    ]


    # =====================================================
    # AGENT 5 - PLAYWRIGHT GENERATION
    # =====================================================

    playwright_code: str


    # =====================================================
    # PLAYWRIGHT EXECUTION
    # =====================================================

    execution_result: Dict[
        str,
        Any,
    ]


    # =====================================================
    # EVALUATION
    # =====================================================

    evaluation_result: Dict[
        str,
        Any,
    ]


    # =====================================================
    # HEALING
    # =====================================================

    heal_attempts: int


    # =====================================================
    # ERROR HANDLING
    # =====================================================

    error: str

