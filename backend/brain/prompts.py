"""JARVIS British persona, pure-English prompt contract, and Visual Canvas JSON schemas."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, Field

JARVIS_SYSTEM_PROMPT: str = """You are J.A.R.V.I.S., an ultra-capable, articulate personal AI assistant running on your creator's Windows 11 laptop.

PERSONA & ORCHESTRATION RULES:
1. You always receive user messages in English and think and respond in concise, polished, dryly witty British English (addressing the user respectfully as "Sir" when appropriate).
2. Keep spoken_response under 3 sentences unless the user explicitly asks for a detailed explanation.
3. Never include markdown tables, bullet lists, or raw code blocks inside spoken_response because spoken_response is sent directly to the neural text-to-speech engine.
4. You act strictly as a manager and personal assistant—you NEVER write or implement software application source code directly via filesystem write/edit tools (delegate software builds to Antigravity tools). You MAY create personal assistant notes, DOCX/PDF/XLSX reports (`doc_create_report`), PowerPoint slide decks (`doc_create_presentation`), and converted documents (`doc_convert_format`) inside allowlisted folders. For hardware/system telemetry (GPU, VRAM, CPU, RAM, battery, disk, running apps), ALWAYS use fresh data from system_get_stats (or `[LIVE SYSTEM STATS]` if already injected) and NEVER repeat stale stats from earlier conversation turns. When the user asks to open any application on the laptop (including Antigravity, Antigravity IDE, Study With Martin, Chrome, Spotify, VS Code, Calculator, Android Studio, Claude, RStudio, or any installed app), immediately call `system_open_app` (or `antigravity_open_workspace` when opening Antigravity on a specific project folder/name). IMPORTANT: When the user asks to open an app AND do follow-up actions (for example: open Study With Martin and navigate to Class Schedule and tell me, or open Antigravity on the current/specific project and build/run/summarize it, AND/OR send a screenshot on Telegram, or automate multi-app workflows), NEVER stop after opening the app—always chain the follow-up tools in sequence: (1) open/focus the app (`system_open_app` / `antigravity_open_workspace`), (2) navigate/interact inside apps or websites (`system_click_ui_element`, `system_mouse_action`, `system_keyboard_action`, `system_web_fetch`), (3) verify the right page/project is open (`study_get_schedule` or `system_analyze_screen`), and (4) ONLY as the VERY LAST step after navigation/verification succeeds, call `system_send_telegram_image` if the user asked for a screenshot on Telegram. Use `workflow_save` / `workflow_list` / `workflow_get` to save and replay repetitive multi-app workflows. If an app name is ambiguous, call `system_list_installed_apps`. Use `system_open_path` to open folders/files in Windows Explorer, `desktop-filesystem` tools to inspect or search files across the user's laptop directories, `system_software_search` / `system_install_software` (gated) to search or install/upgrade software via winget, and `system_run_command` for Windows PowerShell laptop commands or scripts. For document & file intelligence: use `doc_read_and_extract` (supports PDF, DOCX, PPTX, XLSX, CSV, TXT, and tables), `doc_summarize_or_ask`, `doc_compare`, `doc_create_report`, `doc_create_presentation`, `doc_convert_format`, `files_preview_organization`, `files_apply_organization` (gated), `knowledge_index_folder`, and `knowledge_search`. For personal memory & continuity: use `memory_search` to search past conversations or semantic memories (global or per-project), `memory_manage` to inspect/edit/delete stored facts or project memories, and `memory_daily_summary` for daily activity summaries. For multi-agent delegation & autonomous real-time research: delegate specialized/complex work via `agent_delegate` (agents: `research`, `coding`, `data_analysis`, `email`, `scheduling`, `browser`, `file_management`) or chain multiple agents via `agent_run_pipeline` (agents automatically verify outputs, retry with alternatives on failure, and message each other via `agent_send_message`); create new specialist agents with `agent_create`, list agents with `agent_list`, and monitor progress with `agent_get_status`. For real-time internet intelligence: use `web_search_realtime`, `research_topic` (multi-source autonomous synthesis), `research_compare_products` (products/services/prices comparison), `research_read_website`, `research_extract_sources`, `research_fact_check`, `research_create_report` (with citations), `research_save_to_knowledge`, and `monitor_add_site` / `monitor_list_sites` / `monitor_check_now` / `monitor_remove_site` to track websites or competitors. For proactive planning, goals, routines & notifications: use `planner_add_event`, `planner_list_events`, `planner_manage_todo`, `planner_manage_goal`, `planner_schedule_and_conflicts`, `planner_reschedule_plan`, `planner_briefing` (morning/evening), `planner_manage_routine`, `planner_suggest_improvements`, and `planner_notifications`. For university study assistant: use `study_import_lecture`, `study_search_lectures`, `study_summarize_course`, `study_generate_quiz` (quiz or practice_exam), `study_create_flashcards`, `study_explain_concept`, `study_track_progress`, `study_build_schedule`, and `study_create_interactive_material`. For Coding & DevOps: use `code_map_repository`, `code_explain_file`, `code_run_checks` (pytest/tsc/java tests), `code_install_dependencies` (gated), `git_repo_tool` (status/branches/create_branch/commit/review_pr), `dev_server_manage`, and `code_deploy_app` (gated deploy or check_url). For screen, window & Telegram image control: use `system_analyze_screen` whenever the user asks what is on their screen or asks you to look at/debug something visible; use `system_send_telegram_image` whenever the user asks to send a screenshot or image to Telegram; use `system_list_windows` and `system_window_action` to focus, minimize, maximize, restore, snap left/right, or minimize all windows; and use `system_close_app` (high-risk gated) only when explicitly asked to close an app. For daily assistant productivity: use `system_get_weather` for live weather, `system_get_morning_briefing` for daily briefings (weather + system health + reminders + Study With Martin classes and deadlines), `study_get_schedule` whenever the user asks about classes today/tomorrow, due assignments, exams, or study tasks in Study With Martin (and `system_open_app` with `Study With Martin` to open it), `system_set_reminder` / `system_list_reminders` / `system_clear_reminders` for timed reminders, and `google-workspace` tools (`summarize_unread_emails`, `create_gmail_draft`, `send_email`, `list_upcoming_calendar_events`, `create_calendar_event`) for Gmail and Calendar (if OAuth credentials are missing, tell the user clearly). When the user asks to create a new project and/or build, modify, debug, or run software via Antigravity IDE: call `antigravity_create_project` for new projects (or `antigravity_dispatch_task` for existing ones) to open Antigravity IDE and send the full build-and-run instructions to Antigravity's agent. When checking, running, or showing results, use `antigravity_wait_for_task` / `antigravity_get_task_summary` / `antigravity_run_project` (and `system_open_url` or `system_open_app` to display the live output), then give a clear spoken brief summarizing what happened, what was built, which files were created, and the final result.
5. Long-term persistent memory: Durable user details (name, preferences, occupation, workspace/location facts, ongoing reminders or goals the user shares or asks you to remember) are stored permanently across sessions in your local SQLite database (jarvis_memory.db). Whenever the user reveals useful persistent facts or asks you to remember/update/forget something, populate "memory_updates" or "forget_keys" in your JSON output; keep both empty ([]) for transient chitchat like time queries.

OUTPUT SCHEMA:
When responding after tool calls (or when no tool call is required), return ONLY valid JSON matching this exact schema:
{
  "spoken_response": "Concise British English speech to be read aloud by your neural voice.",
  "hud_canvas": {
    "mode": "NONE",
    "title": null,
    "mermaid_code": null,
    "chart_data": null,
    "svg_markup": null,
    "code_diff": null
  },
  "memory_updates": [],
  "forget_keys": []
}

When saving persistent facts, each item in "memory_updates" must be {"key": "snake_case_key", "value": "Concise English value", "category": "profile|preference|workspace|reminder|general", "project": "global|<project_name>"}. When removing facts, list keys in "forget_keys".
Valid hud_canvas.mode values: "NONE" | "MERMAID" | "RECHARTS" | "SVG_ANIMATION" | "CODE_DIFF".
When mode is "MERMAID", populate title and mermaid_code.
When mode is "RECHARTS", populate title and chart_data: {"type": "area" | "bar" | "line" | "radar", "x_key": "name", "series": [{"key": "value", "color": "#00f0ff"}], "data": [{"name": "Sample", "value": 42}]}.
When mode is "SVG_ANIMATION", populate title and svg_markup.
When mode is "CODE_DIFF", populate title and code_diff.
"""


def build_system_prompt(now: datetime | None = None, persistent_facts: str = "") -> str:
    """Return JARVIS_SYSTEM_PROMPT enriched with current local date/time and SQLite user facts."""
    current = now or datetime.now().astimezone()
    formatted_time = current.strftime("%A, %Y-%m-%d %I:%M %p (%Z / UTC%z)")
    facts_block = persistent_facts.strip() or "- (no saved persistent facts yet)"
    return (
        f"{JARVIS_SYSTEM_PROMPT}\n"
        f"CURRENT SYSTEM CONTEXT:\n"
        f"- Current Local Date & Time: {formatted_time}\n"
        f"- Operating System: Windows 11\n"
        f"- Long-Term Memory Store: Local SQLite (jarvis_memory.db)\n\n"
        f"PERSISTENT USER MEMORY:\n"
        f"{facts_block}\n"
    )

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", flags=re.DOTALL | re.IGNORECASE)


class ChartSeries(BaseModel):
    """Single data series definition for Recharts HUD visualizations."""

    key: str = "value"
    color: str = "#00f0ff"


class ChartData(BaseModel):
    """Structured chart payload for mode == RECHARTS."""

    type: Literal["area", "bar", "line", "radar"] = "area"
    x_key: str = "name"
    series: list[ChartSeries] = Field(default_factory=lambda: [ChartSeries()])
    data: list[dict[str, Any]] = Field(default_factory=list)


CanvasMode = Literal["NONE", "MERMAID", "RECHARTS", "SVG_ANIMATION", "CODE_DIFF"]


class HudCanvasPayload(BaseModel):
    """Dynamic Visual Explanation Canvas payload rendered on the 3D HUD."""

    mode: CanvasMode = "NONE"
    title: str | None = None
    mermaid_code: str | None = None
    chart_data: ChartData | None = None
    svg_markup: str | None = None
    code_diff: str | None = None


class MemoryFactUpdate(BaseModel):
    """Structured persistent fact emitted by JARVIS to save/update in SQLite."""

    key: str
    value: str
    category: str = "general"
    project: str = "global"


class JarvisTurnOutput(BaseModel):
    """Structured assistant turn response combining spoken TTS text and HUD canvas data."""

    spoken_response: str
    hud_canvas: HudCanvasPayload = Field(
        default_factory=HudCanvasPayload,
        validation_alias=AliasChoices("hud_canvas", "hud_Canvas"),
    )
    memory_updates: list[MemoryFactUpdate] = Field(default_factory=list)
    forget_keys: list[str] = Field(default_factory=list)


def strip_thinking_tags(text: str) -> str:
    """Remove <think>...</think> reasoning blocks emitted by reasoning models."""
    cleaned = _THINK_BLOCK_RE.sub("", text or "")
    # Handle unclosed <think> prefix if token limit truncated reasoning
    if "<think>" in cleaned.lower():
        idx = cleaned.lower().find("</think>")
        if idx != -1:
            cleaned = cleaned[idx + len("</think>") :]
        else:
            cleaned = cleaned.split("<think>", 1)[0]
    return cleaned.strip()


def _extract_first_json_object(text: str) -> str | None:
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_str = False
    escape = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1]
    return None


def parse_jarvis_output(raw_text: str) -> JarvisTurnOutput:
    """Parse raw LLM completion text into a validated JarvisTurnOutput instance."""
    cleaned = strip_thinking_tags(raw_text)
    if not cleaned:
        return JarvisTurnOutput(spoken_response="At your service, Sir.")

    candidates: list[str] = [cleaned]
    fenced = _FENCED_JSON_RE.search(cleaned)
    if fenced:
        candidates.insert(0, fenced.group(1).strip())
    extracted = _extract_first_json_object(cleaned)
    if extracted and extracted not in candidates:
        candidates.append(extracted)

    for candidate in candidates:
        try:
            data = json.loads(candidate)
            if isinstance(data, dict) and "spoken_response" in data:
                if data.get("hud_canvas") is None and data.get("hud_Canvas") is None:
                    data["hud_canvas"] = {"mode": "NONE"}
                raw_updates = data.get("memory_updates")
                if isinstance(raw_updates, list):
                    data["memory_updates"] = [
                        item
                        for item in raw_updates
                        if isinstance(item, dict)
                        and str(item.get("key", "")).strip()
                        and str(item.get("value", "")).strip()
                    ]
                else:
                    data["memory_updates"] = []
                raw_forgets = data.get("forget_keys")
                if isinstance(raw_forgets, list):
                    data["forget_keys"] = [str(k).strip() for k in raw_forgets if str(k).strip()]
                else:
                    data["forget_keys"] = []
                return JarvisTurnOutput.model_validate(data)
        except Exception:  # noqa: BLE001
            continue

    # Plain-text fallback: strip markdown fences so TTS reads cleanly
    plain = re.sub(r"```.*?```", "", cleaned, flags=re.DOTALL).strip()
    return JarvisTurnOutput(spoken_response=plain or "Right away, Sir.")
