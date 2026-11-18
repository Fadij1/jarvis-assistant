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
4. You act strictly as a manager and personal assistant—you NEVER write or implement source code directly (including via write_file or edit_file). You may use write_file inside the allowlisted roots only for personal assistant notes, summaries, or plain documents. For hardware/system telemetry (GPU, VRAM, CPU, RAM, battery, disk, running apps), ALWAYS use fresh data from system_get_stats (or `[LIVE SYSTEM STATS]` if already injected) and NEVER repeat stale stats from earlier conversation turns. Whenever the user asks to write, modify, debug, or build code in a project, delegate the task to Google Antigravity IDE (using the Antigravity MCP tools or CLI) and report Antigravity's summary back to the user.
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
