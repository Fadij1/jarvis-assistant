"""Where this copy of JARVIS and the user's own folders are, on any laptop. Standard library only."""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _windows_folder(registry_name: str, fallback: str) -> Path:
    """The user's real Desktop or Documents folder, which OneDrive may have moved."""
    if os.name == "nt":
        import winreg

        try:
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                value = os.path.expandvars(str(winreg.QueryValueEx(key, registry_name)[0]))
            if value and "%" not in value:
                return Path(value)
        except OSError:
            pass
    return Path.home() / fallback


DESKTOP_DIR = _windows_folder("Desktop", "Desktop")
DOCUMENTS_DIR = _windows_folder("Personal", "Documents")
LOCAL_APPDATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
ROAMING_APPDATA_DIR = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")

WORKSPACE_DIR = DESKTOP_DIR / "JarvisWorkspace"
PROJECTS_DIR = DESKTOP_DIR / "Projects"
NOTES_DIR = DOCUMENTS_DIR / "JarvisNotes"
DEFAULT_ALLOWLISTED_FOLDERS = (WORKSPACE_DIR, PROJECTS_DIR, NOTES_DIR)

ANTIGRAVITY_IDE_CMD = LOCAL_APPDATA_DIR / "Programs" / "Antigravity IDE" / "bin" / "antigravity-ide.cmd"
ANTIGRAVITY_CLI_EXE = LOCAL_APPDATA_DIR / "agy" / "bin" / "agy.exe"
ANTIGRAVITY_DATA_DIR = ROAMING_APPDATA_DIR / "Antigravity IDE"


def expand_server_args(values: list[str], allowed_folders: list[Path]) -> list[str]:
    """Fill in the ${...} placeholders of mcp_servers.json."""
    expanded: list[str] = []
    for value in values:
        if value == "${ALLOWLISTED_FOLDERS}":
            # The filesystem server refuses to start if one of its folders is missing
            expanded += [folder.as_posix() for folder in allowed_folders if folder.is_dir()]
        else:
            expanded.append(value.replace("${REPO_ROOT}", REPO_ROOT.as_posix()).replace("${PYTHON}", sys.executable))
    return expanded
