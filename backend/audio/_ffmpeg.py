"""Shared FFmpeg binary resolution and subprocess helpers for audio modules."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def find_ffmpeg() -> str:
    """Locate the ffmpeg executable on PATH or Windows WinGet Links."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    if sys.platform == "win32":
        winget_link = (
            Path(os.environ.get("LOCALAPPDATA", ""))
            / "Microsoft"
            / "WinGet"
            / "Links"
            / "ffmpeg.exe"
        )
        if winget_link.is_file():
            return str(winget_link)
    raise FileNotFoundError("ffmpeg executable not found on PATH or WinGet Links.")


def run_ffmpeg(args: list[str], input_bytes: bytes) -> bytes:
    """Execute ffmpeg synchronously with piped stdin/stdout and raise on failure."""
    ffmpeg_exe = find_ffmpeg()
    cmd = [ffmpeg_exe, "-nostdin", "-hide_banner", "-loglevel", "error", *args]
    proc = subprocess.run(cmd, input=input_bytes, capture_output=True, check=False)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {err}")
    return proc.stdout
