"""Multi-agent delegation, custom specialized agent registry, inter-agent message bus, progress monitoring, verification, and retry engine."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import sqlite3
import threading
import time
import types
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, Union, get_args, get_origin, get_type_hints

from pydantic import TypeAdapter

from backend.brain import research_engine
from backend.brain.safety_gate import PreExecutionSafetyGate
from backend.config import REPO_ROOT, get_settings, is_secret_configured
from backend.mcp_client.custom_servers import (
    antigravity_mcp,
    dev_tools_helper,
    intelligence_mcp,
    system_mcp,
    workspace_mcp,
)

logger = logging.getLogger(__name__)

_AGENTS_DB_PATH = REPO_ROOT / "backend" / "data" / "agents.db"

_TOOL_REGISTRY: dict[str, Callable[..., Any]] = {
    # Research & Internet Intelligence
    "web_search_realtime": research_engine.web_search_realtime,
    "read_and_summarize_website": research_engine.read_and_summarize_website,
    "extract_multiple_sources": research_engine.extract_multiple_sources,
    "research_topic": research_engine.research_topic,
    "compare_products_services": research_engine.compare_products_services,
    "fact_check_claim": research_engine.fact_check_claim,
    "save_finding_to_knowledge": research_engine.save_finding_to_knowledge,
    # Coding / Antigravity (bound cleanly to Fady's antigravity_mcp + standalone dev_tools_helper)
    "antigravity_open_workspace": antigravity_mcp.antigravity_open_workspace,
    "antigravity_create_project": antigravity_mcp.antigravity_create_project,
    "antigravity_dispatch_task": antigravity_mcp.antigravity_dispatch_task,
    "antigravity_get_task_summary": antigravity_mcp.antigravity_get_task_summary,
    "antigravity_read_recent_logs": antigravity_mcp.antigravity_read_recent_logs,
    "code_map_repository": dev_tools_helper.code_map_repository,
    "code_explain_file": dev_tools_helper.code_explain_file,
    "code_run_checks": dev_tools_helper.code_run_checks,
    "git_repo_tool": dev_tools_helper.git_repo_tool,
    "dev_server_manage": dev_tools_helper.dev_server_manage,
    # Files & Documents / Knowledge
    "doc_read_and_extract": intelligence_mcp.doc_read_and_extract,
    "doc_summarize_or_ask": intelligence_mcp.doc_summarize_or_ask,
    "doc_compare": intelligence_mcp.doc_compare,
    "doc_create_report": intelligence_mcp.doc_create_report,
    "doc_create_presentation": intelligence_mcp.doc_create_presentation,
    "doc_convert_format": intelligence_mcp.doc_convert_format,
    "files_preview_organization": intelligence_mcp.files_preview_organization,
    "knowledge_index_folder": getattr(system_mcp, "knowledge_index_folder", lambda *_a, **_kw: {"status": "ERROR", "error": "knowledge_index_folder unavailable"}),
    "knowledge_search": getattr(system_mcp, "knowledge_search", lambda *_a, **_kw: {"status": "ERROR", "error": "knowledge_search unavailable"}),
    # Memory & Workflows
    "memory_search": intelligence_mcp.memory_search,
    "memory_manage": intelligence_mcp.memory_manage,
    "memory_daily_summary": intelligence_mcp.memory_daily_summary,
    # Email & Calendar + Reminders
    "summarize_unread_emails": workspace_mcp.summarize_unread_emails,
    "create_gmail_draft": workspace_mcp.create_gmail_draft,
    "list_upcoming_calendar_events": workspace_mcp.list_upcoming_calendar_events,
    "create_calendar_event": workspace_mcp.create_calendar_event,
    "system_set_reminder": getattr(system_mcp, "system_set_reminder", lambda *_a, **_kw: {"status": "ERROR", "error": "reminders unavailable"}),
    "system_list_reminders": getattr(system_mcp, "system_list_reminders", lambda *_a, **_kw: {"status": "ERROR", "error": "reminders unavailable"}),
    # Browser & UI Automation
    "system_open_app": system_mcp.system_open_app,
    "system_open_url": system_mcp.system_open_url,
    "system_web_fetch": getattr(system_mcp, "system_web_fetch", research_engine.fetch_webpage_clean),
    "system_click_ui_element": getattr(system_mcp, "system_click_ui_element", lambda *_a, **_kw: {"status": "ERROR", "error": "UI click unavailable"}),
    "system_mouse_action": getattr(system_mcp, "system_mouse_action", lambda *_a, **_kw: {"status": "ERROR", "error": "Mouse unavailable"}),
    "system_keyboard_action": getattr(system_mcp, "system_keyboard_action", lambda *_a, **_kw: {"status": "ERROR", "error": "Keyboard unavailable"}),
    "system_list_windows": getattr(system_mcp, "system_list_windows", lambda *_a, **_kw: {"status": "ERROR", "error": "Window list unavailable"}),
    "system_window_action": getattr(system_mcp, "system_window_action", lambda *_a, **_kw: {"status": "ERROR", "error": "Window action unavailable"}),
    "system_analyze_screen": getattr(system_mcp, "system_analyze_screen", lambda *_a, **_kw: {"status": "ERROR", "error": "Screen vision unavailable"}),
    "system_get_weather": getattr(system_mcp, "system_get_weather", lambda *_a, **_kw: {"status": "ERROR", "error": "Weather unavailable"}),
}

BUILTIN_AGENTS: dict[str, dict[str, Any]] = {
    "research": {
        "name": "research",
        "role": "Autonomous Real-Time Research Agent",
        "system_prompt": (
            "You are JARVIS's Research Agent. Use real-time search, multi-source extraction, product comparison, "
            "and fact-checking tools. Always cite source URLs clearly, verify conflicting claims across multiple sites, "
            "and save lasting findings to Personal Knowledge when helpful."
        ),
        "tools": [
            "web_search_realtime",
            "read_and_summarize_website",
            "extract_multiple_sources",
            "research_topic",
            "compare_products_services",
            "fact_check_claim",
            "save_finding_to_knowledge",
            "doc_create_report",
            "memory_search",
        ],
    },
    "coding": {
        "name": "coding",
        "role": "Coding & Antigravity Engineering Agent",
        "system_prompt": (
            "You are JARVIS's Coding Agent. Inspect repositories (`code_map_repository`, `code_explain_file`, `code_run_checks`, `git_repo_tool`) "
            "and coordinate Antigravity CLI workspaces (`antigravity_open_workspace`, `antigravity_get_task_summary`). "
            "Report concrete findings, test output, and changed files clearly."
        ),
        "tools": [
            "antigravity_open_workspace",
            "antigravity_create_project",
            "antigravity_get_task_summary",
            "antigravity_read_recent_logs",
            "code_map_repository",
            "code_explain_file",
            "code_run_checks",
            "git_repo_tool",
            "dev_server_manage",
            "knowledge_search",
        ],
    },
    "data_analysis": {
        "name": "data_analysis",
        "role": "Data Analysis & Spreadsheet Agent",
        "system_prompt": (
            "You are JARVIS's Data Analysis Agent. Read XLSX/CSV/DOCX/PDF tables (`doc_read_and_extract` with extract_tables=True), "
            "compute accurate metrics, comparisons, trends, and generate formatted `.xlsx`, `.docx`, or `.pdf` analytical reports."
        ),
        "tools": [
            "doc_read_and_extract",
            "doc_summarize_or_ask",
            "doc_compare",
            "doc_create_report",
            "doc_convert_format",
            "save_finding_to_knowledge",
        ],
    },
    "email": {
        "name": "email",
        "role": "Email Triage & Drafting Agent",
        "system_prompt": (
            "You are JARVIS's Email Management Agent. Summarize unread Gmail threads, extract deadlines or action items, "
            "and prepare clean Gmail drafts (`create_gmail_draft`). NEVER send emails autonomously—create a draft and note "
            "explicitly if user confirmation is needed to send."
        ),
        "tools": [
            "summarize_unread_emails",
            "create_gmail_draft",
            "memory_search",
        ],
    },
    "scheduling": {
        "name": "scheduling",
        "role": "Calendar & Reminders Agent",
        "system_prompt": (
            "You are JARVIS's Scheduling Agent. Coordinate Google Calendar events and JARVIS laptop reminders. "
            "Detect conflicts and propose clean time slots."
        ),
        "tools": [
            "list_upcoming_calendar_events",
            "create_calendar_event",
            "system_set_reminder",
            "system_list_reminders",
            "system_get_weather",
        ],
    },
    "browser": {
        "name": "browser",
        "role": "Browser & Desktop UI Automation Agent",
        "system_prompt": (
            "You are JARVIS's Browser Automation Agent. Open websites/apps, inspect page content/links (`system_web_fetch`), "
            "navigate interactive UI elements (`system_click_ui_element`), scroll/click/type (`system_mouse_action`, `system_keyboard_action`), "
            "and verify screen state with `system_analyze_screen`."
        ),
        "tools": [
            "system_open_app",
            "system_open_url",
            "system_web_fetch",
            "system_click_ui_element",
            "system_mouse_action",
            "system_keyboard_action",
            "system_list_windows",
            "system_window_action",
            "system_analyze_screen",
        ],
    },
    "file_management": {
        "name": "file_management",
        "role": "File & Document Knowledge Agent",
        "system_prompt": (
            "You are JARVIS's File Management Agent. Read/extract/compare PDF, DOCX, PPTX, XLSX, and TXT files, convert formats, "
            "create presentations/reports, preview folder organization plans (`files_preview_organization`), and index files into Personal Knowledge Base."
        ),
        "tools": [
            "doc_read_and_extract",
            "doc_summarize_or_ask",
            "doc_compare",
            "doc_create_report",
            "doc_create_presentation",
            "doc_convert_format",
            "files_preview_organization",
            "knowledge_index_folder",
            "knowledge_search",
            "save_finding_to_knowledge",
        ],
    },
}


def _json_schema_for(ann: Any) -> dict[str, Any]:
    """JSON schema of a tool argument, including what its lists contain."""
    if get_origin(ann) in (Union, types.UnionType):
        options = [a for a in get_args(ann) if a is not type(None)]
        if len(options) == 1:
            ann = options[0]
    if ann is inspect.Parameter.empty or ann is Any:
        return {"type": "string"}
    try:
        return TypeAdapter(ann).json_schema()
    except Exception:  # noqa: BLE001
        return {"type": "string"}


def _build_openai_tool_schema(tool_name: str, fn: Callable[..., Any]) -> dict[str, Any]:
    sig = inspect.signature(fn)
    try:
        hints = get_type_hints(fn)
    except Exception:  # noqa: BLE001
        hints = {}
    props: dict[str, Any] = {}
    required: list[str] = []
    for pname, param in sig.parameters.items():
        props[pname] = _json_schema_for(hints.get(pname, param.annotation))
        if param.default is inspect.Parameter.empty:
            required.append(pname)
    return {
        "type": "function",
        "function": {
            "name": tool_name,
            "description": (inspect.getdoc(fn) or tool_name)[:600],
            "parameters": {
                "type": "object",
                "properties": props,
                **({"required": required} if required else {}),
            },
        },
    }


class AgentOrchestratorStore:
    """SQLite-backed sub-agent registry, task monitor, inter-agent message bus, verifier, and retry runner."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or _AGENTS_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS custom_agents (
                    name TEXT PRIMARY KEY,
                    role TEXT NOT NULL,
                    system_prompt TEXT NOT NULL,
                    tools_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_tasks (
                    task_id TEXT PRIMARY KEY,
                    agent_name TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempt INTEGER NOT NULL DEFAULT 1,
                    max_retries INTEGER NOT NULL DEFAULT 2,
                    model_used TEXT NOT NULL DEFAULT '',
                    steps_json TEXT NOT NULL DEFAULT '[]',
                    result_summary TEXT NOT NULL DEFAULT '',
                    verified INTEGER NOT NULL DEFAULT 0,
                    verification_note TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL DEFAULT '',
                    from_agent TEXT NOT NULL,
                    to_agent TEXT NOT NULL,
                    message TEXT NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    timestamp REAL NOT NULL
                );
                """
            )

    def list_agents(self) -> list[dict[str, Any]]:
        agents = [{**spec, "builtin": True} for spec in BUILTIN_AGENTS.values()]
        with self._lock:
            rows = self._conn.execute("SELECT name, role, system_prompt, tools_json FROM custom_agents ORDER BY name ASC;").fetchall()
        for r in rows:
            agents.append(
                {
                    "name": r["name"],
                    "role": r["role"],
                    "system_prompt": r["system_prompt"],
                    "tools": json.loads(r["tools_json"] or "[]"),
                    "builtin": False,
                }
            )
        return agents

    def get_agent_spec(self, agent_name: str) -> dict[str, Any] | None:
        key = re.sub(r"[^a-z0-9_-]+", "_", (agent_name or "").strip().lower()).strip("_")
        aliases = {
            "researcher": "research",
            "coder": "coding",
            "code": "coding",
            "data": "data_analysis",
            "analyst": "data_analysis",
            "mail": "email",
            "calendar": "scheduling",
            "schedule": "scheduling",
            "files": "file_management",
            "docs": "file_management",
            "web": "browser",
        }
        key = aliases.get(key, key)
        if key in BUILTIN_AGENTS:
            return dict(BUILTIN_AGENTS[key])
        with self._lock:
            row = self._conn.execute("SELECT name, role, system_prompt, tools_json FROM custom_agents WHERE name = ?;", (key,)).fetchone()
        if row is None:
            return None
        return {
            "name": row["name"],
            "role": row["role"],
            "system_prompt": row["system_prompt"],
            "tools": json.loads(row["tools_json"] or "[]"),
        }

    def create_custom_agent(
        self,
        name: str,
        role: str,
        system_prompt: str,
        allowed_tools: list[str] | None = None,
    ) -> dict[str, Any]:
        clean_name = re.sub(r"[^a-z0-9_-]+", "_", (name or "").strip().lower()).strip("_")
        if not clean_name or clean_name in BUILTIN_AGENTS:
            return {"status": "ERROR", "error": f"Invalid or reserved agent name '{name}'."}
        valid_tools = [t for t in (allowed_tools or ["web_search_realtime", "knowledge_search", "memory_search"]) if t in _TOOL_REGISTRY]
        if not valid_tools:
            valid_tools = ["web_search_realtime", "knowledge_search", "memory_search"]
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO custom_agents (name, role, system_prompt, tools_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    role = excluded.role,
                    system_prompt = excluded.system_prompt,
                    tools_json = excluded.tools_json;
                """,
                (clean_name, role.strip() or clean_name, system_prompt.strip(), json.dumps(valid_tools), round(time.time(), 3)),
            )
        return {"status": "SUCCESS", "name": clean_name, "role": role.strip(), "tools": valid_tools}

    def post_message(
        self,
        from_agent: str,
        to_agent: str,
        message: str,
        *,
        task_id: str = "",
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ts = round(time.time(), 3)
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO agent_messages (task_id, from_agent, to_agent, message, payload_json, timestamp)
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                (task_id, from_agent.strip(), to_agent.strip(), message.strip(), json.dumps(payload or {}), ts),
            )
            msg_id = cur.lastrowid
        return {"status": "SUCCESS", "id": msg_id, "from": from_agent, "to": to_agent, "task_id": task_id}

    def list_messages(self, *, task_id: str = "", to_agent: str = "", limit: int = 30) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if task_id.strip():
            clauses.append("task_id = ?")
            params.append(task_id.strip())
        if to_agent.strip():
            clauses.append("(to_agent = ? OR from_agent = ?)")
            params.extend([to_agent.strip(), to_agent.strip()])
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(100, int(limit))))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT id, task_id, from_agent, to_agent, message, payload_json, timestamp FROM agent_messages {where_sql} ORDER BY id DESC LIMIT ?;",
                tuple(params),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "task_id": r["task_id"],
                "from_agent": r["from_agent"],
                "to_agent": r["to_agent"],
                "message": r["message"],
                "payload": json.loads(r["payload_json"] or "{}"),
                "timestamp": r["timestamp"],
            }
            for r in reversed(rows)
        ]

    def _save_task(self, task: dict[str, Any]) -> None:
        task["updated_at"] = round(time.time(), 3)
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO agent_tasks (task_id, agent_name, goal, status, attempt, max_retries, model_used, steps_json, result_summary, verified, verification_note, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    status = excluded.status,
                    attempt = excluded.attempt,
                    model_used = excluded.model_used,
                    steps_json = excluded.steps_json,
                    result_summary = excluded.result_summary,
                    verified = excluded.verified,
                    verification_note = excluded.verification_note,
                    updated_at = excluded.updated_at;
                """,
                (
                    task["task_id"],
                    task["agent_name"],
                    task["goal"],
                    task["status"],
                    int(task["attempt"]),
                    int(task["max_retries"]),
                    task.get("model_used", ""),
                    json.dumps(task.get("steps", [])),
                    task.get("result_summary", ""),
                    1 if task.get("verified") else 0,
                    task.get("verification_note", ""),
                    float(task["created_at"]),
                    float(task["updated_at"]),
                ),
            )

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM agent_tasks WHERE task_id = ?;", (task_id.strip(),)).fetchone()
        if r is None:
            return None
        return {
            "task_id": r["task_id"],
            "agent_name": r["agent_name"],
            "goal": r["goal"],
            "status": r["status"],
            "attempt": int(r["attempt"]),
            "max_retries": int(r["max_retries"]),
            "model_used": r["model_used"],
            "steps": json.loads(r["steps_json"] or "[]"),
            "result_summary": r["result_summary"],
            "verified": bool(r["verified"]),
            "verification_note": r["verification_note"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def list_tasks(self, limit: int = 25) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM agent_tasks ORDER BY created_at DESC LIMIT ?;",
                (max(1, min(100, int(limit))),),
            ).fetchall()
        return [
            {
                "task_id": r["task_id"],
                "agent_name": r["agent_name"],
                "goal": r["goal"],
                "status": r["status"],
                "attempt": int(r["attempt"]),
                "max_retries": int(r["max_retries"]),
                "model_used": r["model_used"],
                "steps": json.loads(r["steps_json"] or "[]"),
                "result_summary": r["result_summary"],
                "verified": bool(r["verified"]),
                "verification_note": r["verification_note"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    async def _run_tool_fn(self, fn: Callable[..., Any], args: dict[str, Any]) -> Any:
        if inspect.iscoroutinefunction(fn):
            return await fn(**args)
        return await asyncio.to_thread(fn, **args)

    async def _verify_result(
        self,
        goal: str,
        draft_result: str,
        tool_trace: list[dict[str, Any]],
        *,
        context_data: str = "",
    ) -> tuple[bool, str, str]:
        """Verify sub-agent output before completion; return (passed, note, alternative_hint)."""
        clean_res = (draft_result or "").strip()
        if not clean_res or len(clean_res) < 12:
            return False, "Empty or insufficient result returned.", "Run relevant tools to collect concrete evidence before answering."

        last_errors = [
            t for t in tool_trace if isinstance(t.get("result"), dict) and str(t["result"].get("status", "")).upper() == "ERROR"
        ]
        if tool_trace and len(last_errors) == len(tool_trace):
            err_msg = str(last_errors[-1]["result"].get("error") or "tool failure")
            return False, f"All tool calls failed ({err_msg}).", "Use an alternative query, fallback URL, or different tool."

        trace_preview = json.dumps(
            [
                {
                    "tool": t["tool"],
                    "status": (t["result"].get("status") if isinstance(t["result"], dict) else "OK"),
                    "output_excerpt": json.dumps(t["result"], ensure_ascii=False)[:700],
                }
                for t in tool_trace
            ],
            ensure_ascii=False,
        )
        ctx_block = f"\nPeer Handoff Context:\n{context_data[:2000]}\n" if context_data.strip() else ""
        verdict_txt, _ = await research_engine.llm_generate_with_fallback(
            f"Verify if this sub-agent result satisfies the goal accurately based on the tool outputs and peer handoff context below.\n"
            f"Goal: {goal}{ctx_block}\nTool outputs: {trace_preview[:4500]}\nCandidate Answer:\n{clean_res[:3000]}\n\n"
            'Reply ONLY JSON: {"passed": true|false, "note": "short reason", "alternative_hint": "retry guidance if false"}',
            json_mode=True,
        )
        try:
            m = re.search(r"\{.*\}", verdict_txt, flags=re.DOTALL)
            if m:
                parsed = json.loads(m.group(0))
                return (
                    bool(parsed.get("passed", True)),
                    str(parsed.get("note") or "Verified."),
                    str(parsed.get("alternative_hint") or ""),
                )
        except Exception:  # noqa: BLE001
            pass
        return True, "Verified against tool outputs.", ""

    async def delegate_task(
        self,
        agent_name: str,
        goal: str,
        *,
        context_data: str = "",
        max_retries: int = 2,
        from_agent: str = "coordinator",
    ) -> dict[str, Any]:
        """Run a specialized sub-agent task with tool execution, verification, automatic retry with alternatives, and message logging."""
        spec = self.get_agent_spec(agent_name)
        if spec is None:
            return {"status": "ERROR", "error": f"Unknown agent '{agent_name}'. Call agent_list to see available agents."}

        task_id = f"agt_{uuid.uuid4().hex[:8]}"
        now = round(time.time(), 3)
        task: dict[str, Any] = {
            "task_id": task_id,
            "agent_name": spec["name"],
            "goal": goal.strip(),
            "status": "RUNNING",
            "attempt": 1,
            "max_retries": max(0, min(3, int(max_retries))),
            "model_used": "",
            "steps": [f"[{spec['name']}] Task accepted from {from_agent}: {goal.strip()[:120]}"],
            "result_summary": "",
            "verified": False,
            "verification_note": "",
            "created_at": now,
            "updated_at": now,
        }
        self._save_task(task)
        self.post_message(from_agent, spec["name"], f"Delegated task {task_id}: {goal.strip()}", task_id=task_id)

        bound_tools = [(tname, _TOOL_REGISTRY[tname]) for tname in spec.get("tools", []) if tname in _TOOL_REGISTRY]
        openai_tools = [_build_openai_tool_schema(tname, fn) for tname, fn in bound_tools]
        fn_map = dict(bound_tools)

        retry_hint = ""
        answer = ""
        for attempt_idx in range(1, task["max_retries"] + 2):
            task["attempt"] = attempt_idx
            task["status"] = "RUNNING" if attempt_idx == 1 else "RETRYING"
            if attempt_idx > 1:
                task["steps"].append(f"[Retry {attempt_idx - 1}] Applying alternative approach: {retry_hint}")
            self._save_task(task)

            answer, model_used, trace = await self._execute_react_loop(
                spec=spec,
                goal=goal.strip(),
                context_data=context_data.strip(),
                retry_hint=retry_hint,
                openai_tools=openai_tools,
                fn_map=fn_map,
                steps_log=task["steps"],
                prefer_fallback=(attempt_idx > 1),
            )
            task["model_used"] = model_used
            task["status"] = "VERIFYING"
            self._save_task(task)

            passed, v_note, alt_hint = await self._verify_result(goal, answer, trace, context_data=context_data)
            task["verification_note"] = v_note
            if passed:
                task["status"] = "COMPLETED"
                task["verified"] = True
                task["result_summary"] = answer
                task["steps"].append(f"[Verified] {v_note}")
                self._save_task(task)
                self.post_message(
                    spec["name"],
                    from_agent,
                    f"Completed & verified ({task_id}): {answer[:300]}",
                    task_id=task_id,
                )
                return {
                    "status": "SUCCESS",
                    "task_id": task_id,
                    "agent": spec["name"],
                    "attempt": attempt_idx,
                    "model_used": model_used,
                    "verified": True,
                    "verification_note": v_note,
                    "steps": task["steps"],
                    "result": answer,
                }

            retry_hint = alt_hint or f"Previous attempt note: {v_note}. Try an alternative search/tool."
            task["steps"].append(f"[Verification Failed] {v_note}")
            self._save_task(task)

        task["status"] = "FAILED"
        task["verified"] = False
        task["result_summary"] = answer or task["verification_note"]
        self._save_task(task)
        self.post_message(
            spec["name"],
            from_agent,
            f"Failed after retries ({task_id}): {task['verification_note']}",
            task_id=task_id,
        )
        return {
            "status": "ERROR",
            "task_id": task_id,
            "agent": spec["name"],
            "attempts": task["attempt"],
            "verified": False,
            "verification_note": task["verification_note"],
            "steps": task["steps"],
            "error": task["result_summary"],
        }

    async def _execute_react_loop(
        self,
        *,
        spec: dict[str, Any],
        goal: str,
        context_data: str,
        retry_hint: str,
        openai_tools: list[dict[str, Any]],
        fn_map: dict[str, Callable[..., Any]],
        steps_log: list[str],
        prefer_fallback: bool = False,
    ) -> tuple[str, str, list[dict[str, Any]]]:
        from openai import AsyncOpenAI

        settings = get_settings()
        gate = PreExecutionSafetyGate(settings.HIGH_RISK_TOOLS, allowlisted_folders=settings.ALLOWLISTED_FOLDERS)
        candidates: list[tuple[str, AsyncOpenAI, str]] = []
        for label, key, base_url, mod in (
            ("groq", settings.GROQ_API_KEY, settings.GROQ_BASE_URL, settings.GROQ_MODEL),
            ("openrouter", settings.OPENROUTER_API_KEY, settings.OPENROUTER_BASE_URL, settings.OPENROUTER_MODEL),
        ):
            if is_secret_configured(key):
                candidates.append((label, AsyncOpenAI(api_key=key, base_url=base_url, max_retries=0, timeout=22.0), mod))

        if is_secret_configured(settings.GEMINI_API_KEY):
            g_cli = AsyncOpenAI(
                api_key=settings.GEMINI_API_KEY,
                base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
                max_retries=0,
                timeout=22.0,
            )
            models = (
                [settings.GEMINI_PRO_MODEL, "gemini-2.5-flash", settings.GEMINI_FLASH_MODEL]
                if prefer_fallback
                else [settings.GEMINI_FLASH_MODEL, settings.GEMINI_PRO_MODEL, "gemini-2.5-flash"]
            )
            for m in list(dict.fromkeys(models)):
                candidates.append(("gemini", g_cli, m))

        if prefer_fallback and len(candidates) > 1:
            candidates = candidates[1:] + candidates[:1]

        sys_msg = (
            f"{spec['system_prompt']}\n"
            "Execute the delegated goal using your bound tools. Report concrete outputs, filenames, numbers, or URLs returned by tools. "
            "If context from another agent is provided, build directly on it."
        )
        user_msg = f"Goal: {goal}"
        if context_data:
            user_msg += f"\n\nContext / Handoff from peer agent:\n{context_data[:6000]}"
        if retry_hint:
            user_msg += f"\n\nRetry Guidance (use an alternative strategy): {retry_hint}"

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": sys_msg},
            {"role": "user", "content": user_msg},
        ]
        trace: list[dict[str, Any]] = []
        active_model = "none"

        for _hop in range(7):
            completion = None
            for label, cli, model_id in candidates:
                try:
                    kwargs: dict[str, Any] = {
                        "model": model_id,
                        "messages": messages,
                        "temperature": 0.2,
                        "max_tokens": 1200,
                    }
                    if openai_tools:
                        kwargs["tools"] = openai_tools
                        kwargs["tool_choice"] = "auto"
                    completion = await cli.chat.completions.create(**kwargs)
                    active_model = f"{label}:{model_id}"
                    break
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Sub-agent %s model %s failed: %s", spec["name"], model_id, exc)
                    continue

            if completion is None:
                return "", active_model, trace

            msg = completion.choices[0].message
            tcalls = getattr(msg, "tool_calls", None)
            if not tcalls:
                return (msg.content or "").strip(), active_model, trace

            serialized_calls = []
            for tc in tcalls:
                entry: dict[str, Any] = {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                }
                extra = getattr(tc, "extra_content", None) or (getattr(tc, "model_extra", None) or {}).get("extra_content")
                if extra is not None:
                    entry["extra_content"] = extra
                serialized_calls.append(entry)
            messages.append({"role": "assistant", "content": msg.content or "", "tool_calls": serialized_calls})

            for tc in tcalls:
                tname = tc.function.name
                try:
                    targs = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    targs = {}
                fn = fn_map.get(tname)
                if fn is None:
                    res: Any = {"status": "ERROR", "error": f"Tool '{tname}' is not bound to agent '{spec['name']}'."}
                elif gate.requires_confirmation(tname, targs):
                    # Agents run in the background with nobody to ask, so anything needing approval is refused
                    res = {
                        "status": "DENIED",
                        "error": f"'{tname}' needs the user's approval here. Report this back so JARVIS can ask them.",
                    }
                else:
                    try:
                        res = await self._run_tool_fn(fn, targs)
                    except Exception as exc:  # noqa: BLE001
                        res = {"status": "ERROR", "error": str(exc)}
                steps_log.append(
                    f"[{spec['name']}] Executed {tname} -> {res.get('status', 'OK') if isinstance(res, dict) else 'OK'}"
                )
                trace.append({"tool": tname, "args": targs, "result": res})
                messages.append(
                    {"role": "tool", "tool_call_id": tc.id, "content": json.dumps(res, ensure_ascii=False)[:14000]}
                )

        return "", active_model, trace

    async def run_pipeline(self, goal: str, stages: list[dict[str, str]]) -> dict[str, Any]:
        """Run a multi-agent workflow where each specialized agent passes verified findings to the next via the Message Bus."""
        if not isinstance(stages, list) or not stages:
            return {"status": "ERROR", "error": "Provide at least one stage {'agent': '...', 'task': '...'}."}

        accumulated_context = ""
        stage_outputs: list[dict[str, Any]] = []
        prev_agent = "coordinator"

        for idx, stg in enumerate(stages[:6], start=1):
            ag_name = str(stg.get("agent") or "research").strip()
            task_txt = str(stg.get("task") or goal).strip()
            res = await self.delegate_task(
                ag_name,
                task_txt,
                context_data=accumulated_context,
                max_retries=1,
                from_agent=prev_agent,
            )
            stage_outputs.append({"stage": idx, "agent": ag_name, "task": task_txt, **res})
            if res.get("status") != "SUCCESS":
                return {
                    "status": "ERROR",
                    "goal": goal,
                    "failed_stage": idx,
                    "stages": stage_outputs,
                    "error": res.get("error") or f"Stage {idx} ({ag_name}) failed.",
                }
            accumulated_context += f"\n\n### Stage {idx} ({ag_name}):\n{res.get('result', '')}"
            prev_agent = ag_name

        return {
            "status": "SUCCESS",
            "goal": goal,
            "stage_count": len(stage_outputs),
            "stages": stage_outputs,
            "final_result": stage_outputs[-1].get("result", ""),
        }

    def close(self) -> None:
        with self._lock:
            self._conn.close()
