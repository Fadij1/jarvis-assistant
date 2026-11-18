"""Unit tests for JarvisTTSEngine (edge-tts ticks, Kokoro fallback, cancel, OGG, chimes)."""

from __future__ import annotations

import numpy as np
import pytest

from backend.audio.tts_engine import JarvisTTSEngine
from backend.config import Settings


class _FakeCommunicate:
    def __init__(self, chunks: list[dict], *, fail_with: Exception | None = None, on_chunk=None) -> None:
        self._chunks = chunks
        self._fail_with = fail_with
        self._on_chunk = on_chunk

    async def stream(self):
        for chunk in self._chunks:
            if self._on_chunk is not None:
                self._on_chunk()
            yield chunk
        if self._fail_with is not None:
            raise self._fail_with


class _FakeKokoro:
    async def create_stream(self, text: str, **_kwargs):
        _ = text
        samples = (np.sin(2 * np.pi * 220 * np.arange(4800) / 24000.0) * 0.2).astype(np.float32)
        yield samples, 24000


@pytest.mark.asyncio
async def test_edge_tts_streaming_word_boundary_math() -> None:
    settings = Settings(_env_file=None)
    fake_chunks = [
        {"type": "audio", "data": b"ID3-fake-mp3-chunk"},
        {"type": "WordBoundary", "text": "Good", "offset": 500_000, "duration": 2_250_000},
        {"type": "WordBoundary", "text": "evening", "offset": 2_750_000, "duration": 3_000_000},
    ]
    engine = JarvisTTSEngine(
        settings=settings,
        communicate_factory=lambda **_kw: _FakeCommunicate(fake_chunks),
    )

    events: list[tuple[str, dict]] = []

    async def capture(ev: str, payload: dict) -> None:
        events.append((ev, payload))

    summary = await engine.stream_to_hud("Good evening", capture)
    assert summary["provider"] == "edge-tts"
    assert summary["cancelled"] is False
    assert summary["word_count"] == 2

    assert events[0][0] == "TTS_AUDIO_CHUNK"
    assert events[0][1]["format"] == "mp3"
    assert events[1] == ("TTS_WORD_BOUNDARY", {"word": "Good", "offset_ms": 50.0, "duration_ms": 225.0})
    assert events[2] == ("TTS_WORD_BOUNDARY", {"word": "evening", "offset_ms": 275.0, "duration_ms": 300.0})
    assert events[3] == ("TTS_STREAM_END", {"cancelled": False, "provider": "edge-tts"})


@pytest.mark.asyncio
async def test_kokoro_offline_fallback_and_ogg_synthesis() -> None:
    settings = Settings(_env_file=None)
    engine = JarvisTTSEngine(
        settings=settings,
        communicate_factory=lambda **_kw: _FakeCommunicate([], fail_with=ConnectionError("offline")),
        kokoro_factory=lambda: _FakeKokoro(),
    )

    events: list[tuple[str, dict]] = []
    summary = await engine.stream_to_hud("Systems online", lambda e, p: events.append((e, p)))
    assert summary["provider"] == "kokoro"
    assert summary["audio_bytes"] > 0
    assert summary["word_count"] == 2
    assert any(ev == "TTS_AUDIO_CHUNK" for ev, _ in events)
    assert events[-1] == ("TTS_STREAM_END", {"cancelled": False, "provider": "kokoro"})

    ogg_bytes = await engine.synthesize_ogg_bytes("Systems online")
    assert ogg_bytes.startswith(b"OggS")


@pytest.mark.asyncio
async def test_barge_in_cancel_and_chime_generation() -> None:
    settings = Settings(_env_file=None)
    engine_holder: list[JarvisTTSEngine] = []

    def cancel_on_second_chunk():
        if len(events) >= 1:
            engine_holder[0].cancel()

    fake_chunks = [
        {"type": "audio", "data": b"chunk1"},
        {"type": "audio", "data": b"chunk2"},
    ]
    engine = JarvisTTSEngine(
        settings=settings,
        communicate_factory=lambda **_kw: _FakeCommunicate(fake_chunks, on_chunk=cancel_on_second_chunk),
    )
    engine_holder.append(engine)

    events: list[tuple[str, dict]] = []
    summary = await engine.stream_to_hud("Hello Sir", lambda e, p: events.append((e, p)))
    assert summary["cancelled"] is True
    assert events[-1] == ("TTS_STREAM_END", {"cancelled": True, "provider": "edge-tts"})

    chime = engine.generate_chime_mp3("wake")
    assert len(chime) > 200
