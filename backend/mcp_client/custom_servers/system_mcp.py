"""Custom FastMCP server for Windows 11 laptop personal-assistant controls."""

from __future__ import annotations

import ctypes
import html
import os
import re
import shutil
import subprocess
import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any

import httpx
import psutil
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("laptop-system")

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

_SCREENSHOT_DIR = Path("C:/Users/fadij/Desktop/JarvisWorkspace/screenshots")

_ALLOWLISTED_APPS: dict[str, list[str]] = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "explorer": ["explorer.exe"],
    "files": ["explorer.exe"],
    "terminal": ["wt.exe"],
    "wt": ["wt.exe"],
    "powershell": ["powershell.exe"],
    "cmd": ["cmd.exe"],
    "taskmgr": ["taskmgr.exe"],
    "settings": ["cmd.exe", "/c", "start", "", "ms-settings:"],
    "browser": ["cmd.exe", "/c", "start", "", "https://www.google.com"],
    "edge": ["cmd.exe", "/c", "start", "", "msedge"],
    "chrome": ["cmd.exe", "/c", "start", "", "chrome"],
    "brave": ["cmd.exe", "/c", "start", "", "brave"],
    "spotify": ["cmd.exe", "/c", "start", "", "spotify:"],
    "whatsapp": ["cmd.exe", "/c", "start", "", "whatsapp:"],
    "discord": ["cmd.exe", "/c", "start", "", "discord:"],
    "vscode": ["code"],
    "code": ["code"],
    "antigravity": ["D:/Antigravity/bin/antigravity.cmd"],
}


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
    """Launch an allowlisted Windows 11 desktop application (e.g. notepad, calculator, explorer, terminal, browser, edge, chrome, spotify, vscode, antigravity, settings)."""
    key = app_name.strip().lower()
    cmd_template = _ALLOWLISTED_APPS.get(key)
    if cmd_template is None:
        return {
            "status": "DENIED",
            "app_name": app_name,
            "allowed_apps": sorted(_ALLOWLISTED_APPS.keys()),
            "error": f"Application '{app_name}' is not in the allowlisted desktop apps.",
        }

    cmd = list(cmd_template)
    resolved_exe = shutil.which(cmd[0]) or cmd[0]
    cmd[0] = resolved_exe
    if target_path.strip():
        cmd.append(target_path.strip())

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        return {
            "status": "SUCCESS",
            "app_name": key,
            "pid": proc.pid,
            "command": cmd,
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "app_name": key, "error": str(exc)}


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
    """Capture a PNG screenshot of the primary screen into C:/Users/fadij/Desktop/JarvisWorkspace/screenshots/."""
    _SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", filename.strip()).strip("_")
    if not safe_name:
        safe_name = f"screenshot_{int(time.time())}"
    out_path = (_SCREENSHOT_DIR / f"{safe_name}.png").resolve()

    ps_script = (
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
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
