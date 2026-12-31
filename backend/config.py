"""Application configuration via Pydantic BaseSettings loading .env and allowlists."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = REPO_ROOT / ".env"

_PLACEHOLDER_PREFIXES = ("your_",)
_PLACEHOLDER_EXACT = {"123456789"}


# Tools that always need the user's approval. HIGH_RISK_TOOLS in .env can add to this list, but
# PreExecutionSafetyGate never lets it remove one, so an outdated .env can't switch approvals off.
BUILTIN_HIGH_RISK_TOOLS: tuple[str, ...] = (
    "send_email",
    "reply_email",
    "whatsapp_send_message",
    "whatsapp_send_file",
    "whatsapp_send_audio_message",
    "delete_file",
    "move_file",
    "write_file",
    "antigravity_run_command",
    "system_lock_screen",
    "system_run_command",
    "system_install_software",
    "files_apply_organization",
    "code_install_dependencies",
    "code_deploy_app",
)


def is_secret_configured(value: str | int | None) -> bool:
    """Return True when a credential/token value is non-empty and not a template placeholder."""
    if value is None:
        return False
    text = str(value).strip()
    if not text:
        return False
    if text in _PLACEHOLDER_EXACT:
        return False
    return not any(text.startswith(prefix) for prefix in _PLACEHOLDER_PREFIXES)


def _parse_string_list(raw: Any) -> list[str]:
    """Parse a JSON array string, comma-separated string, or sequence into stripped strings."""
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        if text.startswith(("[", "{")):
            parsed = json.loads(text)
            if not isinstance(parsed, list):
                raise ValueError("Expected JSON array for list setting.")
            return [str(item).strip() for item in parsed if str(item).strip()]
        return [part.strip() for part in text.split(",") if part.strip()]
    if isinstance(raw, (list, tuple, set)):
        return [str(item).strip() for item in raw if str(item).strip()]
    raise ValueError(f"Unsupported list value type: {type(raw).__name__}")


class Settings(BaseSettings):
    """Typed configuration container for the J.A.R.V.I.S. backend orchestrator."""

    model_config = SettingsConfigDict(
        env_file=DEFAULT_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # FastAPI & WebSocket Server
    JARVIS_HOST: str = "127.0.0.1"
    JARVIS_PORT: int = Field(default=8765, ge=1, le=65535)
    LOG_LEVEL: str = "INFO"

    # Audio & Wake Word
    MIC_SAMPLE_RATE: int = Field(default=16000, ge=8000, le=48000)
    MIC_CHANNELS: int = Field(default=1, ge=1, le=2)
    MIC_CHUNK_SAMPLES: int = Field(default=1280, ge=160)
    WAKE_WORD_MODEL: str = "hey_jarvis_v0.1"
    WAKE_WORD_THRESHOLD: float = Field(default=0.35, ge=0.0, le=1.0)
    VAD_SPEECH_THRESHOLD: float = Field(default=0.22, ge=0.0, le=1.0)
    VAD_SILENCE_DURATION_MS: int = Field(default=500, ge=100, le=10000)
    MAX_UTTERANCE_SECONDS: int = Field(default=25, ge=2, le=120)
    CONVERSATION_FOLLOWUP_TIMEOUT_SECONDS: float = Field(default=7.0, ge=0.0, le=120.0)

    # Faster-Whisper STT
    WHISPER_MODEL_SIZE: str = "deepdml/faster-whisper-large-v3-turbo-ct2"
    WHISPER_DEVICE: str = "cuda"
    WHISPER_COMPUTE_TYPE: str = "int8_float16"
    WHISPER_BEAM_SIZE: int = Field(default=3, ge=1, le=10)

    # TTS Output
    TTS_PRIMARY_PROVIDER: str = "edge-tts"
    TTS_EDGE_VOICE: str = "en-GB-RyanNeural"
    TTS_EDGE_RATE: str = "+4%"
    TTS_EDGE_PITCH: str = "-2Hz"
    TTS_FALLBACK_PROVIDER: str = "kokoro"
    KOKORO_VOICE: str = "bm_george"
    KOKORO_MODEL_PATH: Path = REPO_ROOT / "backend" / "models" / "kokoro" / "kokoro-v1.0.onnx"
    KOKORO_VOICES_PATH: Path = REPO_ROOT / "backend" / "models" / "kokoro" / "voices-v1.0.bin"

    # Cloud LLM Orchestrator Brain (Groq / OpenRouter / Optional Gemini)
    LLM_PRIMARY_PROVIDER: str = "groq"
    LLM_FALLBACK_PROVIDER: str = "openrouter"
    GROQ_API_KEY: str = Field(default="", repr=False)
    GROQ_MODEL: str = "qwen/qwen3.8-27b"
    GROQ_BASE_URL: str = "https://api.groq.com/openai/v1"
    OPENROUTER_API_KEY: str = Field(default="", repr=False)
    OPENROUTER_MODEL: str = "google/gemini-2.5-flash"
    OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"
    GEMINI_API_KEY: str = Field(default="", repr=False)
    GEMINI_FLASH_MODEL: str = "gemini-2.5-flash"
    GEMINI_PRO_MODEL: str = "gemini-2.5-pro"
    VRAM_MIN_FREE_MB: int = Field(default=950, ge=0)

    # Safety Gate & Allowlisted Paths
    ALLOWLISTED_FOLDERS: Annotated[list[Path], NoDecode] = Field(
        default_factory=lambda: [
            Path("C:/Users/fadij/Desktop/JarvisWorkspace"),
            Path("C:/Users/fadij/Desktop/Projects"),
            Path("C:/Users/fadij/Documents/JarvisNotes"),
        ]
    )
    HIGH_RISK_TOOLS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: list(BUILTIN_HIGH_RISK_TOOLS)
    )
    CONFIRMATION_TIMEOUT_SECONDS: int = Field(default=120, ge=5, le=600)

    # Telegram Bridge (postponed to Phase 2.5)
    TELEGRAM_BOT_TOKEN: str = Field(default="", repr=False)
    TELEGRAM_ALLOWED_CHAT_ID: int | None = None

    # Google Workspace OAuth (postponed to Phase 2.4)
    GOOGLE_CREDENTIALS_PATH: Path = REPO_ROOT / "backend" / "credentials" / "google_oauth_client.json"
    GOOGLE_TOKEN_PATH: Path = REPO_ROOT / "backend" / "credentials" / "google_token.json"

    # Memory Persistence
    MEMORY_PERSIST_PATH: Path = REPO_ROOT / "backend" / "data" / "conversation_memory.json"
    MEMORY_DB_PATH: Path = REPO_ROOT / "backend" / "data" / "jarvis_memory.db"

    # Google Antigravity IDE & CLI (agy)
    ANTIGRAVITY_BIN_PATH: Path = Path(
        "C:/Users/fadij/AppData/Local/Programs/Antigravity IDE/bin/antigravity-ide.cmd"
    )
    ANTIGRAVITY_CLI_PATH: Path = Path("C:/Users/fadij/AppData/Local/agy/bin/agy.exe")

    # Desktop Browsers (optional explicit executable overrides)
    EDGE_BIN_PATH: Path | None = None
    CHROME_BIN_PATH: Path | None = None
    ANTIGRAVITY_LOG_DIR: Path = Path("C:/Users/fadij/AppData/Roaming/Antigravity IDE/logs")
    ANTIGRAVITY_STATE_DB_PATH: Path = Path(
        "C:/Users/fadij/AppData/Roaming/Antigravity IDE/User/globalStorage/state.vscdb"
    )
    ANTIGRAVITY_PROJECT_ROOTS: Annotated[list[Path], NoDecode] = Field(
        default_factory=lambda: [
            Path("C:/Users/fadij/Desktop/Projects"),
            Path("C:/Users/fadij/Desktop/JarvisWorkspace"),
            Path("C:/Users/fadij/Desktop"),
        ]
    )
    ANTIGRAVITY_NEW_PROJECT_ROOT: Path = Path("C:/Users/fadij/Desktop/Projects")
    ANTIGRAVITY_KNOWN_MODELS_PATH: Path = (
        REPO_ROOT / "backend" / "data" / "antigravity_known_models.json"
    )
    ANTIGRAVITY_TASKS_PATH: Path = REPO_ROOT / "backend" / "data" / "antigravity_tasks.json"
    ANTIGRAVITY_DEFAULT_GEMINI_MODELS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "Gemini 4 Argon",
            "Gemini 4 Hydrogen",
            "Gemini 4 Neon",
            "Gemini 3.8 Flash",
        ]
    )

    @field_validator("LOG_LEVEL", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: Any) -> str:
        return str(value or "INFO").strip().upper()

    @field_validator("ALLOWLISTED_FOLDERS", "ANTIGRAVITY_PROJECT_ROOTS", mode="before")
    @classmethod
    def _parse_allowlisted_folders(cls, value: Any) -> list[Path]:
        if isinstance(value, list) and all(isinstance(item, Path) for item in value):
            return [item.expanduser().resolve() for item in value]
        return [Path(item).expanduser().resolve() for item in _parse_string_list(value)]

    @field_validator("HIGH_RISK_TOOLS", "ANTIGRAVITY_DEFAULT_GEMINI_MODELS", mode="before")
    @classmethod
    def _parse_high_risk_tools(cls, value: Any) -> list[str]:
        return _parse_string_list(value)

    @field_validator(
        "KOKORO_MODEL_PATH",
        "KOKORO_VOICES_PATH",
        "MEMORY_PERSIST_PATH",
        "MEMORY_DB_PATH",
        "GOOGLE_CREDENTIALS_PATH",
        "GOOGLE_TOKEN_PATH",
        "ANTIGRAVITY_BIN_PATH",
        "ANTIGRAVITY_CLI_PATH",
        "ANTIGRAVITY_LOG_DIR",
        "ANTIGRAVITY_STATE_DB_PATH",
        "ANTIGRAVITY_NEW_PROJECT_ROOT",
        "ANTIGRAVITY_KNOWN_MODELS_PATH",
        "ANTIGRAVITY_TASKS_PATH",
        mode="before",
    )
    @classmethod
    def _expand_path(cls, value: Any) -> Path:
        return Path(str(value)).expanduser()

    @field_validator("EDGE_BIN_PATH", "CHROME_BIN_PATH", mode="before")
    @classmethod
    def _expand_optional_path(cls, value: Any) -> Path | None:
        if value is None:
            return None
        text = str(value).strip().strip('"').strip("'")
        if not text:
            return None
        return Path(text).expanduser()

    @field_validator("TELEGRAM_ALLOWED_CHAT_ID", mode="before")
    @classmethod
    def _parse_optional_chat_id(cls, value: Any) -> int | None:
        if value is None:
            return None
        text = str(value).strip()
        if not text:
            return None
        return int(text)

    @property
    def telegram_enabled(self) -> bool:
        """True when both Telegram bot token and non-placeholder allowed chat ID are configured."""
        return is_secret_configured(self.TELEGRAM_BOT_TOKEN) and is_secret_configured(
            self.TELEGRAM_ALLOWED_CHAT_ID
        )

    def validate_startup_paths(self) -> list[str]:
        """Validate active local paths and return human-readable warnings for missing items."""
        warnings: list[str] = []
        for folder in self.ALLOWLISTED_FOLDERS:
            if not folder.is_dir():
                warnings.append(f"Allowlisted folder missing: {folder}")
        if not self.KOKORO_MODEL_PATH.is_file():
            warnings.append(f"Kokoro model file missing: {self.KOKORO_MODEL_PATH}")
        if not self.KOKORO_VOICES_PATH.is_file():
            warnings.append(f"Kokoro voices file missing: {self.KOKORO_VOICES_PATH}")
        if not self.ANTIGRAVITY_BIN_PATH.is_file():
            warnings.append(f"Antigravity binary missing: {self.ANTIGRAVITY_BIN_PATH}")
        if not self.ANTIGRAVITY_LOG_DIR.is_dir():
            warnings.append(f"Antigravity log dir missing: {self.ANTIGRAVITY_LOG_DIR}")
        return warnings

    def safe_summary(self) -> dict[str, Any]:
        """Return a redacted configuration snapshot safe for /api/status and logs."""
        return {
            "host": self.JARVIS_HOST,
            "port": self.JARVIS_PORT,
            "log_level": self.LOG_LEVEL,
            "conversation_followup_timeout_seconds": self.CONVERSATION_FOLLOWUP_TIMEOUT_SECONDS,
            "whisper_model": self.WHISPER_MODEL_SIZE,
            "whisper_device": self.WHISPER_DEVICE,
            "whisper_compute_type": self.WHISPER_COMPUTE_TYPE,
            "tts_primary": self.TTS_PRIMARY_PROVIDER,
            "tts_edge_voice": self.TTS_EDGE_VOICE,
            "tts_fallback": self.TTS_FALLBACK_PROVIDER,
            "kokoro_voice": self.KOKORO_VOICE,
            "llm_primary_provider": self.LLM_PRIMARY_PROVIDER,
            "llm_fallback_provider": self.LLM_FALLBACK_PROVIDER,
            "groq_model": self.GROQ_MODEL,
            "groq_configured": is_secret_configured(self.GROQ_API_KEY),
            "openrouter_model": self.OPENROUTER_MODEL,
            "openrouter_configured": is_secret_configured(self.OPENROUTER_API_KEY),
            "gemini_configured": is_secret_configured(self.GEMINI_API_KEY),
            "telegram_enabled": self.telegram_enabled,
            "allowlisted_folders": [str(p) for p in self.ALLOWLISTED_FOLDERS],
            "high_risk_tools": sorted({*BUILTIN_HIGH_RISK_TOOLS, *self.HIGH_RISK_TOOLS}),
            "memory_db_path": str(self.MEMORY_DB_PATH),
            "antigravity_bin_path": str(self.ANTIGRAVITY_BIN_PATH),
            "antigravity_cli_path": str(self.ANTIGRAVITY_CLI_PATH),
            "antigravity_new_project_root": str(self.ANTIGRAVITY_NEW_PROJECT_ROOT),
            "edge_bin_path": str(self.EDGE_BIN_PATH) if self.EDGE_BIN_PATH else None,
            "chrome_bin_path": str(self.CHROME_BIN_PATH) if self.CHROME_BIN_PATH else None,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached singleton Settings instance."""
    return Settings()


def reset_settings_cache() -> None:
    """Clear the cached Settings singleton (primarily for unit tests)."""
    get_settings.cache_clear()
