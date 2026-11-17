"""AsyncExitStack MCP stdio/SSE client pool using the official mcp Python SDK.

TODO: Implement MCPClientPool to load mcp_servers.json, discover tools,
      and enforce PreExecutionSafetyGate on tool invocation.
"""


class MCPClientPool:
    """Manages connections to configured MCP servers and aggregates tool schemas."""

    async def initialize(self) -> None:
        raise NotImplementedError("TODO: Implement MCPClientPool.initialize")

    async def call_tool(self, tool_name: str, arguments: dict, ws_broadcast_fn, telegram_notify_fn) -> dict:
        raise NotImplementedError("TODO: Implement MCPClientPool.call_tool")

    async def close(self) -> None:
        raise NotImplementedError("TODO: Implement MCPClientPool.close")
