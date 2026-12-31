"""Regression tests for everyday bugs 8-18 (and 35) in BUG_REPORT.md: each one replays the problem."""

from __future__ import annotations

import ast
import asyncio
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

import backend.main as main_module
from backend.audio.mic_stream import MicStream
from backend.audio.wake_word import WakeWordAndVADEngine
from backend.brain.memory import ConversationMemory, PersistentMemoryStore
from backend.brain.prompts import parse_jarvis_output
from backend.brain.router import HybridBrainRouter
from backend.config import REPO_ROOT, Settings
from backend.main import JarvisOrchestrator, is_bare_wake
from backend.mcp_client.manager import MCPClientPool
from backend.state_machine import AssistantState

CHUNK = np.ones(1280, dtype=np.int16)  # 80 ms of audio


class _FakeTTS:
    def __init__(self) -> None:
        self.said: list[str] = []

    def cancel(self) -> None:
        pass

    def generate_chime_mp3(self, _kind: str = "wake") -> bytes:
        return b""

    async def play_audio_locally_async(self, _audio: bytes, input_format: str = "mp3") -> None:
        pass

    async def stream_to_hud(self, text: str, _fn: Any, *, play_locally: bool = False) -> dict[str, Any]:
        self.said.append(text)
        return {}


class _FakeRouter:
    last_model_status = None

    def __init__(self, delay: float = 0.0, error: Exception | None = None) -> None:
        self.prompts: list[str] = []
        self.delay = delay
        self.error = error

    async def process_turn(self, text: str, *_a: Any, **_k: Any) -> dict[str, Any]:
        self.prompts.append(text)
        await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return {"spoken_response": f"Answer to {text}"}


class _SlowSTT:
    """Transcribes like the real model: one phrase per capture, after a short delay."""

    def __init__(self, *transcripts: str, delay: float = 0.15) -> None:
        self.transcripts = list(transcripts)
        self.delay = delay

    async def transcribe_pcm16_async(self, _pcm: np.ndarray) -> dict[str, Any]:
        await asyncio.sleep(self.delay)
        return {"text": self.transcripts.pop(0) if self.transcripts else "", "contains_arabic": False}


class _WakeModel:
    def __init__(self, scores: list[float]) -> None:
        self.scores = list(scores)

    def predict(self, _pcm: np.ndarray) -> dict[str, float]:
        return {"hey_jarvis_v0.1": self.scores.pop(0) if self.scores else 0.0}

    def reset(self) -> None:
        pass


class _Rig:
    """An orchestrator wired to the real wake/VAD engine, fed with hand-made audio."""

    def __init__(self, *, stt: Any = None, router: Any = None, wake_scores: list[float] | None = None, **kwargs: Any) -> None:
        store = PersistentMemoryStore()
        self.tts = _FakeTTS()
        self.router = router if router is not None else _FakeRouter()
        self.orch = JarvisOrchestrator(
            Settings(_env_file=None, TTS_FALLBACK_PROVIDER="none"),
            memory=ConversationMemory(store=store),
            fact_store=store,
            tts=self.tts,  # type: ignore[arg-type]
            router=self.router,
            stt=stt,
            mcp_pool=SimpleNamespace(),
            enable_audio=False,
            enable_gpu_stt=False,
            enable_vram_monitor=False,
            **kwargs,
        )
        self.engine = WakeWordAndVADEngine(
            self.orch.settings,
            self.orch.handle_wake_detected,
            self.orch.handle_utterance_ready,
            asyncio.get_running_loop(),
            wake_model=_WakeModel(wake_scores or []),
            vad_model=SimpleNamespace(predict=lambda *_a, **_k: 0.0),
            wake_on_vad=True,
            on_wake_timeout=self.orch.handle_wake_timeout,
        )
        self.orch.wake_engine = self.engine
        self.orch.mic_stream = SimpleNamespace(muted=False)  # type: ignore[assignment]
        self.orch.state_machine.subscribe(self.orch._on_state_envelope)

    def hear(self, *, speech: int = 0, silence: int = 0) -> None:
        for _ in range(speech):
            self.engine.process_pcm16_chunk(CHUNK, 0.9)
        for _ in range(silence):
            self.engine.process_pcm16_chunk(CHUNK, 0.0)

    @property
    def state(self) -> AssistantState:
        return self.orch.state_machine.state


# Bug 8: "Hey Jarvis", a pause, then the question


@pytest.mark.parametrize("text", ["Hey Jarvis.", "Hey, Jarvis!", "Jarvis", "Jarvis, Jarvis", "OK Jarvis", "يا جارفيس", ""])
def test_calling_his_name_is_not_a_question(text: str) -> None:
    assert is_bare_wake(text)


@pytest.mark.parametrize("text", ["Hey Jarvis, what time is it?", "Jarvis stop", "Hello Jarvis", "What's the weather"])
def test_questions_are_not_mistaken_for_his_name(text: str) -> None:
    assert not is_bare_wake(text)


@pytest.mark.asyncio
@pytest.mark.parametrize("wake_scores", [[0.9], []], ids=["wake-word", "heard-as-speech"])
async def test_question_after_a_pause_is_answered(wake_scores: list[float]) -> None:
    """The question arrives while "Hey Jarvis" is still being transcribed, as it does with the real model."""
    rig = _Rig(stt=_SlowSTT("Hey, Jarvis.", "what is the weather in Cairo"), wake_scores=wake_scores)
    rig.hear(speech=3, silence=7)
    await asyncio.sleep(0.02)
    rig.hear(speech=6, silence=7)
    await asyncio.sleep(0.6)
    assert rig.router.prompts == ["what is the weather in Cairo"]
    assert rig.tts.said == ["Answer to what is the weather in Cairo"]


@pytest.mark.asyncio
@pytest.mark.parametrize("first_transcript", ["Hey Jarvis.", ""], ids=["heard-name", "nothing-left-to-transcribe"])
async def test_question_after_a_longer_pause_is_answered(first_transcript: str) -> None:
    rig = _Rig(stt=_SlowSTT(first_transcript, "open Spotify", delay=0.02), wake_scores=[0.9])
    rig.hear(speech=1, silence=7)
    await asyncio.sleep(0.15)
    assert rig.state == AssistantState.LISTENING
    rig.hear(silence=10)
    rig.hear(speech=5, silence=7)
    await asyncio.sleep(0.3)
    assert rig.router.prompts == ["open Spotify"]


@pytest.mark.asyncio
async def test_calling_his_name_then_nothing_returns_to_idle() -> None:
    rig = _Rig(stt=_SlowSTT("Hey Jarvis.", delay=0.02), wake_scores=[0.9])
    rig.hear(speech=1, silence=7)
    await asyncio.sleep(0.15)
    rig.hear(silence=35)
    await asyncio.sleep(0.1)
    assert rig.state == AssistantState.IDLE
    assert rig.router.prompts == []


@pytest.mark.asyncio
async def test_background_talk_during_an_answer_is_still_ignored() -> None:
    rig = _Rig(stt=_SlowSTT("Jarvis what time is it", "pass me the salt", delay=0.02), router=_FakeRouter(delay=0.4))
    rig.hear(speech=5, silence=7)
    await asyncio.sleep(0.15)
    rig.hear(speech=5, silence=7)
    await asyncio.sleep(0.7)
    assert rig.router.prompts == ["what time is it"]


# Bug 9: the Talk button in a noisy room, or with the mic off


@pytest.mark.asyncio
async def test_talk_button_works_during_background_noise() -> None:
    rig = _Rig(stt=_SlowSTT("what is the weather", delay=0.02))
    rig.hear(speech=40)
    assert rig.engine.is_capturing_utterance
    await rig.orch.handle_hud_message(json.dumps({"action": "TRIGGER_LISTEN"}))
    assert len(rig.engine.active_utterance) <= 5  # the earlier noise is dropped
    rig.hear(speech=5, silence=7)
    await asyncio.sleep(0.3)
    assert rig.router.prompts == ["what is the weather"]
    assert rig.state == AssistantState.IDLE


@pytest.mark.asyncio
async def test_listening_ends_when_no_audio_arrives(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main_module, "_LISTEN_PATIENCE_SEC", 0.3)
    rig = _Rig()
    rig.orch.mic_stream.muted = True  # type: ignore[union-attr]
    await rig.orch.handle_hud_message(json.dumps({"action": "TRIGGER_LISTEN"}))
    assert rig.state == AssistantState.LISTENING
    await asyncio.sleep(0.9)
    assert rig.state == AssistantState.IDLE
    assert not rig.engine.is_capturing_utterance


@pytest.mark.asyncio
async def test_a_long_question_is_not_cut_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main_module, "_LISTEN_PATIENCE_SEC", 0.3)
    rig = _Rig(stt=_SlowSTT("a long question", delay=0.02))
    await rig.orch.handle_hud_message(json.dumps({"action": "TRIGGER_LISTEN"}))
    rig.hear(speech=5)
    await asyncio.sleep(0.9)
    assert rig.state == AssistantState.LISTENING
    rig.hear(speech=5, silence=7)
    await asyncio.sleep(0.2)
    assert rig.router.prompts == ["a long question"]


# Bug 10: Approve and Reject buttons in Telegram


@pytest.mark.asyncio
async def test_telegram_approval_tap_reaches_the_waiting_command(monkeypatch: pytest.MonkeyPatch) -> None:
    """Runs the real python-telegram-bot application, with only its network calls replaced."""
    import telegram.ext as tg_ext
    from telegram import Update, User

    from backend.brain.safety_gate import PreExecutionSafetyGate
    from backend.bridges.telegram_bot import TelegramBridge

    sent: list[dict[str, Any]] = []
    real_builder = tg_ext.ApplicationBuilder

    async def _record(_self: Any, *_a: Any, **kwargs: Any) -> Any:
        sent.append(kwargs)
        return SimpleNamespace(message_id=1)

    for name in ("send_message", "answer_callback_query", "edit_message_text"):
        monkeypatch.setattr(tg_ext.ExtBot, name, _record)

    async def _offline_initialize(self: Any) -> None:
        self.bot._bot_user = User(1, "jarvis", True)
        self._initialized = True

    monkeypatch.setattr(tg_ext.Application, "initialize", _offline_initialize)
    monkeypatch.setattr(tg_ext, "ApplicationBuilder", lambda: real_builder().updater(None))

    gate = PreExecutionSafetyGate([], timeout_sec=5)
    outcomes: list[tuple[str, bool]] = []

    class _ApprovalRouter:
        async def process_turn(self, text: str, *_a: Any, telegram_notify_fn: Any, **_k: Any) -> dict[str, Any]:
            approved = True
            if "email" in text:
                approved = await gate.request_approval("send_email", {}, telegram_notify_fn=telegram_notify_fn)
            outcomes.append((text, approved))
            return {"spoken_response": "Sent, Sir."}

    bridge = TelegramBridge(
        Settings(_env_file=None, TELEGRAM_BOT_TOKEN="123456:TEST", TELEGRAM_ALLOWED_CHAT_ID=42),
        router=_ApprovalRouter(),
        safety_gate=gate,
    )
    await bridge.start()
    app = bridge._app
    assert app is not None
    chat, user = {"id": 42, "type": "private"}, {"id": 42, "first_name": "Fady", "is_bot": False}

    def _text(update_id: int, text: str) -> Any:
        message = {"message_id": update_id, "date": int(time.time()), "chat": chat, "from": user, "text": text}
        return Update.de_json({"update_id": update_id, "message": message}, app.bot)

    try:
        await app.update_queue.put(_text(1, "email Omar"))
        await app.update_queue.put(_text(2, "what time is it"))
        for _ in range(100):
            if gate.pending_confirmations:
                break
            await asyncio.sleep(0.02)
        request_id = next(iter(gate.pending_confirmations))
        tap = {
            "id": "1",
            "from": user,
            "chat_instance": "1",
            "data": f"approve:{request_id}",
            "message": {"message_id": 9, "date": int(time.time()), "chat": chat, "text": "Security Intercept"},
        }
        await app.update_queue.put(Update.de_json({"update_id": 3, "callback_query": tap}, app.bot))
        for _ in range(100):
            if len(outcomes) == 2:
                break
            await asyncio.sleep(0.02)
    finally:
        await app.stop()
    assert outcomes == [("email Omar", True), ("what time is it", True)]  # approved, and still in order


# Bug 11: reminders that come due while he's busy


@pytest.mark.asyncio
async def test_reminders_due_while_busy_are_spoken_afterwards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = tmp_path / "backend" / "data"
    data.mkdir(parents=True)
    file = data / "reminders.json"
    due = time.time() - 1
    file.write_text(
        json.dumps(
            [
                {"id": "1", "message": "take your medicine.", "due_at": due, "triggered": False},
                {"id": "2", "message": "call Omar", "due_at": due, "triggered": False},
                {"id": "3", "message": "later", "due_at": due + 9999, "triggered": False},
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(main_module, "REPO_ROOT", tmp_path)
    rig = _Rig()
    rig.orch._reminder_check_sec = 0.05
    watcher = asyncio.create_task(rig.orch._watch_reminders())
    async with rig.orch._turn_lock:
        await asyncio.sleep(0.3)
        assert rig.tts.said == []
    await asyncio.sleep(0.3)
    watcher.cancel()
    assert rig.tts.said == ["Sir, a reminder: take your medicine. Also, call Omar."]
    assert [r["triggered"] for r in json.loads(file.read_text(encoding="utf-8"))] == [True, True, False]


# Bug 12: raw code read aloud


@pytest.mark.parametrize(
    ("raw", "spoken", "mode"),
    [
        (
            '{"spoken_response": "Here is your chart.", "hud_canvas": {"mode": "RECHARTS", "chart_data": {"type": "pie", "data": [{"name": "a", "value": 1}]}}}',
            "Here is your chart.",
            "RECHARTS",
        ),
        ('{"spoken_response": "Here you go.", "hud_canvas": {"mode": "HOLOGRAM"}}', "Here you go.", "NONE"),
        ('{"spoken_response": "Here is the diagram.", "hud_canvas": {"mode": "MERMAID", "mermaid_code": "graph TD; A--', "Here is the diagram.", "NONE"),
        ('{"spoken_response": "The answer was cut o', "The answer was cut o", "NONE"),
        ('{"spoken_response": "He said \\"hi\\" to', 'He said "hi" to', "NONE"),
        ('{"spoken_response": "Line one\nline two"}', "Line one\nline two", "NONE"),
        ('{"spoken_response": "Saved.", "memory_updates": [{"key": "a"}, "junk", {"key": "b", "value": "c", "category": null}]}', "Saved.", "NONE"),
        ('{"response": "Plain name."}', "Plain name.", "NONE"),
        ('Opening it now, Sir. {"tool": "system_open_app", "args": {}}', "Opening it now, Sir.", "NONE"),
        ('{"tool": "system_open_app", "args": {"app_name": "edge"}}', "My answer came back garbled, Sir. Please ask me once more.", "NONE"),
        ("```json\n{\"broken\": ", "Right away, Sir.", "NONE"),
        ("It is 3 PM, Sir.", "It is 3 PM, Sir.", "NONE"),
    ],
)
def test_only_words_are_ever_spoken(raw: str, spoken: str, mode: str) -> None:
    parsed = parse_jarvis_output(raw)
    assert parsed.spoken_response == spoken
    assert parsed.hud_canvas.mode == mode


def test_unsupported_chart_is_drawn_as_bars() -> None:
    raw = '{"spoken_response": "x", "hud_canvas": {"mode": "recharts", "chart_data": {"type": "pie", "data": [{"name": "a", "value": 1}]}}}'
    canvas = parse_jarvis_output(raw).hud_canvas
    assert canvas.chart_data is not None and canvas.chart_data.type == "bar"
    assert canvas.chart_data.data == [{"name": "a", "value": 1}]


# Bugs 13 and 18: results dropped at the step limit, and failures nobody hears about


def _reply(content: str = "", tool: str = "") -> SimpleNamespace:
    calls = [SimpleNamespace(id="c", function=SimpleNamespace(name=tool, arguments="{}"))] if tool else None
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=calls))])


class _LoopingLLM:
    """Keeps asking for tools for as long as it is offered any."""

    def __init__(self, final: Any) -> None:
        self.final = final
        self.last_messages: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs: Any) -> SimpleNamespace:
        if kwargs.get("tools"):
            return _reply(tool="lookup")
        self.last_messages = kwargs["messages"]
        if isinstance(self.final, Exception):
            raise self.final
        return self.final


class _LookupMCP:
    openai_tools = [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]

    async def call_tool(self, _name: str, *_a: Any) -> dict[str, Any]:
        return {"status": "SUCCESS", "result": {"price": 42}}


def _router(llm: Any, **kwargs: Any) -> HybridBrainRouter:
    store = PersistentMemoryStore()
    return HybridBrainRouter(
        Settings(_env_file=None),
        mcp_manager=_LookupMCP(),
        fact_store=store,
        memory=ConversationMemory(store=store),
        groq_client=llm,
        **kwargs,
    )


@pytest.mark.asyncio
async def test_results_are_used_when_the_step_limit_is_reached() -> None:
    llm = _LoopingLLM(_reply('{"spoken_response": "It costs 42, Sir."}'))
    res = await _router(llm).process_turn("find the price")
    assert res["spoken_response"] == "It costs 42, Sir."
    assert len(res["tool_calls"]) == 8
    assert any("42" in str(m["content"]) for m in llm.last_messages if m["role"] == "tool")


@pytest.mark.asyncio
@pytest.mark.parametrize("final", [RuntimeError("down"), _reply(tool="lookup")], ids=["model-fails", "wants-more-tools"])
async def test_step_limit_is_explained_when_no_answer_comes(final: Any) -> None:
    res = await _router(_LoopingLLM(final)).process_turn("find the price")
    assert "limit of 8 steps" in res["spoken_response"]


@pytest.mark.asyncio
@pytest.mark.parametrize("by_voice", [True, False])
async def test_failures_are_spoken(by_voice: bool) -> None:
    rig = _Rig(
        stt=_SlowSTT("Jarvis what time is it", delay=0.0),
        router=_FakeRouter(error=RuntimeError("All cloud LLM backends failed: rate limit")),
    )
    if by_voice:
        rig.hear(speech=5, silence=7)
        await asyncio.sleep(0.2)
    else:
        with pytest.raises(RuntimeError):
            await rig.orch.handle_user_text("what time is it")
    assert len(rig.tts.said) == 1
    assert "None of my AI models are answering" in rig.tts.said[0]
    assert rig.state == AssistantState.IDLE


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupted", [False, True])
async def test_step_list_is_closed_when_a_turn_does_not_finish(interrupted: bool) -> None:
    class _OneToolThenStuck:
        def __init__(self) -> None:
            self.calls = 0
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        async def _create(self, **_kw: Any) -> SimpleNamespace:
            self.calls += 1
            if self.calls == 1:
                return _reply(tool="lookup")
            if interrupted:
                await asyncio.sleep(30)
            raise RuntimeError("rate limit")

    updates: list[dict[str, Any]] = []
    router = _router(_OneToolThenStuck(), emit_session_updates=True)
    turn = asyncio.create_task(
        router.process_turn("x", ws_broadcast_fn=lambda ev, p: updates.append(p) if ev == "SESSION_UPDATE" else None)
    )
    await asyncio.sleep(0.2)
    turn.cancel()
    await asyncio.gather(turn, return_exceptions=True)
    assert updates[-1]["status"] == ("CANCELLED" if interrupted else "ERROR")
    assert all(step["status"] != "active" for step in updates[-1]["steps"])


# Bugs 14 and 35: slow tools cut off, and holding up everything else


@pytest.mark.asyncio
async def test_slow_tools_get_more_time_and_do_not_block_others() -> None:
    pool = MCPClientPool(tool_timeout_sec=0.2)
    assert MCPClientPool()._timeout_for("agent_delegate") >= 600
    assert MCPClientPool()._timeout_for("system_get_stats") == 45

    class _Session:
        async def call_tool(self, name: str, _args: dict[str, Any]) -> SimpleNamespace:
            await asyncio.sleep(0.0 if name == "quick" else 0.5)
            return SimpleNamespace(isError=False, content=[SimpleNamespace(text='{"ok": true}')])

    pool._servers["s"] = SimpleNamespace(session=_Session())  # type: ignore[assignment]
    pool.tool_to_server.update({"agent_delegate": "s", "quick": "s", "ordinary": "s"})

    finished: list[str] = []

    async def _call(name: str) -> dict[str, Any]:
        res = await pool.call_tool(name, {})
        finished.append(name)
        return res

    slow, quick, ordinary = await asyncio.gather(_call("agent_delegate"), _call("quick"), _call("ordinary"))
    assert slow["status"] == quick["status"] == "SUCCESS"
    assert finished[0] == "quick" and finished[-1] == "agent_delegate"
    assert ordinary["status"] == "ERROR" and "may still be running" in ordinary["error"]


@pytest.mark.asyncio
async def test_a_crashed_server_is_restarted_once_for_all_waiting_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    pool = MCPClientPool()
    restarts: list[str] = []

    class _Session:
        def __init__(self, alive: bool) -> None:
            self.alive = alive

        async def call_tool(self, *_a: Any) -> SimpleNamespace:
            await asyncio.sleep(0)
            if not self.alive:
                raise ConnectionError("pipe closed")
            return SimpleNamespace(isError=False, content=[SimpleNamespace(text='{"ok": true}')])

    async def _restart(name: str) -> bool:
        restarts.append(name)
        pool._servers.pop(name)
        await asyncio.sleep(0.05)
        pool._servers[name] = SimpleNamespace(session=_Session(True))  # type: ignore[assignment]
        return True

    pool._servers["s"] = SimpleNamespace(session=_Session(False))  # type: ignore[assignment]
    pool.tool_to_server["t"] = "s"
    monkeypatch.setattr(pool, "_reconnect_server", _restart)

    async def _late_call() -> dict[str, Any]:
        await asyncio.sleep(0.02)  # arrives while the server is down
        return await pool.call_tool("t", {})

    results = await asyncio.gather(pool.call_tool("t", {}), pool.call_tool("t", {}), _late_call())
    assert [r["status"] for r in results] == ["SUCCESS"] * 3
    assert restarts == ["s"]


# Bug 15: git and Python hanging inside a tool server


def test_tool_servers_never_share_their_stdin() -> None:
    missing = []
    for path in (REPO_ROOT / "backend" / "mcp_client" / "custom_servers").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("run", "Popen")
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "subprocess"
                and not any(kw.arg == "stdin" for kw in node.keywords)
            ):
                missing.append(f"{path.name}:{node.lineno}")
    assert missing == []


def test_every_tool_server_starts_through_the_shared_launcher() -> None:
    servers = list((REPO_ROOT / "backend" / "mcp_client" / "custom_servers").glob("*_mcp.py"))
    assert len(servers) == 5
    for path in servers:
        source = path.read_text(encoding="utf-8")
        assert "run_stdio_server(mcp)" in source and "mcp.run(" not in source, path.name


@pytest.mark.asyncio
async def test_child_processes_and_late_imports_work_inside_a_tool_server(tmp_path: Path) -> None:
    """Runs a real stdio server, because the hang only happens while one is waiting for its next request."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    script = tmp_path / "server.py"
    script.write_text(
        """
import subprocess, sys
from mcp.server.fastmcp import FastMCP
from backend.mcp_client.custom_servers._stdio import run_stdio_server
from backend.config import REPO_ROOT
from backend.mcp_client.custom_servers import dev_tools_helper
from backend.mcp_client.custom_servers.dev_tools_helper import git_repo_tool

mcp = FastMCP("t")
REPO = str(REPO_ROOT)
dev_tools_helper._resolve_allowed_workspace = lambda *_a: REPO_ROOT  # wherever this copy lives

@mcp.tool()
async def check() -> dict:
    log = await git_repo_tool("log", REPO)  # loads the research engine, and numpy with it, on first use
    child = subprocess.run([sys.executable, "-c", "print('child')"], capture_output=True, text=True, timeout=10)
    return {"git": log["status"], "child": child.stdout.strip(), "numpy": "numpy" in sys.modules}

run_stdio_server(mcp)
""",
        encoding="utf-8",
    )
    params = StdioServerParameters(command=sys.executable, args=[str(script)], cwd=str(REPO_ROOT))
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        for _ in range(2):  # the connection still works after the first request
            result = await asyncio.wait_for(session.call_tool("check", {}), timeout=20)
            assert json.loads(result.content[0].text) == {  # type: ignore[union-attr]
                "git": "SUCCESS",
                "child": "child",
                "numpy": True,
            }


# Bugs 16 and 17: no microphone at startup, and one that is unplugged later


class _FakeMic:
    muted = False
    active_device = None
    active_samplerate = 16000

    def __init__(self, healthy: bool) -> None:
        self.is_healthy = healthy
        self.plugged_in = healthy

    def start(self) -> None:
        if not self.plugged_in:
            raise RuntimeError("No working audio input device available")
        self.is_healthy = True

    def recover_if_needed(self) -> bool:
        self.is_healthy = self.plugged_in
        return self.plugged_in

    def stop(self) -> None:
        pass


def _voice_orchestrator(mic: Any, **kwargs: Any) -> JarvisOrchestrator:
    store = PersistentMemoryStore()
    orch = JarvisOrchestrator(
        Settings(_env_file=None, TTS_FALLBACK_PROVIDER="none"),
        memory=ConversationMemory(store=store),
        fact_store=store,
        tts=_FakeTTS(),  # type: ignore[arg-type]
        router=_FakeRouter(),  # type: ignore[arg-type]
        mcp_pool=SimpleNamespace(),
        mic_stream=mic,
        wake_engine=SimpleNamespace(cancel_utterance=lambda: None, set_speaking=lambda _f: None),  # type: ignore[arg-type]
        enable_audio=True,
        enable_vram_monitor=False,
        **kwargs,
    )
    orch._mic_check_sec = 0.05
    return orch


@pytest.mark.asyncio
async def test_starts_without_a_microphone_and_picks_one_up_later() -> None:
    mic = _FakeMic(healthy=False)
    orch = _voice_orchestrator(mic, stt=_SlowSTT())
    events: list[Any] = []
    orch.state_machine.subscribe(lambda env: events.append(env.payload) if env.event.value == "TOOL_STATUS" else None)
    await orch.startup()
    try:
        assert "No microphone found" in (orch._voice_problem or "")
        assert (await orch.handle_user_text("hello"))["spoken_response"] == "Answer to hello"
        await orch.handle_hud_message(json.dumps({"action": "TRIGGER_LISTEN"}))
        assert orch.state_machine.state == AssistantState.IDLE

        mic.plugged_in = True
        await asyncio.sleep(0.4)
        assert orch._voice_problem is None
        assert events[-1]["voice_problem"] is None

        mic.plugged_in = mic.is_healthy = False
        await asyncio.sleep(0.2)
        assert "stopped working" in (orch._voice_problem or "")
        mic.plugged_in = True
        await asyncio.sleep(0.5)
        assert orch._voice_problem is None
    finally:
        await orch.shutdown()


@pytest.mark.asyncio
async def test_starts_without_the_speech_model(monkeypatch: pytest.MonkeyPatch) -> None:
    def _no_model(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("CUDA is not available")

    monkeypatch.setattr(main_module, "BilingualWhisperSTT", _no_model)
    orch = _voice_orchestrator(_FakeMic(healthy=True), enable_gpu_stt=True)
    await orch.startup()
    try:
        assert "Speech recognition couldn't load" in (orch._voice_problem or "")
        assert (await orch.handle_user_text("hello"))["spoken_response"] == "Answer to hello"
    finally:
        await orch.shutdown()


def test_microphone_that_goes_silent_is_reopened(monkeypatch: pytest.MonkeyPatch) -> None:
    order: list[str] = []
    mic = MicStream(Settings(_env_file=None), on_audio_chunk=lambda _c: None)
    mic._stream = SimpleNamespace(active=True)  # type: ignore[assignment]
    mic._last_audio_at = time.monotonic()
    assert mic.is_healthy

    # An unplugged mic can leave the stream "active" while no audio arrives
    mic._last_audio_at = time.monotonic() - 10
    assert not mic.is_healthy

    monkeypatch.setattr(mic, "stop", lambda: order.append("stop"))
    monkeypatch.setattr(mic, "start", lambda: order.append("start"))
    monkeypatch.setattr("backend.audio.mic_stream.list_input_devices", lambda refresh=False: order.append("refresh"))
    assert mic.recover_if_needed()
    assert order == ["stop", "refresh", "start"]

    class _Unplugged:
        @property
        def active(self) -> bool:
            raise OSError("device gone")

    mic._stream = _Unplugged()  # type: ignore[assignment]
    assert not mic.is_running
