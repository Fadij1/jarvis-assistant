"""Pre-execution confirmation interceptor for high-risk MCP tools."""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import re
import uuid
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

from backend.config import BUILTIN_HIGH_RISK_TOOLS

logger = logging.getLogger(__name__)

WsBroadcastFn = Callable[[str, dict[str, Any]], Awaitable[None] | None]
TelegramNotifyFn = Callable[[dict[str, Any]], Awaitable[None] | None]


# Files that run code when Windows opens them.
_RUNNABLE_SUFFIXES = {
    ".appref-ms", ".bat", ".cmd", ".com", ".cpl", ".exe", ".hta", ".inf", ".jar", ".js", ".jse",
    ".lnk", ".msc", ".msi", ".msp", ".pif", ".ps1", ".psm1", ".py", ".pyw", ".reg", ".scr", ".sh",
    ".url", ".vbe", ".vbs", ".wsf", ".wsh",
}  # fmt: skip
# Apps that run whatever file they are handed, whatever its extension.
_SCRIPT_HOST_RE = re.compile(
    r"\b(?:cmd|command prompt|powershell|pwsh|terminal|wt|bash|wsl|python\w*|py|node|deno|bun|ruby|perl|"
    r"java\w*|wscript|cscript|mshta|rundll32|regsvr32|msiexec)\b",
    flags=re.IGNORECASE,
)


def opens_runnable_file(tool_name: str, tool_args: dict[str, Any] | None) -> bool:
    """Return True when an "open" tool call would start a program or script rather than show a file."""
    if not isinstance(tool_args, dict):
        return False
    if tool_name == "system_open_path":
        raw_target = tool_args.get("path")
    elif tool_name == "system_open_app":
        raw_target = tool_args.get("target_path")
    else:
        return False

    # Windows ignores trailing dots and spaces, so "run.bat. " still runs run.bat
    target = str(raw_target or "").strip().strip("\"'").rstrip(" .")
    if not target:
        return False
    try:
        resolved = Path(target).expanduser().resolve()
        if resolved.is_dir():
            return False
        suffixes = {Path(target).suffix.lower(), resolved.suffix.lower()}
    except (OSError, ValueError):
        return True
    if suffixes & _RUNNABLE_SUFFIXES:
        return True
    app_name = re.sub(r"[_\-.]+", " ", str(tool_args.get("app_name") or ""))
    return tool_name == "system_open_app" and bool(_SCRIPT_HOST_RE.search(app_name))


_TERMINALS = {
    "alacritty.exe", "bash.exe", "cmd.exe", "conhost.exe", "mintty.exe", "openconsole.exe", "powershell.exe",
    "powershell_ise.exe", "putty.exe", "pwsh.exe", "ubuntu.exe", "warp.exe", "wezterm-gui.exe",
    "windowsterminal.exe", "wsl.exe", "wt.exe",
}  # fmt: skip


def controls_a_terminal(tool_name: str, tool_args: dict[str, Any] | None) -> bool:
    """Return True when the mouse or keyboard would be used to run a command, which always needs approval."""
    args = tool_args if isinstance(tool_args, dict) else {}
    action = str(args.get("action") or "").strip().lower()
    if tool_name == "system_keyboard_action":
        keys = set(re.split(r"[\s+]+", str(args.get("keys") or "").lower()))
        if action == "hotkey" and keys & {"win", "windows", "super"} and keys & {"r", "x"}:
            return True  # opens the Run box or the menu with the terminals
    elif tool_name != "system_mouse_action" or action not in ("right_click", "middle_click"):  # these paste
        return False
    if os.name != "nt":
        return False
    from backend.mcp_client.custom_servers import system_mcp

    window_query = str(args.get("window_query") or "")
    try:
        if tool_name == "system_mouse_action" and not window_query.strip():
            target = system_mcp.find_mouse_target(args.get("x"), args.get("y"))
        else:
            target = system_mcp.find_input_target(window_query)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not tell which window %s is for: %s", tool_name, exc)
        return True
    if target is None:
        return False
    process = str(target.get("process_name") or "").lower()
    return process in _TERMINALS or (process == "explorer.exe" and target.get("title") == "Run")


class PreExecutionSafetyGate:
    """Intercepts high-risk tool calls and awaits explicit user approval via HUD or Telegram."""

    def __init__(
        self,
        high_risk_tools: list[str],
        timeout_sec: int = 120,
        allowlisted_folders: Sequence[Path | str] | None = None,
    ) -> None:
        self.high_risk_tools: set[str] = set(BUILTIN_HIGH_RISK_TOOLS) | {
            t.strip() for t in high_risk_tools if t.strip()
        }
        self.timeout_sec = int(timeout_sec)
        self.allowlisted_folders: list[Path] = [
            Path(p).expanduser().resolve() for p in (allowlisted_folders or [])
        ]
        self.pending_confirmations: dict[str, asyncio.Future[bool]] = {}
        self.pending_payloads: dict[str, dict[str, Any]] = {}

    def is_within_allowlisted_folder(self, raw_path: str | Path) -> bool:
        """Return True when `raw_path` resolves inside one of `allowlisted_folders`."""
        if not self.allowlisted_folders:
            return False
        try:
            candidate = Path(str(raw_path)).expanduser().resolve()
        except Exception:  # noqa: BLE001
            return False
        for root in self.allowlisted_folders:
            try:
                if candidate == root or candidate.is_relative_to(root):
                    return True
            except Exception:  # noqa: BLE001
                continue
        return False

    def requires_confirmation(
        self,
        tool_name: str,
        tool_args: dict[str, Any] | None = None,
    ) -> bool:
        """Return True when `tool_name` requires user approval before execution."""
        if opens_runnable_file(tool_name, tool_args) or controls_a_terminal(tool_name, tool_args):
            return True
        if tool_name not in self.high_risk_tools:
            return False
        if tool_name == "write_file" and isinstance(tool_args, dict):
            target_path = tool_args.get("path")
            if isinstance(target_path, str) and target_path.strip():
                if self.is_within_allowlisted_folder(target_path):
                    return False
        return True

    async def request_approval(
        self,
        tool_name: str,
        tool_args: dict[str, Any],
        ws_broadcast_fn: WsBroadcastFn | None = None,
        telegram_notify_fn: TelegramNotifyFn | None = None,
    ) -> bool:
        """Broadcast CONFIRMATION_REQUIRED and wait up to `timeout_sec` for user decision."""
        req_id = str(uuid.uuid4())[:8]
        loop = asyncio.get_running_loop()
        future: asyncio.Future[bool] = loop.create_future()
        payload: dict[str, Any] = {
            "request_id": req_id,
            "tool_name": tool_name,
            "arguments": dict(tool_args or {}),
            "timeout_seconds": self.timeout_sec,
        }
        self.pending_confirmations[req_id] = future
        self.pending_payloads[req_id] = payload

        if ws_broadcast_fn is not None:
            try:
                res = ws_broadcast_fn("CONFIRMATION_REQUIRED", payload)
                if inspect.isawaitable(res):
                    await res
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed broadcasting CONFIRMATION_REQUIRED to HUD: %s", exc)

        if telegram_notify_fn is not None:
            try:
                res = telegram_notify_fn(payload)
                if inspect.isawaitable(res):
                    await res
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed sending confirmation prompt to Telegram: %s", exc)

        try:
            approved = await asyncio.wait_for(future, timeout=self.timeout_sec)
            return bool(approved)
        except asyncio.TimeoutError:
            logger.info("Safety confirmation %s for tool '%s' timed out.", req_id, tool_name)
            return False
        finally:
            self.pending_confirmations.pop(req_id, None)
            self.pending_payloads.pop(req_id, None)

    def resolve(self, request_id: str, approved: bool) -> bool:
        """Resolve a pending confirmation request idempotently."""
        fut = self.pending_confirmations.get(request_id)
        if fut is not None and not fut.done():
            fut.set_result(bool(approved))
            return True
        return False
