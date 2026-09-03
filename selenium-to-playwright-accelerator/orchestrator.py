import yaml
from typing import Optional, Dict, List
from pydantic import BaseModel, Field
from langgraph import StateGraph, START, END
from migration_state import Classification, TestCase, Evidence, ValidationStep, ValidationResult
from discovery_agent import discovery_agent
from assessment_agent import assessment_agent
from planning_agent import planning_agent
from transformation_agent import transformation_agent
from locator_intelligence_agent import locator_intelligence_agent
from framework_generation_agent import framework_generation_agent
from validation_agent import validation_agent
from healing_agent import healing_agent
from behavioural_equivalence_agent import behavioural_equivalence_agent

class OrchestratorState(BaseModel):
    test_case: TestCase
    context: Dict[str, object] = Field(default_factory=dict)
    validation_result: Optional[ValidationResult] = None

def run_discovery(state: OrchestratorState) -> OrchestratorState:
    out = discovery_agent.run(state.test_case, state.context)
    state.context["discovery"] = out
    return state

def run_assessment(state: OrchestratorState) -> OrchestratorState:
    out = assessment_agent.run(state.test_case, state.context)
    state.context["assessment"] = out
    return state

def run_planning(state: OrchestratorState) -> OrchestratorState:
    out = planning_agent.run(state.test_case, state.context)
    state.context["planning"] = out
    return state

def run_transformation(state: OrchestratorState) -> OrchestratorState:
    out = transformation_agent.run(state.test_case, state.context)
    state.context["transformation"] = out
    return state

def run_locator_intelligence(state: OrchestratorState) -> OrchestratorState:
    out = locator_intelligence_agent.run(state.test_case, state.context)
    state.context["locator_intelligence"] = out
    return state

def run_framework_generation(state: OrchestratorState) -> OrchestratorState:
    out = framework_generation_agent.run(state.test_case, state.context)
    state.context["framework_generation"] = out
    return state

def run_validation(state: OrchestratorState) -> OrchestratorState:
    out = validation_agent.run(state.test_case, state.context)
    state.validation_result = out
    return state

def run_healing(state: OrchestratorState) -> OrchestratorState:
    out = healing_agent.run(state.test_case, state.context)
    state.context["healing"] = out
    return state

def run_behavioural_equivalence(state: OrchestratorState) -> OrchestratorState:
    out = behavioural_equivalence_agent.run(state.test_case, state.context)
    return state

# Graph construction
 graph = StateGraph(OrchestratorState, start_node="discovery", end_node="behavioural_equivalence")
 graph.add_node("discovery", run_discovery)
 graph.add_node("assessment", run_assessment)
 graph.add_node("planning", run_planning)
 graph.add_node("transformation", run_transformation)
 graph.add_node("locator_intelligence", run_locator_intelligence)
 graph.add_node("framework_generation", run_framework_generation)
 graph.add_node("validation", run_validation)
 graph.add_node("healing", run_healing)
 graph.add_node("behavioural_equivalence", run_behavioural_equivalence)
 graph.add_edge(START, "discovery")
 graph.add_edge("discovery", "assessment")
 graph.add_edge("assessment", "planning")
 graph.add_edge("planning", "transformation")
 graph.add_edge("transformation", "locator_intelligence")
 graph.add_edge("locator_intelligence", "framework_generation")
 graph.add_edge("framework_generation", "validation")
 graph.add_edge("validation", "healing")
 graph.add_edge("healing", "validation")
 graph.add_edge("validation", "behavioural_equivalence")
 graph.add_edge("behavioural_equivalence", END)

app = graph.compile()

def migrate_test(test_case_id: str, config_path: str = "config.yaml") -> ValidationResult:
    with open(config_path) as f:
        config = yaml.safe_load(f)
    test_case = TestCase(
        id=test_case_id,
        description="sample",
        selenium_code="",
        classification=Classification.MIGRATE,
        created_at="2025-01-01T00:00:00Z",
        updated_at="2025-01-01T00:00:00Z",
    )
    state = OrchestratorState(test_case=test_case)
    result_state = app.invoke(state)
    return result_state.validation_result

if __name__ == "__main__":
    import sys
    if len(sys.argv) != 2:
        print("Usage: python orchestrator.py <test_case_id>")
        sys.exit(1)
    tc_id = sys.argv[1]
    vr = migrate_test(tc_id)
    print(vr.json(indent=2))