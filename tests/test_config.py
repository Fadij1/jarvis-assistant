"""Unit tests for backend.config.Settings and helper validators."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.config import (
    Settings,
    get_settings,
    is_secret_configured,
    reset_settings_cache,
)


def test_is_secret_configured() -> None:
    assert not is_secret_configured(None)
    assert not is_secret_configured("")
    assert not is_secret_configured("   ")
    assert not is_secret_configured("your_groq_api_key_here")
    assert not is_secret_configured("123456789")
    assert is_secret_configured("1234567890")
    assert is_secret_configured("gsk_real_token_value")


def test_settings_parses_json_and_csv_lists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder_a = tmp_path / "ws_a"
    folder_b = tmp_path / "ws_b"
    folder_a.mkdir()
    folder_b.mkdir()

    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                f"ALLOWLISTED_FOLDERS={json.dumps([str(folder_a), str(folder_b)])}",
                "HIGH_RISK_TOOLS=send_email, delete_file , system_lock_screen",
                "GROQ_API_KEY=gsk_super_secret_key_1234",
                "TELEGRAM_ALLOWED_CHAT_ID=",
                "LOG_LEVEL=debug",
            ]
        ),
        encoding="utf-8",
    )

    settings = Settings(_env_file=env_file)
    assert settings.ALLOWLISTED_FOLDERS == [folder_a.resolve(), folder_b.resolve()]
    assert settings.HIGH_RISK_TOOLS == ["send_email", "delete_file", "system_lock_screen"]
    assert settings.TELEGRAM_ALLOWED_CHAT_ID is None
    assert settings.LOG_LEVEL == "DEBUG"
    assert not settings.telegram_enabled

    # Secret must not appear in repr() or safe_summary()
    assert "gsk_super_secret_key_1234" not in repr(settings)
    summary = settings.safe_summary()
    assert summary["groq_configured"] is True
    assert "gsk_super_secret_key_1234" not in json.dumps(summary)


def test_settings_rejects_non_list_json(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text('HIGH_RISK_TOOLS={"not": "a list"}\n', encoding="utf-8")
    with pytest.raises(ValueError):
        Settings(_env_file=env_file)


def test_validate_startup_paths_and_singleton_cache(tmp_path: Path) -> None:
    missing_dir = tmp_path / "missing_folder"
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"ALLOWLISTED_FOLDERS={json.dumps([str(missing_dir)])}\n"
        f"KOKORO_MODEL_PATH={tmp_path / 'missing.onnx'}\n",
        encoding="utf-8",
    )
    settings = Settings(_env_file=env_file)
    warnings = settings.validate_startup_paths()
    assert any("Allowlisted folder missing" in w for w in warnings)
    assert any("Kokoro model file missing" in w for w in warnings)

    reset_settings_cache()
    s1 = get_settings()
    s2 = get_settings()
    assert s1 is s2
    reset_settings_cache()
