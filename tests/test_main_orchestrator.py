"""Integration tests for backend.main FastAPI orchestrator and /ws/hud hub."""

from __future__ import annotations

import asyncio
import json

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
    assert extract_command_after_wake("Jarvis") == (True, "")
    assert extract_command_after_wake("Let's talk about dinner") == (False, "")
