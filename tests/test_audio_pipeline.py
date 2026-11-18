"""Unit tests for MicStream and WakeWordAndVADEngine."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import numpy as np
import pytest

from backend.audio.mic_stream import MicStream, _ChunkResampler, compute_rms_energy
from backend.audio.wake_word import WakeWordAndVADEngine
from backend.config import Settings


class _StubWakeModel:
    def __init__(self, scores: list[float]) -> None:
        self._scores = list(scores)
        self.reset_calls = 0

    def predict(self, _pcm: np.ndarray) -> dict[str, float]:
        val = self._scores.pop(0) if self._scores else 0.0
        return {"hey_jarvis_v0.1": val}

    def reset(self) -> None:
        self.reset_calls += 1


class _StubVAD:
    def __init__(self, probs: list[float] | None = None) -> None:
        self._probs = list(probs or [])
        self.reset_calls = 0

    def predict(self, _pcm: np.ndarray, frame_size: int = 640) -> float:
        _ = frame_size
        return self._probs.pop(0) if self._probs else 0.0

    def reset_states(self) -> None:
        self.reset_calls += 1


def test_chunk_resampler_44100_to_16000_and_rms() -> None:
    resampler = _ChunkResampler(input_rate=44100, output_rate=16000, chunk_samples=1280)
    # Feed ~1 second of 44.1 kHz audio in 3528-sample (80 ms) blocks
    t = np.arange(35280, dtype=np.float32) / 44100.0
    sine = (np.sin(2 * np.pi * 440 * t) * 16000).astype(np.int16)

    emitted: list[np.ndarray] = []
    for i in range(0, len(sine), 3528):
        emitted.extend(resampler.push(sine[i : i + 3528]))

    assert len(emitted) >= 9
    assert all(chunk.dtype == np.int16 and len(chunk) == 1280 for chunk in emitted)
    assert compute_rms_energy(np.zeros(1280, dtype=np.int16)) == 0.0
    assert 0.25 < compute_rms_energy(emitted[0]) < 0.50


def test_mic_stream_mute_and_any_available_input_fallback() -> None:
    settings = Settings(_env_file=None)
    received: list[np.ndarray] = []
    energies: list[float] = []
    stream = MicStream(settings=settings, on_audio_chunk=received.append, on_energy=energies.append)

    # Simulate default device (None) failing and device 3 succeeding
    opened: list[tuple[int | str | None, int]] = []

    def fake_open(dev: int | str | None, rate: int) -> None:
        if dev is None:
            raise OSError("default device unavailable")
        opened.append((dev, rate))
        stream._resampler = _ChunkResampler(rate, 16000, 1280)

    fake_devices = [{"index": 3, "name": "USB Mic", "channels": 1, "default_samplerate": 48000.0, "is_default": False}]
    with (
        patch("backend.audio.mic_stream.list_input_devices", return_value=fake_devices),
        patch.object(stream, "_safe_query_device", return_value={"name": "USB Mic", "default_samplerate": 48000.0}),
        patch.object(stream, "_open_stream", side_effect=fake_open),
    ):
        stream.start()

    assert opened == [(3, 16000)]

    # Callback forwards when unmuted and drops when muted
    pcm = np.full((1280, 1), 1000, dtype=np.int16)
    stream._audio_callback(pcm, 1280, None, type("Flag", (), {"__bool__": lambda self: False})())
    assert len(received) == 1
    assert energies[-1] > 0.0

    assert stream.toggle_mute() is True
    stream._audio_callback(pcm, 1280, None, type("Flag", (), {"__bool__": lambda self: False})())
    assert len(received) == 1
    assert energies[-1] == 0.0


@pytest.mark.asyncio
async def test_wake_word_vad_gating_preroll_and_silence_hangover() -> None:
    settings = Settings(_env_file=None, VAD_SILENCE_DURATION_MS=240)
    loop = asyncio.get_running_loop()
    wakes: list[float] = []
    utterances: list[np.ndarray] = []

    async def on_wake(score: float) -> None:
        wakes.append(score)

    async def on_utt(pcm: np.ndarray) -> None:
        utterances.append(pcm)

    # First high score has low VAD (0.10) -> ignored; second has high VAD (0.80) -> triggers
    wake_model = _StubWakeModel([0.90, 0.85])
    engine = WakeWordAndVADEngine(
        settings=settings,
        on_wake_detected=on_wake,
        on_utterance_ready=on_utt,
        loop=loop,
        wake_model=wake_model,
        vad_model=_StubVAD(),
    )

    chunk = np.ones(1280, dtype=np.int16)
    engine.process_pcm16_chunk(chunk, vad_prob=0.10)
    await asyncio.sleep(0.02)
    assert wakes == []
    assert not engine.is_capturing_utterance

    engine.process_pcm16_chunk(chunk, vad_prob=0.80)
    await asyncio.sleep(0.02)
    assert wakes == [0.85]
    assert engine.is_capturing_utterance

    # Speech chunk resets silence, then 3 silent chunks (3 * 80 ms = 240 ms) finalize utterance
    engine.process_pcm16_chunk(chunk, vad_prob=0.75)
    for _ in range(3):
        engine.process_pcm16_chunk(chunk, vad_prob=0.10)
    await asyncio.sleep(0.02)

    assert not engine.is_capturing_utterance
    assert len(utterances) == 1
    # 2 preroll chunks + 1 speech + 3 silence = 6 chunks of 1280 samples
    assert len(utterances[0]) == 6 * 1280


@pytest.mark.asyncio
async def test_wake_word_triggers_when_peak_arrives_one_frame_after_speech() -> None:
    settings = Settings(_env_file=None, VAD_SILENCE_DURATION_MS=160)
    loop = asyncio.get_running_loop()
    wakes: list[float] = []

    engine = WakeWordAndVADEngine(
        settings=settings,
        on_wake_detected=lambda s: wakes.append(s),
        on_utterance_ready=lambda _p: None,
        loop=loop,
        wake_model=_StubWakeModel([0.10, 0.96]),
        vad_model=_StubVAD(),
    )
    chunk = np.ones(1280, dtype=np.int16)
    # Chunk 1 has strong speech VAD; Chunk 2 (when OWW emits 0.96) has trailing low VAD
    engine.process_pcm16_chunk(chunk, vad_prob=0.92)
    engine.process_pcm16_chunk(chunk, vad_prob=0.05)
    assert wakes == [0.96]
    assert engine.is_capturing_utterance


@pytest.mark.asyncio
async def test_barge_in_threshold_and_manual_trigger_cancel() -> None:
    settings = Settings(_env_file=None, WAKE_WORD_THRESHOLD=0.55)
    loop = asyncio.get_running_loop()
    wakes: list[float] = []
    utterances: list[np.ndarray] = []

    engine = WakeWordAndVADEngine(
        settings=settings,
        on_wake_detected=lambda s: wakes.append(s),
        on_utterance_ready=lambda p: utterances.append(p),
        loop=loop,
        wake_model=_StubWakeModel([0.60, 0.78]),
        vad_model=_StubVAD(),
    )

    chunk = np.ones(1280, dtype=np.int16)
    engine.set_speaking(True)
    assert engine.effective_wake_threshold >= 0.70

    # 0.60 suppressed while speaking; 0.78 triggers barge-in
    engine.process_pcm16_chunk(chunk, vad_prob=0.80)
    assert wakes == []
    engine.process_pcm16_chunk(chunk, vad_prob=0.80)
    assert wakes == [0.78]

    engine.cancel_utterance()
    assert not engine.is_capturing_utterance

    engine.set_speaking(False)
    engine.trigger_manual_listen()
    assert engine.is_capturing_utterance
    engine.cancel_utterance()
    assert utterances == []


@pytest.mark.asyncio
async def test_wake_on_vad_captures_jarvis_without_openwakeword_hit() -> None:
    settings = Settings(_env_file=None, VAD_SILENCE_DURATION_MS=160)
    loop = asyncio.get_running_loop()
    utterances: list[np.ndarray] = []

    engine = WakeWordAndVADEngine(
        settings=settings,
        on_wake_detected=lambda _s: None,
        on_utterance_ready=lambda p: utterances.append(p),
        loop=loop,
        wake_model=_StubWakeModel([0.05, 0.05, 0.05, 0.05, 0.05]),
        vad_model=_StubVAD(),
        wake_on_vad=True,
    )
    chunk = np.ones(1280, dtype=np.int16)
    # 2 consecutive speech frames trigger VAD capture even when OWW score is 0.05
    engine.process_pcm16_chunk(chunk, vad_prob=0.80)
    assert not engine.is_capturing_utterance
    engine.process_pcm16_chunk(chunk, vad_prob=0.85)
    assert engine.is_capturing_utterance
    assert engine.last_utterance_had_explicit_wake is False

    engine.process_pcm16_chunk(chunk, vad_prob=0.10)
    engine.process_pcm16_chunk(chunk, vad_prob=0.10)
    assert len(utterances) == 1


@pytest.mark.asyncio
async def test_quiet_mic_agc_normalizes_for_vad_and_wake_detection() -> None:
    settings = Settings(_env_file=None, WAKE_WORD_THRESHOLD=0.35, VAD_SPEECH_THRESHOLD=0.22)
    loop = asyncio.get_running_loop()
    seen_peaks: list[int] = []

    class _PeakInspectingOWW:
        def predict(self, pcm: np.ndarray) -> dict[str, float]:
            seen_peaks.append(int(np.max(np.abs(pcm))))
            return {settings.WAKE_WORD_MODEL: 0.40}

        def reset(self) -> None:
            pass

    wakes: list[float] = []
    engine = WakeWordAndVADEngine(
        settings=settings,
        on_wake_detected=lambda s: wakes.append(s),
        on_utterance_ready=lambda _p: None,
        loop=loop,
        wake_model=_PeakInspectingOWW(),
        vad_model=_StubVAD(),
    )
    # Quiet conversational speech (~0.015 amplitude -> ~500 int16) gets AGC-boosted cleanly
    quiet_chunk = np.full(1280, 500, dtype=np.int16)
    engine.process_pcm16_chunk(quiet_chunk, vad_prob=0.24)
    assert seen_peaks[0] > 3000
    assert wakes == [0.40]
