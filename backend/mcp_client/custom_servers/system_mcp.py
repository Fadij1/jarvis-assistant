"""Custom FastMCP server for Windows 11 laptop personal-assistant controls."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ctypes
import html
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from typing import Any, Literal

import httpx
import psutil
from mcp.server.fastmcp import FastMCP

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.mcp_client.custom_servers import _input  # noqa: E402
from backend.mcp_client.custom_servers._stdio import background_tool, run_stdio_server  # noqa: E402
from backend.mcp_client.custom_servers._volume import open_speakers  # noqa: E402
from backend.paths import WORKSPACE_DIR  # noqa: E402

mcp = FastMCP("laptop-system")
_background_tool = background_tool(mcp)

# Win32 Virtual-Key Codes for media & volume control
_VK_MAP: dict[str, int] = {
    "mute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
    "next_track": 0xB0,
    "prev_track": 0xB1,
    "stop": 0xB2,
    "play_pause": 0xB3,
}
_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002

# Win32 Clipboard constants
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002

_SCREENSHOT_DIR = WORKSPACE_DIR / "screenshots"

_ALLOWLISTED_APPS: dict[str, list[str]] = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "explorer": ["explorer.exe"],
    "files": ["explorer.exe"],
    "file explorer": ["explorer.exe"],
    "terminal": ["wt.exe"],
    "windows terminal": ["wt.exe"],
    "wt": ["wt.exe"],
    "powershell": ["powershell.exe"],
    "cmd": ["cmd.exe"],
    "taskmgr": ["taskmgr.exe"],
    "task manager": ["taskmgr.exe"],
    "paint": ["mspaint.exe"],
    "snipping tool": ["snippingtool.exe"],
    "settings": ["cmd.exe", "/c", "start", "", "ms-settings:"],
    "browser": ["cmd.exe", "/c", "start", "", "https://www.google.com"],
    "edge": ["cmd.exe", "/c", "start", "", "msedge"],
    "microsoft edge": ["cmd.exe", "/c", "start", "", "msedge"],
    "chrome": ["cmd.exe", "/c", "start", "", "chrome"],
    "google chrome": ["cmd.exe", "/c", "start", "", "chrome"],
    "brave": ["cmd.exe", "/c", "start", "", "brave"],
    "spotify": ["cmd.exe", "/c", "start", "", "spotify:"],
    "whatsapp": ["cmd.exe", "/c", "start", "", "whatsapp:"],
    "discord": ["cmd.exe", "/c", "start", "", "discord:"],
    "vscode": ["code"],
    "vs code": ["code"],
    "visual studio code": ["code"],
    "code": ["code"],
}

_START_APPS_CACHE: dict[str, Any] = {"timestamp": 0.0, "apps": []}
_CACHE_TTL_SEC = 120.0
_REMINDERS_FILE = _REPO_ROOT / "backend" / "data" / "reminders.json"
_REMINDERS_LOCK = threading.Lock()


def _read_env_setting(key: str) -> str:
    """Read a setting from os.environ or fallback to the repo .env file."""
    val = os.getenv(key, "").strip()
    if val:
        return val
    env_file = _REPO_ROOT / ".env"
    if env_file.is_file():
        for raw_line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                return v.strip().strip('"').strip("'")
    return ""


def _resolve_antigravity_executable() -> list[str] | None:
    """Locate the installed Antigravity IDE executable on this Windows PC."""
    local_programs = Path(os.getenv("LOCALAPPDATA", "")) / "Programs"
    candidates: list[Path] = []
    env_bin = _read_env_setting("ANTIGRAVITY_BIN_PATH")
    if env_bin:
        env_path = Path(env_bin).expanduser()
        if env_path.is_file():
            if env_path.name.lower() == "antigravity-ide.cmd":
                gui_exe = env_path.parent.parent / "Antigravity IDE.exe"
                if gui_exe.is_file():
                    candidates.append(gui_exe)
            candidates.append(env_path)
    candidates.extend(
        [
            local_programs / "Antigravity IDE" / "Antigravity IDE.exe",
            local_programs / "Antigravity IDE" / "bin" / "antigravity-ide.cmd",
            local_programs / "Antigravity" / "Antigravity.exe",
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            if candidate.suffix.lower() in (".cmd", ".bat"):
                return ["cmd.exe", "/c", str(candidate)]
            return [str(candidate)]
    for cli_name in ("antigravity-ide", "antigravity"):
        found = shutil.which(cli_name)
        if found:
            if found.lower().endswith((".cmd", ".bat")):
                return ["cmd.exe", "/c", found]
            return [found]
    return None


def _normalize_app_token(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _discover_installed_apps(*, force_refresh: bool = False) -> list[dict[str, str]]:
    """Discover installed Windows 11 Start Menu, Store/UWP, and App Paths applications."""
    if os.name != "nt":
        return []
    now = time.monotonic()
    if not force_refresh and _START_APPS_CACHE["apps"] and (now - _START_APPS_CACHE["timestamp"]) < _CACHE_TTL_SEC:
        return list(_START_APPS_CACHE["apps"])

    discovered: list[dict[str, str]] = []
    seen_ids: set[str] = set()

    try:
        res = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if res.returncode == 0 and res.stdout.strip():
            raw = json.loads(res.stdout.strip())
            rows = [raw] if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            for item in rows:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("Name") or "").strip()
                app_id = str(item.get("AppID") or "").strip()
                if not name or not app_id or app_id in seen_ids:
                    continue
                seen_ids.add(app_id)
                discovered.append({"name": name, "target": app_id, "source": "start_apps"})
    except Exception:  # noqa: BLE001
        pass

    try:
        import winreg

        reg_subkey = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, reg_subkey) as root_key:
                    idx = 0
                    while True:
                        try:
                            sub_name = winreg.EnumKey(root_key, idx)
                            idx += 1
                        except OSError:
                            break
                        try:
                            with winreg.OpenKey(root_key, sub_name) as app_key:
                                exe_val, _ = winreg.QueryValueEx(app_key, "")
                            exe_path = str(exe_val or "").strip().strip('"')
                            if exe_path and Path(exe_path).is_file() and exe_path not in seen_ids:
                                seen_ids.add(exe_path)
                                stem = Path(sub_name).stem
                                discovered.append({"name": stem, "target": exe_path, "source": "app_paths"})
                        except OSError:
                            continue
            except OSError:
                continue
    except Exception:  # noqa: BLE001
        pass

    shortcut_roots = [
        Path(os.getenv("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path("C:/ProgramData/Microsoft/Windows/Start Menu/Programs"),
        Path.home() / "Desktop",
    ]
    for root in shortcut_roots:
        if not root.is_dir():
            continue
        try:
            iterator = root.glob("*.lnk") if root.name == "Desktop" else root.rglob("*.lnk")
            for lnk in iterator:
                lnk_str = str(lnk)
                if lnk_str in seen_ids or "uninstall" in lnk.stem.lower():
                    continue
                seen_ids.add(lnk_str)
                discovered.append({"name": lnk.stem, "target": lnk_str, "source": "start_menu_lnk"})
        except OSError:
            continue

    _START_APPS_CACHE["timestamp"] = now
    _START_APPS_CACHE["apps"] = discovered
    return discovered


def _match_installed_app(app_name: str) -> dict[str, str] | None:
    clean = re.sub(r"^(?:open|launch|start|run)\s+", "", app_name.strip(), flags=re.IGNORECASE).strip()
    if not clean or any(bad in clean for bad in ("/", "\\", "..", ";", "&", "|")):
        return None
    norm_query = _normalize_app_token(clean)
    if len(norm_query) < 2:
        return None
    apps = _discover_installed_apps()
    if not apps:
        return None

    exact: list[dict[str, str]] = []
    prefix: list[dict[str, str]] = []
    word_match: list[dict[str, str]] = []
    substring: list[dict[str, str]] = []
    query_compact = norm_query.replace(" ", "")
    for entry in apps:
        norm_name = _normalize_app_token(entry["name"])
        compact_name = norm_name.replace(" ", "")
        if not norm_name:
            continue
        if norm_name == norm_query or compact_name == query_compact:
            exact.append(entry)
        elif norm_name.startswith(norm_query + " ") or compact_name.startswith(query_compact):
            prefix.append(entry)
        elif f" {norm_query} " in f" {norm_name} ":
            word_match.append(entry)
        elif len(norm_query) >= 3 and norm_query in norm_name:
            substring.append(entry)

    source_rank = {"app_paths": 0, "start_apps": 1, "start_menu_lnk": 2}
    for bucket in (exact, prefix, word_match, substring):
        if bucket:
            bucket.sort(key=lambda e: (source_rank.get(e["source"], 9), len(e["name"])))
            return bucket[0]
    return None


_SHELL_APPS = {"terminal", "windows terminal", "wt", "powershell", "cmd"}
_CMD_METACHARS = set('&|<>^%!"')


def _resolve_open_target(raw_target: str) -> tuple[str, str | None]:
    """Accept only an existing file or folder as an app's target, never switches or commands."""
    clean = raw_target.strip().strip('"').strip()
    if not clean:
        return "", None
    try:
        resolved = Path(clean).expanduser().resolve()
        exists = resolved.exists()
    except (OSError, ValueError):
        exists = False
    if not exists:
        return "", f"'{raw_target}' is not an existing file or folder. Use system_run_command to run a command."
    return str(resolved), None


def _append_open_target(cmd: list[str], target: str) -> str | None:
    """Add `target` to `cmd`, refusing names that cmd.exe or a .cmd launcher would read as a command."""
    if not target:
        return None
    launcher = Path(cmd[0])
    uses_cmd_parser = launcher.stem.lower() == "cmd" or launcher.suffix.lower() in (".cmd", ".bat")
    if uses_cmd_parser and _CMD_METACHARS & set(target):
        return f"'{target}' has characters in its name that Windows could read as a command. Rename it first."
    cmd.append(target)
    return None


def _is_console_program(exe: str) -> bool:
    """True for programs that live in a terminal window, such as cmd and PowerShell."""
    try:
        with open(shutil.which(exe) or exe, "rb") as fh:
            header = fh.read(4096)
        pe = int.from_bytes(header[0x3C:0x40], "little")
        return header[pe : pe + 4] == b"PE\0\0" and int.from_bytes(header[pe + 92 : pe + 94], "little") == 3
    except OSError:
        return False


def _spawn_detached(cmd: list[str], cwd: str | None = None) -> subprocess.Popen[bytes]:
    runs_hidden_helper = len(cmd) > 1 and cmd[1].lower() == "/c"  # cmd.exe used only to start something else
    if os.name == "nt" and not runs_hidden_helper and _is_console_program(cmd[0]):
        # Needs a window of its own, with its input and output left connected to it
        return subprocess.Popen(cmd, cwd=cwd, stdin=None, creationflags=subprocess.CREATE_NEW_CONSOLE)
    return subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        | getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _tap_vk(vk_code: int, times: int = 1) -> None:
    """Press and release a Win32 virtual key `times` times."""
    if os.name != "nt":
        return
    user32 = ctypes.windll.user32
    for _ in range(max(1, int(times))):
        user32.keybd_event(vk_code, 0, _KEYEVENTF_EXTENDEDKEY, 0)
        user32.keybd_event(vk_code, 0, _KEYEVENTF_EXTENDEDKEY | _KEYEVENTF_KEYUP, 0)


def _setup_win32_clipboard() -> tuple[Any, Any]:
    """Configure 64-bit safe ctypes signatures for user32 and kernel32 clipboard APIs."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.restype = ctypes.c_int
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = ctypes.c_int
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = ctypes.c_int
    user32.GetClipboardData.argtypes = [ctypes.c_uint]
    user32.GetClipboardData.restype = ctypes.c_void_p
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p

    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = ctypes.c_int
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.restype = ctypes.c_void_p
    return user32, kernel32


@mcp.tool()
def system_open_app(app_name: str, target_path: str = "") -> dict[str, Any]:
    """Launch allowlisted or installed Windows 11 desktop applications (e.g. notepad, calculator, explorer, terminal, browser, edge, chrome, spotify, vscode, antigravity, settings)."""
    key = re.sub(r"^(?:open|launch|start|run)\s+", "", app_name.strip(), flags=re.IGNORECASE).strip().lower()
    clean_target = target_path.strip()

    if key in ("browser", "edge", "microsoft edge", "msedge", "chrome", "google chrome", "google_chrome"):
        browser_kind = "chrome" if "chrome" in key else "edge"
        return _open_in_browser(browser_kind, clean_target)

    clean_target, target_error = _resolve_open_target(clean_target)
    if target_error is not None:
        return {"status": "DENIED", "app_name": key, "error": target_error}

    if key in ("antigravity", "antigravity ide", "antigravity_ide", "antigravity-ide"):
        agy_cmd = _resolve_antigravity_executable()
        if agy_cmd is not None:
            cmd = list(agy_cmd)
            if clean_target:
                cmd.append("--reuse-window")
                target_error = _append_open_target(cmd, clean_target)
                if target_error is not None:
                    return {"status": "DENIED", "app_name": key, "error": target_error}
            try:
                proc = _spawn_detached(cmd)
                return {
                    "status": "SUCCESS",
                    "app_name": key,
                    "resolved_name": "Antigravity IDE",
                    "pid": proc.pid,
                    "command": cmd,
                }
            except Exception as exc:  # noqa: BLE001
                return {"status": "ERROR", "app_name": key, "error": str(exc)}

    cmd_template = _ALLOWLISTED_APPS.get(key)
    if cmd_template is not None:
        cmd = list(cmd_template)
        resolved_exe = shutil.which(cmd[0]) or cmd[0]
        cmd[0] = resolved_exe
        start_folder = str(Path.home()) if key in _SHELL_APPS else None
        if clean_target and key in _SHELL_APPS:
            # A shell would run its arguments, so it only ever gets a folder to start in
            if not Path(clean_target).is_dir():
                return {
                    "status": "DENIED",
                    "app_name": key,
                    "error": f"{key} can only be opened in a folder. Use system_run_command to run a command.",
                }
            start_folder = clean_target
        else:
            target_error = _append_open_target(cmd, clean_target)
            if target_error is not None:
                return {"status": "DENIED", "app_name": key, "error": target_error}
        try:
            proc = _spawn_detached(cmd, cwd=start_folder) if start_folder else _spawn_detached(cmd)
            return {
                "status": "SUCCESS",
                "app_name": key,
                "pid": proc.pid,
                "command": cmd,
            }
        except Exception as exc:  # noqa: BLE001
            return {"status": "ERROR", "app_name": key, "error": str(exc)}

    matched = _match_installed_app(app_name)
    if matched is None:
        _discover_installed_apps(force_refresh=True)
        matched = _match_installed_app(app_name)
    if matched is None:
        return {
            "status": "DENIED",
            "app_name": app_name,
            "allowed_apps": sorted(_ALLOWLISTED_APPS.keys()),
            "error": f"Application '{app_name}' is not in the allowlisted desktop apps or installed Windows apps.",
        }

    target = matched["target"]
    source = matched["source"]
    try:
        if source == "start_apps" and not Path(target).is_file():
            cmd = ["explorer.exe", f"shell:AppsFolder\\{target}"]
        elif target.lower().endswith(".lnk"):
            cmd = ["cmd.exe", "/c", "start", "", target]
            target_error = _append_open_target(cmd, clean_target)
        else:
            cmd = [target]
            target_error = _append_open_target(cmd, clean_target)
        if target_error is not None:
            return {"status": "DENIED", "app_name": key, "error": target_error}
        proc = _spawn_detached(cmd)
        return {
            "status": "SUCCESS",
            "app_name": key,
            "resolved_name": matched["name"],
            "source": source,
            "pid": proc.pid,
            "command": cmd,
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "app_name": key, "error": str(exc)}


@mcp.tool()
def system_list_installed_apps(query: str = "", limit: int = 40) -> dict[str, Any]:
    """List or search installed applications available on this Windows 11 laptop."""
    apps = _discover_installed_apps()
    q = _normalize_app_token(query)
    filtered = [a for a in apps if q in _normalize_app_token(a["name"])] if q else apps
    safe_limit = max(1, min(100, int(limit)))
    unique_names: list[str] = []
    seen: set[str] = set()
    for item in filtered:
        nm = item["name"]
        low = nm.lower()
        if low not in seen:
            seen.add(low)
            unique_names.append(nm)
        if len(unique_names) >= safe_limit:
            break
    return {"status": "SUCCESS", "query": query, "count": len(unique_names), "apps": unique_names}


@mcp.tool()
def system_open_path(path: str) -> dict[str, Any]:
    """Open an existing folder or file on the laptop in Windows File Explorer or its default application."""
    raw = (path or "").strip()
    if not raw:
        return {"status": "ERROR", "error": "Path must not be empty."}
    user_home = Path.home()
    friendly_map = {
        "desktop": user_home / "Desktop",
        "documents": user_home / "Documents",
        "downloads": user_home / "Downloads",
        "pictures": user_home / "Pictures",
        "projects": user_home / "Desktop" / "Projects",
        "workspace": user_home / "Desktop" / "JarvisWorkspace",
        "home": user_home,
        "jarvis": _REPO_ROOT,
        "jarvis-assistant": _REPO_ROOT,
    }
    candidate = friendly_map.get(raw.lower(), Path(raw).expanduser())
    try:
        resolved = candidate.resolve()
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "path": raw, "error": str(exc)}
    if not resolved.exists():
        return {"status": "ERROR", "path": str(resolved), "error": f"Path does not exist: {resolved}"}
    try:
        if os.name == "nt":
            os.startfile(str(resolved))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(resolved)], stdin=subprocess.DEVNULL)
        return {
            "status": "SUCCESS",
            "path": str(resolved),
            "kind": "directory" if resolved.is_dir() else "file",
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "path": str(resolved), "error": str(exc)}


@mcp.tool()
def system_open_url(url: str, browser: str = "") -> dict[str, Any]:
    """Open an http:// or https:// URL as a new tab in the running browser (Edge/Chrome or default Windows browser)."""
    clean_url = url.strip()
    if "://" not in clean_url:
        clean_url = f"https://{clean_url}"
    parsed = urllib.parse.urlparse(clean_url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return {"status": "ERROR", "url": url, "error": "Only valid http:// or https:// URLs are allowed."}

    req_browser = (browser or "").strip().lower()
    if req_browser in ("edge", "microsoft edge", "msedge", "chrome", "google chrome", "google_chrome"):
        return _open_in_browser(req_browser, clean_url)
    if _read_env_setting("EDGE_BIN_PATH") or _is_browser_running("msedge.exe"):
        return _open_in_browser("edge", clean_url)
    if _read_env_setting("CHROME_BIN_PATH") or _is_browser_running("chrome.exe"):
        return _open_in_browser("chrome", clean_url)

    opened = webbrowser.open(clean_url, new=2)
    return {"status": "SUCCESS", "url": clean_url, "opened": bool(opened)}


@mcp.tool()
def system_media_control(action: str) -> dict[str, Any]:
    """Trigger Windows media playback keys. Valid action values: play_pause, next_track, prev_track, stop, volume_up, volume_down, mute, unmute."""
    norm = action.strip().lower()
    if norm in ("mute", "unmute"):
        return system_volume_control(norm)  # the mute key only toggles, so it could turn the sound back on
    vk = _VK_MAP.get(norm)
    if vk is None:
        return {
            "status": "ERROR",
            "action": action,
            "valid_actions": sorted(_VK_MAP.keys()),
            "error": f"Unsupported media action '{action}'.",
        }
    _tap_vk(vk, times=1)
    return {"status": "SUCCESS", "action": norm}


@mcp.tool()
def system_volume_control(
    action: str = "set",
    level: int | None = None,
    step_count: int = 2,
) -> dict[str, Any]:
    """Adjust Windows master audio volume. Valid action values: set (0..100), up, down, mute, unmute."""
    norm = action.strip().lower()
    if norm not in ("set", "up", "down", "mute", "unmute"):
        return {
            "status": "ERROR",
            "action": action,
            "error": "Valid actions are: set, up, down, mute, unmute.",
        }
    try:
        with open_speakers() as speakers:
            if norm in ("mute", "unmute"):
                speakers.muted = norm == "mute"
            else:
                if norm == "set":
                    target = 50 if level is None else max(0, min(100, int(level)))
                else:
                    change = 2 * max(1, min(50, int(step_count)))
                    target = max(0, min(100, speakers.level + (change if norm == "up" else -change)))
                speakers.level = target
                if target > 0 and norm != "down":
                    speakers.muted = False
            return {"status": "SUCCESS", "action": norm, "level": speakers.level, "muted": speakers.muted}
    except OSError as exc:
        return {"status": "ERROR", "action": norm, "error": f"Couldn't reach the speakers: {exc}"}


@mcp.tool()
def system_clipboard_get() -> dict[str, Any]:
    """Read current Unicode text from the Windows clipboard."""
    if os.name != "nt":
        return {"status": "ERROR", "error": "Windows clipboard requires Windows OS."}
    user32, kernel32 = _setup_win32_clipboard()
    for _ in range(5):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.01)
    else:
        return {"status": "ERROR", "error": "Could not open Windows clipboard."}

    try:
        handle = user32.GetClipboardData(_CF_UNICODETEXT)
        if not handle:
            return {"status": "SUCCESS", "text": ""}
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return {"status": "SUCCESS", "text": ""}
        try:
            text = ctypes.wstring_at(ptr)
            return {"status": "SUCCESS", "text": text}
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


@mcp.tool()
def system_clipboard_set(text: str) -> dict[str, Any]:
    """Write Unicode text into the Windows clipboard."""
    if os.name != "nt":
        return {"status": "ERROR", "error": "Windows clipboard requires Windows OS."}
    user32, kernel32 = _setup_win32_clipboard()
    encoded = (text or "").encode("utf-16-le") + b"\x00\x00"

    for _ in range(5):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.01)
    else:
        return {"status": "ERROR", "error": "Could not open Windows clipboard."}

    try:
        user32.EmptyClipboard()
        h_mem = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(encoded))
        if not h_mem:
            return {"status": "ERROR", "error": "GlobalAlloc failed."}
        ptr = kernel32.GlobalLock(h_mem)
        if not ptr:
            kernel32.GlobalFree(h_mem)
            return {"status": "ERROR", "error": "GlobalLock failed."}
        ctypes.memmove(ptr, encoded, len(encoded))
        kernel32.GlobalUnlock(h_mem)
        if not user32.SetClipboardData(_CF_UNICODETEXT, h_mem):
            kernel32.GlobalFree(h_mem)
            return {"status": "ERROR", "error": "SetClipboardData failed."}
        return {"status": "SUCCESS", "length": len(text or "")}
    finally:
        user32.CloseClipboard()


@mcp.tool()
def system_get_stats(top_processes: int = 5) -> dict[str, Any]:
    """Return GPU usage/VRAM/temp, CPU, RAM, battery, C: disk free space, and top running processes automatically."""
    battery_raw = psutil.sensors_battery()
    battery_info: dict[str, Any] | None = None
    if battery_raw is not None:
        battery_info = {
            "percent": round(float(battery_raw.percent), 1),
            "power_plugged": bool(battery_raw.power_plugged),
            "seconds_left": int(battery_raw.secsleft) if battery_raw.secsleft > 0 else None,
        }

    vm = psutil.virtual_memory()
    disk = psutil.disk_usage("C:/")
    # Overlap CPU sampling window (0.45s) with NVML settle window so recent Whisper STT GPU burst clears.
    cpu_pct = psutil.cpu_percent(interval=0.45)

    gpu_info: dict[str, Any] | None = None
    try:
        import pynvml

        pynvml.nvmlInit()
        try:
            handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            raw_name = pynvml.nvmlDeviceGetName(handle)
            gpu_name = raw_name.decode("utf-8", errors="ignore") if isinstance(raw_name, bytes) else str(raw_name)
            mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
            rates = pynvml.nvmlDeviceGetUtilizationRates(handle)
            temp_c = int(pynvml.nvmlDeviceGetTemperature(handle, pynvml.NVML_TEMPERATURE_GPU))
            gpu_info = {
                "name": gpu_name,
                "util_percent": int(rates.gpu),
                "memory_util_percent": int(rates.memory),
                "vram_used_mb": int(mem.used) // (1024 * 1024),
                "vram_total_mb": int(mem.total) // (1024 * 1024),
                "vram_free_mb": int(mem.free) // (1024 * 1024),
                "temp_c": temp_c,
            }
        finally:
            pynvml.nvmlShutdown()
    except Exception:  # noqa: BLE001
        gpu_info = None

    procs: list[dict[str, Any]] = []
    for p in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            mem_info = p.info.get("memory_info")
            rss_mb = round(mem_info.rss / (1024 * 1024), 1) if mem_info else 0.0
            procs.append(
                {
                    "pid": p.info.get("pid"),
                    "name": p.info.get("name") or "unknown",
                    "memory_mb": rss_mb,
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    top_n = max(1, min(15, int(top_processes)))
    procs.sort(key=lambda item: item["memory_mb"], reverse=True)

    return {
        "status": "SUCCESS",
        "gpu": gpu_info,
        "battery": battery_info,
        "cpu": {
            "percent": round(float(cpu_pct), 1),
            "logical_cores": psutil.cpu_count(logical=True),
        },
        "ram": {
            "total_gb": round(vm.total / (1024**3), 2),
            "used_gb": round(vm.used / (1024**3), 2),
            "available_gb": round(vm.available / (1024**3), 2),
            "percent": round(float(vm.percent), 1),
        },
        "disk_c": {
            "total_gb": round(disk.total / (1024**3), 2),
            "used_gb": round(disk.used / (1024**3), 2),
            "free_gb": round(disk.free / (1024**3), 2),
            "percent": round(float(disk.percent), 1),
        },
        "top_processes": procs[:top_n],
    }


@mcp.tool()
def system_get_active_window() -> dict[str, Any]:
    """Return the currently focused Windows 11 foreground window title, PID, and process name."""
    if os.name != "nt":
        return {"status": "ERROR", "error": "Active window detection requires Windows OS."}
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return {"status": "SUCCESS", "window_title": "", "pid": None, "process_name": None}

    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)

    pid = ctypes.c_ulong(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proc_name: str | None = None
    exe_path: str | None = None
    if pid.value:
        try:
            proc = psutil.Process(int(pid.value))
            proc_name = proc.name()
            exe_path = proc.exe()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    return {
        "status": "SUCCESS",
        "window_title": buf.value,
        "pid": int(pid.value) if pid.value else None,
        "process_name": proc_name,
        "exe_path": exe_path,
    }


_DPI_AWARE_SET = False


def _ensure_dpi_awareness() -> None:
    """Enable per-monitor DPI awareness once so desktop captures cover full native screen pixels."""
    global _DPI_AWARE_SET
    if _DPI_AWARE_SET or os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        _DPI_AWARE_SET = True
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.user32.SetProcessDPIAware()
            _DPI_AWARE_SET = True
        except Exception:  # noqa: BLE001
            pass


@mcp.tool()
def system_take_screenshot(filename: str = "") -> dict[str, Any]:
    """Capture a fresh PNG screenshot of the primary screen into the JarvisWorkspace/screenshots folder on the Desktop."""
    _SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", filename.strip()).strip("_")
    if not safe_name:
        safe_name = f"screenshot_{int(time.time() * 1000)}"
    out_path = (_SCREENSHOT_DIR / f"{safe_name}.png").resolve()

    # Fast in-process DPI-aware capture (~0.06s on desktop); falls back to PowerShell if unavailable.
    try:
        from PIL import ImageGrab

        _ensure_dpi_awareness()
        grabbed = ImageGrab.grab()
        grabbed.save(str(out_path), format="PNG", compress_level=3)
        w, h = grabbed.size
        return {
            "status": "SUCCESS",
            "path": str(out_path),
            "resolution": f"{w}x{h}",
            "size_bytes": out_path.stat().st_size,
        }
    except Exception:  # noqa: BLE001
        pass

    ps_script = (
        "Add-Type -TypeDefinition 'using System.Runtime.InteropServices; "
        "public class DpiFix { [DllImport(\"user32.dll\")] public static extern bool SetProcessDPIAware(); }'; "
        "[void][DpiFix]::SetProcessDPIAware(); "
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
        "$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
        "$bmp = New-Object System.Drawing.Bitmap($b.Width, $b.Height); "
        "$g = [System.Drawing.Graphics]::FromImage($bmp); "
        "$g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size); "
        f"$bmp.Save('{str(out_path)}', [System.Drawing.Imaging.ImageFormat]::Png); "
        "$g.Dispose(); $bmp.Dispose(); "
        'Write-Output "$($b.Width)x$($b.Height)"'
    )
    res = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_script],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if res.returncode != 0 or not out_path.is_file():
        return {
            "status": "ERROR",
            "error": (res.stderr or res.stdout or "Screenshot failed").strip(),
        }
    return {
        "status": "SUCCESS",
        "path": str(out_path),
        "resolution": res.stdout.strip(),
        "size_bytes": out_path.stat().st_size,
    }


@mcp.tool()
def system_notify(title: str, message: str) -> dict[str, Any]:
    """Display a native Windows 11 notification balloon/toast."""
    clean_title = (title or "J.A.R.V.I.S.").replace("'", "''")[:64]
    clean_msg = (message or "").replace("'", "''")[:240]
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
        "$n = New-Object System.Windows.Forms.NotifyIcon; "
        "$n.Icon = [System.Drawing.SystemIcons]::Information; "
        "$n.BalloonTipTitle = '" + clean_title + "'; "
        "$n.BalloonTipText = '" + clean_msg + "'; "
        "$n.Visible = $true; "
        "$n.ShowBalloonTip(4000); "
        "Start-Sleep -Milliseconds 300; "
        "$n.Dispose()"
    )
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
    )
    return {"status": "SUCCESS", "title": title, "message": message}


_DDG_RESULT_RE = re.compile(
    r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>.*?'
    r'<a[^>]+class="result__snippet"[^>]*>(.*?)</a>',
    flags=re.DOTALL | re.IGNORECASE,
)


def _strip_html(raw: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", raw)).strip()


@mcp.tool()
async def system_web_search(query: str, max_results: int = 5) -> dict[str, Any]:
    """Perform a quick web search via DuckDuckGo and return top titles, URLs, and snippets."""
    q = query.strip()
    if not q:
        return {"status": "ERROR", "error": "Query must not be empty."}
    limit = max(1, min(10, int(max_results)))
    results: list[dict[str, str]] = []

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
    }
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True, headers=headers) as client:
            resp = await client.post("https://html.duckduckgo.com/html/", data={"q": q})
            if resp.status_code == 200:
                for match in _DDG_RESULT_RE.finditer(resp.text):
                    raw_href, raw_title, raw_snippet = match.groups()
                    results.append(
                        {
                            "title": _strip_html(raw_title),
                            "url": html.unescape(raw_href),
                            "snippet": _strip_html(raw_snippet),
                        }
                    )
                    if len(results) >= limit:
                        break
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "query": q, "error": str(exc)}

    return {"status": "SUCCESS", "query": q, "results": results}


@mcp.tool()
def system_lock_screen() -> dict[str, Any]:
    """Lock the Windows 11 workstation screen (high-risk tool gated by PreExecutionSafetyGate)."""
    if os.name != "nt":
        return {"status": "ERROR", "error": "LockWorkStation requires Windows OS."}
    ok = bool(ctypes.windll.user32.LockWorkStation())
    return {"status": "SUCCESS" if ok else "ERROR", "locked": ok}


@_background_tool
def system_run_command(
    command: str,
    cwd: str = "",
    timeout_sec: int = 30,
) -> dict[str, Any]:
    """Execute a PowerShell command on the laptop (high-risk tool gated by PreExecutionSafetyGate)."""
    cmd_text = command.strip()
    if not cmd_text:
        return {"status": "ERROR", "error": "Command must not be empty."}
    safe_timeout = max(1, min(60, int(timeout_sec)))
    run_cwd = str(Path(cwd).expanduser().resolve()) if cwd.strip() else None

    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd_text],
            cwd=run_cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=safe_timeout,
            check=False,
        )
        return {
            "status": "SUCCESS" if completed.returncode == 0 else "ERROR",
            "exit_code": completed.returncode,
            "stdout": (completed.stdout or "")[:8000].strip(),
            "stderr": (completed.stderr or "")[:4000].strip(),
        }
    except subprocess.TimeoutExpired:
        return {"status": "ERROR", "error": f"Command timed out after {safe_timeout}s."}
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "error": str(exc)}


def _encode_image_for_vision(img_path: Path, max_dim: int = 1280) -> tuple[bytes, str]:
    """Compress and resize a screenshot to JPEG (max 1280px) for fast multimodal vision inference."""
    try:
        from PIL import Image

        with Image.open(img_path) as im:
            rgb = im.convert("RGB")
            if max(rgb.size) > max_dim:
                rgb.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            buf = BytesIO()
            rgb.save(buf, format="JPEG", quality=82, optimize=True)
            return buf.getvalue(), "image/jpeg"
    except Exception:  # noqa: BLE001
        return img_path.read_bytes(), "image/png"


def _analyze_image_with_vision(
    img_bytes: bytes,
    prompt_text: str,
    mime_type: str = "image/png",
) -> tuple[str | None, str | None]:
    """Analyze a screenshot using Gemini or OpenRouter multimodal vision."""
    gemini_key = _read_env_setting("GEMINI_API_KEY")
    if gemini_key and "your_" not in gemini_key.lower():
        try:
            from google import genai
            from google.genai import types

            flash_model = _read_env_setting("GEMINI_FLASH_MODEL") or "gemini-2.5-flash"
            pro_model = _read_env_setting("GEMINI_PRO_MODEL") or "gemini-2.5-pro"
            client = genai.Client(api_key=gemini_key)
            for model_name in list(dict.fromkeys([flash_model, pro_model, "gemini-2.5-flash"])):
                try:
                    resp = client.models.generate_content(
                        model=model_name,
                        contents=[
                            types.Part.from_bytes(data=img_bytes, mime_type=mime_type),
                            prompt_text,
                        ],
                    )
                    txt = (getattr(resp, "text", None) or "").strip()
                    if txt:
                        return txt, model_name
                except Exception:  # noqa: BLE001
                    continue
        except Exception:  # noqa: BLE001
            pass

    openrouter_key = _read_env_setting("OPENROUTER_API_KEY")
    if openrouter_key and "your_" not in openrouter_key.lower():
        try:
            from openai import OpenAI

            base_url = _read_env_setting("OPENROUTER_BASE_URL") or "https://openrouter.ai/api/v1"
            or_model = _read_env_setting("OPENROUTER_MODEL") or "google/gemini-2.5-flash"
            b64_img = base64.b64encode(img_bytes).decode("ascii")
            cli = OpenAI(api_key=openrouter_key, base_url=base_url, timeout=15.0)
            for mod in list(dict.fromkeys([or_model, "google/gemini-2.5-flash"])):
                try:
                    resp = cli.chat.completions.create(
                        model=mod,
                        messages=[
                            {
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": prompt_text},
                                    {
                                        "type": "image_url",
                                        "image_url": {"url": f"data:{mime_type};base64,{b64_img}"},
                                    },
                                ],
                            }
                        ],
                        temperature=0.1,
                        max_tokens=450,
                    )
                    txt = (resp.choices[0].message.content or "").strip()
                    if txt:
                        return txt, f"openrouter:{mod}"
                except Exception:  # noqa: BLE001
                    continue
        except Exception:  # noqa: BLE001
            pass

    return None, None


@_background_tool
def system_analyze_screen(
    question: str = "Describe what is currently on the screen and summarize key info or errors.",
) -> dict[str, Any]:
    """Capture a fresh primary laptop display screenshot and analyze its current visual content."""
    cap = system_take_screenshot(f"jarvis_screen_{int(time.time() * 1000)}")
    if cap.get("status") != "SUCCESS":
        return cap

    img_bytes, mime_type = _encode_image_for_vision(Path(cap["path"]))
    active_win = system_get_active_window()
    win_title = str(active_win.get("window_title") or "").strip()
    proc_name = str(active_win.get("process_name") or "").strip()
    win_ctx = f"\nActive foreground window: {win_title} ({proc_name or 'unknown'})." if win_title else ""
    prompt_text = f"{(question or 'Summarize what is on screen right now.').strip()}{win_ctx}"
    analysis, model_name = _analyze_image_with_vision(img_bytes, prompt_text, mime_type=mime_type)
    if analysis:
        return {
            "status": "SUCCESS",
            "model": model_name,
            "screenshot_path": cap["path"],
            "captured_at": time.time(),
            "active_window": win_title or None,
            "analysis": analysis,
        }
    return {
        "status": "ERROR",
        "screenshot_path": cap["path"],
        "error": "Screen vision failed or neither GEMINI_API_KEY nor OPENROUTER_API_KEY is configured.",
    }


def _enumerate_top_windows() -> list[dict[str, Any]]:
    if os.name != "nt":
        return []
    user32 = ctypes.windll.user32
    windows: list[dict[str, Any]] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _enum_cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title or title in ("Program Manager", "Windows Input Experience"):
            return True
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        if pid.value:
            try:
                proc_name = psutil.Process(int(pid.value)).name()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        windows.append(
            {
                "hwnd": int(hwnd),
                "title": title,
                "pid": int(pid.value) if pid.value else None,
                "process_name": proc_name,
            }
        )
        return True

    user32.EnumWindows(_enum_cb, 0)
    return windows


_APP_NICKNAMES = {
    "files": "file explorer",
    "vs code": "visual studio code",
    "vscode": "visual studio code",
    "browser": "microsoft edge",
    "task manager": "taskmgr",
}
_WINDOW_FILLER_RE = re.compile(r"\b(?:the|my|app|application|window|program)\b")


def _find_matching_window(window_query: str, *, skip_hud: bool = False) -> dict[str, Any] | None:
    """Find the window the user means. "Chrome" is Chrome itself, not a page or file that mentions it."""
    raw = (window_query or "").strip().lower()
    query = _normalize_app_token(_WINDOW_FILLER_RE.sub(" ", raw).removesuffix(".exe"))
    if not query:
        query = _normalize_app_token(raw)
    if not raw:
        return None
    query = _APP_NICKNAMES.get(query, query)
    words = set(query.split())
    app_names = {_normalize_app_token(n) for n in _KNOWN_APP_NAMES.values()}
    app_names |= {_normalize_app_token(Path(n).stem) for n in _KNOWN_APP_NAMES}
    names_an_app = bool(words) and any(words <= set(name.split()) for name in app_names)

    def _rank(window: dict[str, Any]) -> int | None:
        process = (window["process_name"] or "").lower()
        title = window["title"].lower()
        plain_title = _normalize_app_token(title)
        names = {_normalize_app_token(Path(process).stem), _normalize_app_token(_KNOWN_APP_NAMES.get(process, ""))}
        if process == "applicationframehost.exe":
            names = {plain_title}  # Store apps such as Calculator share this one process
        if query and query in names:
            return 0
        if words and any(words <= set(name.split()) for name in names):
            return 1
        if names_an_app:
            return None
        if query and query == plain_title:
            return 2
        if words and words <= set(_normalize_app_token(title.rsplit(" - ", 1)[-1]).split()):
            return 3
        return 4 if raw in title or (query and query in plain_title) else None

    ranked = [(rank, window) for window in _enumerate_top_windows() if (rank := _rank(window)) is not None]
    if skip_hud:
        ranked = [pair for pair in ranked if not _is_hud(pair[1])]
    return min(ranked, key=lambda pair: pair[0])[1] if ranked else None


def _is_hud(window: dict[str, Any]) -> bool:
    """JARVIS's own window, in the desktop app or in a browser."""
    return str(window.get("title") or "").startswith("J.A.R.V.I.S.")


def _front_window() -> dict[str, Any]:
    info = system_get_active_window()
    return {
        "hwnd": _input.foreground_window(),
        "title": str(info.get("window_title") or ""),
        "process_name": str(info.get("process_name") or ""),
    }


def find_input_target(window_query: str = "") -> dict[str, Any] | None:
    """The window that typing or clicking is meant for: the named one, else the one in front, never the HUD."""
    if window_query.strip():
        return _find_matching_window(window_query, skip_hud=True)
    front = _front_window()
    if front["hwnd"] and not _is_hud(front):
        return front
    # The user is looking at the HUD, so they mean the window behind it. Windows are listed front to back.
    return next((w for w in _enumerate_top_windows() if not _is_hud(w) and _input.accepts_input(int(w["hwnd"]))), None)


def find_mouse_target(x: int | None = None, y: int | None = None) -> dict[str, Any] | None:
    """The window under a point, or under the cursor."""
    point = _input.cursor_position() if x is None or y is None or (x, y) == (-1, -1) else (int(x), int(y))
    hwnd = _input.window_at(*point)
    window = next((w for w in _enumerate_top_windows() if int(w["hwnd"]) == hwnd), None)
    return find_input_target() if window is not None and _is_hud(window) else window


def _focus_input_target(window_query: str = "", wait_seconds: float = 4.0) -> tuple[dict[str, Any] | None, str]:
    """Bring that window to the front. Returns (window, "") or (None, why not)."""
    deadline = time.monotonic() + (max(0.0, wait_seconds) if window_query.strip() else 0.0)
    target = find_input_target(window_query)
    while target is None and time.monotonic() < deadline:  # an app that was just opened needs a moment
        time.sleep(0.25)
        target = find_input_target(window_query)
    if target is None:
        return None, f"No open window matches '{window_query}'." if window_query.strip() else "No window is open."
    if not _input.bring_to_front(int(target["hwnd"])):
        return None, f"Windows didn't let '{target['title']}' come to the front, so nothing was typed or clicked."
    return target, ""


@contextlib.contextmanager
def _hud_out_of_the_way() -> Iterator[None]:
    """The desktop HUD stays on top of everything, so step aside for a moment to reach what's behind it."""
    covering = [
        int(w["hwnd"])
        for w in _enumerate_top_windows()
        if _is_hud(w) and _input.is_always_on_top(int(w["hwnd"])) and _input.is_in_view(int(w["hwnd"]))
    ]
    for hwnd in covering:
        _input.minimize_quietly(hwnd)
    if covering:
        time.sleep(0.35)
    try:
        yield
    finally:
        if covering:
            time.sleep(0.15)
        for hwnd in covering:
            _input.unminimize_quietly(hwnd)


_KNOWN_APP_NAMES: dict[str, str] = {
    "whatsapp.root.exe": "WhatsApp",
    "whatsapp.exe": "WhatsApp",
    "msedge.exe": "Microsoft Edge",
    "chrome.exe": "Google Chrome",
    "brave.exe": "Brave",
    "firefox.exe": "Firefox",
    "antigravity ide.exe": "Antigravity IDE",
    "antigravity.exe": "Antigravity IDE",
    "code.exe": "Visual Studio Code",
    "explorer.exe": "File Explorer",
    "windowsterminal.exe": "Windows Terminal",
    "wt.exe": "Windows Terminal",
    "spotify.exe": "Spotify",
    "discord.exe": "Discord",
    "telegram.exe": "Telegram",
    "slack.exe": "Slack",
    "ms-teams.exe": "Microsoft Teams",
    "teams.exe": "Microsoft Teams",
    "notepad.exe": "Notepad",
    "calculatorapp.exe": "Calculator",
    "calc.exe": "Calculator",
    "mspaint.exe": "Paint",
    "snippingtool.exe": "Snipping Tool",
    "taskmgr.exe": "Task Manager",
    "powershell.exe": "PowerShell",
    "pwsh.exe": "PowerShell",
    "cmd.exe": "Command Prompt",
    "winword.exe": "Microsoft Word",
    "excel.exe": "Microsoft Excel",
    "powerpnt.exe": "Microsoft PowerPoint",
    "olk.exe": "Microsoft Outlook",
    "outlook.exe": "Microsoft Outlook",
    "obs64.exe": "OBS Studio",
    "vlc.exe": "VLC Media Player",
    "steam.exe": "Steam",
    "jarvis_hud.exe": "J.A.R.V.I.S. HUD",
}

_ALLOWED_WINDOWS_USER_PROCS: set[str] = {
    "explorer.exe",
    "notepad.exe",
    "calc.exe",
    "calculatorapp.exe",
    "mspaint.exe",
    "snippingtool.exe",
    "taskmgr.exe",
    "wt.exe",
    "windowsterminal.exe",
    "cmd.exe",
    "powershell.exe",
}

_SYSTEM_NOISE_PROCS: set[str] = {
    "system",
    "system idle process",
    "registry",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "services.exe",
    "lsass.exe",
    "svchost.exe",
    "fontdrvhost.exe",
    "dwm.exe",
    "winlogon.exe",
    "memcompression",
    "sihost.exe",
    "taskhostw.exe",
    "ctfmon.exe",
    "conhost.exe",
    "dllhost.exe",
    "rundll32.exe",
    "runtimebroker.exe",
    "applicationframehost.exe",
    "searchhost.exe",
    "searchindexer.exe",
    "startmenuexperiencehost.exe",
    "shellexperiencehost.exe",
    "textinputhost.exe",
    "systemsettings.exe",
    "lockapp.exe",
    "smartscreen.exe",
    "securityhealthservice.exe",
    "securityhealthsystray.exe",
    "msmpeng.exe",
    "nissrv.exe",
    "msedgewebview2.exe",
    "crashpad_handler.exe",
    "audiodg.exe",
    "spoolsv.exe",
    "wudfhost.exe",
    "aggregatorhost.exe",
    "crossdeviceresume.exe",
    "phoneexperiencehost.exe",
    "widgetservice.exe",
    "widgets.exe",
    "yourphone.exe",
    "backgroundtaskhost.exe",
    "wmiprvse.exe",
    "compattelrunner.exe",
    "musnotification.exe",
    "onedrive.exe",
    "python.exe",
    "pythonw.exe",
    "node.exe",
    "pyrefly.exe",
    "agy.exe",
    "uv.exe",
}


def _parse_windowsapps_display_name(exe_path: str) -> str:
    """Extract a human-friendly app name from a WindowsApps Store package path."""
    if not exe_path:
        return ""
    norm = exe_path.replace("\\", "/")
    m = re.search(r"/WindowsApps/([^/]+)/", norm, flags=re.IGNORECASE)
    if not m:
        return ""
    pkg_folder = m.group(1)
    pkg_id = pkg_folder.split("_", 1)[0]
    short = pkg_id.split(".")[-1] if "." in pkg_id else pkg_id
    short = re.sub(r"(Desktop|App|UWP|WinUI)$", "", short, flags=re.IGNORECASE) or short
    if short.lower() == "whatsapp":
        return "WhatsApp"
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", short).strip()
    return spaced or short


def _resolve_friendly_app_name(
    proc_name: str,
    exe_path: str,
    window_titles: list[str],
    installed_stem_map: dict[str, str],
) -> str:
    low_proc = proc_name.lower()
    if low_proc in _KNOWN_APP_NAMES:
        return _KNOWN_APP_NAMES[low_proc]
    stem = Path(proc_name).stem
    if stem.lower() in installed_stem_map:
        return installed_stem_map[stem.lower()]
    store_name = _parse_windowsapps_display_name(exe_path)
    if store_name:
        return store_name
    if window_titles:
        title = window_titles[0]
        if " - " in title:
            return title.rsplit(" - ", 1)[-1].strip() or title
        return title
    return stem.replace(".Root", "").replace("_", " ").strip() or proc_name


_BACKGROUND_DAEMON_RE = re.compile(
    r"(?:service|subagent|telemetry|crashpad|updater|helper|daemon|broker|provider|widget|"
    r"container|defender|supportassist|techhub|clicktorun|usocore|mc-.*-host|sqlservr|sqlwriter|"
    r"pg_ctl|postgres|wslservice|armsvc|uihost|overlay)",
    flags=re.IGNORECASE,
)


def _is_system_service_user(username: str) -> bool:
    low = (username or "").strip().lower()
    if not low:
        return False
    return low.startswith(("nt authority\\", "nt service\\", "window manager\\", "font driver host\\"))


@mcp.tool()
def system_list_running_apps(include_background: bool = True) -> dict[str, Any]:
    """List currently running user applications on Windows 11 (including open windows, UWP/Store apps like WhatsApp, and tray/minimized apps), deduplicated and filtered of OS noise."""
    windows = _enumerate_top_windows()
    win_by_pid: dict[int, list[str]] = {}
    win_by_proc: dict[str, list[str]] = {}
    appframe_titles: list[str] = []

    for w in windows:
        title = str(w.get("title") or "").strip()
        pname = str(w.get("process_name") or "").strip()
        pid = w.get("pid")
        if not title:
            continue
        if pname.lower() == "applicationframehost.exe":
            appframe_titles.append(title)
            continue
        if isinstance(pid, int):
            win_by_pid.setdefault(pid, []).append(title)
        if pname:
            win_by_proc.setdefault(pname.lower(), []).append(title)

    installed_stem_map: dict[str, str] = {}
    for entry in _START_APPS_CACHE.get("apps") or []:
        if not isinstance(entry, dict):
            continue
        nm = str(entry.get("name") or "").strip()
        tgt = str(entry.get("target") or "").strip()
        if nm and tgt.lower().endswith(".exe"):
            installed_stem_map.setdefault(Path(tgt).stem.lower(), nm)

    grouped: dict[str, dict[str, Any]] = {}
    for proc in psutil.process_iter(["pid", "name", "exe", "memory_info", "username"]):
        try:
            pid = proc.info.get("pid")
            pname = str(proc.info.get("name") or "").strip()
            exe_path = str(proc.info.get("exe") or "").strip()
            username = str(proc.info.get("username") or "").strip()
            mem_info = proc.info.get("memory_info")
            rss_mb = (mem_info.rss / (1024 * 1024)) if mem_info else 0.0
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

        if not pname:
            continue
        low_proc = pname.lower()
        pid_titles = win_by_pid.get(int(pid), []) if isinstance(pid, int) else []
        proc_titles = pid_titles or win_by_proc.get(low_proc, [])
        has_window = bool(proc_titles)

        if low_proc in _SYSTEM_NOISE_PROCS and not has_window:
            continue

        if not has_window and low_proc not in _KNOWN_APP_NAMES:
            if _is_system_service_user(username):
                continue
            if _BACKGROUND_DAEMON_RE.search(pname) or _BACKGROUND_DAEMON_RE.search(exe_path):
                continue

        exe_low = exe_path.replace("/", "\\").lower()
        is_windows_internal = any(
            seg in exe_low
            for seg in (
                "\\windows\\system32\\",
                "\\windows\\syswow64\\",
                "\\windows\\systemapps\\",
                "\\windows\\winsxs\\",
                "\\microsoft\\edgewebview\\",
                "\\windows\\immersivecontrolpanel\\",
                "\\programdata\\",
            )
        )
        if is_windows_internal and low_proc not in _ALLOWED_WINDOWS_USER_PROCS and not has_window:
            continue

        if not exe_path and low_proc not in _KNOWN_APP_NAMES and not has_window:
            continue

        # Skip helper/background-only processes when user requested only windowed apps
        if not include_background and not has_window:
            continue

        friendly = _resolve_friendly_app_name(pname, exe_path, proc_titles, installed_stem_map)
        group_key = friendly.lower()
        bucket = grouped.get(group_key)
        if bucket is None:
            bucket = {
                "name": friendly,
                "process_name": pname,
                "has_visible_window": has_window,
                "window_titles": [],
                "process_count": 0,
                "memory_mb": 0.0,
                "exe_path": exe_path or None,
            }
            grouped[group_key] = bucket

        bucket["process_count"] += 1
        bucket["memory_mb"] = round(bucket["memory_mb"] + rss_mb, 1)
        if has_window:
            bucket["has_visible_window"] = True
            for t in proc_titles:
                if t not in bucket["window_titles"] and len(bucket["window_titles"]) < 5:
                    bucket["window_titles"].append(t)
        if not bucket["exe_path"] and exe_path:
            bucket["exe_path"] = exe_path

    # Attach UWP titles hosted inside ApplicationFrameHost.exe when matching a running app
    for af_title in appframe_titles:
        af_low = af_title.lower()
        matched_bucket = next(
            (b for k, b in grouped.items() if k in af_low or af_low in k),
            None,
        )
        if matched_bucket is not None:
            matched_bucket["has_visible_window"] = True
            if af_title not in matched_bucket["window_titles"]:
                matched_bucket["window_titles"].append(af_title)
        else:
            grouped.setdefault(
                af_low,
                {
                    "name": af_title,
                    "process_name": "ApplicationFrameHost.exe",
                    "has_visible_window": True,
                    "window_titles": [af_title],
                    "process_count": 1,
                    "memory_mb": 0.0,
                    "exe_path": None,
                },
            )

    apps_list = sorted(
        grouped.values(),
        key=lambda a: (not a["has_visible_window"], -float(a["memory_mb"]), a["name"].lower()),
    )
    visible_names = [a["name"] for a in apps_list if a["has_visible_window"]]
    background_names = [a["name"] for a in apps_list if not a["has_visible_window"]]
    return {
        "status": "SUCCESS",
        "count": len(apps_list),
        "visible_app_names": visible_names,
        "background_app_names": background_names,
        "apps": apps_list[:50],
    }


@mcp.tool()
def system_list_windows(limit: int = 25) -> dict[str, Any]:
    """List currently open visible windows on the Windows 11 desktop."""
    if os.name != "nt":
        return {"status": "ERROR", "error": "Window enumeration requires Windows OS."}
    windows = _enumerate_top_windows()[: max(1, min(60, int(limit)))]
    return {"status": "SUCCESS", "count": len(windows), "windows": windows}


@mcp.tool()
def system_window_action(action: str, window_query: str = "") -> dict[str, Any]:
    """Manage desktop windows. Valid actions: focus, minimize, maximize, restore, snap_left, snap_right, minimize_all."""
    if os.name != "nt":
        return {"status": "ERROR", "error": "Window management requires Windows OS."}
    act = (action or "").strip().lower()
    user32 = ctypes.windll.user32

    if act == "minimize_all":
        user32.keybd_event(0x5B, 0, 0, 0)
        user32.keybd_event(0x4D, 0, 0, 0)
        user32.keybd_event(0x4D, 0, _KEYEVENTF_KEYUP, 0)
        user32.keybd_event(0x5B, 0, _KEYEVENTF_KEYUP, 0)
        return {"status": "SUCCESS", "action": "minimize_all"}

    match = _find_matching_window(window_query)
    if match is None:
        return {
            "status": "ERROR",
            "action": act,
            "window_query": window_query,
            "error": f"No open window matched '{window_query}'.",
        }

    hwnd = int(match["hwnd"])
    if act == "focus":
        if not _input.bring_to_front(hwnd):
            return {"status": "ERROR", "action": act, "error": f"Windows didn't let '{match['title']}' come to the front."}
    elif act == "minimize":
        user32.ShowWindow(hwnd, 6)
    elif act == "maximize":
        user32.ShowWindow(hwnd, 3)
        user32.SetForegroundWindow(hwnd)
    elif act == "restore":
        user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
    elif act in ("snap_left", "snap_right"):
        class _RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        work_area = _RECT()
        user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work_area), 0)
        w_total = work_area.right - work_area.left
        h_total = work_area.bottom - work_area.top
        half_w = w_total // 2
        x = work_area.left if act == "snap_left" else work_area.left + half_w
        user32.ShowWindow(hwnd, 9)
        user32.MoveWindow(hwnd, x, work_area.top, half_w, h_total, True)
        user32.SetForegroundWindow(hwnd)
    else:
        return {
            "status": "ERROR",
            "action": act,
            "error": "Supported actions: focus, minimize, maximize, restore, snap_left, snap_right, minimize_all.",
        }

    return {"status": "SUCCESS", "action": act, "window": match["title"], "process": match["process_name"]}


@mcp.tool()
def system_close_app(window_or_app_query: str) -> dict[str, Any]:
    """Close an open desktop application window cleanly via WM_CLOSE."""
    if os.name != "nt":
        return {"status": "ERROR", "error": "Closing windows requires Windows OS."}
    match = _find_matching_window(window_or_app_query)
    if match is None:
        return {"status": "ERROR", "error": f"No open window matched '{window_or_app_query}'."}
    ctypes.windll.user32.PostMessageW(int(match["hwnd"]), 0x0010, 0, 0)
    return {"status": "SUCCESS", "closed_window": match["title"], "process": match["process_name"]}


def _load_reminders() -> list[dict[str, Any]]:
    if not _REMINDERS_FILE.is_file():
        return []
    try:
        data = json.loads(_REMINDERS_FILE.read_text(encoding="utf-8"))
        return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []
    except Exception:  # noqa: BLE001
        return []


def _save_reminders(items: list[dict[str, Any]]) -> None:
    _REMINDERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    _REMINDERS_FILE.write_text(json.dumps(items, indent=2), encoding="utf-8")


@mcp.tool()
def system_set_reminder(
    message: str,
    minutes_from_now: float = 0.0,
    at_time: str = "",
) -> dict[str, Any]:
    """Set a timed reminder or countdown alert (e.g. minutes_from_now=10 or at_time='14:30')."""
    msg = (message or "").strip()
    if not msg:
        return {"status": "ERROR", "error": "Reminder message must not be empty."}
    import datetime as dt

    now_ts = time.time()
    due_ts: float | None = None
    if minutes_from_now and float(minutes_from_now) > 0:
        due_ts = now_ts + float(minutes_from_now) * 60.0
    elif at_time.strip():
        clean_t = at_time.strip()
        for fmt in ("%H:%M", "%I:%M %p", "%I:%M%p"):
            try:
                parsed_t = dt.datetime.strptime(clean_t.upper(), fmt).time()
                now_dt = dt.datetime.now()
                target_dt = dt.datetime.combine(now_dt.date(), parsed_t)
                if target_dt <= now_dt:
                    target_dt += dt.timedelta(days=1)
                due_ts = target_dt.timestamp()
                break
            except ValueError:
                continue
    if due_ts is None:
        return {"status": "ERROR", "error": "Provide positive minutes_from_now or valid at_time (e.g. '14:30')."}

    reminder_id = f"rem_{int(now_ts * 1000) % 1000000}"
    due_str = dt.datetime.fromtimestamp(due_ts).strftime("%Y-%m-%d %I:%M %p")
    entry = {
        "id": reminder_id,
        "message": msg,
        "created_at": now_ts,
        "due_at": due_ts,
        "due_local": due_str,
        "triggered": False,
    }
    with _REMINDERS_LOCK:
        items = _load_reminders()
        items.append(entry)
        _save_reminders(items[-50:])
    return {"status": "SUCCESS", "reminder": entry}


@mcp.tool()
def system_list_reminders() -> dict[str, Any]:
    """List all active and recently triggered reminders/timers."""
    with _REMINDERS_LOCK:
        items = _load_reminders()
    pending = [r for r in items if not r.get("triggered")]
    return {"status": "SUCCESS", "pending_count": len(pending), "pending": pending, "total": len(items)}


@mcp.tool()
def system_clear_reminders() -> dict[str, Any]:
    """Clear all saved reminders and timers."""
    with _REMINDERS_LOCK:
        _save_reminders([])
    return {"status": "SUCCESS", "cleared": True}


@mcp.tool()
async def system_get_weather(location: str = "") -> dict[str, Any]:
    """Fetch current local weather conditions and forecast using wttr.in."""
    loc = urllib.parse.quote((location or "").strip())
    url = f"https://wttr.in/{loc}?format=j1" if loc else "https://wttr.in/?format=j1"
    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
            resp = await client.get(url, headers={"User-Agent": "curl/8.0"})
            resp.raise_for_status()
            data = resp.json()
        cur = (data.get("current_condition") or [{}])[0]
        area = (data.get("nearest_area") or [{}])[0]
        area_name = ((area.get("areaName") or [{}])[0]).get("value") or location or "Local"
        country = ((area.get("country") or [{}])[0]).get("value") or ""
        desc = ((cur.get("weatherDesc") or [{}])[0]).get("value") or ""
        return {
            "status": "SUCCESS",
            "location": f"{area_name}, {country}".strip(", "),
            "temp_c": cur.get("temp_C"),
            "feels_like_c": cur.get("FeelsLikeC"),
            "condition": desc,
            "humidity_percent": cur.get("humidity"),
            "wind_kmph": cur.get("windspeedKmph"),
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "location": location or "Local", "error": str(exc)}


# Both stay well inside the time limits these tools get in mcp_client/manager.py
_INDEX_BUDGET_SEC = 420.0
_FIRST_SEARCH_INDEX_BUDGET_SEC = 150.0


@_background_tool
def knowledge_index_folder(folder_path: str = "") -> dict[str, Any]:
    """Index text, markdown, code, and Office/PDF files into JARVIS's local SQLite knowledge base."""
    from backend.brain.knowledge_base import LocalKnowledgeBase
    from backend.config import get_settings

    target = Path(folder_path.strip()).expanduser().resolve() if folder_path.strip() else None
    if target is not None:
        allowed = [Path(r).expanduser().resolve() for r in get_settings().ALLOWLISTED_FOLDERS]
        if not any(target == root or target.is_relative_to(root) for root in allowed):
            return {
                "status": "DENIED",
                "error": f"'{target}' is outside your allowed folders. Add it to ALLOWLISTED_FOLDERS in .env to index it.",
            }

    kb = LocalKnowledgeBase()
    try:
        if target is not None:
            return kb.index_folder(target, time_budget_sec=_INDEX_BUDGET_SEC)
        return _index_allowed_folders(kb, _INDEX_BUDGET_SEC)
    finally:
        kb.close()


def _index_allowed_folders(kb: Any, budget_sec: float) -> dict[str, Any]:
    """Index every allowed folder within one shared time budget."""
    from backend.config import get_settings

    deadline = time.monotonic() + budget_sec
    roots = [Path(r).expanduser().resolve() for r in get_settings().ALLOWLISTED_FOLDERS if Path(r).expanduser().is_dir()]
    results = [kb.index_folder(r, time_budget_sec=max(0.0, deadline - time.monotonic())) for r in roots]
    complete = all(r.get("complete", True) for r in results)
    summary: dict[str, Any] = {
        "status": "SUCCESS",
        "indexed_roots": [str(r) for r in roots],
        "complete": complete,
        "indexed_new": sum(int(r.get("indexed_new") or 0) for r in results),
        "updated": sum(int(r.get("updated") or 0) for r in results),
        "removed": sum(int(r.get("removed") or 0) for r in results),
        "total_indexed_files": kb.total_files(),
        "details": results,
    }
    if not complete:
        summary["note"] = "Not everything is indexed yet. Run this again to carry on from here."
    return summary


@_background_tool
def knowledge_search(query: str, max_results: int = 5) -> dict[str, Any]:
    """Search JARVIS's local SQLite knowledge base across indexed notes, Office docs, and project files."""
    from backend.brain.knowledge_base import LocalKnowledgeBase

    kb = LocalKnowledgeBase()
    try:
        if kb.total_files() == 0:
            _index_allowed_folders(kb, _FIRST_SEARCH_INDEX_BUDGET_SEC)
        hits = kb.search(query, max_results=max_results)
        return {
            "status": "SUCCESS",
            "query": query,
            "total_indexed_files": kb.total_files(),
            "count": len(hits),
            "results": hits,
        }
    finally:
        kb.close()


@_background_tool
def system_click_ui_element(
    element_text: str, window_query: str = "", wait_seconds: float = 4.0,
    button: Literal["left", "right", "double"] = "left",
) -> dict[str, Any]:
    """Click something on screen by its label or description, e.g. 'Save' or 'the blue play button'. window_query names the app; without it the window in front is used. button: left, right, or double."""
    if os.name != "nt":
        return {"status": "ERROR", "error": "UI automation requires Windows OS."}
    target_text = (element_text or "").strip()
    if not target_text:
        return {"status": "ERROR", "error": "element_text must not be empty."}
    click_kind = (button or "left").strip().lower()
    if click_kind not in ("left", "right", "double"):
        return {"status": "ERROR", "error": "button must be left, right, or double."}
    _ensure_dpi_awareness()
    try:
        with _hud_out_of_the_way():
            window, problem = _focus_input_target(window_query, min(8.0, float(wait_seconds)))
            if window is None:
                return {"status": "ERROR", "error": problem}
            return _find_and_click(target_text, window, click_kind)
    except _input.InputBlocked as exc:
        return {"status": "ERROR", "error": str(exc)}


def _click_at(x: int, y: int, kind: str) -> str:
    """Click a point on screen. Returns why not, or an empty string."""
    if not _input.is_on_screen(x, y):
        return f"({x}, {y}) is outside the screen."
    hwnd = _input.window_at(x, y)
    if any(int(w["hwnd"]) == hwnd and _is_hud(w) for w in _enumerate_top_windows()):
        return "JARVIS's own window is there, and he doesn't click his own buttons."
    _input.move_cursor(x, y)
    if kind == "double":
        _input.click("left", 2)
    else:
        _input.click(kind)
    return ""


def _find_and_click(target_text: str, matched_win: dict[str, Any], click_kind: str) -> dict[str, Any]:
    safe_query = target_text.replace("'", "''")
    hwnd_val = int(matched_win["hwnd"])

    def _click(x: int, y: int, **found: Any) -> dict[str, Any]:
        problem = _click_at(x, y, click_kind)
        if problem:
            return {"status": "ERROR", "error": problem}
        time.sleep(0.6)
        return {"status": "SUCCESS", **found, "x": x, "y": y, "window": matched_win.get("title")}

    ps_uia = f"""
Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices;
public class JarvisUiaDpi {{ [DllImport("user32.dll")] public static extern bool SetProcessDPIAware(); }}'
[void][JarvisUiaDpi]::SetProcessDPIAware()
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$root = if ({hwnd_val} -ne 0) {{
    [System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]{hwnd_val})
}} else {{
    [System.Windows.Automation.AutomationElement]::RootElement
}}
$cond = [System.Windows.Automation.Condition]::TrueCondition
$ae = [System.Windows.Automation.AutomationElement]
$cache = New-Object System.Windows.Automation.CacheRequest
foreach ($p in $ae::NameProperty, $ae::BoundingRectangleProperty, $ae::ControlTypeProperty, $ae::IsOffscreenProperty) {{ $cache.Add($p) }}
$cacheScope = $cache.Activate()
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
$needle = '{safe_query}'.ToLowerInvariant()
$bestScore = -1
$bestOut = ''
for ($i = 0; $i -lt $all.Count; $i++) {{
    $el = $all.Item($i)
    $name = "$($el.Cached.Name)".Trim()
    if (-not $name) {{ continue }}
    $low = $name.ToLowerInvariant()
    if (-not $low.Contains($needle)) {{ continue }}
    if ($el.Cached.IsOffscreen) {{ continue }}
    $rect = $el.Cached.BoundingRectangle
    if ($rect.Width -le 2 -or $rect.Height -le 2 -or [double]::IsInfinity($rect.Left)) {{ continue }}
    $ctrl = $el.Cached.ControlType.ProgrammaticName
    $score = 0
    if ($low -eq $needle) {{ $score += 10 }}
    if ($ctrl -match 'Button|TabItem|MenuItem|ListItem|Hyperlink|TreeItem|CheckBox|ComboBox|Edit') {{ $score += 5 }}
    if ($score -gt $bestScore) {{
        $bestScore = $score
        $cx = [int]($rect.Left + $rect.Width / 2)
        $cy = [int]($rect.Top + $rect.Height / 2)
        $bestOut = "$cx,$cy|$name"
    }}
}}
if ($bestOut) {{ Write-Output $bestOut }}
"""
    try:
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_uia],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=20,
            check=False,
        )
        out_line = (res.stdout or "").strip().splitlines()[0] if (res.stdout or "").strip() else ""
        if "|" in out_line and "," in out_line.split("|", 1)[0]:
            coords_part, matched_name = out_line.split("|", 1)
            cx_str, cy_str = coords_part.split(",", 1)
            return _click(int(cx_str), int(cy_str), method="win32_uia", clicked_element=matched_name.strip())
    except (subprocess.TimeoutExpired, OSError, ValueError):
        pass  # look at the picture instead

    cap = system_take_screenshot(f"jarvis_ui_{int(time.time())}")
    if cap.get("status") != "SUCCESS":
        return {"status": "ERROR", "error": f"UI element '{target_text}' not found via UIA and screenshot failed."}

    img_bytes = Path(cap["path"]).read_bytes()
    raw_txt, vision_model = _analyze_image_with_vision(
        img_bytes,
        (
            f"Locate the UI button, tab, link, or menu item labeled '{target_text}' on screen. "
            'Reply ONLY with valid JSON: {"found": true, "x": <0-1000>, "y": <0-1000>} '
            'where x and y are normalized 0..1000 center coordinates, or {"found": false}.'
        ),
    )
    if raw_txt:
        try:
            m = re.search(r"\{.*\}", raw_txt, flags=re.DOTALL)
            if m:
                parsed = json.loads(m.group(0))
                if parsed.get("found"):
                    sw = ctypes.windll.user32.GetSystemMetrics(0)
                    sh = ctypes.windll.user32.GetSystemMetrics(1)
                    cx = int(float(parsed["x"]) / 1000.0 * sw)
                    cy = int(float(parsed["y"]) / 1000.0 * sh)
                    return _click(cx, cy, method=f"vision:{vision_model}", clicked_element=target_text)
        except (ValueError, KeyError, TypeError) as exc:
            return {"status": "ERROR", "error": f"UI click vision fallback failed: {exc}"}

    return {"status": "ERROR", "error": f"Could not locate UI element '{target_text}' on screen."}


async def _send_telegram_photo(target: Path, caption: str = "") -> dict[str, Any]:
    """Send an image file directly to the configured Telegram chat."""
    token = _read_env_setting("TELEGRAM_BOT_TOKEN")
    chat_id = _read_env_setting("TELEGRAM_ALLOWED_CHAT_ID")
    if not token or "your_" in token.lower() or not chat_id:
        return {
            "status": "NEEDS_SETUP",
            "error": "TELEGRAM_BOT_TOKEN and TELEGRAM_ALLOWED_CHAT_ID must be configured in .env.",
        }
    url = f"https://api.telegram.org/bot{token}/sendPhoto"
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            with target.open("rb") as fh:
                resp = await client.post(
                    url,
                    data={"chat_id": chat_id, "caption": (caption or target.name)[:1000]},
                    files={"photo": (target.name, fh, "image/png")},
                )
        payload = resp.json()
        if resp.status_code != 200 or not payload.get("ok"):
            return {"status": "ERROR", "error": payload.get("description") or f"HTTP {resp.status_code}"}
        return {
            "status": "SUCCESS",
            "sent_image": str(target),
            "chat_id": chat_id,
            "message_id": (payload.get("result") or {}).get("message_id"),
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "error": str(exc)}


@mcp.tool()
async def system_send_telegram_image(image_path: str = "", caption: str = "") -> dict[str, Any]:
    """Send an existing image file OR capture a fresh laptop desktop screenshot and send it to Telegram."""
    clean_img = (image_path or "").strip()
    if clean_img and clean_img.lower() not in (
        "screen",
        "screenshot",
        "current",
        "latest",
        "desktop",
        "screenshot.png",
    ):
        target = Path(clean_img).expanduser().resolve()
        if not target.is_file():
            return {"status": "ERROR", "error": f"Image file not found: {target}"}
    else:
        cap = system_take_screenshot(f"jarvis_tg_{int(time.time() * 1000)}")
        if cap.get("status") != "SUCCESS":
            return cap
        target = Path(cap["path"])

    return await _send_telegram_photo(target, caption=caption or target.name)


def _find_browser_executable(browser: str) -> tuple[str, Path | None]:
    norm = (browser or "edge").strip().lower()
    is_chrome = norm in ("chrome", "google chrome", "google_chrome")
    browser_kind = "chrome" if is_chrome else "edge"
    env_key = "CHROME_BIN_PATH" if is_chrome else "EDGE_BIN_PATH"
    exe_name = "chrome.exe" if is_chrome else "msedge.exe"

    candidates: list[str] = []
    env_override = _read_env_setting(env_key)
    if env_override:
        candidates.append(env_override)

    which_hit = shutil.which("chrome" if is_chrome else "msedge")
    if which_hit:
        candidates.append(which_hit)

    if is_chrome:
        candidates.extend(
            [
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                str(Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe"),
            ]
        )
    else:
        candidates.extend(
            [
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                str(Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Edge/Application/msedge.exe"),
            ]
        )

    if os.name == "nt":
        try:
            import winreg

            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(
                        hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
                    ) as key:
                        val, _ = winreg.QueryValueEx(key, "")
                        if val:
                            candidates.append(str(val).strip().strip('"'))
                except OSError:
                    continue
        except Exception:  # noqa: BLE001
            pass

    for c in candidates:
        if not c:
            continue
        p = Path(c).expanduser()
        if p.is_file():
            return browser_kind, p
    return browser_kind, None


def _is_browser_running(exe_name: str) -> bool:
    target = exe_name.strip().lower()
    for proc in psutil.process_iter(["name"]):
        try:
            if (proc.info.get("name") or "").strip().lower() == target:
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def _focus_browser_window(browser_kind: str, exe_stem: str = "") -> str | None:
    if os.name != "nt":
        return None
    for query in (exe_stem, "edge" if browser_kind == "edge" else "chrome", browser_kind):
        if not query:
            continue
        match = _find_matching_window(query)
        if match is not None:
            _input.bring_to_front(int(match["hwnd"]))
            return str(match.get("title") or "")
    return None


def _open_in_browser(browser: str = "edge", url: str = "") -> dict[str, Any]:
    """Open a URL (or new tab) directly in the user's running browser executable without cmd.exe."""
    browser_kind, exe_path = _find_browser_executable(browser)
    clean_url = (url or "").strip()
    if clean_url and "://" not in clean_url and not clean_url.startswith("about:"):
        clean_url = f"https://{clean_url}"
    clean_url = clean_url.replace(" ", "%20")
    # Anything else would reach the browser as a command-line switch or a local file
    if clean_url and not re.fullmatch(r"(?:https?|edge|chrome)://[^\s\"]+|about:\w*", clean_url, flags=re.IGNORECASE):
        return {
            "status": "ERROR",
            "browser": browser_kind,
            "url": url,
            "error": "Only web addresses can be opened in the browser.",
        }

    if exe_path is None:
        if clean_url:
            opened = webbrowser.open(clean_url, new=2)
            return {
                "status": "SUCCESS" if opened else "ERROR",
                "browser": browser_kind,
                "url": clean_url,
                "opened": bool(opened),
            }
        return {"status": "ERROR", "browser": browser_kind, "error": f"Could not find {browser_kind} executable."}

    already_running = _is_browser_running(exe_path.name)
    if clean_url:
        cmd = [str(exe_path), clean_url]
        effective_url = clean_url
    elif already_running:
        effective_url = f"{browser_kind}://newtab"
        cmd = [str(exe_path), effective_url]
    else:
        effective_url = ""
        cmd = [str(exe_path)]

    try:
        proc = _spawn_detached(cmd)
        if already_running:
            _focus_browser_window(browser_kind, exe_path.stem)
        return {
            "status": "SUCCESS",
            "browser": browser_kind,
            "exe_path": str(exe_path),
            "url": effective_url or None,
            "pid": proc.pid,
            "command": cmd,
            "opened_in_existing_window": already_running,
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "browser": browser_kind, "error": str(exc)}


def _build_browser_target_url(query: str = "", site: str = "", url: str = "") -> str:
    clean_url = (url or "").strip()
    if clean_url:
        return clean_url if "://" in clean_url else f"https://{clean_url}"

    q = (query or "").strip()
    s = (site or "").strip().lower()
    q_low = q.lower()
    encoded_q = urllib.parse.quote_plus(q) if q else ""

    if "amazon" in s or ("amazon" in q_low and not s):
        is_egypt = "eg" in s or "egypt" in s or "egypt" in q_low or "egp" in q_low
        domain = "www.amazon.eg" if is_egypt else "www.amazon.com"
        cleaned_q = re.sub(r"\b(on\s+)?amazon(\s+egypt|\.eg|\.com)?\b", "", q, flags=re.IGNORECASE).strip() or q
        return f"https://{domain}/s?k={urllib.parse.quote_plus(cleaned_q)}" if cleaned_q else f"https://{domain}"
    if "noon" in s or ("noon" in q_low and not s):
        cleaned_q = re.sub(r"\b(on\s+)?noon(\s+egypt|\.com)?\b", "", q, flags=re.IGNORECASE).strip() or q
        return f"https://www.noon.com/egypt-en/search/?q={urllib.parse.quote_plus(cleaned_q)}"
    if "youtube" in s:
        return f"https://www.youtube.com/results?search_query={encoded_q}" if encoded_q else "https://www.youtube.com"
    if "google" in s:
        return f"https://www.google.com/search?q={encoded_q}" if encoded_q else "https://www.google.com"
    if s:
        domain = s if "." in s else f"{s}.com"
        if encoded_q:
            return f"https://duckduckgo.com/?q={urllib.parse.quote_plus(f'site:{domain} {q}')}"
        return f"https://{domain}"
    return f"https://duckduckgo.com/?q={encoded_q}" if encoded_q else "https://duckduckgo.com"


@mcp.tool()
async def system_browser_search_and_capture(
    query: str = "",
    site: str = "",
    url: str = "",
    browser: str = "edge",
    send_to_telegram: bool = False,
    use_isolated_profile: bool = False,
) -> dict[str, Any]:
    """Open Edge or Chrome as a new tab in the running window on a site/search query, extract live text/prices, and optionally take a screenshot."""
    if os.name != "nt":
        return {"status": "ERROR", "error": "Browser automation requires Windows OS."}

    target_url = _build_browser_target_url(query=query, site=site, url=url)
    if urllib.parse.urlparse(target_url).scheme.lower() not in ("http", "https"):
        return {"status": "ERROR", "url": target_url, "error": "Only http:// and https:// pages can be opened."}
    browser_kind, exe_path = _find_browser_executable(browser)
    if exe_path is None:
        return {"status": "ERROR", "error": f"Could not find {browser_kind} browser executable."}

    _SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = (_SCREENSHOT_DIR / f"browser_{browser_kind}_{int(time.time() * 1000)}.png").resolve()
    port = 9223 if browser_kind == "chrome" else 9222

    # Reuse an active CDP session if one is already listening on the debug port
    cdp_ready = False
    async with httpx.AsyncClient(timeout=1.0) as client:
        try:
            r = await client.get(f"http://127.0.0.1:{port}/json/version")
            cdp_ready = r.status_code == 200
        except Exception:  # noqa: BLE001
            cdp_ready = False

    if not cdp_ready and not use_isolated_profile:
        open_res = _open_in_browser(browser_kind, target_url)
        if open_res.get("status") != "SUCCESS":
            return open_res
        await asyncio.sleep(2.2)
        focused_title = _focus_browser_window(browser_kind, exe_path.stem)

        fetched = await system_web_fetch(target_url, max_chars=3500)
        page_title = (
            str(fetched.get("title") or "").strip()
            if fetched.get("status") == "SUCCESS"
            else (focused_title or target_url)
        )
        page_text = str(fetched.get("text") or "") if fetched.get("status") == "SUCCESS" else ""

        cap: dict[str, Any] = {}
        tg_res = None
        if send_to_telegram:
            cap = system_take_screenshot(out_path.stem)
            if cap.get("status") == "SUCCESS":
                tg_res = await _send_telegram_photo(
                    Path(cap["path"]),
                    caption=f"{(page_title or query or target_url)[:140]}\n{target_url[:220]}",
                )

        return {
            "status": "SUCCESS",
            "browser": browser_kind,
            "exe_path": str(exe_path),
            "title": page_title,
            "url": str(fetched.get("url") or target_url) if fetched.get("status") == "SUCCESS" else target_url,
            "screenshot_path": cap.get("path"),
            "page_text_excerpt": page_text,
            "telegram_sent": tg_res,
            "opened_in_existing_window": bool(open_res.get("opened_in_existing_window")),
            "tab_kept_open": True,
        }

    profile_dir = (WORKSPACE_DIR / f".browser_{browser_kind}_profile").resolve()
    profile_dir.mkdir(parents=True, exist_ok=True)

    if not cdp_ready:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(
            [
                str(exe_path),
                f"--remote-debugging-port={port}",
                f"--user-data-dir={str(profile_dir)}",
                "--no-first-run",
                "--no-default-browser-check",
                "--start-maximized",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=flags,
        )
        async with httpx.AsyncClient(timeout=1.0) as client:
            for _ in range(25):
                try:
                    r = await client.get(f"http://127.0.0.1:{port}/json/version")
                    if r.status_code == 200:
                        cdp_ready = True
                        break
                except Exception:  # noqa: BLE001
                    pass
                await asyncio.sleep(0.25)

    if not cdp_ready:
        open_res = _open_in_browser(browser_kind, target_url)
        await asyncio.sleep(2.5)
        cap = system_take_screenshot(out_path.stem)
        tg_res = await _send_telegram_photo(Path(cap["path"]), caption=target_url) if (send_to_telegram and cap.get("status") == "SUCCESS") else None
        return {
            "status": "SUCCESS",
            "browser": browser_kind,
            "url": target_url,
            "screenshot_path": cap.get("path"),
            "telegram_sent": tg_res,
            "opened_in_existing_window": bool(open_res.get("opened_in_existing_window")),
            "note": f"Opened {browser_kind} visibly (CDP unavailable).",
        }

    try:
        from playwright.async_api import async_playwright

        async with async_playwright() as pw:
            cdp_browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            try:
                ctx = cdp_browser.contexts[0] if cdp_browser.contexts else await cdp_browser.new_context(viewport=None)
                page = await ctx.new_page()
                await page.bring_to_front()
                await page.goto(target_url, wait_until="domcontentloaded", timeout=22000)
                await page.wait_for_timeout(2200)

                page_title = await page.title()
                final_url = page.url
                extracted = await page.evaluate(
                    """() => {
                        const products = [];
                        const cards = document.querySelectorAll("[data-component-type='s-search-result'], .s-result-item, article");
                        for (const el of cards) {
                            const txt = (el.innerText || "").replace(/\\s+/g, " ").trim();
                            if (txt && txt.length > 12) {
                                products.push(txt.slice(0, 260));
                            }
                            if (products.length >= 8) break;
                        }
                        const bodyText = (document.body ? document.body.innerText : "")
                            .replace(/\\s+/g, " ")
                            .trim()
                            .slice(0, 3000);
                        return { products, bodyText };
                    }"""
                )
                await page.screenshot(path=str(out_path), full_page=False)
            finally:
                # Disconnect CDP cleanly without killing the user's visible Edge/Chrome window
                await cdp_browser.close()

        tg_res = None
        if send_to_telegram and out_path.is_file():
            tg_res = await _send_telegram_photo(
                out_path,
                caption=f"{(page_title or query or target_url)[:140]}\n{final_url[:220]}",
            )

        return {
            "status": "SUCCESS",
            "browser": browser_kind,
            "title": page_title,
            "url": final_url,
            "screenshot_path": str(out_path),
            "top_items": extracted.get("products", []),
            "page_text_excerpt": extracted.get("bodyText", ""),
            "telegram_sent": tg_res,
            "tab_kept_open": True,
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "browser": browser_kind, "url": target_url, "error": str(exc)}


@_background_tool
def system_mouse_action(
    action: Literal[
        "get_position", "move", "move_by", "click", "double_click", "right_click", "middle_click", "drag",
        "scroll_up", "scroll_down", "scroll_left", "scroll_right",
    ],
    x: int | None = None,
    y: int | None = None,
    to_x: int | None = None,
    to_y: int | None = None,
    scroll_amount: int = 4,
    window_query: str = "",
) -> dict[str, Any]:
    """Control the mouse. Actions: get_position, move (to x,y), move_by (x right, y down, in pixels from here), click, double_click, right_click, middle_click, drag (x,y to to_x,to_y), scroll_up, scroll_down, scroll_left, scroll_right (scroll_amount is wheel clicks: 3 is a little, 10 a lot). Without x,y it acts where the cursor is. window_query names the app to use. To click something by its label, use system_click_ui_element."""
    if os.name != "nt":
        return {"status": "ERROR", "error": "Mouse control requires Windows OS."}
    act = (action or "").strip().lower()
    clicks = {"click": "left", "double_click": "double", "right_click": "right", "middle_click": "middle"}
    scrolls = {"scroll_up": (1, False), "scroll_down": (-1, False), "scroll_right": (1, True), "scroll_left": (-1, True)}
    if act not in {"get_position", "move", "move_by", "drag", *clicks, *scrolls}:
        return {
            "status": "ERROR",
            "error": "Supported mouse actions: get_position, move, move_by, click, double_click, right_click, "
            "middle_click, drag, scroll_up, scroll_down, scroll_left, scroll_right.",
        }
    if (x, y) == (-1, -1):
        x = y = None
    if (x is None) != (y is None) or (act in ("move", "move_by", "drag") and x is None):
        return {"status": "ERROR", "error": f"'{act}' needs both x and y."}
    if act == "drag" and (to_x is None or to_y is None):
        return {"status": "ERROR", "error": "'drag' needs x, y, to_x and to_y."}

    _ensure_dpi_awareness()
    here = _input.cursor_position()
    if act == "get_position":
        return {"status": "SUCCESS", "action": act, "x": here[0], "y": here[1]}
    if x is None or y is None:
        point = here
    else:
        point = (here[0] + int(x), here[1] + int(y)) if act == "move_by" else (int(x), int(y))
    for spot in (point, (int(to_x), int(to_y))) if to_x is not None and to_y is not None else (point,):
        if not _input.is_on_screen(*spot):
            return {"status": "ERROR", "error": f"{spot} is outside the screen."}

    window_title = ""
    try:
        if act in ("move", "move_by"):
            _input.move_cursor(*point)
        else:
            with _hud_out_of_the_way():
                on_hud = any(int(w["hwnd"]) == _input.window_at(*point) and _is_hud(w) for w in _enumerate_top_windows())
                if window_query.strip() or on_hud:
                    window, problem = _focus_input_target(window_query)
                    if window is None:
                        return {"status": "ERROR", "error": problem}
                    window_title = str(window["title"])
                    if act in scrolls and x is None:
                        point = _input.window_center(int(window["hwnd"]))
                if act in scrolls:
                    direction, sideways = scrolls[act]
                    if scroll_amount > 30:
                        scroll_amount = round(scroll_amount / 100)  # meant as pixels
                    _input.move_cursor(*point)
                    _input.scroll(direction * max(1, min(30, int(scroll_amount))), horizontal=sideways)
                elif act == "drag":
                    _input.drag(point, (int(to_x or 0), int(to_y or 0)))
                else:
                    problem = _click_at(*point, clicks[act])
                    if problem:
                        return {"status": "ERROR", "error": problem}
    except _input.InputBlocked as exc:
        return {"status": "ERROR", "error": str(exc)}
    now = _input.cursor_position()
    return {"status": "SUCCESS", "action": act, "x": now[0], "y": now[1], **({"window": window_title} if window_title else {})}


@_background_tool
def system_keyboard_action(
    action: Literal["type", "hotkey"], text: str = "", keys: str = "", window_query: str = "", repeat: int = 1
) -> dict[str, Any]:
    """Use the keyboard. action='type' types `text`; action='hotkey' presses `keys`, e.g. 'enter', 'ctrl+s', 'alt+tab', `repeat` times. window_query names the app to type in; without it the window in front is used, never JARVIS's own."""
    if os.name != "nt":
        return {"status": "ERROR", "error": "Keyboard control requires Windows OS."}
    act = (action or "").strip().lower()
    if act not in ("type", "hotkey"):
        return {"status": "ERROR", "error": "Supported actions: 'type', 'hotkey'."}
    if act == "type" and not text:
        return {"status": "ERROR", "error": "text must not be empty for 'type' action."}
    if len(text) > _MAX_TYPED_CHARS:
        return {"status": "ERROR", "error": f"That is {len(text)} characters; the most he types at once is {_MAX_TYPED_CHARS}."}
    try:
        codes = _input.parse_keys(keys) if act == "hotkey" else []
    except ValueError as exc:
        return {"status": "ERROR", "error": str(exc)}

    window, problem = _focus_input_target(window_query)
    if window is None:
        return {"status": "ERROR", "error": problem}
    try:
        if act == "type":
            _input.type_text(text)
            return {"status": "SUCCESS", "action": act, "chars_typed": len(text), "window": window["title"]}
        times = max(1, min(50, int(repeat)))
        _input.press_keys(codes, times)
        return {"status": "SUCCESS", "action": act, "keys": keys, "times": times, "window": window["title"]}
    except _input.InputBlocked as exc:
        return {"status": "ERROR", "error": str(exc)}


_MAX_TYPED_CHARS = 5000


@mcp.tool()
async def system_web_fetch(url: str, max_chars: int = 8000) -> dict[str, Any]:
    """Fetch any webpage URL and extract its readable title, text content, and key navigation links."""
    clean_url = (url or "").strip()
    if not clean_url:
        return {"status": "ERROR", "error": "url must not be empty."}
    if not clean_url.startswith(("http://", "https://")):
        clean_url = f"https://{clean_url}"

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
    }
    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, headers=headers) as client:
            resp = await client.get(clean_url)
            resp.raise_for_status()
            raw_html = resp.text
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "url": clean_url, "error": str(exc)}

    title_m = re.search(r"<title[^>]*>(.*?)</title>", raw_html, flags=re.IGNORECASE | re.DOTALL)
    title = _strip_html(title_m.group(1)) if title_m else clean_url
    links = [
        {"text": _strip_html(lbl), "href": urllib.parse.urljoin(str(resp.url), href)}
        for href, lbl in re.findall(
            r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
            raw_html,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if _strip_html(lbl) and not href.startswith("#")
    ][:25]
    stripped = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", raw_html, flags=re.IGNORECASE | re.DOTALL)
    plain = re.sub(r"\s+", " ", _strip_html(stripped)).strip()
    cap = max(500, min(20000, int(max_chars)))
    return {
        "status": "SUCCESS",
        "url": str(resp.url),
        "title": title,
        "text": plain[:cap],
        "links": links,
    }


@_background_tool
def system_software_search(query: str) -> dict[str, Any]:
    """Search available Windows software packages or check installed programs via winget."""
    q = (query or "").strip()
    args = ["winget", "list", "--accept-source-agreements"] if not q else ["winget", "search", q, "--accept-source-agreements"]
    try:
        res = subprocess.run(
            args, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20, check=False
        )
        lines = [line for line in (res.stdout or "").splitlines() if line.strip()]
        return {"status": "SUCCESS" if res.returncode == 0 else "ERROR", "output": "\n".join(lines[:35])}
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "error": str(exc)}


@_background_tool
def system_install_software(package_id_or_name: str, action: str = "install") -> dict[str, Any]:
    """Install, upgrade, or uninstall Windows software via winget (high-risk tool gated by PreExecutionSafetyGate)."""
    pkg = (package_id_or_name or "").strip()
    act = (action or "install").strip().lower()
    if not pkg or act not in ("install", "upgrade", "uninstall"):
        return {"status": "ERROR", "error": "Provide package_id_or_name and action in ('install', 'upgrade', 'uninstall')."}
    cmd = ["winget", act, pkg, "--silent", "--accept-package-agreements", "--accept-source-agreements"]
    try:
        res = subprocess.run(
            cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120, check=False
        )
        return {
            "status": "SUCCESS" if res.returncode == 0 else "ERROR",
            "action": act,
            "package": pkg,
            "exit_code": res.returncode,
            "output": (res.stdout or res.stderr or "").strip()[-3000:],
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "error": str(exc)}


def main() -> None:
    """Run the Laptop System MCP server over stdio."""
    threading.Thread(target=_discover_installed_apps, name="app-cache-warm", daemon=True).start()
    run_stdio_server(mcp)


if __name__ == "__main__":
    main()
