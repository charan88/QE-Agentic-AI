import streamlit as st

from pathlib import Path

from agents.generic_agent import (
    generic_agent,
    resume_generic_agent,
)
from document_loader import (
    extract_multiple_files,
)

from tools.filesystem_tool import (
    PROJECT_ROOT,
    approve_workspace,
    list_approved_workspaces,
)

from tools.registry import (
    execute_tool,
)


# =========================================================
# CSS
# =========================================================

def inject_generic_chat_css():

    st.markdown(
        """
<style>

.block-container {
    max-width: 1100px;
    padding-top: 2rem;
    padding-bottom: 7rem;
}

.agent-hero {
    text-align: center;
    padding-top: 4vh;
    padding-bottom: 2rem;
}

.agent-logo {
    width: 60px;
    height: 60px;
    margin-left: auto;
    margin-right: auto;
    display: flex;
    align-items: center;
    justify-content: center;
    border-radius: 18px;
    font-size: 30px;
    font-weight: 700;
    color: white;
    background: linear-gradient(
        135deg,
        #6d5dfc,
        #8d65ff,
        #4ea5ff
    );
    box-shadow:
        0 10px 35px
        rgba(109, 93, 252, 0.25);
}

.agent-title {
    font-size: 34px;
    font-weight: 700;
    margin-top: 18px;
    letter-spacing: -0.8px;
}

.agent-subtitle {
    margin-top: 8px;
    font-size: 16px;
    opacity: 0.65;
}

div[data-testid="stButton"] > button {
    border-radius: 16px;
    padding: 14px 18px;
    border:
        1px solid
        rgba(120, 120, 120, 0.18);
    transition:
        all 0.18s ease;
}

div[data-testid="stButton"] > button:hover {
    transform:
        translateY(-2px);
    border-color:
        rgba(109, 93, 252, 0.45);
    box-shadow:
        0 8px 24px
        rgba(0, 0, 0, 0.07);
}

div[data-testid="stChatInput"] {
    border-radius: 22px;
    border:
        1px solid
        rgba(120, 120, 120, 0.20);
    box-shadow:
        0 8px 30px
        rgba(0, 0, 0, 0.07);
}

.file-chip {
    display: inline-block;
    padding: 5px 10px;
    margin-right: 6px;
    margin-top: 5px;
    border-radius: 20px;
    font-size: 12px;
    background:
        rgba(109, 93, 252, 0.08);
    border:
        1px solid
        rgba(109, 93, 252, 0.16);
}

.generic-agent-badge {
    display: flex;
    justify-content: center;
    margin-top: 8px;
    margin-bottom: 24px;
}

.generic-agent-badge-inner {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    padding: 6px 12px;
    border-radius: 30px;
    font-size: 12px;
    background:
        rgba(80, 200, 120, 0.10);
    border:
        1px solid
        rgba(80, 200, 120, 0.20);
}

.generic-status-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #43c77b;
}

</style>
        """,
        unsafe_allow_html=True,
    )


# =========================================================
# SESSION STATE
# =========================================================

def initialize_generic_chat():

    if "generic_messages" not in st.session_state:
        st.session_state["generic_messages"] = []

    if "generic_pending_prompt" not in st.session_state:
        st.session_state["generic_pending_prompt"] = None

    if "generic_uploaded_files" not in st.session_state:
        st.session_state["generic_uploaded_files"] = []

    if "generic_rag_context" not in st.session_state:
        st.session_state["generic_rag_context"] = None

    # Persistent extracted documents for the current chat.
    if "generic_chat_documents" not in st.session_state:
        st.session_state["generic_chat_documents"] = []

    # External workspaces explicitly approved by the user.
    # These approvals persist across normal Streamlit reruns.
    if (
        "generic_external_workspaces"
        not in st.session_state
    ):
        st.session_state[
            "generic_external_workspaces"
        ] = []

    # Re-register session-approved workspaces because the
    # filesystem tool keeps approved roots in memory.
    for workspace in st.session_state[
        "generic_external_workspaces"
    ]:

        try:

            approve_workspace(
                workspace
            )

        except Exception:

            # Keep the UI alive if a previously approved
            # path is temporarily unavailable.
            pass

    if (
        "generic_pending_command_approval"
        not in st.session_state
    ):
        st.session_state[
            "generic_pending_command_approval"
        ] = None

    if (
        "generic_command_approval_result"
        not in st.session_state
    ):
        st.session_state[
            "generic_command_approval_result"
        ] = None


# =========================================================
# EXTERNAL WORKSPACE ACCESS
# =========================================================

def render_workspace_access():

    st.sidebar.markdown(
        "#### Workspace Access"
    )

    st.sidebar.caption(
        "Approve an external folder before the Generic Agent "
        "can read, create, edit, or run commands inside it."
    )

    workspace_path = st.sidebar.text_input(
        "External workspace path",
        placeholder=(
            r"D:\Automation\MIGA-Playwright"
        ),
        key="generic_workspace_path_input",
    )

    if st.sidebar.button(
        "Approve Workspace",
        use_container_width=True,
        key="generic_approve_workspace",
    ):

        workspace_path = str(
            workspace_path
            or ""
        ).strip()

        if not workspace_path:

            st.sidebar.warning(
                "Enter a workspace path first."
            )

        else:

            try:

                approval_result = (
                    approve_workspace(
                        workspace_path
                    )
                )

                approved_path = (
                    approval_result.get(
                        "workspace"
                    )
                )

                if approved_path:

                    approved_workspaces = (
                        st.session_state[
                            "generic_external_workspaces"
                        ]
                    )

                    if (
                        approved_path
                        not in approved_workspaces
                    ):

                        approved_workspaces.append(
                            approved_path
                        )

                    st.sidebar.success(
                        "Workspace approved."
                    )

            except Exception as error:

                st.sidebar.error(
                    "Workspace approval failed: "
                    f"{error}"
                )

    # -----------------------------------------------------
    # SHOW CURRENTLY APPROVED EXTERNAL WORKSPACES
    # -----------------------------------------------------

    approved_external = []

    try:

        all_approved = (
            list_approved_workspaces()
        )

        project_root_text = str(
            PROJECT_ROOT
        )

        approved_external = [
            workspace
            for workspace in all_approved
            if workspace != project_root_text
        ]

    except Exception:

        approved_external = (
            st.session_state.get(
                "generic_external_workspaces",
                [],
            )
        )

    if approved_external:

        st.sidebar.caption(
            "✅ Approved external workspaces:"
        )

        for workspace in approved_external:

            st.sidebar.code(
                workspace,
                language=None,
            )

    else:

        st.sidebar.caption(
            "No external workspace approved."
        )

    st.sidebar.caption(
        "🔒 Accelerator project workspace "
        "is approved by default."
    )


# =========================================================
# FIND PENDING COMMAND APPROVAL
# =========================================================

def find_pending_command_approval(
    tools_used,
):

    if not tools_used:
        return None

    for tool_entry in reversed(
        tools_used
    ):

        if tool_entry.get(
            "tool_name"
        ) != "run_command":
            continue

        arguments = tool_entry.get(
            "arguments",
            {},
        ) or {}

        result = tool_entry.get(
            "result",
            {},
        ) or {}

        if result.get(
            "approval_required"
        ) is True:

            command = (
                arguments.get(
                    "command"
                )
                or result.get(
                    "command"
                )
            )

            cwd = (
                arguments.get(
                    "cwd"
                )
                or result.get(
                    "cwd"
                )
            )

            if not command:
                continue

            return {
                "type": "command",
                "command": command,
                "cwd": cwd,
                "timeout": int(
                    result.get(
                        "timeout",
                        60,
                    )
                    or 60
                ),
                "resume_state": (
                    result.get(
                        "resume_state"
                    )
                ),
            }

    return None


# =========================================================
# COMMAND APPROVAL PANEL
# =========================================================

def render_command_approval_panel():

    pending = st.session_state.get(
        "generic_pending_command_approval"
    )

    if not pending:
        return

    st.warning(
        "⚠️ A terminal command requires your approval."
    )

    st.code(
        pending.get(
            "command",
            "",
        ),
        language=None,
    )

    if pending.get(
        "cwd"
    ):

        st.caption(
            "Working directory:"
        )

        st.code(
            pending[
                "cwd"
            ],
            language=None,
        )

    approve_col, reject_col = st.columns(
        2
    )

    with approve_col:

        approve_clicked = st.button(
            "✅ Approve Command",
            use_container_width=True,
            key="generic_approve_command",
        )

    with reject_col:

        reject_clicked = st.button(
            "❌ Reject Command",
            use_container_width=True,
            key="generic_reject_command",
        )

    if approve_clicked:

        command = pending.get(
            "command"
        )

        cwd = pending.get(
            "cwd"
        )

        resume_state = pending.get(
            "resume_state"
        )

        pending_runtime_skills = []
        if isinstance(resume_state, dict):
            pending_runtime_skills = [
                item
                for item in list(
                    resume_state.get("runtime_skills", [])
                    or []
                )
                if isinstance(item, dict)
            ]

        command_timeout = max(
            1,
            min(
                300,
                int(
                    pending.get(
                        "timeout",
                        60,
                    )
                    or 60
                ),
            ),
        )

        # -------------------------------------------------
        # EXECUTE APPROVED COMMAND
        # -------------------------------------------------

        with st.spinner(
            "Running approved command..."
        ):

            result = execute_tool(
                "run_command",
                {
                    "command": command,
                    "cwd": cwd,
                    "timeout": command_timeout,
                    "approved": True,
                },
            )

        st.session_state[
            "generic_command_approval_result"
        ] = {
            "decision": "approved",
            "command": command,
            "cwd": cwd,
            "result": result,
        }

        st.session_state[
            "generic_pending_command_approval"
        ] = None

        success = result.get(
            "success",
            False,
        )

        status_text = (
            "succeeded"
            if success
            else "failed"
        )

        stdout = result.get(
            "stdout",
            "",
        )

        stderr = result.get(
            "stderr",
            "",
        )

        command_message = (
            f"Approved command `{command}` "
            f"{status_text}."
        )

        if stdout:

            command_message += (
                "\n\nSTDOUT:\n"
                f"```\n{stdout}\n```"
            )

        if stderr:

            command_message += (
                "\n\nSTDERR:\n"
                f"```\n{stderr}\n```"
            )

        st.session_state[
            "generic_messages"
        ].append(
            {
                "role": "assistant",
                "content": command_message,
                "selected_skills": [],
                "runtime_model": (
                    "Tool Execution"
                ),
                "rag_sources": [],
                "tools_used": [
                    {
                        "tool_name": (
                            "run_command"
                        ),
                        "arguments": {
                            "command": command,
                            "cwd": cwd,
                            "timeout": command_timeout,
                            "approved": True,
                        },
                        "result": result,
                    }
                ],
                "subagent_count": 0,
                "subagents_used": [],
                "runtime_skills": pending_runtime_skills,
                "operational_summary": {},
            }
        )

        # -------------------------------------------------
        # AUTO-RESUME ORIGINAL AGENT WORKFLOW
        # -------------------------------------------------

        if resume_state:

            provider = (
                st.session_state.get(
                    "llm_provider",
                    "OpenRouter",
                )
            )

            model = (
                st.session_state.get(
                    "llm_model",
                    "openrouter/free",
                )
            )

            try:

                with st.spinner(
                    "Generic Agent is continuing..."
                ):

                    resumed = (
                        resume_generic_agent(
                            provider=provider,
                            model=model,
                            resume_state=(
                                resume_state
                            ),
                            approved_tool_result=(
                                result
                            ),
                        )
                    )

                resumed_response = (
                    resumed.get(
                        "response",
                        "No response received.",
                    )
                )

                resumed_model = (
                    resumed.get(
                        "runtime_model",
                        model,
                    )
                )

                resumed_tools = (
                    resumed.get(
                        "tools_used",
                        [],
                    )
                )

                resumed_skills = (
                    resumed.get(
                        "selected_skills",
                        [],
                    )
                )

                resumed_sources = (
                    resumed.get(
                        "rag_sources",
                        [],
                    )
                )

                resumed_subagent_count = (
                    resumed.get(
                        "subagent_count",
                        0,
                    )
                )

                resumed_subagents = (
                    resumed.get(
                        "subagents_used",
                        [],
                    )
                )

                resumed_artifact = resumed.get(
                    "artifact"
                )

                resumed_execution_events = resumed.get(
                    "execution_events",
                    [],
                )

                resumed_runtime_skills = resumed.get(
                    "runtime_skills",
                    [],
                )

                resumed_operational_summary = resumed.get(
                    "operational_summary",
                    {},
                )

                next_pending = (
                    resumed.get(
                        "pending_approval"
                    )
                )

                if next_pending:

                    st.session_state[
                        "generic_pending_command_approval"
                    ] = next_pending

                st.session_state[
                    "generic_messages"
                ].append(
                    {
                        "role": "assistant",
                        "content": (
                            resumed_response
                        ),
                        "selected_skills": (
                            resumed_skills
                        ),
                        "runtime_model": (
                            resumed_model
                        ),
                        "rag_sources": (
                            resumed_sources
                        ),
                        "tools_used": (
                            resumed_tools
                        ),
                        "subagent_count": (
                            resumed_subagent_count
                        ),
                        "subagents_used": (
                            resumed_subagents
                        ),
                        "artifact": (
                            resumed_artifact
                        ),
                        "execution_events": (
                            resumed_execution_events
                        ),
                        "runtime_skills": (
                            resumed_runtime_skills
                        ),
                        "operational_summary": (
                            resumed_operational_summary
                        ),
                    }
                )

            except Exception as error:

                st.session_state[
                    "generic_messages"
                ].append(
                    {
                        "role": "assistant",
                        "content": (
                            "The approved command "
                            "finished, but the Generic "
                            "Agent could not resume "
                            "automatically:\n\n"
                            f"`{error}`"
                        ),
                        "selected_skills": [],
                        "runtime_model": (
                            "Resume Error"
                        ),
                        "rag_sources": [],
                        "tools_used": [],
                        "subagent_count": 0,
                        "subagents_used": [],
                    }
                )

        else:

            st.session_state[
                "generic_messages"
            ].append(
                {
                    "role": "assistant",
                    "content": (
                        "The command was executed, "
                        "but no resume state was "
                        "available for this approval. "
                        "Send `continue` to resume "
                        "manually."
                    ),
                    "selected_skills": [],
                    "runtime_model": (
                        "Tool Execution"
                    ),
                    "rag_sources": [],
                    "tools_used": [],
                    "subagent_count": 0,
                    "subagents_used": [],
                }
            )

        st.rerun()

    if reject_clicked:

        command = pending.get(
            "command"
        )

        reject_resume_state = pending.get(
            "resume_state"
        )
        reject_runtime_skills = []
        if isinstance(reject_resume_state, dict):
            reject_runtime_skills = [
                item
                for item in list(
                    reject_resume_state.get("runtime_skills", [])
                    or []
                )
                if isinstance(item, dict)
            ]

        st.session_state[
            "generic_command_approval_result"
        ] = {
            "decision": "rejected",
            "command": command,
            "cwd": pending.get(
                "cwd"
            ),
        }

        st.session_state[
            "generic_pending_command_approval"
        ] = None

        st.session_state[
            "generic_messages"
        ].append(
            {
                "role": "assistant",
                "content": (
                    "Terminal command was rejected "
                    f"and was not executed: `{command}`"
                ),
                "selected_skills": [],
                "runtime_model": "Tool Approval",
                "rag_sources": [],
                "tools_used": [],
                "subagent_count": 0,
                "subagents_used": [],
                "runtime_skills": reject_runtime_skills,
                "operational_summary": {},
            }
        )

        st.rerun()


# =========================================================
# GENERIC AGENT SETTINGS
# =========================================================

def render_generic_agent_settings():

    st.sidebar.divider()

    st.sidebar.subheader(
        "Generic Agent Settings"
    )

    if st.sidebar.button(
        "＋ New Chat",
        use_container_width=True,
        key="generic_new_chat",
    ):

        st.session_state["generic_messages"] = []
        st.session_state["generic_pending_prompt"] = None
        st.session_state["generic_uploaded_files"] = []
        st.session_state["generic_rag_context"] = None

        # Clear all document knowledge for the old chat.
        st.session_state["generic_chat_documents"] = []

        st.session_state[
            "generic_pending_command_approval"
        ] = None

        st.session_state[
            "generic_command_approval_result"
        ] = None

        st.rerun()

    skill_mode = st.sidebar.radio(
        "Skill Selection",
        [
            "Auto",
            "Manual",
        ],
        horizontal=True,
        key="generic_skill_mode",
    )

    selected_skills = []

    if skill_mode == "Manual":

        skill_directory = Path(
            "skills"
        )

        if skill_directory.exists():

            available_skills = sorted(
                [
                    file.name
                    for file
                    in skill_directory.glob(
                        "*.md"
                    )
                ]
            )

            if available_skills:

                selected_skills = (
                    st.sidebar.multiselect(
                        "Select Skills",
                        available_skills,
                        key=(
                            "generic_selected_skills"
                        ),
                    )
                )

            else:

                st.sidebar.caption(
                    "No .md skill files found."
                )

        else:

            st.sidebar.warning(
                "Skills folder not found."
            )

    else:

        st.sidebar.caption(
            "✨ Relevant skills will be "
            "selected automatically."
        )

    # -----------------------------------------------------
    # EXTERNAL WORKSPACE APPROVAL
    # -----------------------------------------------------

    render_workspace_access()

    st.sidebar.markdown(
        "#### Knowledge"
    )

    use_rag = st.sidebar.toggle(
        "Use RAG",
        value=True,
        key="generic_use_rag",
    )

    if use_rag:

        st.sidebar.caption(
            "📚 Uploaded documents will "
            "be used as knowledge."
        )

    else:

        st.sidebar.caption(
            "RAG retrieval is disabled."
        )

    # -----------------------------------------------------
    # CURRENT CHAT KNOWLEDGE
    # -----------------------------------------------------

    remembered_documents = st.session_state.get(
        "generic_chat_documents",
        [],
    )

    if remembered_documents:

        st.sidebar.caption(
            f"📚 Chat knowledge: "
            f"{len(remembered_documents)} document(s)"
        )

        for document in remembered_documents:

            st.sidebar.caption(
                f"• {document.get('source', 'Unknown')}"
            )

    else:

        st.sidebar.caption(
            "📚 Chat knowledge: 0 documents"
        )

    return {
        "skill_mode": skill_mode,
        "selected_skills": selected_skills,
        "use_rag": use_rag,
        "approved_workspaces": (
            st.session_state.get(
                "generic_external_workspaces",
                [],
            )
        ),
    }


# =========================================================
# WELCOME SCREEN
# =========================================================

def render_welcome():

    hero_html = """
<div class="agent-hero">
<div class="agent-logo">✦</div>
<div class="agent-title">What can I help you build?</div>
<div class="agent-subtitle">Ask anything, attach documents, or let the agent choose the right skills.</div>
</div>
"""

    st.markdown(
        hero_html,
        unsafe_allow_html=True,
    )

    col1, col2 = st.columns(
        2,
        gap="small",
    )

    with col1:

        if st.button(
            "🔎 Analyze Requirements\n\n"
            "Find gaps, ambiguities and risks",
            use_container_width=True,
            key="generic_analyze",
        ):

            st.session_state[
                "generic_pending_prompt"
            ] = (
                "Analyze the requirements and "
                "identify gaps, ambiguities and risks."
            )

            st.rerun()

    with col2:

        if st.button(
            "🎭 Generate Playwright Tests\n\n"
            "Create maintainable automation",
            use_container_width=True,
            key="generic_playwright",
        ):

            st.session_state[
                "generic_pending_prompt"
            ] = (
                "Generate maintainable Playwright "
                "automation for the supplied requirement."
            )

            st.rerun()

    col3, col4 = st.columns(
        2,
        gap="small",
    )

    with col3:

        if st.button(
            "🧪 Create Test Scenarios\n\n"
            "Generate comprehensive test coverage",
            use_container_width=True,
            key="generic_test_scenarios",
        ):

            st.session_state[
                "generic_pending_prompt"
            ] = (
                "Create comprehensive test scenarios "
                "for the supplied requirement."
            )

            st.rerun()

    with col4:

        if st.button(
            "📄 Understand Documents\n\n"
            "Summarize and answer questions",
            use_container_width=True,
            key="generic_documents",
        ):

            st.session_state[
                "generic_pending_prompt"
            ] = (
                "Analyze the supplied documents "
                "and explain the important information."
            )

            st.rerun()


# =========================================================
# DISPLAY UPLOADED FILES
# =========================================================

def show_uploaded_files(
    files
):

    if not files:
        return

    file_html = ""

    for file in files:

        file_html += (
            '<span class="file-chip">'
            f'📎 {file.name}'
            '</span>'
        )

    st.markdown(
        file_html,
        unsafe_allow_html=True,
    )


# =========================================================
# READ CHAT INPUT SAFELY
# =========================================================

def extract_submission(
    submission
):

    if submission is None:
        return "", []

    text = getattr(
        submission,
        "text",
        "",
    )

    if text is None:
        text = ""

    text = str(
        text
    ).strip()

    files = getattr(
        submission,
        "files",
        [],
    )

    if files is None:
        files = []

    return text, files


# =========================================================
# SUBAGENT DISPLAY
# =========================================================

def _short_subagent_description(
    description,
    max_chars=180,
):
    value = " ".join(
        str(
            description
            or ""
        ).split()
    )

    if len(value) <= max_chars:
        return value

    return (
        value[:max_chars].rstrip()
        + "..."
    )


def render_subagent_summary(
    subagent_count=0,
    subagents_used=None,
):
    subagents_used = list(
        subagents_used
        or []
    )

    try:
        count = int(
            subagent_count
            or 0
        )
    except Exception:
        count = len(
            subagents_used
        )

    if count <= 0 and subagents_used:
        count = len(
            subagents_used
        )

    if count <= 0:
        return

    label = (
        "subagent"
        if count == 1
        else "subagents"
    )

    with st.expander(
        f"🤖 {count} {label} used",
        expanded=True,
    ):

        if not subagents_used:
            st.caption(
                "Deep Agents delegated work through the native task tool."
            )
            return

        for subagent in subagents_used:

            number = subagent.get(
                "number",
                "",
            )

            agent_type = str(
                subagent.get(
                    "type",
                    "general-purpose",
                )
                or "general-purpose"
            )

            description = _short_subagent_description(
                subagent.get(
                    "description",
                    "",
                )
            )

            title = (
                f"✅ Agent {number}"
                if number
                else "✅ Subagent"
            )

            st.markdown(
                f"**{title}** · `{agent_type}`"
            )

            if description:
                st.caption(
                    description
                )




# =========================================================
# RUNTIME SKILLS + OPERATIONAL TRUTH
# =========================================================

def render_skill_summary(
    native_skills=None,
    runtime_skills=None,
):
    """Render native and uploaded runtime skills as distinct concepts."""

    native_skills = [
        str(item).strip()
        for item in list(native_skills or [])
        if str(item).strip()
    ]

    runtime_skills = [
        item
        for item in list(runtime_skills or [])
        if isinstance(item, dict)
    ]

    if native_skills:
        st.caption(
            "🧠 Native Skills used: "
            + ", ".join(native_skills)
        )
    else:
        st.caption("🧠 Native Skills used: None")

    runtime_names = []
    for item in runtime_skills:
        name = str(
            item.get("name")
            or item.get("source")
            or ""
        ).strip()
        if name and name not in runtime_names:
            runtime_names.append(name)

    if runtime_names:
        st.caption(
            "⚡ Runtime Skills: "
            + ", ".join(runtime_names)
        )
    else:
        st.caption("⚡ Runtime Skills: None")


def render_operational_summary(
    operational_summary=None,
):
    """Render deterministic runtime facts supplied by generic_agent.py."""

    summary = (
        dict(operational_summary)
        if isinstance(operational_summary, dict)
        else {}
    )

    if not summary:
        return

    approvals_required = int(
        summary.get("approval_required_count", 0) or 0
    )
    approvals_resolved = int(
        summary.get("approval_resolved_count", 0) or 0
    )
    commands_started = int(
        summary.get("commands_started_count", 0) or 0
    )
    commands_finished = int(
        summary.get("commands_finished_count", 0) or 0
    )
    commands_passed = int(
        summary.get("commands_passed_count", 0) or 0
    )
    commands_failed = int(
        summary.get("commands_failed_count", 0) or 0
    )
    commands_blocked = int(
        summary.get("commands_blocked_count", 0) or 0
    )

    if (
        approvals_required <= 0
        and approvals_resolved <= 0
        and commands_started <= 0
        and commands_finished <= 0
        and commands_blocked <= 0
    ):
        return

    with st.expander(
        "📊 Runtime facts",
        expanded=False,
    ):
        st.caption(
            "HITL approvals: "
            f"{approvals_resolved} resolved / "
            f"{approvals_required} required"
        )
        st.caption(
            "Commands: "
            f"{commands_started} started · "
            f"{commands_finished} finished · "
            f"{commands_passed} passed · "
            f"{commands_failed} failed · "
            f"{commands_blocked} blocked"
        )


# =========================================================
# NESTED EXECUTION VISIBILITY
# =========================================================

def render_execution_events(execution_events=None):
    """Show command/MCP activity captured inside parent and task() workers."""

    events = list(execution_events or [])
    if not events:
        return

    command_events = [
        item for item in events
        if str(item.get("type", "")).startswith("command_")
    ]
    mcp_events = [
        item for item in events
        if str(item.get("type", "")).startswith("mcp_")
    ]

    if not command_events and not mcp_events:
        return

    with st.expander("▶️ Execution activity", expanded=True):
        for event in command_events:
            event_type = str(event.get("type", ""))
            command = str(event.get("command", "") or "").strip()
            cwd = str(event.get("cwd", "") or "").strip()

            if event_type == "command_started":
                st.markdown("**▶ Command started**")
            elif event_type == "command_finished":
                success = bool(event.get("success"))
                st.markdown("**✅ Command passed**" if success else "**❌ Command failed**")
            elif event_type == "command_approval_required":
                st.markdown("**⚠️ Command requires approval**")
            elif event_type == "command_approval_resolved":
                approved = bool(event.get("approved"))
                st.markdown(
                    "**✅ Command approval resolved: approved**"
                    if approved
                    else "**❌ Command approval resolved: rejected**"
                )
            elif event_type == "command_blocked":
                st.markdown("**⛔ Command blocked by policy**")
            else:
                continue

            if command:
                st.code(command, language=None)
            if cwd:
                st.caption(f"cwd: {cwd}")
            if event.get("timed_out"):
                st.caption("Timed out: yes")

        # MCP is summarized rather than dumping browser payloads into the UI.
        investigation_calls = [
            item for item in mcp_events
            if item.get("type") == "mcp_call"
        ]
        if investigation_calls:
            latest = investigation_calls[-1]
            st.caption(
                "MCP budget usage: "
                f"{latest.get('kind', 'investigation')} "
                f"{latest.get('count', 0)}/{latest.get('limit', 0)}"
            )


# =========================================================
# DOWNLOADABLE ARTIFACTS
# =========================================================

def render_artifact_download(
    artifact,
    key_prefix="artifact",
):
    """Render a ZIP produced by the Generic Agent if it still exists locally."""

    if not isinstance(
        artifact,
        dict,
    ):
        return

    if artifact.get(
        "success"
    ) is not True:
        return

    artifact_path = Path(
        str(
            artifact.get(
                "path",
                "",
            )
            or ""
        )
    )

    if (
        not artifact_path.exists()
        or not artifact_path.is_file()
    ):
        st.warning(
            "The generated ZIP is no longer available on this machine."
        )
        return

    name = str(
        artifact.get(
            "name",
            "",
        )
        or artifact_path.name
    )

    file_count = int(
        artifact.get(
            "file_count",
            0,
        )
        or 0
    )

    size_bytes = int(
        artifact.get(
            "size_bytes",
            0,
        )
        or artifact_path.stat().st_size
    )

    size_mb = (
        size_bytes
        / (1024 * 1024)
    )

    st.caption(
        f"📦 {file_count} packaged files · {size_mb:.2f} MB"
    )

    with artifact_path.open(
        "rb"
    ) as handle:

        st.download_button(
            label=(
                f"⬇️ Download {name}"
            ),
            data=handle.read(),
            file_name=name,
            mime="application/zip",
            key=(
                f"{key_prefix}-"
                f"{hash(str(artifact_path))}"
            ),
            use_container_width=True,
        )


# =========================================================
# DISPLAY CHAT HISTORY
# =========================================================

def render_chat_history():

    for message in st.session_state[
        "generic_messages"
    ]:

        with st.chat_message(
            message["role"]
        ):

            if message["role"] == "assistant":

                saved_skills = message.get(
                    "selected_skills",
                    [],
                )

                saved_model = message.get(
                    "runtime_model"
                )

                saved_sources = message.get(
                    "rag_sources",
                    [],
                )

                saved_tools = message.get(
                    "tools_used",
                    [],
                )

                saved_subagent_count = message.get(
                    "subagent_count",
                    0,
                )

                saved_subagents = message.get(
                    "subagents_used",
                    [],
                )

                saved_artifact = message.get(
                    "artifact"
                )

                saved_execution_events = message.get(
                    "execution_events",
                    [],
                )

                saved_runtime_skills = message.get(
                    "runtime_skills",
                    [],
                )

                saved_operational_summary = message.get(
                    "operational_summary",
                    {},
                )

                render_skill_summary(
                    native_skills=saved_skills,
                    runtime_skills=saved_runtime_skills,
                )

                if saved_model:

                    st.caption(
                        f"⚡ Model: {saved_model}"
                    )

                if saved_sources:

                    st.caption(
                        "📚 Sources: "
                        + ", ".join(
                            saved_sources
                        )
                    )

                if saved_tools:

                    saved_tool_names = []

                    for tool_entry in saved_tools:

                        tool_name = tool_entry.get(
                            "tool_name"
                        )

                        if (
                            tool_name
                            and tool_name not in saved_tool_names
                        ):

                            saved_tool_names.append(
                                tool_name
                            )

                    if saved_tool_names:

                        st.caption(
                            "🛠 Tools used: "
                            + ", ".join(
                                saved_tool_names
                            )
                        )

                render_subagent_summary(
                    subagent_count=(
                        saved_subagent_count
                    ),
                    subagents_used=(
                        saved_subagents
                    ),
                )

                render_execution_events(
                    saved_execution_events
                )

                render_operational_summary(
                    saved_operational_summary
                )

            st.markdown(
                message["content"]
            )

            if message["role"] == "assistant":

                render_artifact_download(
                    locals().get(
                        "saved_artifact"
                    ),
                    key_prefix=(
                        "history-artifact"
                    ),
                )

            if message.get(
                "files"
            ):

                show_uploaded_files(
                    message["files"]
                )


# =========================================================
# GENERIC CHAT
# =========================================================

def render_generic_chat():

    inject_generic_chat_css()

    initialize_generic_chat()

    generic_config = (
        render_generic_agent_settings()
    )

    provider = st.session_state.get(
        "llm_provider",
        "OpenRouter",
    )

    model = st.session_state.get(
        "llm_model",
        "openrouter/free",
    )

    if not st.session_state[
        "generic_messages"
    ]:

        render_welcome()

        skill_mode = (
            generic_config[
                "skill_mode"
            ]
        )

        rag_status = (
            "RAG On"
            if generic_config[
                "use_rag"
            ]
            else "RAG Off"
        )

        badge_html = (
            '<div class="generic-agent-badge">'
            '<div class="generic-agent-badge-inner">'
            '<span class="generic-status-dot"></span>'
            f'{provider} · {model} · '
            f'Skills: {skill_mode} · '
            f'{rag_status}'
            '</div>'
            '</div>'
        )

        st.markdown(
            badge_html,
            unsafe_allow_html=True,
        )

    render_chat_history()

    render_command_approval_panel()

    submission = st.chat_input(
        "Ask anything or attach your project files...",
        accept_file="multiple",
        file_type=[
            "pdf",
            "txt",
            "md",
            "docx",
            "csv",
            "json",
            "yaml",
            "yml",
        ],
        key="generic_chat_input",
    )

    prompt_text = ""
    uploaded_files = []

    pending_prompt = (
        st.session_state.get(
            "generic_pending_prompt"
        )
    )

    if pending_prompt:

        prompt_text = str(
            pending_prompt
        ).strip()

        uploaded_files = []

        st.session_state[
            "generic_pending_prompt"
        ] = None

    elif submission is not None:

        (
            prompt_text,
            uploaded_files,
        ) = extract_submission(
            submission
        )

    # =====================================================
    # PERSIST UPLOADED DOCUMENTS FOR THIS CHAT
    # =====================================================

    if uploaded_files:

        new_documents = extract_multiple_files(
            uploaded_files
        )

        remembered_documents = st.session_state[
            "generic_chat_documents"
        ]

        # Index existing documents by source name so a
        # re-uploaded file replaces the older copy.
        existing_by_source = {
            document.get("source"): index
            for index, document in enumerate(
                remembered_documents
            )
            if document.get("source")
        }

        for document in new_documents:

            source = document.get(
                "source"
            )

            text = document.get(
                "text",
                "",
            )

            # Skip failed/empty extractions.
            if not source or not text:
                continue

            if source in existing_by_source:

                remembered_documents[
                    existing_by_source[source]
                ] = document

            else:

                remembered_documents.append(
                    document
                )

                existing_by_source[
                    source
                ] = (
                    len(remembered_documents) - 1
                )

    # These are the documents available to EVERY
    # question in the current chat.
    documents = st.session_state[
        "generic_chat_documents"
    ]

    if not prompt_text:
        return

    previous_history = list(
        st.session_state[
            "generic_messages"
        ]
    )

    user_message = {
        "role": "user",
        "content": prompt_text,
        "files": uploaded_files,
    }

    st.session_state[
        "generic_messages"
    ].append(
        user_message
    )

    with st.chat_message(
        "user"
    ):

        st.markdown(
            prompt_text
        )

        show_uploaded_files(
            uploaded_files
        )

    try:

        # -------------------------------------------------
        # CALL GENERIC AGENT
        #
        # "documents" now comes from session_state and
        # contains all files remembered for this chat.
        # -------------------------------------------------

        with st.spinner(
            "Generic Agent is thinking..."
        ):

            result = generic_agent(
                user_prompt=prompt_text,
                provider=provider,
                model=model,
                chat_history=previous_history,
                skill_mode=generic_config[
                    "skill_mode"
                ],
                selected_skills=generic_config[
                    "selected_skills"
                ],
                documents=documents,
                use_rag=generic_config[
                    "use_rag"
                ],
                approved_workspaces=generic_config[
                    "approved_workspaces"
                ],
            )

        response = result.get(
            "response",
            "No response received.",
        )

        active_skills = result.get(
            "selected_skills",
            [],
        )

        runtime_model = result.get(
            "runtime_model",
            model,
        )

        rag_sources = result.get(
            "rag_sources",
            [],
        )

        tools_used = result.get(
            "tools_used",
            [],
        )

        subagent_count = result.get(
            "subagent_count",
            0,
        )

        subagents_used = result.get(
            "subagents_used",
            [],
        )

        artifact = result.get(
            "artifact"
        )

        execution_events = result.get(
            "execution_events",
            [],
        )

        runtime_skills = result.get(
            "runtime_skills",
            [],
        )

        operational_summary = result.get(
            "operational_summary",
            {},
        )

        pending_approval = (
            result.get(
                "pending_approval"
            )
            or find_pending_command_approval(
                tools_used
            )
        )

        if pending_approval:

            st.session_state[
                "generic_pending_command_approval"
            ] = pending_approval

    except Exception as error:

        response = (
            "The Generic Agent encountered an error:\n\n"
            f"`{error}`"
        )

        active_skills = []
        runtime_model = model
        rag_sources = []
        tools_used = []
        subagent_count = 0
        subagents_used = []
        artifact = None
        execution_events = []
        runtime_skills = []
        operational_summary = {}

    with st.chat_message(
        "assistant"
    ):

        render_skill_summary(
            native_skills=active_skills,
            runtime_skills=runtime_skills,
        )

        st.caption(
            f"⚡ Model: {runtime_model}"
        )

        if rag_sources:

            st.caption(
                "📚 Sources: "
                + ", ".join(
                    rag_sources
                )
            )

        if tools_used:

            tool_names = []

            for tool_entry in tools_used:

                tool_name = tool_entry.get(
                    "tool_name"
                )

                if (
                    tool_name
                    and tool_name not in tool_names
                ):

                    tool_names.append(
                        tool_name
                    )

            if tool_names:

                st.caption(
                    "🛠 Tools used: "
                    + ", ".join(
                        tool_names
                    )
                )

        render_subagent_summary(
            subagent_count=(
                subagent_count
            ),
            subagents_used=(
                subagents_used
            ),
        )

        render_execution_events(
            execution_events
        )

        render_operational_summary(
            operational_summary
        )

        st.markdown(
            response
        )

        render_artifact_download(
            artifact,
            key_prefix=(
                "current-artifact"
            ),
        )

        if st.session_state.get(
            "generic_pending_command_approval"
        ):

            st.info(
                "A terminal command is waiting "
                "for your approval."
            )

    st.session_state[
        "generic_messages"
    ].append(
        {
            "role": "assistant",
            "content": response,
            "selected_skills": active_skills,
            "runtime_model": runtime_model,
            "rag_sources": rag_sources,
            "tools_used": tools_used,
            "subagent_count": subagent_count,
            "subagents_used": subagents_used,
            "execution_events": execution_events,
            "runtime_skills": runtime_skills,
            "operational_summary": operational_summary,
            "artifact": artifact,
        }
    )

    # =====================================================
    # SHOW PENDING COMMAND APPROVAL IMMEDIATELY
    # =====================================================
    # The approval panel is rendered earlier in this page.
    # If a command becomes pending during this same run,
    # rerun once so the Approve / Reject controls appear.
    if st.session_state.get(
        "generic_pending_command_approval"
    ):

        st.rerun()
