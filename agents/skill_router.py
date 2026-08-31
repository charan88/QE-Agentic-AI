import json
import re
from pathlib import Path

from langchain_core.prompts import PromptTemplate

from llm import get_llm


# =========================================================
# CONFIGURATION
# =========================================================

SKILLS_DIRECTORY = Path("skills")


# =========================================================
# EXTRACT TEXT FROM LLM RESPONSE
# =========================================================

def extract_llm_text(
    response,
):

    content = response.content

    # -----------------------------------------------------
    # NORMAL STRING RESPONSE
    # -----------------------------------------------------

    if isinstance(
        content,
        str,
    ):

        return content


    # -----------------------------------------------------
    # STRUCTURED CONTENT RESPONSE
    # Gemini and some multimodal models
    # -----------------------------------------------------

    if isinstance(
        content,
        list,
    ):

        text_parts = []

        for item in content:

            if isinstance(
                item,
                str,
            ):

                text_parts.append(
                    item
                )

                continue

            if isinstance(
                item,
                dict,
            ):

                text = item.get(
                    "text"
                )

                if text:

                    text_parts.append(
                        str(text)
                    )

        return "\n".join(
            text_parts
        )


    # -----------------------------------------------------
    # FALLBACK
    # -----------------------------------------------------

    return str(
        content
    )


# =========================================================
# NORMALIZE USER PROMPT
# =========================================================

def normalize_prompt(
    user_prompt,
):

    if user_prompt is None:
        return ""

    text = str(
        user_prompt
    ).lower()

    text = re.sub(
        r"\s+",
        " ",
        text,
    )

    return text.strip()


# =========================================================
# DISCOVER SKILLS
# =========================================================

def discover_skills():

    if not SKILLS_DIRECTORY.exists():
        return []

    skills = []

    for skill_file in sorted(
        SKILLS_DIRECTORY.glob(
            "*.md"
        )
    ):

        skills.append(
            {
                "name": skill_file.name,
                "path": skill_file,
            }
        )

    return skills


# =========================================================
# GET AVAILABLE SKILL NAMES
# =========================================================

def get_available_skill_names():

    return [
        skill["name"]
        for skill in discover_skills()
    ]


# =========================================================
# LOAD SKILL
# =========================================================

def load_skill(
    skill_name,
):

    skill_path = (
        SKILLS_DIRECTORY
        / skill_name
    )

    if not skill_path.exists():

        raise FileNotFoundError(
            f"Skill not found: {skill_name}"
        )

    return skill_path.read_text(
        encoding="utf-8"
    )


# =========================================================
# LOAD MULTIPLE SKILLS
# =========================================================

def load_skills(
    skill_names,
):

    loaded_skills = []

    for skill_name in skill_names:

        try:

            content = load_skill(
                skill_name
            )

            loaded_skills.append(
                {
                    "name": skill_name,
                    "content": content,
                }
            )

        except Exception as error:

            print(
                f"Unable to load skill "
                f"{skill_name}: {error}"
            )

    return loaded_skills


# =========================================================
# CHECK IF SKILL EXISTS
# =========================================================

def skill_exists(
    skill_name,
    available_skill_names,
):

    return (
        skill_name
        in available_skill_names
    )


# =========================================================
# LOCAL REQUIREMENTS VALIDATION ROUTING
# =========================================================

def match_requirements_validation(
    prompt,
):

    phrases = [
        "validate requirement",
        "validate requirements",
        "validate these requirement",
        "validate these requirements",
        "validate this requirement",
        "validate this requirements",
        "requirements validation",
        "requirement validation",
        "check requirement quality",
        "check requirements quality",
        "assess requirement quality",
        "assess requirements quality",
        "review requirement quality",
        "review requirements quality",
        "identify requirement gaps",
        "identify requirements gaps",
        "find requirement gaps",
        "find requirements gaps",
        "check these requirements",
        "assess these requirements",
        "review these requirements",
        "is this requirement complete",
        "are these requirements complete",
    ]

    return any(
        phrase in prompt
        for phrase in phrases
    )


# =========================================================
# LOCAL REQUIREMENTS INTERPRETATION ROUTING
# =========================================================

def match_requirements_interpretation(
    prompt,
):

    phrases = [
        "interpret requirement",
        "interpret requirements",
        "interpret this requirement",
        "interpret these requirements",
        "understand requirement",
        "understand requirements",
        "explain requirement",
        "explain requirements",
        "derive test scenarios",
        "extract test scenarios",
        "identify actors",
        "identify preconditions",
        "identify alternate flows",
        "identify dependencies",
        "identify risks",
        "convert requirement into scenarios",
    ]

    return any(
        phrase in prompt
        for phrase in phrases
    )


# =========================================================
# LOCAL AMBIGUITY ROUTING
# =========================================================

def match_ambiguity_analysis(
    prompt,
):

    ambiguity_terms = [
        "ambiguity",
        "ambiguities",
        "ambiguous",
        "unclear",
        "missing information",
        "requirement gaps",
        "requirements gaps",
    ]

    requirement_terms = [
        "requirement",
        "requirements",
        "user story",
        "acceptance criteria",
    ]

    has_ambiguity = any(
        term in prompt
        for term in ambiguity_terms
    )

    has_requirement = any(
        term in prompt
        for term in requirement_terms
    )

    return (
        has_ambiguity
        and has_requirement
    )


# =========================================================
# LOCAL GENERIC / RAG LOOKUP DETECTION
# =========================================================

def looks_like_generic_lookup(
    prompt,
):

    lookup_starters = [
        "what is ",
        "what are ",
        "what happens ",
        "which ",
        "who ",
        "where ",
        "when ",
        "how many ",
        "how much ",
        "tell me ",
        "show me ",
        "give me ",
        "list ",
        "find ",
    ]

    specialist_terms = [
        "validate",
        "validation",
        "interpret",
        "ambiguity",
        "ambiguities",
        "acceptance criteria",
        "requirement quality",
        "requirement gaps",
        "requirements gaps",
    ]

    starts_like_lookup = any(
        prompt.startswith(
            starter
        )
        for starter in lookup_starters
    )

    has_specialist_intent = any(
        term in prompt
        for term in specialist_terms
    )

    return (
        starts_like_lookup
        and not has_specialist_intent
    )


# =========================================================
# LOCAL-FIRST SKILL SELECTION
# =========================================================

def local_select_skills(
    user_prompt,
    available_skill_names,
):

    prompt = normalize_prompt(
        user_prompt
    )

    if not prompt:

        return {
            "resolved": True,
            "selected_skills": [],
            "reason": "Empty prompt",
        }


    selected = []


    # -----------------------------------------------------
    # REQUIREMENTS VALIDATION
    # -----------------------------------------------------

    if (
        match_requirements_validation(
            prompt
        )
        or match_ambiguity_analysis(
            prompt
        )
    ):

        skill_name = (
            "requirements_validation.md"
        )

        if skill_exists(
            skill_name,
            available_skill_names,
        ):

            selected.append(
                skill_name
            )


    # -----------------------------------------------------
    # REQUIREMENTS INTERPRETATION
    # -----------------------------------------------------

    if match_requirements_interpretation(
        prompt
    ):

        skill_name = (
            "requirements_interpretation.md"
        )

        if skill_exists(
            skill_name,
            available_skill_names,
        ):

            selected.append(
                skill_name
            )


    # -----------------------------------------------------
    # LOCAL SKILL MATCH FOUND
    # -----------------------------------------------------

    if selected:

        return {
            "resolved": True,
            "selected_skills": list(
                dict.fromkeys(
                    selected
                )
            ),
            "reason": (
                "Matched local skill rules"
            ),
        }


    # -----------------------------------------------------
    # OBVIOUS GENERIC / RAG LOOKUP
    # No specialized skill required.
    # -----------------------------------------------------

    if looks_like_generic_lookup(
        prompt
    ):

        return {
            "resolved": True,
            "selected_skills": [],
            "reason": (
                "Generic or document lookup "
                "does not require a skill"
            ),
        }


    # -----------------------------------------------------
    # CLEARLY NO AVAILABLE SKILLS
    # -----------------------------------------------------

    if not available_skill_names:

        return {
            "resolved": True,
            "selected_skills": [],
            "reason": "No skills available",
        }


    # -----------------------------------------------------
    # AMBIGUOUS
    # Let LLM fallback decide.
    # -----------------------------------------------------

    return {
        "resolved": False,
        "selected_skills": [],
        "reason": (
            "No confident local routing rule"
        ),
    }


# =========================================================
# CLEAN LLM ROUTER RESPONSE
# =========================================================

def clean_router_response(
    raw_response,
):

    cleaned = (
        str(
            raw_response
        )
        .replace(
            "```json",
            "",
        )
        .replace(
            "```JSON",
            "",
        )
        .replace(
            "```",
            "",
        )
        .strip()
    )

    # -----------------------------------------------------
    # TRY TO EXTRACT JSON ARRAY FROM EXTRA TEXT
    # -----------------------------------------------------

    if not (
        cleaned.startswith("[")
        and cleaned.endswith("]")
    ):

        match = re.search(
            r"\[[\s\S]*?\]",
            cleaned,
        )

        if match:

            cleaned = (
                match.group(0)
            )

    return cleaned


# =========================================================
# LLM FALLBACK SKILL SELECTION
# =========================================================

def llm_select_skills(
    user_prompt,
    provider,
    model,
    available_skill_names,
):

    if not available_skill_names:
        return []


    skill_list = "\n".join(
        f"- {name}"
        for name
        in available_skill_names
    )


    template = (
        PromptTemplate.from_template(
            """
You are a skill-routing component for an AI agent.

Select only the skill files that are genuinely required
to perform the user's request.

Available skills:

{skills}

User request:

{user_prompt}

Rules:

1. Select only genuinely relevant skills.
2. Multiple skills may be selected.
3. Do not invent skill names.
4. Every selected value must exactly match an available
   skill filename.
5. If the request can be answered using general LLM
   knowledge or supplied documents without specialized
   instructions, return [].
6. Return ONLY a valid JSON array.
7. Do not include Markdown.
8. Do not include explanations.

Examples:

User:
Validate these requirements

Return:
["requirements_validation.md"]

User:
Interpret these requirements

Return:
["requirements_interpretation.md"]

User:
What is the maximum transaction amount in this document?

Return:
[]

Return only the JSON array.
"""
        )
    )


    prompt = template.format(
        skills=skill_list,
        user_prompt=user_prompt,
    )


    llm = get_llm(
        provider=provider,
        model=model,
    )


    response = llm.invoke(
        prompt
    )


    raw_response = extract_llm_text(
        response
    )


    if not raw_response:

        return []


    cleaned = clean_router_response(
        raw_response
    )


    try:

        selected = json.loads(
            cleaned
        )

    except json.JSONDecodeError:

        print(
            "Skill router returned invalid JSON:"
        )

        print(
            raw_response
        )

        return []


    if not isinstance(
        selected,
        list,
    ):

        return []


    valid_skills = set(
        available_skill_names
    )


    selected = [
        skill
        for skill in selected
        if (
            isinstance(
                skill,
                str,
            )
            and skill in valid_skills
        )
    ]


    return list(
        dict.fromkeys(
            selected
        )
    )


# =========================================================
# AUTOMATIC SKILL SELECTION
# =========================================================

def auto_select_skills(
    user_prompt,
    provider,
    model,
):

    available_skill_names = (
        get_available_skill_names()
    )


    if not available_skill_names:

        return {
            "selected_skills": [],
            "routing_method": "local",
            "routing_reason": (
                "No skills available"
            ),
        }


    # -----------------------------------------------------
    # LOCAL-FIRST ROUTING
    # -----------------------------------------------------

    local_result = (
        local_select_skills(
            user_prompt=user_prompt,
            available_skill_names=(
                available_skill_names
            ),
        )
    )


    if local_result[
        "resolved"
    ]:

        selected = local_result[
            "selected_skills"
        ]

        print(
            "Skill router:"
            f" local -> {selected}"
        )

        return {
            "selected_skills": selected,
            "routing_method": "local",
            "routing_reason": (
                local_result[
                    "reason"
                ]
            ),
        }


    # -----------------------------------------------------
    # LLM FALLBACK
    # Only used for ambiguous prompts.
    # -----------------------------------------------------

    selected = llm_select_skills(
        user_prompt=user_prompt,
        provider=provider,
        model=model,
        available_skill_names=(
            available_skill_names
        ),
    )


    print(
        "Skill router:"
        f" llm_fallback -> {selected}"
    )


    return {
        "selected_skills": selected,
        "routing_method": (
            "llm_fallback"
        ),
        "routing_reason": (
            "Local router could not "
            "confidently resolve request"
        ),
    }


# =========================================================
# MAIN SKILL ROUTER
# =========================================================

def route_skills(
    user_prompt,
    skill_mode,
    selected_skills,
    provider,
    model,
):

    # -----------------------------------------------------
    # MANUAL MODE
    # -----------------------------------------------------

    if skill_mode == "Manual":

        selected = (
            selected_skills
            or []
        )

        routing_method = "manual"

        routing_reason = (
            "User selected skills manually"
        )


    # -----------------------------------------------------
    # AUTO MODE
    # -----------------------------------------------------

    else:

        auto_result = (
            auto_select_skills(
                user_prompt=user_prompt,
                provider=provider,
                model=model,
            )
        )

        selected = auto_result[
            "selected_skills"
        ]

        routing_method = (
            auto_result[
                "routing_method"
            ]
        )

        routing_reason = (
            auto_result[
                "routing_reason"
            ]
        )


    # -----------------------------------------------------
    # LOAD CONTENT
    # -----------------------------------------------------

    loaded = load_skills(
        selected
    )


    return {
        "selected_skills": selected,
        "loaded_skills": loaded,
        "routing_method": routing_method,
        "routing_reason": routing_reason,
    }
