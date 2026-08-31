import os

from dotenv import load_dotenv


load_dotenv()


class Settings:

    # -----------------------------------
    # LLM selection
    # -----------------------------------

    LLM_PROVIDER = os.getenv(
        "LLM_PROVIDER",
        "openrouter"
    )

    # -----------------------------------
    # OpenRouter
    # -----------------------------------

    OPENROUTER_API_KEY = os.getenv(
        "OPENROUTER_API_KEY",
        ""
    )

    OPENROUTER_MODEL = os.getenv(
        "OPENROUTER_MODEL",
        "openrouter/free"
    )

    # -----------------------------------
    # Gemini
    # -----------------------------------

    GOOGLE_API_KEY = os.getenv(
        "GOOGLE_API_KEY",
        ""
    )

    GEMINI_MODEL = os.getenv(
        "GEMINI_MODEL",
        ""
    )

    # -----------------------------------
    # Groq
    # -----------------------------------

    GROQ_API_KEY = os.getenv(
        "GROQ_API_KEY",
        ""
    )

    GROQ_MODEL = os.getenv(
        "GROQ_MODEL",
        "openai/gpt-oss-120b"
    )

    # -----------------------------------
    # LangSmith
    # -----------------------------------

    LANGSMITH_TRACING = os.getenv(
        "LANGSMITH_TRACING",
        "true"
    )

    LANGSMITH_API_KEY = os.getenv(
        "LANGSMITH_API_KEY",
        ""
    )

    LANGSMITH_PROJECT = os.getenv(
        "LANGSMITH_PROJECT",
        "AGENTIC AI QE AGENTS"
    )

    # -----------------------------------
    # QE workflow
    # -----------------------------------

    MAX_HEAL_ATTEMPTS = int(
        os.getenv(
            "MAX_HEAL_ATTEMPTS",
            "2"
        )
    )

    EVALUATION_PASS_SCORE = float(
        os.getenv(
            "EVALUATION_PASS_SCORE",
            "0.80"
        )
    )

    PLAYWRIGHT_OUTPUT_DIR = os.getenv(
        "PLAYWRIGHT_OUTPUT_DIR",
        "generated/playwright"
    )


settings = Settings()