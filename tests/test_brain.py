"""Unit tests for backend.brain (prompts, safety_gate, memory, vram_guard, router)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.audio.stt_whisper import contains_arabic_text
from backend.brain.memory import ConversationMemory, PersistentMemoryStore
from backend.brain.prompts import JARVIS_SYSTEM_PROMPT, build_system_prompt, parse_jarvis_output
from backend.brain.router import HybridBrainRouter
from backend.brain.safety_gate import PreExecutionSafetyGate
from backend.brain.vram_guard import VRAMGuard
from backend.config import Settings


class _FakeCompletions:
    def __init__(self, responses: list[SimpleNamespace | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[dict] = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class _FakeOpenAIClient:
    def __init__(self, responses: list[SimpleNamespace | Exception]) -> None:
        self.completions = _FakeCompletions(responses)
        self.chat = SimpleNamespace(completions=self.completions)


def _make_response(content: str = "", tool_calls: list | None = None) -> SimpleNamespace:
    msg = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def test_prompts_pure_english_and_json_parser() -> None:
    assert not contains_arabic_text(JARVIS_SYSTEM_PROMPT)
    prompt_with_time = build_system_prompt()
    assert "Current Local Date & Time:" in prompt_with_time
    assert not contains_arabic_text(prompt_with_time)

    # Reasoning <think> block + fenced JSON + hud_Canvas alias
    raw = (
        "<think>Let me prepare a Mermaid diagram.</think>\n"
        "```json\n"
        '{"spoken_response": "Here is the architecture, Sir.", '
        '"hud_Canvas": {"mode": "MERMAID", "title": "Arch", "mermaid_code": "graph TD; A-->B"}}\n'
        "```"
    )
    parsed = parse_jarvis_output(raw)
    assert parsed.spoken_response == "Here is the architecture, Sir."
    assert parsed.hud_canvas.mode == "MERMAID"
    assert parsed.hud_canvas.mermaid_code == "graph TD; A-->B"

    # Plain-text fallback
    fallback = parse_jarvis_output("<think>thinking</think>All systems nominal, Sir.")
    assert fallback.spoken_response == "All systems nominal, Sir."
    assert fallback.hud_canvas.mode == "NONE"


@pytest.mark.asyncio
async def test_safety_gate_approval_rejection_and_timeout() -> None:
    gate = PreExecutionSafetyGate(["send_email", "system_lock_screen"], timeout_sec=1)
    assert gate.requires_confirmation("send_email")
    assert not gate.requires_confirmation("read_file")

    captured_req_ids: list[str] = []

    async def on_ws(event: str, payload: dict) -> None:
        assert event == "CONFIRMATION_REQUIRED"
        captured_req_ids.append(payload["request_id"])
        # Approve asynchronously shortly after broadcast
        asyncio.get_running_loop().call_later(0.02, gate.resolve, payload["request_id"], True)

    approved = await gate.request_approval("send_email", {"to": "a@b.com"}, ws_broadcast_fn=on_ws)
    assert approved is True
    # Second resolve on already-completed request is safely False
    assert gate.resolve(captured_req_ids[0], False) is False

    # Timeout returns False
    gate_short = PreExecutionSafetyGate(["send_email"], timeout_sec=0)
    timed_out = await gate_short.request_approval("send_email", {})
    assert timed_out is False


def test_conversation_memory_sliding_window_and_persistence(tmp_path: Path) -> None:
    mem_file = tmp_path / "memory.json"
    mem = ConversationMemory(max_turns=2, persist_path=mem_file)
    mem.add_exchange("Turn 1 user", "Turn 1 assistant")
    mem.add_exchange("Turn 2 user", "Turn 2 assistant")
    mem.add_exchange("Turn 3 user", "Turn 3 assistant")

    assert len(mem.turns) == 2
    assert mem.turns[0]["user"] == "Turn 2 user"

    reloaded = ConversationMemory(max_turns=2, persist_path=mem_file)
    msgs = reloaded.build_messages("SYS", "Current prompt")
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user", "assistant", "user"]
    assert msgs[-1]["content"] == "Current prompt"

    reloaded.clear()
    assert reloaded.turns == []


@pytest.mark.asyncio
async def test_vram_guard_telemetry_broadcast() -> None:
    settings = Settings()
    guard = VRAMGuard(settings)
    status = guard.get_vram_status_mb()
    assert "total_mb" in status and "free_mb" in status and "ram_percent" in status

    events: list[tuple[str, dict]] = []
    guard.start(lambda ev, p: events.append((ev, p)), interval_sec=0.05)
    await asyncio.sleep(0.08)
    await guard.stop()
    assert len(events) >= 1
    assert events[0][0] == "SYSTEM_METRICS"


@pytest.mark.asyncio
async def test_router_enforces_english_only_tool_loop_and_fallback() -> None:
    settings = Settings()

    tc = SimpleNamespace(
        id="call_1",
        function=SimpleNamespace(name="antigravity_open_workspace", arguments='{"project": "jarvis"}'),
    )
    groq_client = _FakeOpenAIClient(
        [
            # 1st call: translate Arabic user input into English
            _make_response("Hello Jarvis, open the jarvis workspace in Antigravity."),
            # 2nd call: JARVIS orchestrator returns a tool call
            _make_response("", tool_calls=[tc]),
            # 3rd call: simulate Groq error so router falls back to OpenRouter
            RuntimeError("rate limit"),
            RuntimeError("rate limit"),
            RuntimeError("rate limit"),
        ]
    )
    openrouter_client = _FakeOpenAIClient(
        [
            _make_response(
                json.dumps(
                    {
                        "spoken_response": "I have opened the workspace in Antigravity, Sir.",
                        "hud_canvas": {
                            "mode": "MERMAID",
                            "title": "Workspace Flow",
                            "mermaid_code": "graph LR; User-->Antigravity",
                        },
                    }
                )
            )
        ]
    )

    class _StubMCP:
        openai_tools = [
            {
                "type": "function",
                "function": {"name": "antigravity_open_workspace", "parameters": {"type": "object"}},
            }
        ]

        async def call_tool(self, name: str, args: dict, _ws, _tg) -> dict:
            return {"status": "SUCCESS", "tool": name, "args": args}

    router = HybridBrainRouter(
        settings=settings,
        mcp_manager=_StubMCP(),
        groq_client=groq_client,
        openrouter_client=openrouter_client,
    )

    ws_events: list[tuple[str, dict]] = []
    res = await router.process_turn(
        "يا جارفيس افتح البروجكت في Antigravity",
        {"contains_arabic": True},
        ws_broadcast_fn=lambda e, p: ws_events.append((e, p)),
    )

    # Verify JARVIS orchestrator prompt & memory received ONLY English
    assert not contains_arabic_text(res["english_user_text"])
    assert res["english_user_text"] == "Hello Jarvis, open the jarvis workspace in Antigravity."
    orchestrator_messages = groq_client.completions.calls[1]["messages"]
    assert all(not contains_arabic_text(m.get("content", "")) for m in orchestrator_messages)

    assert res["backend_used"] == "OPENROUTER"
    assert len(res["tool_calls"]) == 1
    assert res["tool_calls"][0]["name"] == "antigravity_open_workspace"
    assert res["spoken_response"] == "I have opened the workspace in Antigravity, Sir."
    assert ws_events == [
        (
            "VISUAL_CANVAS_UPDATE",
            {
                "mode": "MERMAID",
                "title": "Workspace Flow",
                "mermaid_code": "graph LR; User-->Antigravity",
                "chart_data": None,
                "svg_markup": None,
                "code_diff": None,
            },
        )
    ]


def test_persistent_sqlite_memory_store_reloads_and_preserves_facts(tmp_path: Path) -> None:
    db_path = tmp_path / "jarvis_memory.db"
    store = PersistentMemoryStore(db_path=db_path)
    mem = ConversationMemory(max_turns=2, store=store)

    assert store.upsert_fact("User Name", "Fadi", category="profile") is True
    assert store.upsert_fact("preferred_city", "Cairo", category="profile") is True
    mem.add_exchange("My name is Fadi.", "Noted in persistent memory, Sir.")
    mem.add_exchange("Remember I live in Cairo.", "Saved, Sir.")
    mem.add_exchange("What time is it?", "It is 3 PM, Sir.")
    store.close()

    # Simulate fresh process/session startup on same SQLite database
    reloaded_store = PersistentMemoryStore(db_path=db_path)
    reloaded_mem = ConversationMemory(max_turns=2, store=reloaded_store)
    assert len(reloaded_mem.turns) == 2
    assert reloaded_mem.turns[0]["user"] == "Remember I live in Cairo."
    assert reloaded_store.fact_count() == 2
    prompt_facts = reloaded_store.format_facts_for_prompt()
    assert "- [profile] user_name: Fadi" in prompt_facts
    assert "- [profile] preferred_city: Cairo" in prompt_facts

    # Clearing short-term conversation window preserves persistent SQLite user_facts
    reloaded_mem.clear()
    assert reloaded_mem.turns == []
    assert reloaded_store.fact_count() == 2

    assert reloaded_store.delete_fact("preferred_city") is True
    assert reloaded_store.fact_count() == 1
    reloaded_store.close()


@pytest.mark.asyncio
async def test_router_persists_and_recalls_facts_across_sessions(tmp_path: Path) -> None:
    db_path = tmp_path / "jarvis_memory.db"
    settings = Settings()

    store_1 = PersistentMemoryStore(db_path=db_path)
    groq_1 = _FakeOpenAIClient(
        [
            _make_response(
                json.dumps(
                    {
                        "spoken_response": "Very good, Sir. I have saved your name in my persistent SQLite database.",
                        "hud_canvas": {"mode": "NONE"},
                        "memory_updates": [
                            {"key": "user_name", "value": "Fadi", "category": "profile"}
                        ],
                    }
                )
            )
        ]
    )
    router_1 = HybridBrainRouter(
        settings=settings,
        fact_store=store_1,
        groq_client=groq_1,
        openrouter_client=_FakeOpenAIClient([]),
    )
    res_1 = await router_1.process_turn("My name is Fadi, please remember it.")
    assert res_1["memory_saved_count"] == 1
    store_1.close()

    # Session 2: fresh SQLite store instance & cleared short-term ConversationMemory
    store_2 = PersistentMemoryStore(db_path=db_path)
    mem_2 = ConversationMemory(store=store_2)
    mem_2.clear()
    groq_2 = _FakeOpenAIClient(
        [
            _make_response(
                json.dumps(
                    {
                        "spoken_response": "Your name is Fadi, Sir, recalled from SQLite.",
                        "hud_canvas": None,
                        "memory_updates": [{"bad": "ignored"}],
                        "forget_keys": ["user_name"],
                    }
                )
            )
        ]
    )
    router_2 = HybridBrainRouter(
        settings=settings,
        memory=mem_2,
        fact_store=store_2,
        groq_client=groq_2,
        openrouter_client=_FakeOpenAIClient([]),
    )
    res_2 = await router_2.process_turn("What is my name?")
    assert res_2["spoken_response"] == "Your name is Fadi, Sir, recalled from SQLite."
    system_msg_sent = groq_2.completions.calls[0]["messages"][0]["content"]
    assert "- [profile] user_name: Fadi" in system_msg_sent
    assert store_2.fact_count() == 0
    store_2.close()


@pytest.mark.asyncio
async def test_router_prefetches_live_stats_instead_of_repeating_stale_history() -> None:
    settings = Settings()
    mem = ConversationMemory()
    # Inject stale 19% GPU response into prior conversation history
    mem.add_exchange("Tell me the GPU usage.", "Your GPU is at nineteen percent utilisation, Sir.")

    class _StatsMCP:
        openai_tools = [
            {
                "type": "function",
                "function": {"name": "system_get_stats", "parameters": {"type": "object", "properties": {}}},
            }
        ]

        async def call_tool(self, name: str, args: dict, _ws, _tg) -> dict:
            return {"status": "SUCCESS", "result": {"gpu": {"util_percent": 0, "vram_used_mb": 1860}}}

    groq_client = _FakeOpenAIClient(
        [
            _make_response(
                json.dumps(
                    {
                        "spoken_response": "Your GPU is idle at zero percent utilisation, Sir.",
                        "hud_canvas": {"mode": "NONE"},
                    }
                )
            )
        ]
    )
    router = HybridBrainRouter(
        settings=settings,
        mcp_manager=_StatsMCP(),
        memory=mem,
        groq_client=groq_client,
        openrouter_client=_FakeOpenAIClient([]),
    )

    res = await router.process_turn("Tell me the GPU usage.")
    assert [t["name"] for t in res["tool_calls"]] == ["system_get_stats"]
    user_msg_sent = groq_client.completions.calls[0]["messages"][-1]["content"]
    assert '"util_percent": 0' in user_msg_sent
    assert res["spoken_response"] == "Your GPU is idle at zero percent utilisation, Sir."
