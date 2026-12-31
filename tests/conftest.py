"""Keeps the tests away from the user's real memories, Antigravity tasks and Telegram bot."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

# Set before anything loads the settings. Environment variables win over .env, and tool servers inherit them.
_SCRATCH = Path(tempfile.mkdtemp(prefix="jarvis-tests-"))
os.environ.update(
    TELEGRAM_BOT_TOKEN="",
    MEMORY_DB_PATH=str(_SCRATCH / "jarvis_memory.db"),
    MEMORY_PERSIST_PATH=str(_SCRATCH / "conversation_memory.json"),
    ANTIGRAVITY_TASKS_PATH=str(_SCRATCH / "antigravity_tasks.json"),
    ANTIGRAVITY_KNOWN_MODELS_PATH=str(_SCRATCH / "antigravity_known_models.json"),
)
