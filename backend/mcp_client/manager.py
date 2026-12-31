"""AsyncExitStack MCP stdio client pool using the official mcp Python SDK."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import logging
import os
import shutil
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from backend.brain.safety_gate import PreExecutionSafetyGate
from backend.config import REPO_ROOT, Settings, get_settings
from backend.paths import expand_server_args
from backend.state_machine import (
     VALID_TRANSITIONS,
    AssistantState,
    EventType,
    JarvisStateMachine,
)

logger = logging.getLogger(__name__)

WsBroadcastFn = Callable[[str, dict[str, Any]], Awaitable[None] | None]
TelegramNotifyFn = Callable[[dict[str, Any]], Awaitable[None] | None]


# Tools that legitimately need longer than the default limit (seconds).
_SLOW_TOOL_TIMEOUTS_SEC: dict[str, float] = {
    "agent_delegate": 600.0,
    "agent_run_pipeline": 900.0,
    "research_topic": 240.0,
    "research_compare_products": 180.0,
    "research_extract_sources": 180.0,
    "research_fact_check": 180.0,
    "research_read_website": 90.0,
    "research_create_report": 300.0,
    "monitor_check_now": 300.0,
    "knowledge_index_folder": 600.0,
    "knowledge_search": 300.0,  # the first search builds the index
    "doc_read_and_extract": 120.0,
    "doc_summarize_or_ask": 120.0,
    "doc_compare": 120.0,
    "doc_convert_format": 120.0,
    "memory_daily_summary": 90.0,
    "system_install_software": 150.0,
    "system_run_command": 75.0,
    "antigravity_run_command": 75.0,
    "system_analyze_screen": 90.0,
    "system_browser_search_and_capture": 90.0,
    "system_click_ui_element": 90.0,
    "system_keyboard_action": 90.0,
}


@dataclass
class _ServerHandle:
    """Tracks an active MCP stdio server running in its own isolated asyncio task."""

    name: str
    config: dict[str, Any]
    session: ClientSession
    stop_event: asyncio.Event
    runner_task: asyncio.Task[None]
    tool_names: list[str] = field(default_factory=list)

    async def close(self) -> None:
        """Close the stdio_client & ClientSession inside the exact task that entered them."""
        self.stop_event.set()
        if not self.runner_task.done():
            with contextlib.suppress(BaseException):
                await asyncio.wait_for(self.runner_task, timeout=5.0)
        if not self.runner_task.done():
            self.runner_task.cancel()
            with contextlib.suppress(BaseException):
                await self.runner_task


def _inline_refs(node: Any, defs: dict[str, Any], depth: int = 0) -> Any:
    """Replace "$ref" pointers with what they point to, because the definitions aren't sent along."""
    if isinstance(node, list):
        return [_inline_refs(item, defs, depth) for item in node]
    if not isinstance(node, dict):
        return node
    ref = node.get("$ref")
    if isinstance(ref, str):
        found = defs.get(ref.rsplit("/", 1)[-1])
        if not isinstance(found, dict) or depth > 5:
            return {"type": "object"}
        node = {**found, **{k: v for k, v in node.items() if k != "$ref"}}
        depth += 1
    return {k: _inline_refs(v, defs, depth) for k, v in node.items()}


def _compact_property(prop: dict[str, Any]) -> dict[str, Any]:
    """Keep what the model needs to fill in one argument. An optional argument keeps its real type."""
    kind = prop.get("type")
    if isinstance(kind, list):
        kinds = [k for k in kind if k != "null"]
        prop = {**prop, "type": kinds[0]} if len(kinds) == 1 else {**prop, "anyOf": [{"type": k} for k in kinds]}
        kind = prop["type"] if len(kinds) == 1 else None

    entry: dict[str, Any] = {}
    if kind is None:
        options = [
            o for o in (prop.get("anyOf") or prop.get("oneOf") or []) if isinstance(o, dict) and o.get("type") != "null"
        ]
        if len(options) == 1:
            entry = _compact_property(options[0])
        elif options:
            entry = {"anyOf": [_compact_property(o) for o in options]}
        else:
            entry = {"type": "string"}
    else:
        entry["type"] = kind
        if kind == "array":
            entry["items"] = prop.get("items") or {}
        for detail in ("properties", "required", "additionalProperties"):
            if kind == "object" and detail in prop:
                entry[detail] = prop[detail]
    desc = prop.get("description")
    if isinstance(desc, str) and desc.strip():
        entry["description"] = desc.strip()[:90]
    if "enum" in prop:
        entry["enum"] = prop["enum"]
    return entry


def _normalize_parameters_schema(raw_schema: Any) -> dict[str, Any]:
    """Ensure tool inputSchema is a compact, valid JSON Schema object for OpenAI/Groq/OpenRouter."""
    if not isinstance(raw_schema, dict):
        return {"type": "object", "properties": {}}
    schema: dict[str, Any] = {
        "type": raw_schema.get("type", "object"),
        "properties": {},
    }
    defs = {**(raw_schema.get("definitions") or {}), **(raw_schema.get("$defs") or {})}
    raw_props = raw_schema.get("properties")
    if isinstance(raw_props, dict):
        schema["properties"] = {
            str(name): _compact_property(_inline_refs(prop, defs))
            for name, prop in raw_props.items()
            if isinstance(prop, dict)
        }
    required = raw_schema.get("required")
    if isinstance(required, list) and required:
        schema["required"] = list(required)
    return schema


def _extract_mcp_result_payload(call_result: Any) -> tuple[bool, Any]:
    """Extract (is_error, structured_payload) from an MCP CallToolResult."""
    is_error = bool(getattr(call_result, "isError", False))
    content_items = getattr(call_result, "content", None) or []
    extracted: list[Any] = []

    for item in content_items:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            stripped = text.strip()
            if stripped.startswith(("{", "[")):
                try:
                    extracted.append(json.loads(stripped))
                    continue
                except json.JSONDecodeError:
                    pass
            extracted.append(text)
        elif hasattr(item, "model_dump"):
            extracted.append(item.model_dump(mode="json"))
        else:
            extracted.append(str(item))

    if len(extracted) == 1:
        return is_error, extracted[0]
    return is_error, extracted


class MCPClientPool:
    """Manages connections to configured MCP servers, aggregates schemas, and enforces safety gating."""

    def __init__(
        self,
        config_path: Path | None = None,
        *,
        settings: Settings | None = None,
        safety_gate: PreExecutionSafetyGate | None = None,
        state_machine: JarvisStateMachine | None = None,
        tool_timeout_sec: float = 45.0,
        startup_timeout_sec: float = 20.0,
    ) -> None:
        self.settings = settings or get_settings()
        self.config_path = config_path or (REPO_ROOT / "mcp_servers.json")
        self.safety_gate = safety_gate or PreExecutionSafetyGate(
            high_risk_tools=self.settings.HIGH_RISK_TOOLS,
            timeout_sec=self.settings.CONFIRMATION_TIMEOUT_SECONDS,
            allowlisted_folders=self.settings.ALLOWLISTED_FOLDERS,
        )
        self.state_machine = state_machine
        self.tool_timeout_sec = float(tool_timeout_sec)
        self.startup_timeout_sec = float(startup_timeout_sec)

        self._servers: dict[str, _ServerHandle] = {}
        self._server_configs: dict[str, dict[str, Any]] = {}
        self.tool_to_server: dict[str, str] = {}
        self.openai_tools: list[dict[str, Any]] = []
        self.gemini_tools: list[dict[str, Any]] = []
        self._tool_schemas_by_server: dict[str, list[dict[str, Any]]] = {}
        self._lock = asyncio.Lock()
        self._reconnect_locks: dict[str, asyncio.Lock] = {}

    def _timeout_for(self, tool_name: str) -> float:
        return max(self.tool_timeout_sec, _SLOW_TOOL_TIMEOUTS_SEC.get(tool_name, 0.0))

    @property
    def active_servers(self) -> list[str]:
        """Return names of currently connected MCP servers."""
        return list(self._servers.keys())

    async def initialize(self) -> None:
        """Load mcp_servers.json and connect all enabled MCP servers with error isolation."""
        if not self.config_path.is_file():
            logger.warning("mcp_servers.json not found at %s; starting with 0 MCP servers.", self.config_path)
            return

        raw_cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
        servers_map = raw_cfg.get("mcpServers", {})
        if not isinstance(servers_map, dict):
            return

        for server_name, server_cfg in servers_map.items():
            if not isinstance(server_cfg, dict):
                continue
            if bool(server_cfg.get("disabled", False)):
                logger.info("Skipping disabled MCP server '%s'.", server_name)
                continue
            self._server_configs[server_name] = server_cfg
            await self._connect_server(server_name, server_cfg)

        self._rebuild_aggregated_schemas()
        logger.info(
            "MCPClientPool initialized: %d active server(s) (%s), %d total tool(s).",
            len(self._servers),
            ", ".join(self.active_servers) or "none",
            len(self.openai_tools),
        )

    async def _connect_server(self, server_name: str, server_cfg: dict[str, Any]) -> bool:
        """Connect a single stdio MCP server inside its own isolated asyncio task."""
        raw_cmd = expand_server_args([str(server_cfg.get("command", "")).strip()], [])[0]
        if not raw_cmd:
            logger.warning("MCP server '%s' has no command; skipping.", server_name)
            return False

        resolved_cmd = shutil.which(raw_cmd) or raw_cmd
        raw_args = server_cfg.get("args", [])
        args = [str(a) for a in raw_args] if isinstance(raw_args, list) else []
        args = expand_server_args(args, self.settings.ALLOWLISTED_FOLDERS)

        env = dict(os.environ)
        extra_env = server_cfg.get("env")
        if isinstance(extra_env, dict):
            for k, v in extra_env.items():
                env[str(k)] = str(v)

        loop = asyncio.get_running_loop()
        ready_fut: asyncio.Future[tuple[ClientSession, Any]] = loop.create_future()
        stop_event = asyncio.Event()

        async def _runner() -> None:
            stack = AsyncExitStack()
            try:
                params = StdioServerParameters(command=resolved_cmd, args=args, env=env)
                read_stream, write_stream = await stack.enter_async_context(stdio_client(params))
                session = await stack.enter_async_context(ClientSession(read_stream, write_stream))
                await asyncio.wait_for(session.initialize(), timeout=self.startup_timeout_sec)
                tools_resp = await asyncio.wait_for(session.list_tools(), timeout=self.startup_timeout_sec)
                if not ready_fut.done():
                    ready_fut.set_result((session, tools_resp))
                await stop_event.wait()
            except BaseException as exc:  # noqa: BLE001
                if not ready_fut.done():
                    ready_fut.set_exception(exc)
            finally:
                with contextlib.suppress(BaseException):
                    await stack.aclose()

        runner_task = asyncio.create_task(_runner(), name=f"mcp-server-{server_name}")
        try:
            session, tools_resp = await asyncio.wait_for(
                ready_fut, timeout=self.startup_timeout_sec + 5.0
            )
        except BaseException as exc:  # noqa: BLE001
            stop_event.set()
            if not runner_task.done():
                runner_task.cancel()
                with contextlib.suppress(BaseException):
                    await runner_task
            if isinstance(exc, asyncio.CancelledError):
                raise
            logger.warning("MCP server '%s' failed to start (skipping): %s", server_name, exc)
            return False

        discovered_names: list[str] = []
        server_schemas: list[dict[str, Any]] = []
        for tool in getattr(tools_resp, "tools", []) or []:
            t_name = str(getattr(tool, "name", "")).strip()
            if not t_name:
                continue
            t_desc = str(getattr(tool, "description", "") or f"MCP tool {t_name} ({server_name})")
            t_desc = t_desc.strip().splitlines()[0][:140]
            t_params = _normalize_parameters_schema(getattr(tool, "inputSchema", None))
            discovered_names.append(t_name)
            server_schemas.append(
                {
                    "name": t_name,
                    "description": t_desc,
                    "parameters": t_params,
                }
            )

        self._servers[server_name] = _ServerHandle(
            name=server_name,
            config=server_cfg,
            session=session,
            stop_event=stop_event,
            runner_task=runner_task,
            tool_names=discovered_names,
        )
        self._tool_schemas_by_server[server_name] = server_schemas
        logger.info("Connected MCP server '%s' with %d tool(s).", server_name, len(discovered_names))
        return True

    def _rebuild_aggregated_schemas(self) -> None:
        """Rebuild unified OpenAI and Gemini tool declaration lists across connected servers."""
        self.tool_to_server.clear()
        self.openai_tools.clear()
        self.gemini_tools.clear()

        for server_name, schemas in self._tool_schemas_by_server.items():
            if server_name not in self._servers:
                continue
            for item in schemas:
                t_name = item["name"]
                self.tool_to_server[t_name] = server_name
                self.openai_tools.append(
                    {
                        "type": "function",
                        "function": {
                            "name": t_name,
                            "description": item["description"],
                            "parameters": item["parameters"],
                        },
                    }
                )
                self.gemini_tools.append(
                    {
                        "name": t_name,
                        "description": item["description"],
                        "parameters": item["parameters"],
                    }
                )

    async def _reconnect_server(self, server_name: str) -> bool:
        """Close a crashed stdio server handle and respawn it from saved config."""
        cfg = self._server_configs.get(server_name)
        if cfg is None:
            return False
        old_handle = self._servers.pop(server_name, None)
        if old_handle is not None:
            with contextlib.suppress(BaseException):
                await old_handle.close()
        logger.warning("Reconnecting crashed MCP stdio server '%s'...", server_name)
        ok = await self._connect_server(server_name, cfg)
        self._rebuild_aggregated_schemas()
        return ok

    async def _emit_tool_status(
        self,
        ws_broadcast_fn: WsBroadcastFn | None,
        payload: dict[str, Any],
    ) -> None:
        if ws_broadcast_fn is not None:
            try:
                res = ws_broadcast_fn(EventType.TOOL_STATUS.value, payload)
                if inspect.isawaitable(res):
                    await res
            except Exception as exc:  # noqa: BLE001
                logger.debug("Failed broadcasting TOOL_STATUS: %s", exc)
        elif self.state_machine is not None:
            await self.state_machine.emit_event(EventType.TOOL_STATUS, payload)

    async def _transition_state_safe(
        self,
        target: AssistantState,
        payload: dict[str, Any] | None = None,
    ) -> None:
        if self.state_machine is None:
            return
        allowed = VALID_TRANSITIONS.get(self.state_machine.state, frozenset())
        if target in allowed:
            await self.state_machine.transition_to(target, payload)

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        ws_broadcast_fn: WsBroadcastFn | None = None,
        telegram_notify_fn: TelegramNotifyFn | None = None,
        emit_hud_state: bool = True,
    ) -> dict[str, Any]:
        """Execute an MCP tool with PreExecutionSafetyGate interception, timeout, and crash recovery."""
        args = dict(arguments or {})
        server_name = self.tool_to_server.get(tool_name)
        reconnecting = self._reconnect_locks.get(server_name or "")
        if reconnecting is not None and reconnecting.locked():
            async with reconnecting:
                pass  # another call is restarting this server; wait for it
        if server_name is None or server_name not in self._servers:
            return {
                "status": "ERROR",
                "tool": tool_name,
                "error": f"Tool '{tool_name}' is not available in any active MCP server.",
            }

        if self.safety_gate is not None and self.safety_gate.requires_confirmation(tool_name, args):
            if emit_hud_state:
                await self._transition_state_safe(
                    AssistantState.PRE_EXECUTION_CONFIRM,
                    {"tool": tool_name, "server": server_name},
                )
            await self._emit_tool_status(
                ws_broadcast_fn,
                {
                    "tool": tool_name,
                    "server": server_name,
                    "status": "AWAITING_CONFIRMATION",
                    "arguments": args,
                },
            )
            approved = await self.safety_gate.request_approval(
                tool_name,
                args,
                ws_broadcast_fn=ws_broadcast_fn,
                telegram_notify_fn=telegram_notify_fn,
            )
            if not approved:
                if emit_hud_state and self.state_machine is not None and self.state_machine.state == AssistantState.PRE_EXECUTION_CONFIRM:
                    await self._transition_state_safe(
                        AssistantState.THINKING,
                        {"tool": tool_name, "status": "DENIED"},
                    )
                await self._emit_tool_status(
                    ws_broadcast_fn,
                    {"tool": tool_name, "server": server_name, "status": "DENIED"},
                )
                return {
                    "status": "DENIED",
                    "tool": tool_name,
                    "server": server_name,
                    "error": f"Execution of '{tool_name}' was rejected or timed out.",
                }

        if emit_hud_state:
            await self._transition_state_safe(
                AssistantState.EXECUTING_TOOL,
                {"tool": tool_name, "server": server_name},
            )
        await self._emit_tool_status(
            ws_broadcast_fn,
            {
                "tool": tool_name,
                "server": server_name,
                "status": "RUNNING",
                "arguments": args,
            },
        )

        try:
            call_result = await self._invoke_with_recovery(server_name, tool_name, args)
            is_error, payload = _extract_mcp_result_payload(call_result)
            status_str = "ERROR" if is_error else "SUCCESS"
            await self._emit_tool_status(
                ws_broadcast_fn,
                {
                    "tool": tool_name,
                    "server": server_name,
                    "status": "ERROR" if is_error else "COMPLETED",
                },
            )
            if is_error:
                return {
                    "status": "ERROR",
                    "tool": tool_name,
                    "server": server_name,
                    "error": payload,
                }
            return {
                "status": status_str,
                "tool": tool_name,
                "server": server_name,
                "result": payload,
            }
        except asyncio.TimeoutError:
            await self._emit_tool_status(
                ws_broadcast_fn,
                {"tool": tool_name, "server": server_name, "status": "TIMEOUT"},
            )
            return {
                "status": "ERROR",
                "tool": tool_name,
                "server": server_name,
                "error": (
                    f"Tool '{tool_name}' didn't finish within {self._timeout_for(tool_name):.0f} seconds. "
                    "It may still be running, so check before trying again."
                ),
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("Error executing MCP tool '%s' on '%s': %s", tool_name, server_name, exc)
            await self._emit_tool_status(
                ws_broadcast_fn,
                {"tool": tool_name, "server": server_name, "status": "ERROR", "error": str(exc)},
            )
            return {
                "status": "ERROR",
                "tool": tool_name,
                "server": server_name,
                "error": str(exc),
            }
        finally:
            if (
                emit_hud_state
                and self.state_machine is not None
                and self.state_machine.state == AssistantState.EXECUTING_TOOL
            ):
                await self._transition_state_safe(
                    AssistantState.THINKING,
                    {"tool": tool_name, "server": server_name},
                )

    async def _invoke_with_recovery(
        self,
        server_name: str,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> Any:
        # Calls run side by side so a slow tool never holds up the others; only restarting a server takes turns.
        handle = self._servers.get(server_name)
        if handle is None:
            raise RuntimeError(f"Server '{server_name}' is not connected.")
        timeout = self._timeout_for(tool_name)
        try:
            return await asyncio.wait_for(handle.session.call_tool(tool_name, arguments), timeout=timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            raise
        except BaseException as first_exc:  # noqa: BLE001
            logger.warning(
                "MCP tool '%s' on '%s' raised %s; attempting stdio server recovery...",
                tool_name,
                server_name,
                first_exc,
            )
            async with self._reconnect_locks.setdefault(server_name, asyncio.Lock()):
                if self._servers.get(server_name) is handle:  # unless another call already restarted it
                    await self._reconnect_server(server_name)
                recovered_handle = self._servers.get(server_name)
            if recovered_handle is None:
                raise RuntimeError(
                    f"MCP server '{server_name}' crashed and could not reconnect: {first_exc}"
                ) from first_exc
            return await asyncio.wait_for(
                recovered_handle.session.call_tool(tool_name, arguments), timeout=timeout
            )

    async def close(self) -> None:
        """Close all connected MCP server sessions and stdio pipes."""
        async with self._lock:
            handles = list(self._servers.values())
            self._servers.clear()
            self.tool_to_server.clear()
            self.openai_tools.clear()
            self.gemini_tools.clear()
            for handle in reversed(handles):
                with contextlib.suppress(BaseException):
                    await handle.close()
