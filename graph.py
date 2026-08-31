
from langgraph.graph import (
    StateGraph,
    START,
    END,
)

from state import QEState

from agents.requirements_validator import (
    requirements_validation_agent,
)

from agents.requirements_interpreter import (
    requirements_interpreter_agent,
)


# =========================================================
# BUILD QE WORKFLOW
# =========================================================

def build_graph():

    workflow = StateGraph(
        QEState
    )


    # =====================================================
    # ADD AGENTS
    # =====================================================

    workflow.add_node(
        "validate_requirement",
        requirements_validation_agent,
    )

    workflow.add_node(
        "interpret_requirement",
        requirements_interpreter_agent,
    )


    # =====================================================
    # DEFINE WORKFLOW
    # =====================================================

    workflow.add_edge(
        START,
        "validate_requirement",
    )

    workflow.add_edge(
        "validate_requirement",
        "interpret_requirement",
    )

    workflow.add_edge(
        "interpret_requirement",
        END,
    )


    # =====================================================
    # COMPILE GRAPH
    # =====================================================

    return workflow.compile()


# =========================================================
# CREATE QE GRAPH
# =========================================================

qe_graph = build_graph()
