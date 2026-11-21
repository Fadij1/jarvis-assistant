
"""Cloud LLM orchestrator router using Groq and OpenRouter (with English-only prompt enforcement)."""

from __future__ import annotations

import inspect
import json
import logging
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
from backend.brain.session_tracker import (
    SessionProgressTracker,
    attach_session_to_watched_workspace,
)
from backend.config import Settings, is_secret_configured

logger = logging.getLogger(__name__)

WsBroadcastFn = Callable[[str, dict[str, Any]], Awaitable[None] | None]
TelegramNotifyFn = Callable[[dict[str, Any]], Awaitable[None] | None]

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

GROQ_FALLBACK_MODELS = [
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-20b",
    "openai/gpt-oss-120b",
]

OPENROUTER_FALLBACK_MODELS = [
    "google/gemini-2.5-flash",
    "inclusionai/ling-3.2-flash:free",
    "cohere/north-mini-code:free",
]

GEMINI_FALLBACK_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.8-flash",
]

_TRANSLATION_SYSTEM_PROMPT = (
    "You are an accurate Egyptian Arabic (Masri) + English code-switched translator. Translate the user's "
    "spoken transcript into clear, natural English. Users frequently mix Egyptian Arabic grammar with "
    "English technical/desktop words (e.g. 'Jarvis قولي الـ GPU usage كام' -> 'Jarvis, tell me what the GPU usage is', "
    "'افتح الـ Chrome browser' -> 'Open the Chrome browser', 'شوف الـ memory' -> 'Check memory', "
    "'الساعةكام' -> 'What time is it right now?', 'عاملايه' -> 'How are you doing?', 'ياجارفيس' -> 'Jarvis'). "
    "Preserve all English technical terms, folder names, and app names verbatim. Output ONLY the English translation."
)


def _serialize_tool_call(tc: Any) -> dict[str, Any]:
    """Serialize an OpenAI-compatible tool call while preserving Gemini thought_signature extra_content."""
    entry: dict[str, Any] = {
        "id": tc.id,
        "type": "function",
        "function": {
            "name": tc.function.name,
            "arguments": tc.function.arguments,
        },
    }
    extra_content = getattr(tc, "extra_content", None)
    if extra_content is None:
        model_extra = getattr(tc, "model_extra", None)
        if isinstance(model_extra, dict):
            extra_content = model_extra.get("extra_content")
    if extra_content is not None:
        entry["extra_content"] = extra_content
    return entry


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
        max_tool_hops: int = 12,
    ) -> None:
        self.settings = settings
        self.mcp_manager = mcp_manager
        self.safety_gate = safety_gate
        self.fact_store = fact_store if fact_store is not None else PersistentMemoryStore()
        self.memory = memory if memory is not None else ConversationMemory(store=self.fact_store)
        self.max_tool_hops = max(1, int(max_tool_hops))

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

    def select_backend(self, stt_meta: dict[str, Any] | None, user_text: str) -> str:
        """Choose between 'GEMINI', 'GROQ', or 'OPENROUTER' based on config and turn characteristics."""
        meta = stt_meta or {}
        text_lower = user_text.lower()
        word_count = len(user_text.split())

        primary = (self.settings.LLM_PRIMARY_PROVIDER or "").lower()
        if primary == "gemini" and self.gemini_client is not None:
            return "GEMINI"
        if primary == "groq" and self.groq_client is not None:
            return "GROQ"
        if primary == "openrouter" and self.openrouter_client is not None:
            return "OPENROUTER"

        if any(kw in text_lower for kw in _DIAGRAM_KEYWORDS):
            if self.openrouter_client is not None:
                return "OPENROUTER"
            if self.gemini_client is not None:
                return "GEMINI"

        if (meta.get("contains_arabic", False) or contains_arabic_text(user_text)) and word_count > 8:
            if self.gemini_client is not None:
                return "GEMINI"
            if self.openrouter_client is not None:
                return "OPENROUTER"

        if self.gemini_client is not None:
            return "GEMINI"
        if self.groq_client is not None:
            return "GROQ"
        if self.openrouter_client is not None:
            return "OPENROUTER"
        raise RuntimeError("No LLM API key configured (set GEMINI_API_KEY, GROQ_API_KEY, or OPENROUTER_API_KEY).")

    async def ensure_english_input(self, user_text: str) -> str:
        """Guarantee that JARVIS always receives the user's message in English (never Arabic)."""
        clean = user_text.strip()
        if not clean or not contains_arabic_text(clean):
            return clean

        messages = [
            {"role": "system", "content": _TRANSLATION_SYSTEM_PROMPT},
            {"role": "user", "content": clean},
        ]
        # Prefer available LLM backend to translate into English before hitting JARVIS brain
        for backend in ("GEMINI", "GROQ", "OPENROUTER"):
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

        if raw_text.lower() in ("reset conversation", "clear memory", "new session"):
            self.memory.clear()
            return {
                "english_user_text": raw_text,
                "spoken_response": "Conversation memory cleared, Sir.",
                "hud_canvas": {"mode": "NONE"},
                "backend_used": "LOCAL",
                "model_used": "memory",
                "tool_calls": [],
            }

        preferred_backend = self.select_backend(stt_meta, raw_text)
        english_user_text = await self.ensure_english_input(raw_text)

        persistent_facts = self.fact_store.format_facts_for_prompt()
        messages = self.memory.build_messages(
            build_system_prompt(persistent_facts=persistent_facts),
            english_user_text,
        )
        tools = self._get_available_tools()
        executed_tools: list[dict[str, Any]] = []
        initial_model = (
            self.settings.GEMINI_FLASH_MODEL
            if preferred_backend == "GEMINI"
            else (
                self.settings.GROQ_MODEL
                if preferred_backend == "GROQ"
                else self.settings.OPENROUTER_MODEL
            )
        )
        tracker = SessionProgressTracker(english_user_text, preferred_backend, initial_model)

        # Fast-path live hardware telemetry: execute system_get_stats directly once so
        # the LLM answers in a single hop with guaranteed fresh numbers (never stale history).
        available_tool_names = {
            t.get("function", {}).get("name") for t in (tools or []) if isinstance(t, dict)
        }
        lower_q = english_user_text.lower()
        if "system_get_stats" in available_tool_names and any(
            kw in lower_q for kw in _LIVE_TELEMETRY_KEYWORDS
        ):
            step_id = tracker.start_tool_step("system_get_stats", {})
            await tracker.emit(ws_broadcast_fn)
            stats_res = await self._execute_mcp_tool(
                "system_get_stats", {}, ws_broadcast_fn, telegram_notify_fn
            )
            tracker.finish_tool_step(step_id, "system_get_stats", {}, stats_res)
            await tracker.emit(ws_broadcast_fn)
            executed_tools.append({"name": "system_get_stats", "arguments": {}, "result": stats_res})
            messages[-1] = {
                "role": "user",
                "content": (
                    f"{english_user_text}\n\n"
                    f"[LIVE SYSTEM STATS FROM system_get_stats JUST EXECUTED — USE ONLY THESE NUMBERS]: "
                    f"{json.dumps(stats_res, ensure_ascii=False)}"
                ),
            }

        backend_used = preferred_backend
        model_used = initial_model
        final_content = ""

        for _hop in range(self.max_tool_hops):
            completion, backend_used, model_used = await self._call_with_fallback(
                preferred_backend=backend_used,
                messages=messages,
                tools=tools,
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
                "tool_calls": [_serialize_tool_call(tc) for tc in tool_calls],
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

                step_id = tracker.start_tool_step(t_name, t_args)
                await tracker.emit(ws_broadcast_fn)
                tool_result = await self._execute_mcp_tool(
                    t_name, t_args, ws_broadcast_fn, telegram_notify_fn
                )
                tracker.finish_tool_step(step_id, t_name, t_args, tool_result)
                await tracker.emit(ws_broadcast_fn)
                executed_tools.append({"name": t_name, "arguments": t_args, "result": tool_result})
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

        parsed: JarvisTurnOutput = parse_jarvis_output(final_content)
        tracker.finalize(parsed.spoken_response, backend_used, model_used)
        await tracker.emit(ws_broadcast_fn)
        if tracker.waiting_for_antigravity and tracker.workspace:
            attach_session_to_watched_workspace(tracker.workspace, tracker.to_payload())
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

    def _get_available_tools(self) -> list[dict[str, Any]] | None:
        if self.mcp_manager is None:
            return None
        for attr in ("openai_tools", "ollama_tools"):
            tools = getattr(self.mcp_manager, attr, None)
            if tools:
                return list(tools)
        return None

    async def _execute_mcp_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        ws_broadcast_fn: WsBroadcastFn | None,
        telegram_notify_fn: TelegramNotifyFn | None,
    ) -> dict[str, Any]:
        if self.mcp_manager is None:
            return {"status": "ERROR", "error": f"No MCP manager configured for tool '{tool_name}'."}
        return await self.mcp_manager.call_tool(
            tool_name, arguments, ws_broadcast_fn, telegram_notify_fn
        )

    async def _call_with_fallback(
        self,
        preferred_backend: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> tuple[Any, str, str]:
        all_backends = ["GEMINI", "GROQ", "OPENROUTER"]
        order = [preferred_backend] + [b for b in all_backends if b != preferred_backend]
        last_exc: Exception | None = None
        for backend in order:
            client = (
                self.gemini_client
                if backend == "GEMINI"
                else (self.groq_client if backend == "GROQ" else self.openrouter_client)
            )
            if client is None:
                continue
            try:
                resp, model_id = await self._create_completion(
                    backend,
                    messages=messages,
                    tools=tools,
                    reasoning_effort="low" if backend == "GROQ" else None,
                )
                return resp, backend, model_id
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                logger.warning("LLM backend %s failed (%s); trying fallback.", backend, exc)
        raise RuntimeError(f"All cloud LLM backends failed: {last_exc}") from last_exc

    async def _create_completion(
        self,
        backend: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        reasoning_effort: str | None = None,
    ) -> tuple[Any, str]:
        if backend == "GEMINI":
            if self.gemini_client is None:
                raise RuntimeError("Gemini client is not configured.")
            client = self.gemini_client
            candidates = [self.settings.GEMINI_FLASH_MODEL] + [
                m for m in GEMINI_FALLBACK_MODELS if m != self.settings.GEMINI_FLASH_MODEL
            ]
        elif backend == "GROQ":
            if self.groq_client is None:
                raise RuntimeError("Groq client is not configured.")
            client = self.groq_client
            candidates = [self.settings.GROQ_MODEL] + [
                m for m in GROQ_FALLBACK_MODELS if m != self.settings.GROQ_MODEL
            ]
        else:
            if self.openrouter_client is None:
                raise RuntimeError("OpenRouter client is not configured.")
            client = self.openrouter_client
            candidates = [self.settings.OPENROUTER_MODEL] + [
                m for m in OPENROUTER_FALLBACK_MODELS if m != self.settings.OPENROUTER_MODEL
            ]

        last_exc: Exception | None = None
        for model_id in candidates:
            kwargs: dict[str, Any] = {
                "model": model_id,
                "messages": messages,
                "temperature": 0.2,
                "max_tokens": 1536 if backend == "GEMINI" else 512,
            }
            if tools:
                kwargs["tools"] = tools
                kwargs["tool_choice"] = "auto"
            if reasoning_effort is not None and backend == "GROQ":
                kwargs["reasoning_effort"] = reasoning_effort

            try:
                resp = await client.chat.completions.create(**kwargs)
                return resp, model_id
            except Exception as exc:  # noqa: BLE001
                if "reasoning_effort" in kwargs:
                    kwargs.pop("reasoning_effort", None)
                    try:
                        resp = await client.chat.completions.create(**kwargs)
                        return resp, model_id
                    except Exception as inner_exc:  # noqa: BLE001
                        exc = inner_exc
                last_exc = exc
                logger.debug("%s model '%s' failed: %s", backend, model_id, exc)
        raise RuntimeError(f"{backend} models exhausted: {last_exc}") from last_exc
