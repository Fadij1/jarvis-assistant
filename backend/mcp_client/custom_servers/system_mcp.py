"""Custom FastMCP server for Windows 11 laptop personal-assistant controls."""

from __future__ import annotations

import ctypes
import html
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any

import httpx
import psutil
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("laptop-system")

_REPO_ROOT = Path(__file__).resolve().parents[3]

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

_SCREENSHOT_DIR = Path(
    os.getenv("JARVIS_SCREENSHOT_DIR", str(_REPO_ROOT / "backend" / "data" / "screenshots"))
)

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
    """Locate the installed Antigravity IDE / Antigravity executable on this Windows PC."""
    local_programs = Path(os.getenv("LOCALAPPDATA", "")) / "Programs"
    candidates: list[Path] = []

    env_bin = _read_env_setting("ANTIGRAVITY_BIN_PATH")
    if env_bin:
        env_path = Path(env_bin).expanduser()
        if env_path.is_file():
            # Prefer GUI exe sibling when launching the app directly without CLI-only flags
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
    """Normalize app name for fuzzy matching across punctuation and spacing."""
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

    # 1. Windows Start Apps (UWP + Desktop Start Menu apps)
    try:
        res = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress",
            ],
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

    # 2. Windows App Paths Registry (HKCU + HKLM)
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

    # 3. Start Menu & Desktop .lnk shortcuts
    shortcut_roots = [
        Path(os.getenv("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path("C:/ProgramData/Microsoft/Windows/Start Menu/Programs"),
        Path.home() / "Desktop",
        Path.home() / "OneDrive - University of East London" / "Desktop",
    ]
    for root in shortcut_roots:
        if not root.is_dir():
            continue
        try:
            iterator = root.glob("*.lnk") if "Desktop" in root.name else root.rglob("*.lnk")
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
    """Find best installed Windows application matching `app_name`."""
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
        name = entry["name"]
        norm_name = _normalize_app_token(name)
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

    for bucket in (exact, prefix, word_match, substring):
        if bucket:
            # Prefer start_apps > app_paths > start_menu_lnk and shorter names
            source_rank = {"app_paths": 0, "start_apps": 1, "start_menu_lnk": 2}
            bucket.sort(key=lambda e: (source_rank.get(e["source"], 9), len(e["name"])))
            return bucket[0]
    return None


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


def _spawn_detached(cmd: list[str]) -> subprocess.Popen[bytes]:
    """Launch a detached GUI/desktop process cleanly without blocking the MCP server."""
    return subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        | getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


@mcp.tool()
def system_open_app(app_name: str, target_path: str = "") -> dict[str, Any]:
    """Launch Antigravity or any installed Windows 11 application (e.g. antigravity, chrome, spotify, vscode, claude, word, calculator, settings, android studio)."""
    key = re.sub(r"^(?:open|launch|start|run)\s+", "", app_name.strip(), flags=re.IGNORECASE).strip().lower()
    clean_target = target_path.strip()

    # 1. Antigravity IDE / Antigravity app (dynamic local install discovery)
    if key in ("antigravity", "antigravity ide", "antigravity_ide", "antigravity-ide"):
        agy_cmd = _resolve_antigravity_executable()
        if agy_cmd is not None:
            resolved_target = clean_target
            if clean_target and not Path(clean_target).expanduser().exists():
                try:
                    from backend.mcp_client.custom_servers.antigravity_mcp import _resolve_workspace

                    ws = _resolve_workspace(clean_target)
                    if ws is not None:
                        resolved_target = str(ws)
                    else:
                        return {
                            "status": "ERROR",
                            "app_name": key,
                            "target_path": clean_target,
                            "error": (
                                f"Project folder '{clean_target}' was not found on disk. "
                                "Use antigravity_create_project to create it, or pass an existing project path."
                            ),
                        }
                except Exception:  # noqa: BLE001
                    pass
            cmd = list(agy_cmd)
            if resolved_target:
                cmd.extend(["--reuse-window", resolved_target])
            try:
                proc = _spawn_detached(cmd)
                if resolved_target:
                    proj_name = Path(resolved_target).name.lower()
                    deadline = time.time() + 3.0
                    while time.time() < deadline:
                        win = _find_matching_window(proj_name) or _find_matching_window("antigravity")
                        if win is not None and proj_name in win["title"].lower():
                            ctypes.windll.user32.ShowWindow(int(win["hwnd"]), 9)
                            ctypes.windll.user32.SetForegroundWindow(int(win["hwnd"]))
                            break
                        time.sleep(0.35)
                return {
                    "status": "SUCCESS",
                    "app_name": key,
                    "resolved_name": "Antigravity IDE",
                    "workspace": resolved_target or None,
                    "pid": proc.pid,
                    "command": cmd,
                }
            except Exception as exc:  # noqa: BLE001
                return {"status": "ERROR", "app_name": key, "error": str(exc)}

    # 1b. Study With Martin personal academic studio (Chrome PWA shortcut or proxy fallback)
    if key in (
        "study with martin",
        "studywithmartin",
        "study planner",
        "studyplanner",
        "academic studio",
        "my academic studio",
        "nook",
    ):
        lnk_candidates = [
            Path(os.getenv("APPDATA", ""))
            / "Microsoft"
            / "Windows"
            / "Start Menu"
            / "Programs"
            / "Chrome Apps"
            / "Study With Martin.lnk",
            Path.home() / "OneDrive - University of East London" / "Desktop" / "Study With Martin.lnk",
            Path.home() / "Desktop" / "Study With Martin.lnk",
        ]
        for lnk in lnk_candidates:
            if lnk.is_file():
                try:
                    cmd = ["cmd.exe", "/c", "start", "", str(lnk)]
                    proc = _spawn_detached(cmd)
                    return {
                        "status": "SUCCESS",
                        "app_name": key,
                        "resolved_name": "Study With Martin",
                        "source": "chrome_pwa_lnk",
                        "pid": proc.pid,
                        "command": cmd,
                    }
                except Exception as exc:  # noqa: BLE001
                    return {"status": "ERROR", "app_name": key, "error": str(exc)}
        chrome_proxy = Path("C:/Program Files/Google/Chrome/Application/chrome_proxy.exe")
        if chrome_proxy.is_file():
            try:
                cmd = [
                    str(chrome_proxy),
                    "--profile-directory=Default",
                    "--app-id=gghbocccmdapnfjdininkmdcibpejapm",
                ]
                proc = _spawn_detached(cmd)
                return {
                    "status": "SUCCESS",
                    "app_name": key,
                    "resolved_name": "Study With Martin",
                    "source": "chrome_pwa_proxy",
                    "pid": proc.pid,
                    "command": cmd,
                }
            except Exception as exc:  # noqa: BLE001
                return {"status": "ERROR", "app_name": key, "error": str(exc)}

    # 2. Fast-path known Windows system & URI aliases
    cmd_template = _ALLOWLISTED_APPS.get(key)
    if cmd_template is not None:
        cmd = list(cmd_template)
        if cmd[0] == "cmd.exe":
            # For URI schemes like spotify:/whatsapp:/discord:, prefer native StartApp if installed
            if key in ("spotify", "whatsapp", "discord"):
                native = _match_installed_app(key)
                if native is not None:
                    cmd = (
                        [native["target"]]
                        if Path(native["target"]).is_file() and not native["target"].lower().endswith(".lnk")
                        else ["explorer.exe", f"shell:AppsFolder\\{native['target']}"]
                        if native["source"] == "start_apps"
                        else ["cmd.exe", "/c", "start", "", native["target"]]
                    )
            if clean_target:
                cmd.append(clean_target)
            try:
                proc = _spawn_detached(cmd)
                return {"status": "SUCCESS", "app_name": key, "pid": proc.pid, "command": cmd}
            except Exception as exc:  # noqa: BLE001
                return {"status": "ERROR", "app_name": key, "error": str(exc)}

        resolved_exe = shutil.which(cmd[0])
        if resolved_exe:
            cmd[0] = resolved_exe
            if clean_target:
                cmd.append(clean_target)
            try:
                proc = _spawn_detached(cmd)
                return {"status": "SUCCESS", "app_name": key, "pid": proc.pid, "command": cmd}
            except Exception as exc:  # noqa: BLE001
                return {"status": "ERROR", "app_name": key, "error": str(exc)}

    # 3. Dynamic discovery across installed Windows Start Apps, App Paths, and Start Menu shortcuts
    matched = _match_installed_app(app_name)
    if matched is None:
        # Retry once with refreshed cache in case the app was recently installed
        _discover_installed_apps(force_refresh=True)
        matched = _match_installed_app(app_name)

    if matched is None:
        return {
            "status": "DENIED",
            "app_name": app_name,
            "allowed_apps": sorted(_ALLOWLISTED_APPS.keys()),
            "error": (
                f"Application '{app_name}' was not found among installed Windows apps. "
                "Call system_list_installed_apps to inspect installed apps."
            ),
        }

    target = matched["target"]
    source = matched["source"]
    try:
        if source == "start_apps" and not Path(target).is_file():
            cmd = ["explorer.exe", f"shell:AppsFolder\\{target}"]
            proc = _spawn_detached(cmd)
        elif target.lower().endswith(".lnk"):
            cmd = ["cmd.exe", "/c", "start", "", target]
            if clean_target:
                cmd.append(clean_target)
            proc = _spawn_detached(cmd)
        else:
            cmd = [target]
            if clean_target:
                cmd.append(clean_target)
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
    if q:
        filtered = [a for a in apps if q in _normalize_app_token(a["name"])]
    else:
        filtered = apps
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
    return {
        "status": "SUCCESS",
        "query": query,
        "count": len(unique_names),
        "apps": unique_names,
    }


@mcp.tool()
def system_open_path(path: str) -> dict[str, Any]:
    """Open an existing folder or file on the laptop in Windows File Explorer or its default application."""
    raw = (path or "").strip()
    if not raw:
        return {"status": "ERROR", "error": "Path must not be empty."}
    # Expand common friendly folder names
    low = raw.lower()
    user_home = Path.home()
    onedrive_uel = user_home / "OneDrive - University of East London"
    friendly_map = {
        "desktop": onedrive_uel / "Desktop" if (onedrive_uel / "Desktop").is_dir() else user_home / "Desktop",
        "documents": onedrive_uel / "Documents" if (onedrive_uel / "Documents").is_dir() else user_home / "Documents",
        "downloads": user_home / "Downloads",
        "pictures": onedrive_uel / "Pictures" if (onedrive_uel / "Pictures").is_dir() else user_home / "Pictures",
        "home": user_home,
        "jarvis": _REPO_ROOT,
        "jarvis-assistant": _REPO_ROOT,
    }
    candidate = friendly_map.get(low, Path(raw).expanduser())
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
            subprocess.Popen(["xdg-open", str(resolved)])
        return {
            "status": "SUCCESS",
            "path": str(resolved),
            "kind": "directory" if resolved.is_dir() else "file",
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "path": str(resolved), "error": str(exc)}


@mcp.tool()
def system_open_url(url: str) -> dict[str, Any]:
    """Open an http:// or https:// URL in the default Windows browser."""
    clean_url = url.strip()
    if "://" not in clean_url:
        clean_url = f"https://{clean_url}"
    parsed = urllib.parse.urlparse(clean_url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return {"status": "ERROR", "url": url, "error": "Only valid http:// or https:// URLs are allowed."}
    opened = webbrowser.open(clean_url, new=2)
    return {"status": "SUCCESS", "url": clean_url, "opened": bool(opened)}


@mcp.tool()
def system_media_control(action: str) -> dict[str, Any]:
    """Trigger Windows media playback keys. Valid action values: play_pause, next_track, prev_track, stop, volume_up, volume_down, mute."""
    norm = action.strip().lower()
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
    if norm == "mute":
        _tap_vk(_VK_MAP["mute"], times=1)
        return {"status": "SUCCESS", "action": "mute"}
    if norm == "unmute":
        _tap_vk(_VK_MAP["volume_up"], times=1)
        return {"status": "SUCCESS", "action": "unmute"}
    if norm == "up":
        steps = max(1, min(50, int(step_count)))
        _tap_vk(_VK_MAP["volume_up"], times=steps)
        return {"status": "SUCCESS", "action": "up", "steps": steps}
    if norm == "down":
        steps = max(1, min(50, int(step_count)))
        _tap_vk(_VK_MAP["volume_down"], times=steps)
        return {"status": "SUCCESS", "action": "down", "steps": steps}
    if norm == "set":
        target = 50 if level is None else max(0, min(100, int(level)))
        # Reset to 0 (50 steps of 2%) then step up to target // 2
        _tap_vk(_VK_MAP["volume_down"], times=50)
        up_steps = round(target / 2.0)
        if up_steps > 0:
            _tap_vk(_VK_MAP["volume_up"], times=up_steps)
        return {"status": "SUCCESS", "action": "set", "level": target}
    return {
        "status": "ERROR",
        "action": action,
        "error": "Valid actions are: set, up, down, mute, unmute.",
    }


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


@mcp.tool()
def system_take_screenshot(filename: str = "") -> dict[str, Any]:
    """Capture a PNG screenshot of the primary screen into the configured screenshot directory."""
    _SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", filename.strip()).strip("_")
    if not safe_name:
        safe_name = f"screenshot_{int(time.time())}"
    out_path = (_SCREENSHOT_DIR / f"{safe_name}.png").resolve()

    ps_script = (
        "Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; "
        "public class JarvisDpi { [DllImport(\"user32.dll\")] public static extern bool SetProcessDPIAware(); }'; "
        "[void][JarvisDpi]::SetProcessDPIAware(); "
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


@mcp.tool()
def system_analyze_screen(question: str = "Describe what is currently on the screen and summarize key info or errors.") -> dict[str, Any]:
    """Capture the primary laptop display and analyze its visual content using Gemini multimodal vision."""
    cap = system_take_screenshot(f"jarvis_screen_{int(time.time())}")
    if cap.get("status") != "SUCCESS":
        return cap

    api_key = _read_env_setting("GEMINI_API_KEY")
    if not api_key or "your_" in api_key.lower():
        return {
            "status": "ERROR",
            "screenshot_path": cap["path"],
            "error": "GEMINI_API_KEY is missing; screenshot was captured locally.",
        }

    img_bytes = Path(cap["path"]).read_bytes()
    active_win = system_get_active_window()
    prompt_text = (
        f"{(question or 'Summarize what is on screen.').strip()}\n"
        f"Active window metadata: {active_win.get('window_title') or 'unknown'} "
        f"({active_win.get('process_name') or 'unknown'})."
    )

    flash_model = _read_env_setting("GEMINI_FLASH_MODEL") or "gemini-3.5-flash-lite"
    pro_model = _read_env_setting("GEMINI_PRO_MODEL") or "gemini-3.5-flash"
    candidates = list(dict.fromkeys([flash_model, pro_model, "gemini-2.5-flash"]))

    try:
        from google import genai
        from google.genai import types
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "screenshot_path": cap["path"], "error": f"google-genai import failed: {exc}"}

    client = genai.Client(api_key=api_key)
    for model_name in candidates:
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=[
                    types.Part.from_bytes(data=img_bytes, mime_type="image/png"),
                    prompt_text,
                ],
            )
            analysis = (getattr(resp, "text", None) or "").strip()
            if analysis:
                return {
                    "status": "SUCCESS",
                    "model": model_name,
                    "screenshot_path": cap["path"],
                    "active_window": active_win.get("window_title"),
                    "analysis": analysis,
                }
        except Exception:  # noqa: BLE001
            continue

    return {
        "status": "ERROR",
        "screenshot_path": cap["path"],
        "error": "Gemini vision request failed on all configured models.",
    }


def _enumerate_top_windows() -> list[dict[str, Any]]:
    """Enumerate visible top-level Windows 11 desktop windows via Win32 EnumWindows."""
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


def _find_matching_window(window_query: str) -> dict[str, Any] | None:
    q = (window_query or "").strip().lower()
    if not q:
        return None
    windows = _enumerate_top_windows()
    for w in windows:
        if q in w["title"].lower() or q in (w["process_name"] or "").lower():
            return w
    return None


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
        user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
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
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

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
    """Close an open desktop application window cleanly via WM_CLOSE (high-risk tool gated by PreExecutionSafetyGate)."""
    if os.name != "nt":
        return {"status": "ERROR", "error": "Closing windows requires Windows OS."}
    match = _find_matching_window(window_or_app_query)
    if match is None:
        return {"status": "ERROR", "error": f"No open window matched '{window_or_app_query}'."}
    ctypes.windll.user32.PostMessageW(int(match["hwnd"]), 0x0010, 0, 0)
    return {"status": "SUCCESS", "closed_window": match["title"], "process": match["process_name"]}


_REMINDERS_FILE = _REPO_ROOT / "backend" / "data" / "reminders.json"
_REMINDERS_LOCK = threading.Lock()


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


def _find_latest_nook_workspace() -> Path | None:
    """Locate the newest exported Study With Martin (.nook) workspace file on the laptop."""
    home = Path.home()
    onedrive = home / "OneDrive - University of East London"
    search_dirs = [
        home / "Downloads",
        onedrive / "Desktop",
        home / "Desktop",
        onedrive / "Documents",
        home / "Documents",
    ]
    candidates: list[Path] = []
    for folder in search_dirs:
        if folder.is_dir():
            candidates.extend(folder.glob("*.nook"))
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


@mcp.tool()
def study_get_schedule(day_offset: int = 0) -> dict[str, Any]:
    """Read today's (or day_offset=+1 tomorrow) classes, pending assignments, study tasks, and upcoming exams from Study With Martin."""
    import datetime as dt

    nook_path = _find_latest_nook_workspace()
    if nook_path is None:
        return {
            "status": "NEEDS_SETUP",
            "error": "No .nook workspace file found in Downloads/Desktop/Documents. Export a workspace snapshot from Study With Martin to sync classes and deadlines.",
        }

    try:
        data = json.loads(nook_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "workspace_file": str(nook_path), "error": str(exc)}

    target_date = (dt.datetime.now() + dt.timedelta(days=int(day_offset))).date()
    day_names = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    # StudyPlanner JS Date.getDay(): 0=Sunday..6=Saturday; Python weekday(): 0=Monday..6=Sunday
    target_js_dow = (target_date.weekday() + 1) % 7
    day_name = day_names[target_js_dow]

    courses = data.get("courses") or []
    course_map = {str(c.get("id")): c for c in courses if isinstance(c, dict) and c.get("id")}

    classes_for_day: list[dict[str, Any]] = []
    for course in courses:
        if not isinstance(course, dict) or course.get("isArchived"):
            continue
        for slot in course.get("meetingSlots") or []:
            if not isinstance(slot, dict):
                continue
            try:
                slot_day = int(slot.get("day"))
            except (TypeError, ValueError):
                continue
            if slot_day == target_js_dow:
                classes_for_day.append(
                    {
                        "course_code": course.get("code") or "",
                        "course_name": course.get("name") or "",
                        "type": slot.get("type") or "class",
                        "start_time": slot.get("startTime") or "",
                        "end_time": slot.get("endTime") or "",
                        "location": slot.get("location") or course.get("location") or "",
                        "instructor": course.get("instructor") or "",
                    }
                )
    classes_for_day.sort(key=lambda item: item.get("start_time") or "99:99")

    def _course_label(course_id: Any) -> str:
        c = course_map.get(str(course_id))
        if not c:
            return ""
        return f"{c.get('code', '')} {c.get('name', '')}".strip()

    assignments_all = [a for a in (data.get("assignments") or []) if isinstance(a, dict)]
    pending_assignments = [
        {
            "title": a.get("title"),
            "course": _course_label(a.get("courseId")),
            "status": a.get("status"),
            "priority": a.get("priority"),
            "due_date": a.get("dueDate"),
        }
        for a in assignments_all
        if str(a.get("status") or "").lower() not in ("completed", "done", "submitted")
    ]
    pending_assignments.sort(key=lambda item: str(item.get("due_date") or "9999"))

    tasks_all = [t for t in (data.get("tasks") or []) if isinstance(t, dict)]
    pending_tasks = [
        {
            "title": t.get("title"),
            "course": _course_label(t.get("courseId")),
            "priority": t.get("priority"),
            "due_date": t.get("dueDate"),
        }
        for t in tasks_all
        if not t.get("completed")
    ]
    pending_tasks.sort(key=lambda item: str(item.get("due_date") or "9999"))

    today_iso = dt.date.today().isoformat()
    exams_all = [e for e in (data.get("exams") or []) if isinstance(e, dict)]
    upcoming_exams = [
        {
            "name": e.get("name"),
            "course": _course_label(e.get("courseId")),
            "date": e.get("date"),
            "start_time": e.get("startTime"),
            "room": e.get("room") or e.get("building") or "",
        }
        for e in exams_all
        if str(e.get("date") or "") >= today_iso
    ]
    upcoming_exams.sort(key=lambda item: str(item.get("date") or "9999"))

    events_all = [ev for ev in (data.get("events") or []) if isinstance(ev, dict)]
    upcoming_events = [
        {
            "title": ev.get("title"),
            "start": ev.get("start"),
            "end": ev.get("end"),
            "location": ev.get("location") or "",
            "type": ev.get("type") or "",
        }
        for ev in events_all
        if str(ev.get("start") or "")[:10] >= today_iso
    ]
    upcoming_events.sort(key=lambda item: str(item.get("start") or "9999"))

    return {
        "status": "SUCCESS",
        "workspace_file": nook_path.name,
        "exported_at": data.get("exportedAt"),
        "target_date": target_date.isoformat(),
        "day_name": day_name,
        "classes": classes_for_day,
        "pending_assignments": pending_assignments,
        "total_assignments": len(assignments_all),
        "pending_tasks": pending_tasks[:10],
        "pending_tasks_count": len(pending_tasks),
        "upcoming_exams": upcoming_exams[:8],
        "total_exams_recorded": len(exams_all),
        "upcoming_events": upcoming_events[:8],
    }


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


@mcp.tool()
async def system_get_morning_briefing(location: str = "") -> dict[str, Any]:
    """Compile an executive morning briefing: time, weather, laptop health, reminders, and Study With Martin classes & deadlines."""
    import datetime as dt

    now_str = dt.datetime.now().strftime("%A, %B %d, %Y at %I:%M %p")
    weather = await system_get_weather(location)
    stats = system_get_stats(top_processes=3)
    reminders = system_list_reminders()
    study = study_get_schedule(0)
    return {
        "status": "SUCCESS",
        "local_time": now_str,
        "weather": weather,
        "system_health": {
            "cpu_percent": stats.get("cpu", {}).get("percent"),
            "ram_percent": stats.get("ram", {}).get("percent"),
            "disk_c_free_gb": stats.get("disk_c", {}).get("free_gb"),
            "battery": stats.get("battery"),
        },
        "pending_reminders": reminders.get("pending", []),
        "study_with_martin": {
            "status": study.get("status"),
            "workspace_file": study.get("workspace_file"),
            "day_name": study.get("day_name"),
            "classes_today": study.get("classes", []),
            "pending_assignments": study.get("pending_assignments", []),
            "pending_tasks_count": study.get("pending_tasks_count", 0),
            "pending_tasks": study.get("pending_tasks", [])[:5],
            "upcoming_exams": study.get("upcoming_exams", []),
        },
    }


@mcp.tool()
def knowledge_index_folder(folder_path: str = "") -> dict[str, Any]:
    """Index text, markdown, code, and Word (.docx) files in a laptop folder into JARVIS's local SQLite knowledge base."""
    from backend.brain.knowledge_base import LocalKnowledgeBase

    kb = LocalKnowledgeBase()
    try:
        if folder_path.strip():
            target = Path(folder_path.strip()).expanduser().resolve()
            return kb.index_folder(target)

        home = Path.home()
        onedrive = home / "OneDrive - University of East London"
        roots = [
            p
            for p in (
                onedrive / "Documents",
                onedrive / "Desktop" / "Projects",
                home / "Documents",
                _REPO_ROOT,
            )
            if p.is_dir()
        ]
        results = [kb.index_folder(r, max_files=250) for r in roots]
        return {
            "status": "SUCCESS",
            "indexed_roots": [str(r) for r in roots],
            "total_indexed_files": kb.total_files(),
            "details": results,
        }
    finally:
        kb.close()


@mcp.tool()
def knowledge_search(query: str, max_results: int = 5) -> dict[str, Any]:
    """Search JARVIS's local SQLite knowledge base across indexed notes, Word docs, and project files."""
    from backend.brain.knowledge_base import LocalKnowledgeBase

    kb = LocalKnowledgeBase()
    try:
        if kb.total_files() == 0:
            knowledge_index_folder("")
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


def _click_screen_xy(x: int, y: int) -> None:
    """Move cursor to physical screen coordinates (x, y) and perform a left click."""
    user32 = ctypes.windll.user32
    try:
        user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        pass
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    user32.mouse_event(0x0002, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTDOWN
    time.sleep(0.03)
    user32.mouse_event(0x0004, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTUP


@mcp.tool()
def system_click_ui_element(element_text: str, window_query: str = "", wait_seconds: float = 2.5) -> dict[str, Any]:
    """Focus an open app window and click a visible button, tab, or menu item by its text/label (e.g. 'Class Schedule')."""
    if os.name != "nt":
        return {"status": "ERROR", "error": "UI automation requires Windows OS."}
    target_text = (element_text or "").strip()
    if not target_text:
        return {"status": "ERROR", "error": "element_text must not be empty."}

    # Wait briefly if the app was just launched, then focus the target window
    deadline = time.time() + max(0.0, min(8.0, float(wait_seconds)))
    matched_win: dict[str, Any] | None = None
    if window_query.strip():
        while time.time() <= deadline:
            matched_win = _find_matching_window(window_query)
            if matched_win is not None:
                break
            time.sleep(0.35)
        if matched_win is not None:
            hwnd = int(matched_win["hwnd"])
            ctypes.windll.user32.ShowWindow(hwnd, 9)
            ctypes.windll.user32.SetForegroundWindow(hwnd)
            time.sleep(0.6)

    # 1. Try Windows UI Automation (DPI-aware; prefer exact & clickable control types)
    safe_query = target_text.replace("'", "''")
    hwnd_val = int(matched_win["hwnd"]) if matched_win else 0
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
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
$needle = '{safe_query}'.ToLowerInvariant()
$bestScore = -1
$bestOut = ''
for ($i = 0; $i -lt $all.Count; $i++) {{
    $el = $all.Item($i)
    $name = ($el.Current.Name | Out-String).Trim()
    if (-not $name) {{ continue }}
    $low = $name.ToLowerInvariant()
    if (-not $low.Contains($needle)) {{ continue }}
    $rect = $el.Current.BoundingRectangle
    if ($rect.Width -le 2 -or $rect.Height -le 2 -or [double]::IsInfinity($rect.Left)) {{ continue }}
    $ctrl = $el.Current.ControlType.ProgrammaticName
    $score = 0
    if ($low -eq $needle) {{ $score += 10 }}
    if ($ctrl -match 'Button|TabItem|MenuItem|ListItem|Hyperlink|TreeItem') {{ $score += 5 }}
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
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        out_line = (res.stdout or "").strip().splitlines()[0] if (res.stdout or "").strip() else ""
        if "|" in out_line and "," in out_line.split("|", 1)[0]:
            coords_part, matched_name = out_line.split("|", 1)
            cx_str, cy_str = coords_part.split(",", 1)
            cx, cy = int(cx_str), int(cy_str)
            _click_screen_xy(cx, cy)
            time.sleep(0.8)
            return {
                "status": "SUCCESS",
                "method": "win32_uia",
                "clicked_element": matched_name.strip(),
                "x": cx,
                "y": cy,
                "window": matched_win.get("title") if matched_win else None,
            }
    except Exception:  # noqa: BLE001
        pass

    # 2. Fallback: Capture screenshot + Gemini vision normalized coordinate detection
    cap = system_take_screenshot(f"jarvis_ui_{int(time.time())}")
    if cap.get("status") != "SUCCESS":
        return {"status": "ERROR", "error": f"UI element '{target_text}' not found via UIA and screenshot failed."}

    api_key = _read_env_setting("GEMINI_API_KEY")
    if not api_key or "your_" in api_key.lower():
        return {"status": "ERROR", "error": f"UI element '{target_text}' not found via UIA and GEMINI_API_KEY is missing."}

    try:
        from google import genai
        from google.genai import types

        img_bytes = Path(cap["path"]).read_bytes()
        client = genai.Client(api_key=api_key)
        flash_model = _read_env_setting("GEMINI_FLASH_MODEL") or "gemini-3.5-flash-lite"
        resp = client.models.generate_content(
            model=flash_model,
            contents=[
                types.Part.from_bytes(data=img_bytes, mime_type="image/png"),
                (
                    f"Locate the UI button, tab, link, or menu item labeled '{target_text}' on screen. "
                    "Reply ONLY with valid JSON: {\"found\": true, \"x\": <0-1000>, \"y\": <0-1000>} "
                    "where x and y are normalized 0..1000 center coordinates, or {\"found\": false}."
                ),
            ],
        )
        raw_txt = (getattr(resp, "text", None) or "").strip()
        m = re.search(r"\{.*\}", raw_txt, flags=re.DOTALL)
        if m:
            parsed = json.loads(m.group(0))
            if parsed.get("found"):
                ctypes.windll.user32.SetProcessDPIAware()
                sw = ctypes.windll.user32.GetSystemMetrics(0)
                sh = ctypes.windll.user32.GetSystemMetrics(1)
                cx = int(float(parsed["x"]) / 1000.0 * sw)
                cy = int(float(parsed["y"]) / 1000.0 * sh)
                _click_screen_xy(cx, cy)
                return {
                    "status": "SUCCESS",
                    "method": "gemini_vision",
                    "clicked_element": target_text,
                    "x": cx,
                    "y": cy,
                    "window": matched_win.get("title") if matched_win else None,
                }
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "error": f"UI click fallback failed: {exc}"}

    return {"status": "ERROR", "error": f"Could not locate UI element '{target_text}' on screen."}


@mcp.tool()
async def system_send_telegram_image(image_path: str = "", caption: str = "") -> dict[str, Any]:
    """Send an image file or a fresh laptop screenshot directly to the user's configured Telegram chat."""
    token = _read_env_setting("TELEGRAM_BOT_TOKEN")
    chat_id = _read_env_setting("TELEGRAM_ALLOWED_CHAT_ID")
    if not token or "your_" in token.lower() or not chat_id:
        return {
            "status": "NEEDS_SETUP",
            "error": "TELEGRAM_BOT_TOKEN and TELEGRAM_ALLOWED_CHAT_ID must be configured in .env.",
        }

    if image_path.strip():
        target = Path(image_path.strip()).expanduser().resolve()
        if not target.is_file():
            return {"status": "ERROR", "error": f"Image file not found: {target}"}
    else:
        cap = system_take_screenshot(f"jarvis_tg_{int(time.time())}")
        if cap.get("status") != "SUCCESS":
            return cap
        target = Path(cap["path"])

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
def system_mouse_action(action: str, x: int = -1, y: int = -1, scroll_amount: int = 4) -> dict[str, Any]:
    """Control mouse cursor and wheel directly. Valid actions: get_position, move, click, right_click, double_click, scroll_up, scroll_down."""
    if os.name != "nt":
        return {"status": "ERROR", "error": "Mouse control requires Windows OS."}
    user32 = ctypes.windll.user32
    try:
        user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        pass

    class _POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    act = (action or "").strip().lower()
    if act == "get_position":
        pt = _POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return {"status": "SUCCESS", "action": act, "x": int(pt.x), "y": int(pt.y)}

    if x >= 0 and y >= 0:
        user32.SetCursorPos(int(x), int(y))
        time.sleep(0.03)

    pt = _POINT()
    user32.GetCursorPos(ctypes.byref(pt))

    if act == "move":
        return {"status": "SUCCESS", "action": act, "x": int(pt.x), "y": int(pt.y)}
    if act == "click":
        user32.mouse_event(0x0002, 0, 0, 0, 0)
        time.sleep(0.02)
        user32.mouse_event(0x0004, 0, 0, 0, 0)
    elif act == "double_click":
        for _ in range(2):
            user32.mouse_event(0x0002, 0, 0, 0, 0)
            time.sleep(0.02)
            user32.mouse_event(0x0004, 0, 0, 0, 0)
            time.sleep(0.04)
    elif act == "right_click":
        user32.mouse_event(0x0008, 0, 0, 0, 0)
        time.sleep(0.02)
        user32.mouse_event(0x0010, 0, 0, 0, 0)
    elif act in ("scroll_up", "scroll_down"):
        notches = max(1, min(30, int(scroll_amount)))
        delta = notches * 120 if act == "scroll_up" else -(notches * 120)
        user32.mouse_event(0x0800, 0, 0, delta, 0)  # MOUSEEVENTF_WHEEL
    else:
        return {"status": "ERROR", "error": "Supported mouse actions: get_position, move, click, right_click, double_click, scroll_up, scroll_down."}

    return {"status": "SUCCESS", "action": act, "x": int(pt.x), "y": int(pt.y)}


_KEY_VK_MAP: dict[str, int] = {
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "shift": 0x10,
    "win": 0x5B,
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "home": 0x24,
    "end": 0x23,
    "pgup": 0x21,
    "pgdn": 0x22,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f11": 0x7A,
    "f12": 0x7B,
}


@mcp.tool()
def system_keyboard_action(action: str, text: str = "", keys: str = "") -> dict[str, Any]:
    """Type unicode text or press keyboard shortcuts/hotkeys in the active window (actions: 'type', 'hotkey', e.g. keys='ctrl+c' or 'alt+tab')."""
    if os.name != "nt":
        return {"status": "ERROR", "error": "Keyboard control requires Windows OS."}
    act = (action or "").strip().lower()
    user32 = ctypes.windll.user32

    if act == "type":
        clean_text = text or ""
        if not clean_text:
            return {"status": "ERROR", "error": "text must not be empty for 'type' action."}

        class _KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", ctypes.c_ushort),
                ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
            ]

        class _INPUT_UNION(ctypes.Union):
            _fields_ = [("ki", _KEYBDINPUT), ("pad", ctypes.c_ubyte * 28)]

        class _INPUT(ctypes.Structure):
            _fields_ = [("type", ctypes.c_ulong), ("union", _INPUT_UNION)]

        inputs: list[_INPUT] = []
        extra = ctypes.c_ulong(0)
        for ch in clean_text[:2000]:
            code = ord(ch)
            for flags in (0x0004, 0x0004 | 0x0002):  # KEYEVENTF_UNICODE, KEYEVENTF_KEYUP
                ki = _KEYBDINPUT(wVk=0, wScan=code, dwFlags=flags, time=0, dwExtraInfo=ctypes.pointer(extra))
                inputs.append(_INPUT(type=1, union=_INPUT_UNION(ki=ki)))
        arr = (_INPUT * len(inputs))(*inputs)
        user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT))
        return {"status": "SUCCESS", "action": "type", "chars_typed": len(clean_text[:2000])}

    if act == "hotkey":
        parts = [p.strip().lower() for p in (keys or "").split("+") if p.strip()]
        if not parts:
            return {"status": "ERROR", "error": "keys must not be empty for 'hotkey' action (e.g. 'ctrl+s')."}
        vks: list[int] = []
        for p in parts:
            if p in _KEY_VK_MAP:
                vks.append(_KEY_VK_MAP[p])
            elif len(p) == 1 and p.isalnum():
                vks.append(ord(p.upper()))
            else:
                return {"status": "ERROR", "error": f"Unknown key token '{p}'."}
        for vk in vks:
            user32.keybd_event(vk, 0, 0, 0)
            time.sleep(0.02)
        for vk in reversed(vks):
            user32.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)
            time.sleep(0.02)
        return {"status": "SUCCESS", "action": "hotkey", "keys": "+".join(parts)}

    return {"status": "ERROR", "error": "Supported actions: 'type', 'hotkey'."}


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
        for href, lbl in re.findall(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', raw_html, flags=re.IGNORECASE | re.DOTALL)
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


@mcp.tool()
def system_software_search(query: str) -> dict[str, Any]:
    """Search available Windows software packages or check installed programs via winget."""
    q = (query or "").strip()
    args = ["winget", "list", "--accept-source-agreements"] if not q else ["winget", "search", q, "--accept-source-agreements"]
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=20, check=False)
        lines = [line for line in (res.stdout or "").splitlines() if line.strip()]
        return {"status": "SUCCESS" if res.returncode == 0 else "ERROR", "output": "\n".join(lines[:35])}
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "error": str(exc)}


@mcp.tool()
def system_install_software(package_id_or_name: str, action: str = "install") -> dict[str, Any]:
    """Install, upgrade, or uninstall Windows software via winget (high-risk tool gated by PreExecutionSafetyGate)."""
    pkg = (package_id_or_name or "").strip()
    act = (action or "install").strip().lower()
    if not pkg or act not in ("install", "upgrade", "uninstall"):
        return {"status": "ERROR", "error": "Provide package_id_or_name and action in ('install', 'upgrade', 'uninstall')."}
    cmd = ["winget", act, pkg, "--silent", "--accept-package-agreements", "--accept-source-agreements"]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
        return {
            "status": "SUCCESS" if res.returncode == 0 else "ERROR",
            "action": act,
            "package": pkg,
            "exit_code": res.returncode,
            "output": (res.stdout or res.stderr or "").strip()[-3000:],
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "error": str(exc)}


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


@mcp.tool()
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


def main() -> None:
    """Run the Laptop System MCP server over stdio."""
    threading.Thread(target=_discover_installed_apps, name="app-cache-warm", daemon=True).start()
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
