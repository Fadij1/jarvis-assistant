"""Integration tests for backend.main FastAPI orchestrator and /ws/hud hub."""

from __future__ import annotations

import asyncio
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.brain.memory import ConversationMemory, PersistentMemoryStore
from backend.config import Settings
from backend.main import JarvisOrchestrator, create_app, extract_command_after_wake


class _FakeTTS:
    def __init__(self) -> None:
        self.cancelled = False
        self.last_play_locally: bool | None = None

    def cancel(self) -> None:
        self.cancelled = True

    def generate_chime_mp3(self, _kind: str = "wake") -> bytes:
        return b"ID3-chime"

    async def play_audio_locally_async(self, _audio: bytes, input_format: str = "mp3") -> None:
        _ = input_format

    async def stream_to_hud(self, text: str, ws_broadcast_fn, *, play_locally: bool = False) -> dict:
        self.last_play_locally = play_locally
        await ws_broadcast_fn("TTS_AUDIO_CHUNK", {"audio_b64": "ZmFrZQ==", "format": "mp3"})
        await ws_broadcast_fn("TTS_WORD_BOUNDARY", {"word": text.split()[0], "offset_ms": 0.0, "duration_ms": 100.0})
        await ws_broadcast_fn("TTS_STREAM_END", {"cancelled": False, "provider": "edge-tts"})
        return {"provider": "edge-tts", "cancelled": False, "audio_bytes": 4, "word_count": 1}


class _FakeRouter:
    async def process_turn(self, user_text: str, _stt_meta=None, **_kwargs) -> dict:
        return {
            "english_user_text": user_text,
            "spoken_response": "All systems nominal, Sir.",
            "hud_canvas": {"mode": "NONE"},
            "backend_used": "GROQ",
            "model_used": "qwen/qwen3.8-27b",
            "tool_calls": [],
        }


class _FakeMCPPool:
    openai_tools: list[dict] = []

    async def close(self) -> None:
        return None


def _make_test_app():
    settings = Settings()
    fake_tts = _FakeTTS()
    fact_store = PersistentMemoryStore()
    orch = JarvisOrchestrator(
        settings=settings,
        memory=ConversationMemory(store=fact_store),
        fact_store=fact_store,
        tts=fake_tts,  # type: ignore[arg-type]
        router=_FakeRouter(),  # type: ignore[arg-type]
        mcp_pool=_FakeMCPPool(),
        enable_audio=False,
        enable_gpu_stt=False,
        enable_vram_monitor=False,
    )
    return create_app(orch), orch, fake_tts


def test_rest_health_status_and_mute() -> None:
    test_app, orch, _ = _make_test_app()
    with TestClient(test_app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok", "state": "IDLE", "ws_clients": 0}

        status_resp = client.get("/api/status")
        assert status_resp.status_code == 200
        assert status_resp.json()["state"] == "IDLE"
        assert "vram" in status_resp.json()
        assert status_resp.json()["persistent_facts_count"] == 0

        mute_resp = client.post("/api/mute", json={"muted": True})
        assert mute_resp.status_code == 200
        assert mute_resp.json() == {"muted": False}  # mic_stream disabled in test
        assert orch.state_machine.state.value == "IDLE"


def test_ws_hud_text_prompt_confirmation_and_origin_check() -> None:
    test_app, orch, fake_tts = _make_test_app()
    with TestClient(test_app) as client:
        # Reject untrusted external origin
        try:
            with client.websocket_connect("/ws/hud", headers={"Origin": "https://evil.example"}):
                raise AssertionError("Untrusted WebSocket origin should have been rejected")
        except WebSocketDisconnect as exc:
            assert exc.code == 1008

        # Connect from allowed localhost origin
        with client.websocket_connect("/ws/hud", headers={"Origin": "http://localhost:3000"}) as ws:
            hello = json.loads(ws.receive_text())
            assert hello["event"] == "STATE_CHANGE"
            assert hello["state"] == "IDLE"
            assert hello["payload"]["connected"] is True

            ws.send_text(json.dumps({"action": "TEXT_PROMPT", "payload": {"text": "Status check"}}))

            received_events = []
            for _ in range(10):
                msg = json.loads(ws.receive_text())
                received_events.append(msg["event"])
                if msg["event"] == "STATE_CHANGE" and msg["state"] == "IDLE":
                    break

            assert "TRANSCRIPT_FINAL" in received_events
            assert "TTS_AUDIO_CHUNK" in received_events
            assert "TTS_WORD_BOUNDARY" in received_events
            assert "TTS_STREAM_END" in received_events
            assert fake_tts.last_play_locally is False  # HUD connected -> WebSocket-only audio

            # Verify CONFIRM_RESPONSE resolves pending safety gate
            loop = orch._loop
            assert loop is not None
            fut = asyncio.run_coroutine_threadsafe(
                orch.safety_gate.request_approval("send_email", {"to": "a@b.com"}, orch.emit_ws_event),
                loop,
            )
            confirm_msg = json.loads(ws.receive_text())
            assert confirm_msg["event"] == "CONFIRMATION_REQUIRED"
            req_id = confirm_msg["payload"]["request_id"]
            ws.send_text(
                json.dumps({"action": "CONFIRM_RESPONSE", "payload": {"request_id": req_id, "approved": True}})
            )
            assert fut.result(timeout=2.0) is True


def test_antigravity_report_endpoint() -> None:
    test_app, orch, fake_tts = _make_test_app()
    with TestClient(test_app) as client:
        resp = client.post(
            "/api/antigravity/report",
            json={
                "task_id": "task-42",
                "workspace": "jarvis-assistant",
                "status": "COMPLETED",
                "summary": "All unit tests are green, Sir.",
                "changed_files": ["backend/main.py"],
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "RECEIVED"
        assert data["spoken"] is True
        assert fake_tts.last_play_locally is True
        assert len(orch.memory.turns) == 1


def test_extract_command_after_wake() -> None:
    assert extract_command_after_wake("Jarvis, what time is it?") == (True, "what time is it?")
    assert extract_command_after_wake("يا جارفيس الساعة كام دلوقتي؟") == (True, "الساعة كام دلوقتي؟")
    assert extract_command_after_wake("ياجارفيس الساعةكام دلوقتي؟") == (True, "الساعةكام دلوقتي؟")
    assert extract_command_after_wake("Jarvis") == (True, "")
    assert extract_command_after_wake("Let's talk about dinner") == (False, "")


@pytest.mark.asyncio
async def test_interrupt_during_thinking_by_wake_and_keyword() -> None:
    from backend.state_machine import AssistantState

    turn1_started = asyncio.Event()
    release_turn1 = asyncio.Event()
    prompts_seen: list[str] = []

    class _SlowThenFastRouter:
        async def process_turn(self, user_text: str, _stt_meta=None, **_kwargs) -> dict:
            prompts_seen.append(user_text)
            if "slow" in user_text.lower():
                turn1_started.set()
                await release_turn1.wait()
            return {
                "english_user_text": user_text,
                "spoken_response": f"Answered: {user_text}",
                "hud_canvas": {"mode": "NONE"},
                "backend_used": "GROQ",
                "model_used": "qwen/qwen3.8-27b",
                "tool_calls": [],
            }

    class _StubSTT:
        async def transcribe_pcm16_async(self, _pcm) -> dict:
            return {"text": "Jarvis what is the time", "contains_arabic": False}

    class _StubWakeEngine:
        last_utterance_had_explicit_wake = False

        def set_speaking(self, _flag: bool) -> None:
            pass

        def trigger_manual_listen(self) -> None:
            pass

    settings = Settings()
    fake_tts = _FakeTTS()
    fact_store = PersistentMemoryStore()
    orch = JarvisOrchestrator(
        settings=settings,
        memory=ConversationMemory(store=fact_store),
        fact_store=fact_store,
        stt=_StubSTT(),
        wake_engine=_StubWakeEngine(),  # type: ignore[arg-type]
        tts=fake_tts,  # type: ignore[arg-type]
        router=_SlowThenFastRouter(),  # type: ignore[arg-type]
        mcp_pool=_FakeMCPPool(),
        enable_audio=False,
        enable_gpu_stt=False,
        enable_vram_monitor=False,
    )

    # 1. Start slow turn (enters THINKING)
    slow_task = asyncio.create_task(orch.handle_user_text("slow query"))
    await asyncio.wait_for(turn1_started.wait(), timeout=2.0)
    assert orch.state_machine.state == AssistantState.THINKING

    # 2. Saying "Jarvis what is the time" while THINKING interrupts turn 1 and handles new prompt
    await orch.handle_utterance_ready(np.zeros(1600, dtype=np.int16))
    await asyncio.gather(slow_task, return_exceptions=True)

    assert prompts_seen == ["slow query", "what is the time"]
    assert orch.state_machine.state == AssistantState.IDLE

    # 3. Direct wake callback during THINKING transitions immediately to LISTENING
    release_turn1.clear()
    turn1_started.clear()
    slow_task2 = asyncio.create_task(orch.handle_user_text("another slow query"))
    await asyncio.wait_for(turn1_started.wait(), timeout=2.0)
    assert orch.state_machine.state == AssistantState.THINKING

    await orch.handle_wake_detected(0.9)
    assert orch.state_machine.state == AssistantState.LISTENING
    await asyncio.gather(slow_task2, return_exceptions=True)
    fact_store.close()


@pytest.mark.asyncio
async def test_followup_conversation_window_and_timeout() -> None:
    """First call requires 'Jarvis'; follow-ups within timeout work without 'Jarvis'; silence past timeout requires 'Jarvis' again."""
    import time

    prompts_seen: list[str] = []
    transcripts = iter(
        [
            "random background chatter",
            "Jarvis open Antigravity",
            "All systems nominal, Sir.",  # self-echo of JARVIS's own reply -> ignored
            "iOS Calculator",  # follow-up without 'Jarvis' within 7s -> accepted!
            "make it dark mode",  # after 7s silence -> ignored!
            "Jarvis make it dark mode",  # re-called with 'Jarvis' -> accepted!
        ]
    )

    class _SeqSTT:
        async def transcribe_pcm16_async(self, _pcm) -> dict:
            return {"text": next(transcripts), "contains_arabic": False}

    class _RecordingRouter:
        async def process_turn(self, user_text: str, _stt_meta=None, **_kwargs) -> dict:
            prompts_seen.append(user_text)
            return {
                "english_user_text": user_text,
                "spoken_response": "All systems nominal, Sir.",
                "hud_canvas": {"mode": "NONE"},
                "backend_used": "GROQ",
                "model_used": "qwen/qwen3.8-27b",
                "tool_calls": [],
            }

    class _StubWakeEngine:
        last_utterance_had_explicit_wake = False
        last_utterance_started_at = 0.0

        def set_speaking(self, _flag: bool) -> None:
            pass

        def trigger_manual_listen(self) -> None:
            pass

    settings = Settings(_env_file=None, CONVERSATION_FOLLOWUP_TIMEOUT_SECONDS=7.0)
    fact_store = PersistentMemoryStore()
    wake = _StubWakeEngine()
    orch = JarvisOrchestrator(
        settings=settings,
        memory=ConversationMemory(store=fact_store),
        fact_store=fact_store,
        stt=_SeqSTT(),
        wake_engine=wake,  # type: ignore[arg-type]
        tts=_FakeTTS(),  # type: ignore[arg-type]
        router=_RecordingRouter(),  # type: ignore[arg-type]
        mcp_pool=_FakeMCPPool(),
        enable_audio=False,
        enable_gpu_stt=False,
        enable_vram_monitor=False,
    )
    pcm = np.zeros(1600, dtype=np.int16)

    # 1. Cold start: no 'Jarvis' -> ignored
    await orch.handle_utterance_ready(pcm)
    assert prompts_seen == []

    # 2. First call with 'Jarvis' -> accepted and arms 7s follow-up window
    await orch.handle_utterance_ready(pcm)
    assert prompts_seen == ["open Antigravity"]
    assert orch._is_followup_window_active() is True

    # 3. Speaker self-echo matching JARVIS's just-spoken reply -> ignored
    await orch.handle_utterance_ready(pcm)
    assert prompts_seen == ["open Antigravity"]

    # 4. Follow-up within 7 seconds WITHOUT saying 'Jarvis' -> accepted!
    wake.last_utterance_started_at = time.monotonic()
    await orch.handle_utterance_ready(pcm)
    assert prompts_seen == ["open Antigravity", "iOS Calculator"]

    # 5. Simulate > 7 seconds of silence -> follow-up without 'Jarvis' is ignored!
    orch._conversation_expires_at = time.monotonic() - 1.0
    wake.last_utterance_started_at = time.monotonic()
    await orch.handle_utterance_ready(pcm)
    assert prompts_seen == ["open Antigravity", "iOS Calculator"]

    # 6. Calling 'Jarvis' again wakes conversation back up
    wake.last_utterance_started_at = time.monotonic()
    await orch.handle_utterance_ready(pcm)
    assert prompts_seen == ["open Antigravity", "iOS Calculator", "make it dark mode"]
    fact_store.close()
