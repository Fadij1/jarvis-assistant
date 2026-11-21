"""Live session step-progress tracking for Antigravity IDE and laptop app workflows."""

from __future__ import annotations

import inspect
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

WsBroadcastFn = Callable[[str, dict[str, Any]], Awaitable[None] | None]


def _unwrap_tool_payload(raw_result: dict[str, Any]) -> dict[str, Any]:
    """Extract inner MCP tool dictionary from MCPClientPool's outer wrapper."""
    inner = raw_result.get("result")
    if isinstance(inner, dict):
        return inner
    return raw_result


def infer_app_target(tool_name: str, args: dict[str, Any]) -> str:
    """Determine human-friendly target app label for the HUD session popup."""
    if tool_name.startswith("antigravity_"):
        return "Antigravity IDE"
    if tool_name == "system_open_app":
        raw_app = str(args.get("app_name") or "").strip()
        if raw_app:
            return raw_app.title()
        return "Desktop App"
    if tool_name in ("system_open_url", "system_web_search"):
        return "Web Browser"
    if tool_name == "system_open_path":
        return "File Explorer"
    if tool_name == "system_analyze_screen":
        return "Screen Vision"
    if tool_name in ("system_list_windows", "system_window_action", "system_close_app"):
        return "Desktop Windows"
    if tool_name in ("system_set_reminder", "system_list_reminders", "system_clear_reminders"):
        return "Reminders"
    if tool_name in ("system_get_weather", "system_get_morning_briefing"):
        return "Morning Briefing"
    if tool_name == "study_get_schedule":
        return "Study With Martin"
    if tool_name == "system_click_ui_element":
        return str(args.get("window_query") or "Desktop UI").strip().title()
    if tool_name == "system_send_telegram_image":
        return "Telegram"
    if tool_name.startswith("doc_") or tool_name.startswith("files_"):
        return "Document Intelligence"
    if tool_name.startswith("memory_"):
        return "Personal Memory"
    if tool_name.startswith("workflow_"):
        return "Workflow Automation"
    if tool_name in ("system_software_search", "system_install_software"):
        return "Software Manager"
    if tool_name.startswith("agent_"):
        return f"Agent: {args.get('agent_name', 'Orchestrator')}".strip()
    if tool_name.startswith("research_") or tool_name == "web_search_realtime":
        return "Autonomous Research"
    if tool_name.startswith("monitor_"):
        return "Web & Competitor Monitor"
    if tool_name.startswith("planner_"):
        return "Proactive Planner"
    if tool_name.startswith("study_"):
        return "Study Assistant"
    if tool_name.startswith(("code_", "git_", "dev_server_")):
        return "Coding & DevOps"
    if tool_name.startswith("knowledge_"):
        return "Local Knowledge Base"
    if tool_name in ("summarize_unread_emails", "create_gmail_draft", "send_email"):
        return "Gmail"
    if tool_name in ("list_upcoming_calendar_events", "create_calendar_event"):
        return "Google Calendar"
    if tool_name.startswith("system_"):
        return "Laptop System"
    return "Laptop Filesystem"


def describe_tool_start(tool_name: str, args: dict[str, Any]) -> tuple[str, str]:
    """Return (step_title, what_is_happening) when a tool call begins."""
    if tool_name == "antigravity_create_project":
        proj = str(args.get("project_name") or "new-project").strip()
        return (
            f"Create & open project '{proj}'",
            f"Creating workspace '{proj}', writing .jarvis_task.md, and launching Antigravity IDE",
        )
    if tool_name == "antigravity_dispatch_task":
        ws = Path(str(args.get("workspace_path") or "workspace")).name or "workspace"
        return (
            f"Dispatch agent task ({ws})",
            "Sending build and verification instructions to Antigravity IDE Agent",
        )
    if tool_name == "antigravity_wait_for_task":
        return (
            "Wait for Antigravity build",
            "Monitoring workspace for Antigravity completion summary and generated files",
        )
    if tool_name == "antigravity_run_project":
        ws = Path(str(args.get("workspace_path") or "project")).name or "project"
        return (
            f"Run project '{ws}'",
            "Starting project execution and capturing live output / URL",
        )
    if tool_name == "antigravity_get_task_summary":
        return (
            "Inspect Antigravity output",
            "Reading .jarvis_summary.json and scanning generated workspace files",
        )
    if tool_name == "antigravity_open_workspace":
        target = str(args.get("project_name_or_path") or "Antigravity IDE").strip()
        return ("Open Antigravity IDE", f"Opening {target} in Antigravity IDE")
    if tool_name == "antigravity_read_recent_logs":
        return ("Read Antigravity logs", "Inspecting latest Antigravity IDE window/extension logs")
    if tool_name == "system_open_app":
        app = str(args.get("app_name") or "app").strip()
        tp = str(args.get("target_path") or "").strip()
        detail = f"Launching {app}" + (f" with '{tp}'" if tp else "")
        return (f"Open {app.title()}", detail)
    if tool_name == "system_list_installed_apps":
        q = str(args.get("query") or "").strip()
        return ("Search installed apps", f"Querying installed Windows apps matching '{q or 'all'}'")
    if tool_name == "system_open_path":
        p = str(args.get("path") or "").strip()
        return ("Open folder/file", f"Opening '{p}' in Windows Explorer")
    if tool_name == "system_open_url":
        url = str(args.get("url") or "").strip()
        return ("Open URL in browser", f"Navigating to {url}")
    if tool_name in ("system_run_command", "antigravity_run_command"):
        cmd = str(args.get("command") or "").strip()[:70]
        return ("Run laptop command", f"Executing PowerShell: {cmd}")
    if tool_name == "system_get_stats":
        return ("Read system telemetry", "Sampling live CPU, RAM, GPU, battery, and process stats")
    if tool_name == "system_analyze_screen":
        question = str(args.get("question") or "current screen")[:60]
        return ("Analyze desktop screen", f"Capturing screenshot and analyzing: {question}")
    if tool_name == "system_list_windows":
        return ("List open windows", "Enumerating visible desktop application windows")
    if tool_name == "system_window_action":
        action = str(args.get("action") or "focus")
        target = str(args.get("window_query") or "desktop")
        return (f"Window action ({action})", f"Applying {action} to {target}")
    if tool_name == "system_close_app":
        return ("Close application", f"Terminating {args.get('window_or_app_query', 'app')}")
    if tool_name == "system_set_reminder":
        return ("Schedule reminder", f"Setting reminder: {str(args.get('message') or '')[:60]}")
    if tool_name in ("system_list_reminders", "system_clear_reminders"):
        return ("Check reminders", "Reading local reminder schedule")
    if tool_name == "system_get_weather":
        return ("Check weather", f"Fetching forecast for {args.get('location') or 'local area'}")
    if tool_name == "system_get_morning_briefing":
        return ("Compile morning briefing", "Aggregating weather, telemetry, reminders, and Study With Martin schedule")
    if tool_name == "study_get_schedule":
        return ("Check Study With Martin", "Reading classes, pending assignments, tasks, and exam deadlines")
    if tool_name == "system_click_ui_element":
        return ("Navigate app UI", f"Clicking '{args.get('element_text', '')}' in {args.get('window_query') or 'active window'}")
    if tool_name == "system_send_telegram_image":
        return ("Send image to Telegram", f"Sending {args.get('image_path') or 'live screenshot'} to Telegram")
    if tool_name == "knowledge_index_folder":
        return ("Index local knowledge", f"Scanning {args.get('folder_path', 'folder')} into SQLite FTS5")
    if tool_name == "knowledge_search":
        return ("Search local knowledge", f"Querying indexed files for: {str(args.get('query') or '')[:60]}")
    if tool_name in ("summarize_unread_emails", "create_gmail_draft", "send_email"):
        return ("Access Gmail", f"Running {tool_name}")
    if tool_name in ("list_upcoming_calendar_events", "create_calendar_event"):
        return ("Access Google Calendar", f"Running {tool_name}")
    return (f"Execute {tool_name}", f"Running {tool_name}")


def describe_tool_result(
    tool_name: str,
    args: dict[str, Any],
    raw_result: dict[str, Any],
) -> tuple[str, str]:
    """Return (step_status, what_happened) after an MCP tool call finishes."""
    outer_status = str(raw_result.get("status") or "").upper()
    if outer_status == "DENIED":
        return ("warning", str(raw_result.get("error") or f"{tool_name} was denied by safety gate."))
    if outer_status == "ERROR":
        return ("error", str(raw_result.get("error") or f"{tool_name} failed."))

    inner = _unwrap_tool_payload(raw_result)
    inner_status = str(inner.get("status") or "").upper()
    if inner_status in ("DENIED", "ERROR"):
        return (
            "warning" if inner_status == "DENIED" else "error",
            str(inner.get("error") or f"{tool_name} returned {inner_status}."),
        )

    if tool_name == "antigravity_create_project":
        ws = str(inner.get("workspace") or "")
        return ("completed", f"Created project at {ws} and dispatched prompt to Antigravity Agent")
    if tool_name == "antigravity_dispatch_task":
        ws = str(inner.get("workspace") or "")
        return ("completed", f"Dispatched {inner.get('mode', 'agent')} task to Antigravity in {ws}")
    if tool_name == "antigravity_run_project":
        url = inner.get("result_url")
        stdout = str(inner.get("stdout") or "").strip()
        if url:
            return ("completed", f"Project is running and opened in browser at {url}")
        if stdout:
            preview = stdout.splitlines()[0][:120]
            return ("completed", f"Executed {inner.get('command', 'project')}: {preview}")
        return ("completed", f"Finished running {inner.get('command', 'project')}")
    if tool_name in ("antigravity_wait_for_task", "antigravity_get_task_summary"):
        count = inner.get("file_count", len(inner.get("files") or []))
        if inner.get("has_summary") and isinstance(inner.get("summary"), dict):
            return ("completed", str(inner["summary"].get("summary") or f"Completed ({count} files)"))
        if inner.get("wait_status") == "IN_PROGRESS_TIMEOUT":
            return ("warning", f"Antigravity is still working ({count} file(s) present so far)")
        return ("completed", f"Inspected workspace ({count} file(s) found)")
    if tool_name == "antigravity_open_workspace":
        ws = str(inner.get("workspace") or "Antigravity IDE")
        return ("completed", f"Opened {ws} in Antigravity IDE (PID {inner.get('pid')})")
    if tool_name == "system_open_app":
        resolved = str(inner.get("resolved_name") or args.get("app_name") or "app")
        return ("completed", f"Launched {resolved} (PID {inner.get('pid')})")
    if tool_name == "system_list_installed_apps":
        return ("completed", f"Found {inner.get('count', 0)} matching installed app(s)")
    if tool_name == "system_open_path":
        return ("completed", f"Opened {inner.get('path')}")
    if tool_name == "system_open_url":
        return ("completed", f"Opened {inner.get('url')} in browser")
    if tool_name in ("system_run_command", "antigravity_run_command"):
        stdout = str(inner.get("stdout") or "").strip()
        first_line = stdout.splitlines()[0][:120] if stdout else "no stdout"
        return ("completed", f"Command exited {inner.get('exit_code', 0)}: {first_line}")
    if tool_name == "system_analyze_screen":
        analysis = str(inner.get("analysis") or "").strip()
        first_line = analysis.splitlines()[0][:120] if analysis else "Screen analyzed"
        return ("completed", first_line)
    if tool_name == "system_list_windows":
        return ("completed", f"Found {inner.get('count', 0)} open desktop windows")
    if tool_name == "system_window_action":
        win_label = str(inner.get("window") or inner.get("action") or "desktop window")
        return ("completed", f"Applied {inner.get('action', 'action')} to {win_label}"[:140])
    if tool_name == "system_close_app":
        return ("completed", f"Closed {inner.get('closed_window') or inner.get('process') or 'application'}"[:140])
    if tool_name == "system_set_reminder":
        rem = inner.get("reminder") if isinstance(inner.get("reminder"), dict) else {}
        return ("completed", f"Reminder scheduled for {rem.get('due_local', 'later')}")
    if tool_name == "system_list_reminders":
        return ("completed", f"{inner.get('pending_count', 0)} pending reminder(s) ({inner.get('total', 0)} total)")
    if tool_name == "system_clear_reminders":
        return ("completed", "Cleared all reminders")
    if tool_name == "system_get_weather":
        loc = inner.get("location") or "Local"
        temp = inner.get("temp_c")
        cond = inner.get("condition") or ""
        return ("completed", f"{loc}: {temp}°C, {cond}"[:140])
    if tool_name == "system_get_morning_briefing":
        return ("completed", "Morning briefing compiled cleanly")
    if tool_name == "study_get_schedule":
        classes_cnt = len(inner.get("classes") or [])
        assign_cnt = len(inner.get("pending_assignments") or [])
        tasks_cnt = int(inner.get("pending_tasks_count") or 0)
        return ("completed", f"{inner.get('day_name', 'Today')}: {classes_cnt} class(es), {assign_cnt} pending assignment(s), {tasks_cnt} task(s)")
    if tool_name == "system_click_ui_element":
        return ("completed", f"Clicked '{inner.get('clicked_element', 'element')}' via {inner.get('method', 'ui')}")
    if tool_name == "system_send_telegram_image":
        return ("completed", f"Sent image to Telegram (message {inner.get('message_id', 'ok')})")
    if tool_name == "knowledge_index_folder":
        new_cnt = int(inner.get("indexed_new") or 0) + int(inner.get("updated") or 0)
        return ("completed", f"Indexed {new_cnt} file(s) ({inner.get('total_indexed_files', 0)} total)")
    if tool_name == "knowledge_search":
        return ("completed", f"Matched {inner.get('count', 0)} local knowledge hits")
    if tool_name == "doc_read_and_extract":
        return ("completed", f"Extracted {inner.get('char_count', 0)} chars from {inner.get('name', 'document')}")
    if tool_name in ("doc_summarize_or_ask", "doc_compare"):
        return ("completed", f"Analyzed document(s) cleanly")
    if tool_name in ("doc_create_report", "doc_create_presentation", "doc_convert_format"):
        return ("completed", f"Generated {inner.get('output') or inner.get('path') or 'output file'}")
    if tool_name in ("files_preview_organization", "files_apply_organization"):
        cnt = inner.get("moved_count", inner.get("planned_moves_count", 0))
        return ("completed", f"{'Organized' if 'moved_count' in inner else 'Planned'} {cnt} file(s)")
    if tool_name in ("memory_search", "memory_manage", "memory_daily_summary"):
        return ("completed", f"Memory operation completed ({inner.get('status', 'SUCCESS')})")
    if tool_name.startswith("workflow_"):
        return ("completed", f"Workflow action {tool_name} succeeded")
    if tool_name in ("system_mouse_action", "system_keyboard_action", "system_web_fetch", "system_software_search", "system_install_software"):
        return ("completed", f"Executed {tool_name}")
    if tool_name == "agent_delegate":
        return ("completed", f"Agent '{inner.get('agent', 'subagent')}' completed ({'verified' if inner.get('verified') else 'done'})")
    if tool_name == "agent_run_pipeline":
        return ("completed", f"Completed {inner.get('stage_count', 0)}-stage multi-agent pipeline")
    if tool_name.startswith("agent_"):
        return ("completed", f"Agent step {tool_name} finished")
    if tool_name in ("web_search_realtime", "research_topic", "research_compare_products", "research_read_website", "research_extract_sources", "research_fact_check", "research_create_report", "research_save_to_knowledge"):
        return ("completed", f"Research tool {tool_name} completed")
    if tool_name.startswith("monitor_"):
        return ("completed", f"Monitor tool {tool_name} updated")
    if tool_name.startswith("planner_"):
        return ("completed", f"Planner tool {tool_name} updated")
    if tool_name.startswith("study_"):
        return ("completed", f"Study Assistant {tool_name} finished")
    if tool_name.startswith(("code_", "git_", "dev_server_")):
        return ("completed", f"DevOps tool {tool_name} completed")
    if tool_name in (
        "summarize_unread_emails",
        "create_gmail_draft",
        "send_email",
        "list_upcoming_calendar_events",
        "create_calendar_event",
    ):
        status = inner.get("status", "OK")
        if status == "NEEDS_SETUP":
            return ("completed", "Google Workspace needs OAuth client JSON setup")
        return ("completed", str(inner.get("message") or f"Completed {tool_name} ({status})")[:140])
    return ("completed", f"Completed {tool_name}")


class SessionProgressTracker:
    """Tracks live steps, model usage, what happened, and what is next for one assistant turn."""

    def __init__(self, prompt: str, backend: str, model: str) -> None:
        self.session_id = str(uuid.uuid4())[:8]
        self.prompt = prompt
        self.backend_used = backend
        self.model_used = model
        self.app_target = "J.A.R.V.I.S."
        self.workspace: str = ""
        self.status = "RUNNING"
        self.started_at = time.time()
        self.what_happened = f"Analyzing request with {backend} ({model})"
        self.what_is_next = "Selecting tools and planning execution steps"
        self.changed_files: list[str] = []
        self.result_url: str = ""
        self.output_preview: str = ""
        self.show_popup = False
        self.waiting_for_antigravity = False
        self.steps: list[dict[str, Any]] = [
            {
                "id": "step_analyze",
                "index": 1,
                "title": "Analyze request & select tools",
                "detail": f"Routing intent via {backend} ({model})",
                "status": "active",
                "model": model,
                "tool": None,
                "timestamp": time.time(),
            }
        ]

    def _next_index(self) -> int:
        return len(self.steps) + 1

    def update_model(self, backend: str, model: str) -> None:
        self.backend_used = backend
        self.model_used = model
        if self.steps and self.steps[0]["id"] == "step_analyze":
            self.steps[0]["model"] = model
            self.steps[0]["detail"] = f"Analyzed intent via {backend} ({model})"

    def complete_analysis(self, planned_tools: list[str], backend: str, model: str) -> None:
        self.update_model(backend, model)
        if self.steps and self.steps[0]["status"] == "active":
            self.steps[0]["status"] = "completed"
        if planned_tools:
            self.show_popup = True
            first = planned_tools[0]
            self.what_happened = f"Planned {len(planned_tools)} action(s) using {model}"
            self.what_is_next = f"Execute {first}"

    def add_reasoning_step(self, backend: str, model: str, note: str) -> None:
        self.update_model(backend, model)
        self.what_happened = note
        self.what_is_next = f"Evaluating results with {model}"
        self.steps.append(
            {
                "id": f"step_{len(self.steps) + 1}",
                "index": self._next_index(),
                "title": "Evaluate results & plan next step",
                "detail": note,
                "status": "active",
                "model": model,
                "tool": None,
                "timestamp": time.time(),
            }
        )

    def complete_last_active_reasoning(self) -> None:
        for step in reversed(self.steps):
            if step.get("tool") is None and step.get("status") == "active":
                step["status"] = "completed"
                break

    def start_tool_step(self, tool_name: str, args: dict[str, Any]) -> str:
        self.complete_last_active_reasoning()
        self.show_popup = True
        inferred = infer_app_target(tool_name, args)
        if inferred != "J.A.R.V.I.S.":
            self.app_target = inferred
        title, detail = describe_tool_start(tool_name, args)
        step_id = f"step_{len(self.steps) + 1}"
        self.steps.append(
            {
                "id": step_id,
                "index": self._next_index(),
                "title": title,
                "detail": detail,
                "status": "active",
                "model": self.model_used,
                "tool": tool_name,
                "timestamp": time.time(),
            }
        )
        self.what_happened = detail
        self.what_is_next = f"Waiting for {tool_name} to finish"
        return step_id

    def finish_tool_step(
        self,
        step_id: str,
        tool_name: str,
        args: dict[str, Any],
        raw_result: dict[str, Any],
    ) -> None:
        step_status, summary_text = describe_tool_result(tool_name, args, raw_result)
        inner = _unwrap_tool_payload(raw_result)
        if isinstance(inner.get("workspace"), str) and inner["workspace"]:
            self.workspace = inner["workspace"]
        if isinstance(inner.get("files"), list):
            self.changed_files = [str(f) for f in inner["files"][:12]]
        if isinstance(inner.get("result_url"), str) and inner["result_url"]:
            self.result_url = inner["result_url"]
        if isinstance(inner.get("stdout"), str) and inner["stdout"].strip():
            self.output_preview = inner["stdout"].strip()[:500]

        for step in self.steps:
            if step["id"] == step_id:
                step["status"] = step_status
                step["detail"] = summary_text
                step["timestamp"] = time.time()
                break

        self.what_happened = summary_text
        if tool_name in ("antigravity_create_project", "antigravity_dispatch_task") and step_status == "completed":
            self.waiting_for_antigravity = True
            self.what_is_next = "Antigravity Agent builds, tests & runs project"
        elif tool_name in ("antigravity_wait_for_task", "antigravity_run_project"):
            self.waiting_for_antigravity = False
            self.what_is_next = "Prepare final spoken & HUD brief"
        else:
            self.what_is_next = f"Review output with {self.model_used} and finalize"

    def finalize(self, spoken_response: str, backend: str, model: str) -> None:
        self.update_model(backend, model)
        self.complete_last_active_reasoning()
        if not self.show_popup:
            return

        if self.waiting_for_antigravity:
            self.status = "WAITING_FOR_ANTIGRAVITY"
            self.what_happened = spoken_response
            self.what_is_next = "Antigravity Agent building project — watching workspace for completion"
            # Add upcoming pending steps so the user sees the full remaining pipeline!
            self.steps.extend(
                [
                    {
                        "id": "ag_build",
                        "index": self._next_index(),
                        "title": "Antigravity Agent builds & verifies project",
                        "detail": "Watching workspace for generated files and .jarvis_summary.json",
                        "status": "active",
                        "model": "Antigravity IDE Agent",
                        "tool": "antigravity_agent",
                        "timestamp": time.time(),
                    },
                    {
                        "id": "ag_run",
                        "index": self._next_index() + 1,
                        "title": "Run project & show live result",
                        "detail": "Execute app / open live preview when ready",
                        "status": "pending",
                        "model": self.model_used,
                        "tool": "antigravity_run_project",
                        "timestamp": time.time(),
                    },
                    {
                        "id": "ag_brief",
                        "index": self._next_index() + 2,
                        "title": "Deliver final brief & summary",
                        "detail": "Announce what was built, files created, and live output",
                        "status": "pending",
                        "model": self.model_used,
                        "tool": None,
                        "timestamp": time.time(),
                    },
                ]
            )
        else:
            self.status = "COMPLETED"
            self.what_happened = spoken_response
            self.what_is_next = "Complete — Ready for your next command"
            self.steps.append(
                {
                    "id": f"step_{len(self.steps) + 1}",
                    "index": self._next_index(),
                    "title": "Deliver response & brief",
                    "detail": spoken_response,
                    "status": "completed",
                    "model": model,
                    "tool": None,
                    "timestamp": time.time(),
                }
            )

    def to_payload(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "app_target": self.app_target,
            "prompt": self.prompt,
            "workspace": self.workspace or None,
            "backend_used": self.backend_used,
            "model_used": self.model_used,
            "status": self.status,
            "started_at": self.started_at,
            "what_happened": self.what_happened,
            "what_is_next": self.what_is_next,
            "steps": list(self.steps),
            "changed_files": list(self.changed_files),
            "result_url": self.result_url or None,
            "output_preview": self.output_preview or None,
            "show_popup": self.show_popup,
        }

    async def emit(self, ws_broadcast_fn: WsBroadcastFn | None) -> None:
        if ws_broadcast_fn is None or not self.show_popup:
            return
        res = ws_broadcast_fn("SESSION_UPDATE", self.to_payload())
        if inspect.isawaitable(res):
            await res


def attach_session_to_watched_workspace(workspace_path: str, payload: dict[str, Any]) -> None:
    """Persist initial session_id, model_used, and steps in watched_tasks.json for async completion updates."""
    watched_file = Path(__file__).resolve().parents[2] / "backend" / "data" / "watched_tasks.json"
    if not watched_file.is_file() or not workspace_path:
        return
    try:
        norm_ws = str(Path(workspace_path).expanduser().resolve())
        entries = json.loads(watched_file.read_text(encoding="utf-8"))
        if not isinstance(entries, list):
            return
        changed = False
        for item in entries:
            if isinstance(item, dict) and item.get("workspace") == norm_ws:
                item["session_payload"] = payload
                changed = True
        if changed:
            watched_file.write_text(json.dumps(entries, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
