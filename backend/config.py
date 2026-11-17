"""Application configuration via Pydantic BaseSettings loading .env and allowlists.

TODO: Implement Settings(BaseSettings) matching .env.example fields (FastAPI, audio,
      faster-whisper, TTS, Groq/OpenRouter/Gemini cloud LLM, safety gate, Telegram,
      Google Workspace OAuth, and Antigravity IDE paths).
"""


class Settings:
    """Configuration container for JARVIS backend."""

    def __init__(self) -> None:
        raise NotImplementedError("TODO: Implement Pydantic BaseSettings in backend/config.py")
