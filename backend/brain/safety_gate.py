"""Pre-execution confirmation interceptor for high-risk MCP tools."""

from __future__ import annotations

import asyncio
import inspect
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

logger = logging.getLogger(__name__)

WsBroadcastFn = Callable[[str, dict[str, Any]], Awaitable[None] | None]
TelegramNotifyFn = Callable[[dict[str, Any]], Awaitable[None] | None]


class PreExecutionSafetyGate:
    """Intercepts high-risk tool calls and awaits explicit user approval via HUD or Telegram."""

    def __init__(self, high_risk_tools: list[str], timeout_sec: int = 120) -> None:
        self.high_risk_tools: set[str] = {t.strip() for t in high_risk_tools if t.strip()}
        self.timeout_sec = int(timeout_sec)
        self.pending_confirmations: dict[str, asyncio.Future[bool]] = {}
        self.pending_payloads: dict[str, dict[str, Any]] = {}

    def requires_confirmation(self, tool_name: str) -> bool:
        """Return True when `tool_name` is listed in HIGH_RISK_TOOLS."""
        return tool_name in self.high_risk_tools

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
