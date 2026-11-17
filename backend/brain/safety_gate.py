"""Pre-execution confirmation interceptor for high-risk MCP tools.

TODO: Implement PreExecutionSafetyGate using asyncio.Future resolved via HUD or Telegram.
"""


class PreExecutionSafetyGate:
    """Intercepts high-risk tool calls and awaits explicit user confirmation."""

    def requires_confirmation(self, tool_name: str) -> bool:
        raise NotImplementedError("TODO: Implement PreExecutionSafetyGate.requires_confirmation")

    async def request_approval(self, tool_name: str, tool_args: dict, ws_broadcast_fn, telegram_notify_fn) -> bool:
        raise NotImplementedError("TODO: Implement PreExecutionSafetyGate.request_approval")

    def resolve(self, request_id: str, approved: bool) -> bool:
        raise NotImplementedError("TODO: Implement PreExecutionSafetyGate.resolve")
