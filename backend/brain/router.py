"""Cloud LLM orchestrator router using Groq and OpenRouter (with English-only prompt enforcement)."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

from openai import AsyncOpenAI

from backend.audio.stt_whisper import contains_arabic_text
from backend.brain.memory import ConversationMemory, PersistentMemoryStore
from backend.brain.prompts import (
    JarvisTurnOutput,
    build_system_prompt,
    parse_jarvis_output,
    strip_thinking_tags,
)
from backend.brain.session_tracker import SessionProgressTracker, explain_failure
from backend.config import Settings, is_secret_configured

logger = logging.getLogger(__name__)

WsBroadcastFn = Callable[[str, dict[str, Any]], Awaitable[None] | None]
TelegramNotifyFn = Callable[[dict[str, Any]], Awaitable[None] | None]
ProgressNarrateFn = Callable[[str], Awaitable[None] | None]

_DIAGRAM_KEYWORDS = (
    "architecture",
    "diagram",
    "flowchart",
    "chart",
    "explain in detail",
    "design",
    "visualize",
    "mermaid",
)

_LIVE_TELEMETRY_KEYWORDS = (
    "gpu",
    "vram",
    "cpu",
    "ram usage",
    "memory usage",
    "battery",
    "disk space",
    "system stats",
    "graphics card",
)

_RUNNING_APPS_KEYWORDS = (
    "running app",
    "running application",
    "running program",
    "apps are running",
    "applications are running",
    "applications running",
    "apps running",
    "open app",
    "open application",
    "what's running",
    "what is running",
    "currently running",
    "currently open",
)

_LIVE_SCREEN_KEYWORDS = (
    "on my screen",
    "on the screen",
    "see my screen",
    "look at my screen",
    "what's on screen",
    "what is on screen",
    "whats on screen",
    "check my screen",
    "read my screen",
    "analyze my screen",
    "describe my screen",
    "current screen",
)

# A screenshot leaves the laptop only when the user plainly asks for that.
_SEND_REQUEST_RE = re.compile(r"\b(?:send|telegram|share|forward)\b")
# Checked against lower-case words without punctuation, because speech arrives as "Clear memory."
_NEW_CONVERSATION_RE = re.compile(
    r"(?:(?:hey|ok|okay|please|jarvis) )*"
    r"(?:new session|(?:start )?(?:a )?new (?:conversation|chat)"
    r"|(?:reset|clear) (?:(?:the|this|our|your) )?(?:conversation|chat|memory|session))"
    r"(?: (?:please|jarvis|sir))*"
)
_NOT_A_SEND_REQUEST_RE = re.compile(
    r"\b(?:don['\u2019]?t|do not|never|without|not to)\b[^.?!]*\b(?:send|sending|telegram|share|sharing|forward)"
    r"|\bhow (?:do|can|could|would|should|to)\b"
)

_SCREEN_ACTION_FOLLOWUP_KEYWORDS = (
    "click",
    "open",
    "close",
    "type",
    "press",
    "scroll",
    "drag",
    "mouse",
    "cursor",
    "select",
    "send",
    "telegram",
    "screenshot",
    "write",
    "reply",
)

_DOCS_MEMORY_KEYWORDS = (
    "pdf",
    "docx",
    "word",
    "pptx",
    "powerpoint",
    "slides",
    "presentation",
    "xlsx",
    "excel",
    "spreadsheet",
    "csv",
    "document",
    "report",
    "convert",
    "compare",
    "organize",
    "folder",
    "memory",
    "summary",
    "summarize",
    "daily",
    "workflow",
    "recipe",
    "knowledge",
    "index",
)

_RESEARCH_AGENT_KEYWORDS = (
    "search",
    "web",
    "internet",
    "online",
    "research",
    "news",
    "fact",
    "verify",
    "compare",
    "website",
    "url",
    "link",
    "monitor",
    "competitor",
    "agent",
    "delegate",
    "pipeline",
    "weather",
    "install",
    "winget",
    "click",
    "mouse",
    "type",
    "hotkey",
    "keyboard",
    "amazon",
    "price",
    "buy",
    "cost",
    "how much",
    "edge",
    "chrome",
    "browser",
    "open",
    "product",
    "shop",
    "find",
    "check",
    "playstation",
    "ps5",
)

_CORE_SYSTEM_TOOLS = {
    "system_open_app",
    "system_open_url",
    "system_browser_search_and_capture",
    "system_open_path",
    "system_list_installed_apps",
    "system_media_control",
    "system_volume_control",
    "system_clipboard_get",
    "system_clipboard_set",
    "system_get_stats",
    "system_get_active_window",
    "system_list_running_apps",
    "system_list_windows",
    "system_window_action",
    "system_close_app",
    "system_take_screenshot",
    "system_analyze_screen",
    "system_send_telegram_image",
    "system_notify",
    "system_set_reminder",
    "system_list_reminders",
    "system_clear_reminders",
    "system_web_search",
    "system_get_weather",
    "system_lock_screen",
    "system_run_command",
    # Always at hand, because people ask for these in too many ways to spot by keyword
    "system_click_ui_element",
    "system_mouse_action",
    "system_keyboard_action",
}

# In the order they are tried when the preferred one fails
_BACKENDS = ("GROQ", "OPENROUTER", "GEMINI")

GROQ_FALLBACK_MODELS = [
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-20b",
    "openai/gpt-oss-120b",
]

OPENROUTER_FALLBACK_MODELS = [
    "deepseek/deepseek-v4.1-flash",
    "deepseek/deepseek-v4-flash",
    "deepseek/deepseek-v3.2",
]

_TRANSLATION_SYSTEM_PROMPT = (
    "You are an accurate Egyptian Arabic (Masri) + English code-switched translator. Translate the user's "
    "spoken transcript into clear, natural English. Users frequently mix Egyptian Arabic grammar with "
    "English technical/desktop words (e.g. 'Jarvis قولي الـ GPU usage كام' -> 'Jarvis, tell me what the GPU usage is', "
    "'افتح الـ Chrome browser' -> 'Open the Chrome browser', 'شوف الـ memory' -> 'Check memory', "
    "'الساعةكام' -> 'What time is it right now?', 'عاملايه' -> 'How are you doing?', 'ياجارفيس' -> 'Jarvis'). "
    "Preserve all English technical terms, folder names, and app names verbatim. Output ONLY the English translation."
)


class HybridBrainRouter:
    """Routes turns across Groq and OpenRouter, translates non-English input to English, and runs MCP tools."""

    def __init__(
        self,
        settings: Settings,
        mcp_manager: Any | None = None,
        safety_gate: Any | None = None,
        memory: ConversationMemory | None = None,
        fact_store: PersistentMemoryStore | None = None,
        *,
        groq_client: Any | None = None,
        openrouter_client: Any | None = None,
        gemini_client: Any | None = None,
        max_tool_hops: int = 8,
        emit_session_updates: bool = False,
    ) -> None:
        self.settings = settings
        self.mcp_manager = mcp_manager
        self.safety_gate = safety_gate
        self.fact_store = fact_store if fact_store is not None else PersistentMemoryStore()
        self.memory = memory if memory is not None else ConversationMemory(store=self.fact_store)
        self.max_tool_hops = max(1, int(max_tool_hops))
        self.emit_session_updates = bool(emit_session_updates)
        self.groq_client = (
            groq_client
            if groq_client is not None
            else (
                AsyncOpenAI(
                    api_key=settings.GROQ_API_KEY,
                    base_url=settings.GROQ_BASE_URL,
                    max_retries=0,
                    timeout=10.0,
                )
                if is_secret_configured(settings.GROQ_API_KEY)
                else None
            )
        )
        self.openrouter_client = (
            openrouter_client
            if openrouter_client is not None
            else (
                AsyncOpenAI(
                    api_key=settings.OPENROUTER_API_KEY,
                    base_url=settings.OPENROUTER_BASE_URL,
                    max_retries=0,
                    timeout=12.0,
                )
                if is_secret_configured(settings.OPENROUTER_API_KEY)
                else None
            )
        )
        self.gemini_client = (
            gemini_client
            if gemini_client is not None
            else (
                AsyncOpenAI(
                    api_key=settings.GEMINI_API_KEY,
                    base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
                    max_retries=0,
                    timeout=15.0,
                )
                if is_secret_configured(settings.GEMINI_API_KEY)
                else None
            )
        )

        configured = settings.LLM_PRIMARY_PROVIDER.strip().upper()
        self._primary_backend = configured if configured in _BACKENDS else "GROQ"
        primary_backend = next(
            (b for b in self._backend_order(self._primary_backend) if self._candidates_for_backend(b)[0] is not None),
            self._primary_backend,
        )
        primary_model = self._candidates_for_backend(primary_backend)[1][0]
        self.last_model_status: dict[str, Any] = {
            "primary_backend": primary_backend,
            "primary_model": primary_model,
            "active_backend": primary_backend,
            "active_model": primary_model,
            "is_fallback": False,
            "fallback_reason": None,
            "latency_ms": None,
            "updated_at": time.time(),
        }

    @staticmethod
    def _backend_order(preferred: str) -> list[str]:
        return [preferred, *(b for b in _BACKENDS if b != preferred)]

    def select_backend(self, stt_meta: dict[str, Any] | None, user_text: str) -> str:
        """Choose 'OPENROUTER' for complex/diagram turns, else the main provider, else whichever one has a key."""
        meta = stt_meta or {}
        text_lower = user_text.lower()
        word_count = len(user_text.split())

        if any(kw in text_lower for kw in _DIAGRAM_KEYWORDS):
            if self.openrouter_client is not None:
                return "OPENROUTER"

        if (meta.get("contains_arabic", False) or contains_arabic_text(user_text)) and word_count > 8:
            if self.openrouter_client is not None:
                return "OPENROUTER"

        for backend in self._backend_order(self._primary_backend):
            if self._candidates_for_backend(backend)[0] is not None:
                return backend
        raise RuntimeError("No AI model is set up: GROQ_API_KEY, OPENROUTER_API_KEY and GEMINI_API_KEY are all missing.")

    async def ensure_english_input(self, user_text: str) -> str:
        """Guarantee that JARVIS always receives the user's message in English (never Arabic)."""
        clean = user_text.strip()
        if not clean or not contains_arabic_text(clean):
            return clean

        messages = [
            {"role": "system", "content": _TRANSLATION_SYSTEM_PROMPT},
            {"role": "user", "content": clean},
        ]
        # Prefer fast Groq or OpenRouter to translate into English before hitting JARVIS brain
        for backend in _BACKENDS:
            try:
                resp, _model = await self._create_completion(
                    backend,
                    messages=messages,
                    tools=None,
                    reasoning_effort="none",
                )
                translated = strip_thinking_tags(resp.choices[0].message.content or "").strip()
                if translated and not contains_arabic_text(translated):
                    logger.info("Translated user input to English: %r -> %r", clean, translated)
                    return translated
            except Exception as exc:  # noqa: BLE001
                logger.debug("Translation via %s failed: %s", backend, exc)

        # Fallback: strip Arabic characters if translation call fails offline so Arabic is never sent
        ascii_only = "".join(ch for ch in clean if not ("\u0600" <= ch <= "\u06FF")).strip()
        return ascii_only or "Hello Jarvis."

    async def process_turn(
        self,
        user_text: str,
        stt_meta: dict[str, Any] | None = None,
        *,
        source: str = "voice",
        ws_broadcast_fn: WsBroadcastFn | None = None,
        telegram_notify_fn: TelegramNotifyFn | None = None,
        progress_narrate_fn: ProgressNarrateFn | None = None,
        emit_hud_state: bool = True,
    ) -> dict[str, Any]:
        """Run one conversational turn, closing its step list in the HUD even if it fails or is interrupted."""
        trackers: list[SessionProgressTracker] = []
        try:
            return await self._run_turn(
                user_text,
                stt_meta,
                source=source,
                ws_broadcast_fn=ws_broadcast_fn,
                telegram_notify_fn=telegram_notify_fn,
                progress_narrate_fn=progress_narrate_fn,
                emit_hud_state=emit_hud_state,
                trackers=trackers,
            )
        except BaseException as exc:
            for tracker in trackers:
                if isinstance(exc, asyncio.CancelledError):
                    tracker.fail("You interrupted this before it finished.", status="CANCELLED")
                else:
                    tracker.fail(explain_failure(exc))
                with contextlib.suppress(Exception):
                    await tracker.emit(ws_broadcast_fn)
            raise

    async def _answer_from_results(
        self,
        messages: list[dict[str, Any]],
        backend_used: str,
        model_used: str,
        ws_broadcast_fn: WsBroadcastFn | None,
    ) -> tuple[str, str, str]:
        """Get an answer out of the tool results already collected once the step limit is reached."""
        prompt = (
            f"[You have used all {self.max_tool_hops} tool steps for this request. Do not call any more tools. "
            "Answer now, in the usual JSON format, from the results above. Say plainly if anything is unfinished.]"
        )
        try:
            completion, backend_used, model_used = await self._call_with_fallback(
                preferred_backend=backend_used,
                messages=[*messages, {"role": "user", "content": prompt}],
                tools=None,
                ws_broadcast_fn=ws_broadcast_fn,
            )
            content = completion.choices[0].message.content or ""
            if strip_thinking_tags(content):
                return content, backend_used, model_used
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not summarize the results after %d tool steps: %s", self.max_tool_hops, exc)
        return (
            f"I reached my limit of {self.max_tool_hops} steps before I could finish, Sir. "
            "The Activity panel shows what I completed.",
            backend_used,
            model_used,
        )

    async def _run_turn(
        self,
        user_text: str,
        stt_meta: dict[str, Any] | None,
        *,
        source: str,
        ws_broadcast_fn: WsBroadcastFn | None,
        telegram_notify_fn: TelegramNotifyFn | None,
        progress_narrate_fn: ProgressNarrateFn | None,
        emit_hud_state: bool,
        trackers: list[SessionProgressTracker],
    ) -> dict[str, Any]:
        """Execute a full conversational turn (English normalization, tool loop, memory, HUD canvas)."""
        raw_text = user_text.strip()
        if not raw_text:
            return {
                "english_user_text": "",
                "spoken_response": "I did not catch that, Sir.",
                "hud_canvas": {"mode": "NONE"},
                "backend_used": "NONE",
                "model_used": "NONE",
                "tool_calls": [],
            }

        if _NEW_CONVERSATION_RE.fullmatch(" ".join(re.findall(r"\w+", raw_text.lower()))):
            self.memory.clear()
            return {
                "english_user_text": raw_text,
                "spoken_response": (
                    "Starting a fresh conversation, Sir. Your past conversations and saved facts are still there."
                ),
                "hud_canvas": {"mode": "NONE"},
                "backend_used": "LOCAL",
                "model_used": "memory",
                "tool_calls": [],
            }

        preferred_backend = self.select_backend(stt_meta, raw_text)
        english_user_text = await self.ensure_english_input(raw_text)

        persistent_facts = self.fact_store.format_facts_for_prompt()
        antigravity_draft = self._read_antigravity_draft_summary()
        antigravity_session = self._read_antigravity_session_summary()
        messages = self.memory.build_messages(
            build_system_prompt(
                persistent_facts=persistent_facts,
                antigravity_draft=antigravity_draft,
                antigravity_session=antigravity_session,
            ),
            english_user_text,
        )
        tools = self._select_tools_for_turn(self._get_available_tools(), english_user_text)
        executed_tools: list[dict[str, Any]] = []
        tracker = SessionProgressTracker(
            english_user_text,
            preferred_backend,
            "",
            emit_enabled=self.emit_session_updates,
        )
        trackers.append(tracker)

        # Fast-path live telemetry, live screen analysis, and screenshot sending so JARVIS
        # never repeats stale answers from conversation history and skips unnecessary hops.
        available_tool_names = {
            t.get("function", {}).get("name") for t in (tools or []) if isinstance(t, dict)
        }
        lower_q = english_user_text.lower()
        fastpath_notes: list[str] = []
        skip_tools_after_fastpath = False

        async def _run_fastpath(tool_name: str, tool_args: dict[str, Any], label: str) -> dict[str, Any]:
            step_id = tracker.start_tool_step(tool_name, tool_args)
            await tracker.emit(ws_broadcast_fn)
            res = await self._execute_mcp_tool(
                tool_name,
                tool_args,
                ws_broadcast_fn,
                telegram_notify_fn,
                emit_hud_state=emit_hud_state,
            )
            tracker.finish_tool_step(step_id, tool_name, tool_args, res)
            await tracker.emit(ws_broadcast_fn)
            executed_tools.append({"name": tool_name, "arguments": tool_args, "result": res})
            fastpath_notes.append(f"[{label}]: {json.dumps(res, ensure_ascii=False)}")
            return res

        if "system_get_stats" in available_tool_names and any(
            kw in lower_q for kw in _LIVE_TELEMETRY_KEYWORDS
        ):
            await _run_fastpath(
                "system_get_stats",
                {},
                "LIVE SYSTEM STATS FROM system_get_stats JUST EXECUTED — USE ONLY THESE NUMBERS",
            )

        if "system_list_running_apps" in available_tool_names and any(
            kw in lower_q for kw in _RUNNING_APPS_KEYWORDS
        ):
            await _run_fastpath(
                "system_list_running_apps",
                {"include_background": True},
                "LIVE RUNNING APPLICATIONS FROM system_list_running_apps JUST EXECUTED — USE ONLY THIS ACCURATE LIST (INCLUDING VISIBLE AND BACKGROUND/TRAY APPS LIKE WHATSAPP)",
            )
            if not any(kw in lower_q for kw in ("open", "close", "focus", "minimize", "maximize", "kill")):
                skip_tools_after_fastpath = True

        wants_web_or_site_search = any(
            k in lower_q
            for k in (
                "search",
                "amazon",
                "google",
                "youtube",
                "noon",
                "ebay",
                "price",
                "buy",
                "cost",
                "how much",
                "edge",
                "chrome",
                "browser",
                "product",
                "website",
                "http",
                ".com",
                ".eg",
            )
        )
        wants_send_screenshot = (
            not wants_web_or_site_search
            and "system_send_telegram_image" in available_tool_names
            and any(k in lower_q for k in ("screenshot", "screen shot", "pic of my screen", "picture of my screen", "photo of my screen", "capture my screen", "snap my screen"))
            and _SEND_REQUEST_RE.search(lower_q) is not None
            and _NOT_A_SEND_REQUEST_RE.search(lower_q) is None
        )
        wants_live_screen = (
            not wants_web_or_site_search
            and "system_analyze_screen" in available_tool_names
            and any(kw in lower_q for kw in _LIVE_SCREEN_KEYWORDS)
        )

        if wants_live_screen:
            await _run_fastpath(
                "system_analyze_screen",
                {"question": english_user_text},
                "LIVE SCREEN CAPTURE JUST ANALYZED — IGNORE ANY EARLIER SCREEN DESCRIPTIONS IN HISTORY AND ANSWER STRICTLY FROM THIS FRESH CAPTURE",
            )
            has_other_action = any(
                kw in lower_q
                for kw in _SCREEN_ACTION_FOLLOWUP_KEYWORDS
                if kw not in ("screenshot", "send")
            )
            if not has_other_action and not wants_send_screenshot:
                skip_tools_after_fastpath = True

        if wants_send_screenshot:
            await _run_fastpath(
                "system_send_telegram_image",
                {"image_path": "", "caption": "Current laptop screen"},
                "LIVE SCREENSHOT CAPTURED AND SENT VIA system_send_telegram_image",
            )
            if not any(kw in lower_q for kw in ("click", "open", "close", "type", "press")):
                skip_tools_after_fastpath = True

        if fastpath_notes:
            messages[-1] = {
                "role": "user",
                "content": f"{english_user_text}\n\n" + "\n\n".join(fastpath_notes),
            }
            if skip_tools_after_fastpath:
                tools = None

        backend_used = preferred_backend
        model_used = ""
        final_content = ""

        for _hop in range(self.max_tool_hops):
            completion, backend_used, model_used = await self._call_with_fallback(
                preferred_backend=backend_used,
                messages=messages,
                tools=tools,
                ws_broadcast_fn=ws_broadcast_fn,
            )
            msg = completion.choices[0].message
            tool_calls = getattr(msg, "tool_calls", None)

            if not tool_calls:
                final_content = msg.content or ""
                break

            if _hop == 0:
                tracker.complete_analysis([tc.function.name for tc in tool_calls], backend_used, model_used)
            else:
                tracker.update_model(backend_used, model_used)
            await tracker.emit(ws_broadcast_fn)

            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in tool_calls
                ],
            }
            messages.append(assistant_msg)

            last_tool_name = ""
            for tc in tool_calls:
                t_name = tc.function.name
                last_tool_name = t_name
                try:
                    t_args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    t_args = {}

                cue = self._build_progress_cue(t_name, t_args)
                if cue and progress_narrate_fn is not None:
                    res = progress_narrate_fn(cue)
                    if inspect.isawaitable(res):
                        await res

                step_id = tracker.start_tool_step(t_name, t_args)
                await tracker.emit(ws_broadcast_fn)
                tool_result = await self._execute_mcp_tool(
                    t_name,
                    t_args,
                    ws_broadcast_fn,
                    telegram_notify_fn,
                    emit_hud_state=emit_hud_state,
                )
                tracker.finish_tool_step(step_id, t_name, t_args, tool_result)
                await tracker.emit(ws_broadcast_fn)
                executed_tools.append({"name": t_name, "arguments": t_args, "result": tool_result})

                # Broadcast immediate HUD updates for Antigravity session & task dispatch
                if t_name in (
                    "antigravity_create_project",
                    "antigravity_open_workspace",
                    "antigravity_dispatch_task",
                    "antigravity_close_session",
                ) and ws_broadcast_fn is not None:
                    inner = tool_result.get("result") if isinstance(tool_result, dict) else None
                    if t_name == "antigravity_dispatch_task" and isinstance(inner, dict) and inner.get("status") == "DISPATCHED":
                        hud_res = ws_broadcast_fn(
                            "ANTIGRAVITY_REPORT",
                            {
                                "task_id": inner.get("task_id"),
                                "task_title": str(t_args.get("prompt", ""))[:90],
                                "workspace": inner.get("workspace", ""),
                                "model": inner.get("model", ""),
                                "effort": inner.get("effort", ""),
                                "status": "DISPATCHED",
                                "summary": (
                                    f"Running in Antigravity with {inner.get('model')} "
                                    f"({inner.get('effort')} effort). Waiting for completion..."
                                ),
                                "changed_files": [],
                            },
                        )
                        if inspect.isawaitable(hud_res):
                            await hud_res

                    session_payload = self._read_antigravity_session_payload()
                    if session_payload is not None:
                        sess_res = ws_broadcast_fn("ANTIGRAVITY_SESSION", session_payload)
                        if inspect.isawaitable(sess_res):
                            await sess_res
                    elif t_name == "antigravity_close_session":
                        sess_res = ws_broadcast_fn(
                            "ANTIGRAVITY_SESSION",
                            {
                                "active": False,
                                "project_name": "",
                                "workspace_path": "",
                                "model": "",
                                "model_id": "",
                                "effort": "",
                                "conversation_id": "",
                                "tasks": [],
                            },
                        )
                        if inspect.isawaitable(sess_res):
                            await sess_res

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps(tool_result, ensure_ascii=False),
                    }
                )

            if _hop + 1 < self.max_tool_hops:
                tracker.add_reasoning_step(
                    backend_used,
                    model_used,
                    f"Evaluating {last_tool_name} result and planning next step",
                )
                await tracker.emit(ws_broadcast_fn)
        else:
            final_content, backend_used, model_used = await self._answer_from_results(
                messages, backend_used, model_used, ws_broadcast_fn
            )

        parsed: JarvisTurnOutput = parse_jarvis_output(final_content)
        tracker.finalize(parsed.spoken_response, backend_used, model_used)
        await tracker.emit(ws_broadcast_fn)
        if parsed.memory_updates:
            saved_count = self.fact_store.upsert_facts(parsed.memory_updates)
            logger.info("Persisted %d SQLite fact(s) to long-term memory.", saved_count)
        if parsed.forget_keys:
            deleted_count = self.fact_store.delete_facts(parsed.forget_keys)
            logger.info("Deleted %d SQLite fact(s) from long-term memory.", deleted_count)
        self.memory.add_exchange(english_user_text, parsed.spoken_response, source=source)

        canvas_dict = parsed.hud_canvas.model_dump(mode="json")
        if parsed.hud_canvas.mode != "NONE" and ws_broadcast_fn is not None:
            res = ws_broadcast_fn("VISUAL_CANVAS_UPDATE", canvas_dict)
            if inspect.isawaitable(res):
                await res

        return {
            "english_user_text": english_user_text,
            "spoken_response": parsed.spoken_response,
            "hud_canvas": canvas_dict,
            "backend_used": backend_used,
            "model_used": model_used,
            "tool_calls": executed_tools,
            "memory_saved_count": len(parsed.memory_updates),
        }

    def _read_antigravity_draft_summary(self) -> str:
        """Read active pending Antigravity draft so multi-turn voice selection never loses state."""
        draft_path = self.settings.ANTIGRAVITY_TASKS_PATH.parent / "antigravity_draft.json"
        if not draft_path.is_file():
            return ""
        try:
            data = json.loads(draft_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not any(str(v).strip() for v in data.values()):
                return ""
            parts = [
                f"- project: {data.get('project_name') or data.get('workspace_path') or '(not set)'}",
                f"- workspace_path: {data.get('workspace_path') or '(not set)'}",
                f"- prompt: {data.get('prompt') or '(not set yet — ask user)'}",
                f"- model: {data.get('model') or '(not set yet)'}",
                f"- effort: {data.get('effort') or '(not set yet)'}",
            ]
            return "\n".join(parts)
        except Exception:  # noqa: BLE001
            return ""

    def _read_antigravity_session_payload(self) -> dict[str, Any] | None:
        """Read the raw temporary Antigravity session JSON if active."""
        session_path = self.settings.ANTIGRAVITY_TASKS_PATH.parent / "antigravity_session.json"
        if not session_path.is_file():
            return None
        try:
            data = json.loads(session_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("active"):
                return data
        except Exception:  # noqa: BLE001
            return None
        return None

    def _read_antigravity_session_summary(self) -> str:
        """Format active temporary Antigravity session & checklist for the system prompt."""
        data = self._read_antigravity_session_payload()
        if not data:
            return ""
        raw_tasks = data.get("tasks")
        tasks: list[Any] = raw_tasks if isinstance(raw_tasks, list) else []
        done_count = sum(
            1 for t in tasks if isinstance(t, dict) and str(t.get("status", "")).upper() == "COMPLETED"
        )
        parts = [
            f"- active_project: {data.get('project_name') or data.get('workspace_path') or '(not set)'}",
            f"- workspace_path: {data.get('workspace_path') or '(not set)'}",
            f"- stored_model: {data.get('model') or '(not set yet)'}",
            f"- stored_effort: {data.get('effort') or '(not set yet)'}",
            f"- conversation_id: {data.get('conversation_id') or '(new session)'}",
            f"- checklist_progress: {done_count}/{len(tasks)} completed",
        ]
        for t in tasks[-5:]:
            if isinstance(t, dict):
                parts.append(f"  * [{t.get('status', 'RUNNING')}] {str(t.get('title') or '')[:80]}")
        return "\n".join(parts)

    def _build_progress_cue(self, tool_name: str, args: dict[str, Any]) -> str:
        """Return a brief spoken narration cue before executing Antigravity actions."""
        if tool_name == "antigravity_open_workspace":
            proj = str(args.get("project_name_or_path") or "your project").strip()
            return f"Selecting {proj} in Antigravity, Sir."
        if tool_name == "antigravity_create_project":
            proj = str(args.get("project_name") or "your new project").strip()
            return f"Creating {proj} in your Projects folder, Sir."
        if tool_name == "antigravity_dispatch_task":
            prompt = str(args.get("prompt") or "").strip()
            model = str(args.get("model") or "").strip()
            effort = str(args.get("effort") or "").strip()
            if prompt and model and effort:
                return f"Sending your prompt to Antigravity with {model} at {effort} effort, Sir."
            if prompt:
                session = self._read_antigravity_session_payload()
                if session and session.get("model") and session.get("effort"):
                    return (
                        f"Sending your follow-up task to Antigravity with {session['model']} "
                        f"at {session['effort']} effort, Sir."
                    )
        return ""

    async def summarize_antigravity_report(self, report: dict[str, Any]) -> str:
        """Convert a raw Antigravity completion report into warm, spoken British English prose."""
        raw_summary = str(report.get("summary") or "").strip()
        if not raw_summary:
            return "Antigravity has finished its task, Sir, though it did not include a detailed summary."

        workspace = str(report.get("workspace") or "your project")
        model = str(report.get("model") or "Antigravity")
        effort = str(report.get("effort") or "")
        status = str(report.get("status") or "COMPLETED")
        changed_files = report.get("changed_files") or []
        files_note = ", ".join(str(f) for f in changed_files[:8]) if changed_files else "none reported"

        summary_messages = [
            {
                "role": "system",
                "content": (
                    "You are J.A.R.V.I.S., a concise British personal assistant. "
                    "Summarize Google Antigravity's completed task aloud for your creator (addressing him as 'Sir'). "
                    "Keep it crisp: 2 to 3 short spoken sentences max covering the key result and modified files. "
                    "Do NOT use markdown, bullet points, or raw code blocks—output ONLY plain spoken English text."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Workspace: {workspace}\n"
                    f"Model: {model} ({effort or 'default'} effort)\n"
                    f"Status: {status}\n"
                    f"Changed files: {files_note}\n"
                    f"Raw Antigravity conclusion:\n{raw_summary[:3000]}"
                ),
            },
        ]
        try:
            resp, _backend, _model = await self._call_with_fallback(
                preferred_backend="GROQ",
                messages=summary_messages,
                tools=None,
            )
            spoken = strip_thinking_tags(resp.choices[0].message.content or "").strip()
            if spoken:
                return spoken
        except Exception as exc:  # noqa: BLE001
            logger.debug("LLM Antigravity summarization fallback: %s", exc)

        # Clean plain-text fallback when offline
        plain = " ".join(raw_summary.replace("`", "").replace("*", "").split())
        if len(plain) > 360:
            plain = plain[:357].rsplit(" ", 1)[0] + "..."
        return f"Sir, Antigravity has finished on {workspace}. {plain}"

    def _get_available_tools(self) -> list[dict[str, Any]] | None:
        if self.mcp_manager is None:
            return None
        for attr in ("openai_tools", "ollama_tools"):
            tools = getattr(self.mcp_manager, attr, None)
            if tools:
                return list(tools)
        return None

    def _select_tools_for_turn(
        self,
        tools: list[dict[str, Any]] | None,
        english_user_text: str,
    ) -> list[dict[str, Any]] | None:
        """Keep Groq tool payloads fast by attaching domain MCP packs dynamically by intent."""
        if not tools or len(tools) <= 45:
            return tools

        tool_to_server = getattr(self.mcp_manager, "tool_to_server", {}) or {}
        if not isinstance(tool_to_server, dict) or not tool_to_server:
            return tools

        q = english_user_text.lower()
        want_docs = any(kw in q for kw in _DOCS_MEMORY_KEYWORDS)
        want_research = any(kw in q for kw in _RESEARCH_AGENT_KEYWORDS)
        want_agents_monitors = any(
            kw in q for kw in ("agent", "delegate", "pipeline", "monitor", "competitor")
        )
        want_ui_or_pkg = any(
            kw in q for kw in ("click", "mouse", "keyboard", "hotkey", "winget", "install", "software", "knowledge")
        )
        want_workspace = any(
            kw in q for kw in ("email", "mail", "gmail", "inbox", "calendar", "meeting", "schedule", "event")
        )
        want_files = want_docs or any(
            kw in q for kw in ("file", "folder", "directory", "note", "desktop", "read ", "write ", "save ", "list ")
        )
        want_antigravity = bool(
            self._read_antigravity_session_payload() or self._read_antigravity_draft_summary()
        ) or any(
            kw in q
            for kw in (
                "antigravity",
                "project",
                "workspace",
                "code",
                "repo",
                "session",
                "draft",
                "bug",
                "refactor",
                "edit ",
                "fix ",
            )
        )

        want_personal_search = want_files or any(
            kw in q for kw in ("search my", "find my", "look up my", "remember", "did i ", "have i ", "last time")
        )

        core_web_research_tools = {
            "web_search_realtime",
            "research_topic",
            "research_read_website",
            "research_compare_products",
            "research_fact_check",
        }
        allowed_servers: set[str] = set()
        if want_files:
            allowed_servers.add("desktop-filesystem")
        if want_antigravity:
            allowed_servers.add("antigravity-ide")
        if want_workspace:
            allowed_servers.add("google-workspace")
        if want_docs:
            allowed_servers.add("intelligence-docs-memory")
        if want_agents_monitors:
            allowed_servers.add("agents-and-research")

        selected: list[dict[str, Any]] = []
        for item in tools:
            t_name = str(item.get("function", {}).get("name") or "")
            srv = tool_to_server.get(t_name, "")
            if want_personal_search and t_name in ("knowledge_search", "knowledge_index_folder", "memory_search"):
                selected.append(item)
            elif srv == "laptop-system":
                if t_name in _CORE_SYSTEM_TOOLS or want_ui_or_pkg:
                    selected.append(item)
            elif srv == "agents-and-research":
                if want_agents_monitors or (want_research and t_name in core_web_research_tools):
                    selected.append(item)
            elif srv in allowed_servers or not srv:
                selected.append(item)

        return selected or tools[:30]

    async def _execute_mcp_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        ws_broadcast_fn: WsBroadcastFn | None,
        telegram_notify_fn: TelegramNotifyFn | None,
        *,
        emit_hud_state: bool = True,
    ) -> dict[str, Any]:
        if self.mcp_manager is None:
            return {"status": "ERROR", "error": f"No MCP manager configured for tool '{tool_name}'."}
        try:
            sig = inspect.signature(self.mcp_manager.call_tool)
            if "emit_hud_state" in sig.parameters:
                return await self.mcp_manager.call_tool(
                    tool_name,
                    arguments,
                    ws_broadcast_fn,
                    telegram_notify_fn,
                    emit_hud_state=emit_hud_state,
                )
        except Exception:  # noqa: BLE001
            pass
        return await self.mcp_manager.call_tool(
            tool_name, arguments, ws_broadcast_fn, telegram_notify_fn
        )

    def _candidates_for_backend(self, backend: str) -> tuple[Any | None, list[str]]:
        if backend == "GROQ":
            return self.groq_client, [self.settings.GROQ_MODEL] + [
                m for m in GROQ_FALLBACK_MODELS if m != self.settings.GROQ_MODEL
            ]
        if backend == "GEMINI":
            return self.gemini_client, list(
                dict.fromkeys([self.settings.GEMINI_FLASH_MODEL, self.settings.GEMINI_PRO_MODEL, "gemini-2.5-flash"])
            )
        return self.openrouter_client, [self.settings.OPENROUTER_MODEL] + [
            m for m in OPENROUTER_FALLBACK_MODELS if m != self.settings.OPENROUTER_MODEL
        ]

    async def _call_with_fallback(
        self,
        preferred_backend: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        ws_broadcast_fn: WsBroadcastFn | None = None,
    ) -> tuple[Any, str, str]:
        order = self._backend_order(preferred_backend)
        primary_backend = "GROQ"
        primary_model = self.settings.GROQ_MODEL
        for cand_b in order:
            cand_client, cand_models = self._candidates_for_backend(cand_b)
            if cand_client is not None and cand_models:
                primary_backend = cand_b
                primary_model = cand_models[0]
                break

        first_failure: str | None = None
        last_exc: Exception | None = None
        for backend in order:
            client, candidates = self._candidates_for_backend(backend)
            if client is None:
                continue
            for model_id in candidates:
                t_start = time.perf_counter()
                try:
                    resp = await self._invoke_single_model(
                        backend=backend,
                        client=client,
                        model_id=model_id,
                        messages=messages,
                        tools=tools,
                        reasoning_effort="low" if backend in ("GROQ", "GEMINI") else None,
                    )
                    latency_ms = round((time.perf_counter() - t_start) * 1000.0)
                    is_fallback = (backend != primary_backend) or (model_id != primary_model)
                    status_payload = {
                        "primary_backend": primary_backend,
                        "primary_model": primary_model,
                        "active_backend": backend,
                        "active_model": model_id,
                        "is_fallback": is_fallback,
                        "fallback_reason": first_failure if is_fallback else None,
                        "latency_ms": latency_ms,
                        "updated_at": time.time(),
                    }
                    self.last_model_status = status_payload
                    if self.emit_session_updates and ws_broadcast_fn is not None:
                        ev_res = ws_broadcast_fn("MODEL_STATUS", status_payload)
                        if inspect.isawaitable(ev_res):
                            await ev_res
                    return resp, backend, model_id
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    if first_failure is None:
                        first_failure = f"{backend}/{model_id}: {str(exc)[:120]}"
                    logger.warning("LLM %s/%s failed (%s); trying fallback.", backend, model_id, exc)
        raise RuntimeError(f"All cloud LLM backends failed: {last_exc}") from last_exc

    async def _invoke_single_model(
        self,
        *,
        backend: str,
        client: Any,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        reasoning_effort: str | None = None,
    ) -> Any:
        kwargs: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": 4096 if backend == "GEMINI" else 1536,  # Gemini counts its thinking too
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if reasoning_effort is not None and backend in ("GROQ", "GEMINI"):
            kwargs["reasoning_effort"] = reasoning_effort

        try:
            resp = await client.chat.completions.create(**kwargs)
        except Exception as exc:  # noqa: BLE001
            if "reasoning_effort" not in kwargs:
                raise
            kwargs.pop("reasoning_effort", None)
            try:
                resp = await client.chat.completions.create(**kwargs)
            except Exception as inner_exc:  # noqa: BLE001
                raise inner_exc from exc

        choice_msg = resp.choices[0].message if getattr(resp, "choices", None) else None
        raw_content = getattr(choice_msg, "content", None) or ""
        has_tool_calls = bool(getattr(choice_msg, "tool_calls", None))
        if not has_tool_calls and not strip_thinking_tags(raw_content):
            raise RuntimeError(
                f"Model '{model_id}' returned empty output (tokens exhausted or suppressed)"
            )
        return resp

    async def _create_completion(
        self,
        backend: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        reasoning_effort: str | None = None,
    ) -> tuple[Any, str]:
        client, candidates = self._candidates_for_backend(backend)
        if client is None:
            raise RuntimeError(f"{backend} client is not configured.")

        last_exc: Exception | None = None
        for model_id in candidates:
            try:
                resp = await self._invoke_single_model(
                    backend=backend,
                    client=client,
                    model_id=model_id,
                    messages=messages,
                    tools=tools,
                    reasoning_effort=reasoning_effort,
                )
                return resp, model_id
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                logger.debug("%s model '%s' failed: %s", backend, model_id, exc)
        raise RuntimeError(f"{backend} models exhausted: {last_exc}") from last_exc
