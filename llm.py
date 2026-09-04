from langchain_openai import ChatOpenAI
from langchain_google_genai import ChatGoogleGenerativeAI

from config import settings


# =========================================================
# OPENROUTER
# =========================================================

def create_openrouter_llm():

    if not settings.OPENROUTER_API_KEY:
        raise ValueError(
            "OPENROUTER_API_KEY is missing in .env"
        )

    return ChatOpenAI(
        model=settings.OPENROUTER_MODEL,
        api_key=settings.OPENROUTER_API_KEY,
        base_url="https://openrouter.ai/api/v1",
        temperature=0,
    )


# =========================================================
# GEMINI
# =========================================================

def create_gemini_llm():

    if not settings.GOOGLE_API_KEY:
        raise ValueError(
            "GOOGLE_API_KEY is missing in .env"
        )

    if not settings.GEMINI_MODEL:
        raise ValueError(
            "GEMINI_MODEL is missing in .env"
        )

    return ChatGoogleGenerativeAI(
        model=settings.GEMINI_MODEL,
        google_api_key=settings.GOOGLE_API_KEY,
    )


# =========================================================
# GROQ
# =========================================================

def create_groq_llm():

    if not settings.GROQ_API_KEY:
        raise ValueError(
            "GROQ_API_KEY is missing in .env"
        )

    if not settings.GROQ_MODEL:
        raise ValueError(
            "GROQ_MODEL is missing in .env"
        )

    return ChatOpenAI(
        model=settings.GROQ_MODEL,
        api_key=settings.GROQ_API_KEY,
        base_url="https://api.groq.com/openai/v1",
        temperature=0,
    )


# =========================================================
# OPENAI
# =========================================================

def create_openai_llm():

    if not settings.OPENAI_API_KEY:
        raise ValueError(
            "OPENAI_API_KEY is missing in .env"
        )

    if not settings.OPENAI_MODEL:
        raise ValueError(
            "OPENAI_MODEL is missing in .env"
        )

    return ChatOpenAI(
        model=settings.OPENAI_MODEL,
        api_key=settings.OPENAI_API_KEY,
        temperature=0,
    )


# =========================================================
# GET LLM
# =========================================================

def get_llm(
    provider=None,
    model=None,
):

    provider = (
        provider
        or settings.LLM_PROVIDER
    ).lower()


    # -----------------------------------------------------
    # OPENROUTER
    # -----------------------------------------------------

    if provider in [
        "openrouter",
        "openrouter free",
    ]:

        if not settings.OPENROUTER_API_KEY:
            raise ValueError(
                "OPENROUTER_API_KEY is missing in .env"
            )

        return ChatOpenAI(
            model=(
                model
                or settings.OPENROUTER_MODEL
            ),
            api_key=settings.OPENROUTER_API_KEY,
            base_url="https://openrouter.ai/api/v1",
            temperature=0,
        )


    # -----------------------------------------------------
    # GEMINI
    # -----------------------------------------------------

    if provider in [
        "gemini",
        "google gemini",
    ]:

        if not settings.GOOGLE_API_KEY:
            raise ValueError(
                "GOOGLE_API_KEY is missing in .env"
            )

        return ChatGoogleGenerativeAI(
            model=(
                model
                or settings.GEMINI_MODEL
            ),
            google_api_key=settings.GOOGLE_API_KEY,
        )


    # -----------------------------------------------------
    # GROQ
    # -----------------------------------------------------

    if provider in [
        "groq",
        "groq free",
    ]:

        if not settings.GROQ_API_KEY:
            raise ValueError(
                "GROQ_API_KEY is missing in .env"
            )

        return ChatOpenAI(
            model=(
                model
                or settings.GROQ_MODEL
            ),
            api_key=settings.GROQ_API_KEY,
            base_url="https://api.groq.com/openai/v1",
            temperature=0,
        )


    # -----------------------------------------------------
    # OPENAI
    # -----------------------------------------------------

    if provider in [
        "openai",
        "openai api",
    ]:

        if not settings.OPENAI_API_KEY:
            raise ValueError(
                "OPENAI_API_KEY is missing in .env"
            )

        if not (
            model
            or settings.OPENAI_MODEL
        ):
            raise ValueError(
                "OPENAI_MODEL is missing in .env"
            )

        return ChatOpenAI(
            model=(
                model
                or settings.OPENAI_MODEL
            ),
            api_key=settings.OPENAI_API_KEY,
            temperature=0,
            use_responses_api=True,
        )


    # -----------------------------------------------------
    # UNSUPPORTED PROVIDER
    # -----------------------------------------------------

    raise ValueError(
        f"Unsupported LLM provider: {provider}"
    )
