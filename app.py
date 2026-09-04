
import streamlit as st

from ui.generic_chat import render_generic_chat

from document_loader import extract_text

from agents.requirements_validator import (
    requirements_validation_agent,
)

from agents.requirements_interpreter import (
    requirements_interpreter_agent,
)


# =========================================================
# PAGE CONFIG
# =========================================================


st.set_page_config(
    page_title="QE Agent Studio",
    page_icon="✦",
    layout="wide",
)


# =========================================================
# SESSION STATE
# =========================================================

if "agent1_result" not in st.session_state:
    st.session_state["agent1_result"] = None

if "agent2_result" not in st.session_state:
    st.session_state["agent2_result"] = None

if "agent1_runtime_model" not in st.session_state:
    st.session_state["agent1_runtime_model"] = "Not run yet"

if "agent2_runtime_model" not in st.session_state:
    st.session_state["agent2_runtime_model"] = "Not run yet"

if "improved_requirement" not in st.session_state:
    st.session_state["improved_requirement"] = ""

if "llm_provider" not in st.session_state:
    st.session_state["llm_provider"] = "OpenRouter"

if "llm_model" not in st.session_state:
    st.session_state["llm_model"] = "openrouter/free"


# =========================================================
# HEADER
# =========================================================

st.title("Agentic AI QE Accelerator")

st.caption(
    "AI-driven requirements validation, test generation "
    "and Playwright automation"
)


# =========================================================
# SIDEBAR - LLM SELECTION
# =========================================================

st.sidebar.header("Global LLM Selection")

provider_options = [
    "OpenRouter",
    "Google Gemini",
    "Groq",
    "OpenAI",
]

saved_provider = st.session_state.get(
    "llm_provider",
    "OpenRouter",
)

if saved_provider not in provider_options:
    saved_provider = "OpenRouter"

provider = st.sidebar.selectbox(
    "Provider",
    provider_options,
    index=provider_options.index(
        saved_provider
    ),
)


# =========================================================
# MODEL SELECTION
# =========================================================

if provider == "OpenRouter":

    model_options = [
        "openrouter/free",
    ]

elif provider == "Google Gemini":

    model_options = [
        "gemini-3.6-flash",
    ]

elif provider == "Groq":

    model_options = [
        "openai/gpt-oss-120b",
        "qwen/qwen3.6-27b",
        "qwen/qwen3.8-27b",
        "openai/gpt-oss-20b",
    ]

elif provider == "OpenAI":

    model_options = [
        "gpt-5.6-luna",
    ]


saved_model = st.session_state.get(
    "llm_model",
    model_options[0],
)

if saved_model not in model_options:
    saved_model = model_options[0]

selected_model = st.sidebar.selectbox(
    "Model",
    model_options,
    index=model_options.index(
        saved_model
    ),
)


st.session_state["llm_provider"] = provider
st.session_state["llm_model"] = selected_model


# =========================================================
# SIDEBAR - RUNTIME MODEL STATUS
# =========================================================

st.sidebar.divider()

st.sidebar.subheader(
    "Runtime Model Status"
)

st.sidebar.write(
    "Agent 1:",
    st.session_state[
        "agent1_runtime_model"
    ],
)

st.sidebar.write(
    "Agent 2:",
    st.session_state[
        "agent2_runtime_model"
    ],
)


# =========================================================
# SIDEBAR - NAVIGATION
# =========================================================

st.sidebar.divider()

st.sidebar.header(
    "Navigate To"
)

page = st.sidebar.radio(
    "Select Agent",
    [
        "Generic Agent",
        "Requirement Validation",
        "Requirement Interpretation",
        "Test Case Prioritization",
        "Synthetic Test Data",
        "Playwright Generation",
        "Unified Agent",
    ],
)


# =========================================================
# GENERIC AI AGENT
# =========================================================

if page == "Generic Agent":

    render_generic_chat()


# =========================================================
# AGENT 1 - REQUIREMENT VALIDATION
# =========================================================

elif page == "Requirement Validation":

    st.header(
        "Requirement Validation"
    )

    requirement_text = st.text_area(
        "Enter Business Requirement",
        height=220,
        placeholder=(
            "Paste the business requirement here..."
        ),
        key="validation_text",
    )

    uploaded_file = st.file_uploader(
        "Or upload CFA Business Requirement",
        type=[
            "pdf",
            "docx",
            "txt",
        ],
        key="validation_upload",
    )


    if uploaded_file:

        requirement_text = extract_text(
            uploaded_file
        )

        st.subheader(
            "Extracted Requirement"
        )

        st.text_area(
            "Requirement",
            value=requirement_text,
            height=250,
            key="validation_extracted",
            disabled=True,
        )


    if st.button(
        "Validate Requirement",
        key="validate_requirement_button",
    ):

        if not requirement_text.strip():

            st.warning(
                "Please enter or upload a requirement."
            )

        else:

            with st.spinner(
                "Requirements Validation Agent is running..."
            ):

                state = {
                    "requirement": requirement_text,
                    "llm_provider": provider,
                    "llm_model": selected_model,
                }

                result = (
                    requirements_validation_agent(
                        state
                    )
                )


            st.session_state[
                "agent1_result"
            ] = result

            st.session_state[
                "agent1_runtime_model"
            ] = result.get(
                "agent1_runtime_model",
                "Unknown",
            )

            st.session_state[
                "improved_requirement"
            ] = result.get(
                "improved_requirement",
                requirement_text,
            )

            st.session_state[
                "llm_provider"
            ] = provider

            st.session_state[
                "llm_model"
            ] = selected_model


            # Force Agent 2 input box to refresh
            # with latest improved requirement.
            if (
                "interpretation_text"
                in st.session_state
            ):
                del st.session_state[
                    "interpretation_text"
                ]


    # -----------------------------------------------------
    # PERSISTED AGENT 1 OUTPUT
    # -----------------------------------------------------

    if st.session_state[
        "agent1_result"
    ]:

        result = st.session_state[
            "agent1_result"
        ]

        validation_result = result.get(
            "validation_result",
            {},
        )

        st.success(
            "Requirement validation completed."
        )

        st.caption(
            f"Provider: "
            f"{result.get('llm_provider', provider)}"
            f" | Configured Model: "
            f"{result.get('llm_model', selected_model)}"
            f" | Runtime Model: "
            f"{st.session_state['agent1_runtime_model']}"
        )


        st.subheader(
            "Validation Result"
        )

        st.json(
            validation_result
        )


        if (
            "quality_score"
            in validation_result
        ):

            st.metric(
                "Quality Score",
                (
                    f"{validation_result['quality_score']}%"
                ),
            )


        suggestions = (
            validation_result.get(
                "improvement_suggestions",
                [],
            )
        )

        if suggestions:

            st.subheader(
                "Improvement Suggestions"
            )

            for suggestion in suggestions:

                st.write(
                    f"- {suggestion}"
                )


        improved_requirement = (
            result.get(
                "improved_requirement",
                "",
            )
        )

        if improved_requirement:

            st.subheader(
                "Improved Requirement"
            )

            st.markdown(
                improved_requirement
            )


# =========================================================
# AGENT 2 - REQUIREMENT INTERPRETATION
# =========================================================

elif page == "Requirement Interpretation":

    st.header(
        "Requirement Interpretation"
    )


    default_requirement = (
        st.session_state.get(
            "improved_requirement",
            "",
        )
    )


    requirement_text = st.text_area(
        "Enter Business Requirement",
        value=default_requirement,
        height=220,
        placeholder=(
            "Paste the business requirement here..."
        ),
        key="interpretation_text",
    )


    uploaded_file = st.file_uploader(
        "Or upload CFA Business Requirement",
        type=[
            "pdf",
            "docx",
            "txt",
        ],
        key="interpretation_upload",
    )


    if uploaded_file:

        requirement_text = extract_text(
            uploaded_file
        )

        st.subheader(
            "Extracted Requirement"
        )

        st.text_area(
            "Requirement",
            value=requirement_text,
            height=250,
            key="interpretation_extracted",
            disabled=True,
        )


    if st.button(
        "Interpret Requirement",
        key="interpret_requirement_button",
    ):

        if not requirement_text.strip():

            st.warning(
                "Please enter or upload a requirement."
            )

        else:

            with st.spinner(
                "Requirement Interpretation Agent is running..."
            ):

                state = {
                    "requirement": requirement_text,
                    "llm_provider": provider,
                    "llm_model": selected_model,
                }

                result = (
                    requirements_interpreter_agent(
                        state
                    )
                )


            st.session_state[
                "agent2_result"
            ] = result

            st.session_state[
                "agent2_runtime_model"
            ] = result.get(
                "agent2_runtime_model",
                "Unknown",
            )


    # -----------------------------------------------------
    # PERSISTED AGENT 2 OUTPUT
    # -----------------------------------------------------

    if st.session_state[
        "agent2_result"
    ]:

        result = st.session_state[
            "agent2_result"
        ]

        interpretation = result.get(
            "interpretation",
            {},
        )

        st.success(
            "Requirement interpretation completed."
        )

        st.caption(
            f"Provider: "
            f"{result.get('llm_provider', provider)}"
            f" | Configured Model: "
            f"{result.get('llm_model', selected_model)}"
            f" | Runtime Model: "
            f"{st.session_state['agent2_runtime_model']}"
        )


        if interpretation.get(
            "error"
        ):

            st.error(
                interpretation.get(
                    "error"
                )
            )

            st.json(
                interpretation
            )

        else:

            st.subheader(
                "Actors"
            )

            for item in interpretation.get(
                "actors",
                [],
            ):
                st.write(
                    f"- {item}"
                )


            st.subheader(
                "Preconditions"
            )

            for item in interpretation.get(
                "preconditions",
                [],
            ):
                st.write(
                    f"- {item}"
                )


            st.subheader(
                "Main Flow"
            )

            for index, item in enumerate(
                interpretation.get(
                    "main_flow",
                    [],
                ),
                start=1,
            ):
                st.write(
                    f"{index}. {item}"
                )


            st.subheader(
                "Alternate Flows"
            )

            for item in interpretation.get(
                "alternate_flows",
                [],
            ):
                st.write(
                    f"- {item}"
                )


            st.subheader(
                "Test Scenarios"
            )

            for item in interpretation.get(
                "test_scenarios",
                [],
            ):
                st.write(
                    f"- {item}"
                )


            st.subheader(
                "Dependencies"
            )

            for item in interpretation.get(
                "dependencies",
                [],
            ):
                st.write(
                    f"- {item}"
                )


            st.subheader(
                "Risks"
            )

            for item in interpretation.get(
                "risks",
                [],
            ):
                st.write(
                    f"- {item}"
                )


            with st.expander(
                "View Complete JSON"
            ):

                st.json(
                    interpretation
                )


# =========================================================
# AGENT 3 - PLACEHOLDER
# =========================================================

elif page == "Test Case Prioritization":

    st.header(
        "Test Case Prioritization"
    )

    st.info(
        "Agent 3 will be added next."
    )


# =========================================================
# AGENT 4 - PLACEHOLDER
# =========================================================

elif page == "Synthetic Test Data":

    st.header(
        "Synthetic Test Data"
    )

    st.info(
        "Agent 4 will be added after "
        "Test Case Prioritization."
    )


# =========================================================
# AGENT 5 - PLACEHOLDER
# =========================================================

elif page == "Playwright Generation":

    st.header(
        "Playwright Automation Script Generation"
    )

    st.info(
        "Agent 5 will generate Playwright "
        "TypeScript automation."
    )


# =========================================================
# UNIFIED AGENT - PLACEHOLDER
# =========================================================

elif page == "Unified Agent":

    st.header(
        "Unified Agent"
    )

    st.info(
        "The complete LangGraph workflow will be "
        "connected here after all five agents "
        "are implemented."
    )
