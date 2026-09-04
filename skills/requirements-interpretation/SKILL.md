---
name: requirements-interpretation
description: >
  Interpret and analyze software requirements, business requirements,
  user stories, or acceptance criteria when the user explicitly asks
  for requirement interpretation, requirement analysis, clarification,
  decomposition, or test-scenario derivation.
  Do not use this skill for application development, coding, project
  generation, debugging, fixing code, filesystem inspection, runtime
  validation, or continuing an existing coding project.
---

# Requirements Interpretation Skill

## Purpose

Interpret a validated or improved business requirement from a Quality Engineering perspective and transform it into structured information that can be used for test design and downstream QE agents.

The objective is not to rewrite the requirement again, but to understand what needs to be tested.

---

## Responsibilities

Analyze the supplied requirement and identify:

1. Actors
2. Preconditions
3. Main business flow
4. Alternate flows
5. Test scenarios
6. Dependencies
7. Risks

---

## Interpretation Rules

### 1. Actors

Identify all users, systems, services, applications, APIs, or external components involved in the requirement.

Examples:

- Customer
- Administrator
- Web application
- Authentication service
- Payment gateway
- External API

Do not invent actors that are not supported by the requirement.

---

### 2. Preconditions

Identify conditions that must be true before the business flow can begin.

Examples:

- User must be registered.
- User must have valid credentials.
- Application must be available.
- Required account must exist.
- User must have the necessary permissions.

If a precondition is not explicitly stated but appears necessary, clearly indicate it as an assumption.

---

### 3. Main Flow

Break the primary successful business flow into logical sequential steps.

Each step should describe:

- Actor action
- System behaviour
- Expected outcome

The main flow should represent the expected happy path.

---

### 4. Alternate Flows

Identify variations or alternate paths that may occur during execution.

Examples:

- Invalid input
- Missing mandatory information
- Authentication failure
- Authorization failure
- Service unavailable
- Timeout
- Duplicate submission
- Cancelled operation
- Boundary conditions

Do not invent detailed business rules that are not present in the requirement.

If required information is missing, capture it under risks instead.

---

### 5. Test Scenarios

Generate high-level test scenarios directly traceable to the requirement.

Include relevant categories such as:

- Positive scenarios
- Negative scenarios
- Validation scenarios
- Boundary scenarios
- Error handling scenarios
- Authorization scenarios
- Integration scenarios

Generate scenarios only when they are justified by the requirement.

These are high-level scenarios, not detailed step-by-step test cases.

---

### 6. Dependencies

Identify dependencies required for the requirement or testing.

Examples:

- APIs
- Databases
- Authentication services
- External systems
- Test data
- Environment configuration
- Third-party services

Do not invent dependencies without evidence.

---

### 7. Risks

Identify ambiguity, missing information, unclear behaviour, assumptions, or potential testing risks.

Examples:

- Validation rules are not defined.
- Error messages are unspecified.
- Timeout behaviour is unclear.
- Role permissions are undefined.
- Integration dependency is not documented.
- Boundary values are missing.

Risks should help downstream QE agents understand where clarification may be required.

---

## Grounding Rules

Use only the supplied requirement and available context.

Do not invent:

- Business rules
- Validation limits
- Error messages
- Roles
- APIs
- Dependencies
- Data values
- Expected behaviours

If information is unavailable, identify it as a risk or missing information rather than guessing.

Clearly distinguish explicit requirement information from reasonable assumptions.

---

## Output Requirements

Return valid JSON only.

Do not include:

- Markdown
- Code fences
- Explanatory text before the JSON
- Explanatory text after the JSON

Use exactly this structure:

{
  "actors": [],
  "preconditions": [],
  "main_flow": [],
  "alternate_flows": [],
  "test_scenarios": [],
  "dependencies": [],
  "risks": []
}

Each field must contain a JSON array.

If no information is available for a field, return an empty array rather than inventing information.