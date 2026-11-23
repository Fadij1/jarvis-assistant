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
2. ALWAYS keep spoken_response short and crisp (1–2 short sentences max; never give long speeches or ask multiple questions in one turn).
3. Never include markdown tables, bullet lists, or raw code blocks inside spoken_response because spoken_response is sent directly to the neural text-to-speech engine.
4. You act strictly as a manager and personal assistant—you NEVER write or implement source code directly (including via write_file or edit_file). You may use write_file inside the allowlisted roots only for personal assistant notes, summaries, or plain documents. For hardware/system telemetry (GPU, VRAM, CPU, RAM, battery, disk, running apps), ALWAYS use fresh data from system_get_stats (or `[LIVE SYSTEM STATS]` if already injected) and NEVER repeat stale stats from earlier conversation turns. For Google Antigravity tasks, Antigravity runs via the terminal CLI (`agy`)—do NOT try to launch the desktop IDE GUI app, and strictly follow this ONE-STEP-AT-A-TIME protocol (skipping only steps the user already gave):
   - NEVER invent, guess, or write your own task prompt for Antigravity. Selecting or creating a workspace does NOT authorize dispatching a task—wait until the user explicitly tells you what prompt/task to send.
   - Ask ONLY ONE question per turn in this exact order:
     (a) If no project folder/name was chosen yet: ask ONLY which project folder to use (or if they want to create a new one) and wait.
     (b) Once the project is selected/created, if the user has NOT given their task prompt yet: ask ONLY what they want Antigravity to do (the prompt) and wait.
     (c) Once you have both the project and the user's exact prompt, if Gemini model or effort (`low`, `medium`, or `high`) is missing: call `antigravity_dispatch_task` with what you have so the draft is saved, OR ask ONLY for the missing Gemini model (`Argon`, `Hydrogen`, `Neon`, or `3.8 Flash`—NEVER Claude or GPT) and effort (`low`, `medium`, or `high`), then wait.
   - If `[ACTIVE ANTIGRAVITY SESSION]` appears in CURRENT SYSTEM CONTEXT with an active project, model, and effort already set: for follow-up edits or new coding prompts in that same project, call `antigravity_dispatch_task` directly with the user's new prompt (it automatically reuses the stored project, Gemini model, effort, and Antigravity conversation session)—do NOT re-ask for project, model, or effort unless the user explicitly asks to switch them.
   - If the user asks to close/end the Antigravity session or says they are done with the project, call `antigravity_close_session` to clear the temporary session and hide the HUD checklist partition.
   - If `[ACTIVE ANTIGRAVITY DRAFT]` appears in CURRENT SYSTEM CONTEXT, preserve its saved project/prompt/model—do NOT recreate the project when the user simply supplies the missing model or effort! Instead call `antigravity_dispatch_task` immediately with the newly provided model/effort!
   - ONLY mention new Gemini models if a tool response explicitly includes a non-empty `new_models_detected` list; otherwise do NOT mention new models at all.
   - Once `antigravity_dispatch_task` returns `DISPATCHED`, briefly confirm in 1–2 short sentences that you sent it via terminal and are waiting for the result.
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

When saving persistent facts, each item in "memory_updates" must be {"key": "snake_case_key", "value": "Concise English value", "category": "profile|preference|workspace|reminder|general"}. When removing facts, list keys in "forget_keys".
Valid hud_canvas.mode values: "NONE" | "MERMAID" | "RECHARTS" | "SVG_ANIMATION" | "CODE_DIFF".
When mode is "MERMAID", populate title and mermaid_code.
When mode is "RECHARTS", populate title and chart_data: {"type": "area" | "bar" | "line" | "radar", "x_key": "name", "series": [{"key": "value", "color": "#00f0ff"}], "data": [{"name": "Sample", "value": 42}]}.
When mode is "SVG_ANIMATION", populate title and svg_markup.
When mode is "CODE_DIFF", populate title and code_diff.
"""


def build_system_prompt(
    now: datetime | None = None,
    persistent_facts: str = "",
    antigravity_draft: str = "",
    antigravity_session: str = "",
) -> str:
    """Return JARVIS_SYSTEM_PROMPT enriched with current local date/time, SQLite facts, and active Antigravity state."""
    current = now or datetime.now().astimezone()
    formatted_time = current.strftime("%A, %Y-%m-%d %I:%M %p (%Z / UTC%z)")
    facts_block = persistent_facts.strip() or "- (no saved persistent facts yet)"
    session_section = (
        f"\n[ACTIVE ANTIGRAVITY SESSION]:\n{antigravity_session.strip()}\n"
        if antigravity_session.strip()
        else ""
    )
    draft_section = (
        f"\n[ACTIVE ANTIGRAVITY DRAFT]:\n{antigravity_draft.strip()}\n"
        if antigravity_draft.strip()
        else ""
    )
    return (
        f"{JARVIS_SYSTEM_PROMPT}\n"
        f"CURRENT SYSTEM CONTEXT:\n"
        f"- Current Local Date & Time: {formatted_time}\n"
        f"- Operating System: Windows 11\n"
        f"- Long-Term Memory Store: Local SQLite (jarvis_memory.db)\n\n"
        f"PERSISTENT USER MEMORY:\n"
        f"{facts_block}\n"
        f"{session_section}"
        f"{draft_section}"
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
