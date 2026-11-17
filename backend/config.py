"""Application configuration via Pydantic BaseSettings loading .env and allowlists.

TODO: Implement Settings(BaseSettings) matching .env.example fields.
"""


class Settings:
    """Configuration container for JARVIS backend."""

    def __init__(self) -> None:
        raise NotImplementedError("TODO: Implement Pydantic BaseSettings in backend/config.py")
