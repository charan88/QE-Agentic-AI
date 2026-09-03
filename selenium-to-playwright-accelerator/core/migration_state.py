from enum import Enum
from typing import List, Optional
from pydantic import BaseModel, Field

class Classification(str, Enum):
    RETAIN = "RETAIN"
    MIGRATE = "MIGRATE"
    REBUILD = "REBUILD"
    RETIRE = "RETIRE"

class Evidence(BaseModel):
    id: str = Field(..., description="Unique identifier for this evidence item")
    type: str = Field(..., description="Category of evidence, e.g., LOG, SCREENSHOT, EXECUTION")
    description: str = Field(..., description="Human‑readable description of the evidence")
    source: Optional[str] = Field(None, description="Origin or file path of the evidence")
    timestamp: Optional[str] = Field(None, description="ISO‑8601 timestamp of evidence capture")

class ValidationStep(BaseModel):
    name: str = Field(..., description="Name of the validation step")
    status: str = Field(..., description="Current status, e.g., PENDING, RUNNING, COMPLETED, FAILED")
    details: Optional[str] = Field(None, description="Optional details about the step outcome")

class ValidationResult(BaseModel):
    test_id: str = Field(..., description="Identifier of the test case being validated")
    overall_status: str = Field(..., description="PASS or FAIL")
    steps: List[ValidationStep] = Field(default_factory=list)
    evidence: List[Evidence] = Field(default_factory=list)
    timestamp: Optional[str] = Field(None, description="ISO‑8601 timestamp of validation")

class TestCase(BaseModel):
    id: str = Field(..., description="Unique identifier for the test case")
    description: str = Field(..., description="Human‑readable description")
    selenium_code: str = Field(..., description="Legacy Selenium script source")
    classification: Classification = Field(..., description="Retain, Migrate, Rebuild, or Retire")
    created_at: Optional[str] = Field(None, description="Creation timestamp")
    updated_at: Optional[str] = Field(None, description="Last update timestamp")

class MigrationPlan(BaseModel):
    test_id: str = Field(..., description="Identifier of the test case being migrated")
    target_framework: str = Field(..., description="Target automation framework, e.g., Playwright")
    plan_steps: List[str] = Field(default_factory=list, description="High‑level migration steps")
    generated_playwright_code: Optional[str] = Field(None, description="Generated Playwright script source")
    created_at: Optional[str] = Field(None, description="Creation timestamp")

class HealingProposal(BaseModel):
    test_id: str = Field(..., description="Identifier of the test case")
    recommendation: str = Field(..., description="Suggested healing action")
    proposed_changes: Optional[str] = Field(None, description="Concrete code diff or snippet")
    approved: bool = Field(False, description="Whether human approval has been given")
    timestamp: Optional[str] = Field(None, description="ISO‑8601 timestamp")

class MigrationState(BaseModel):
    test_cases: List[TestCase] = Field(default_factory=list)
    validation_results: List[ValidationResult] = Field(default_factory=list)
    migration_plans: List[MigrationPlan] = Field(default_factory=list)
    healing_proposals: List[HealingProposal] = Field(default_factory=list)
