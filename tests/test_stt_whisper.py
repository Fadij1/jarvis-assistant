"""Unit tests for BilingualWhisperSTT (normalization, Arabic detection, hallucination filter, ffmpeg)."""

from __future__ import annotations

import io
import wave
from types import SimpleNamespace

import numpy as np

from backend.audio.stt_whisper import (
    BILINGUAL_INITIAL_PROMPT,
    BilingualWhisperSTT,
    contains_arabic_text,
)
from backend.config import Settings


class _StubWhisperModel:
    def __init__(self, segments: list[SimpleNamespace], language: str = "ar", prob: float = 0.94) -> None:
        self._segments = segments
        self._language = language
        self._prob = prob
        self.last_kwargs: dict = {}
        self.last_audio: np.ndarray | None = None

    def transcribe(self, audio: np.ndarray, **kwargs):
        self.last_audio = audio
        self.last_kwargs = kwargs
        info = SimpleNamespace(language=self._language, language_probability=self._prob)
        return iter(self._segments), info


def test_contains_arabic_text() -> None:
    assert contains_arabic_text("يا جارفيس افتح الفولدر")
    assert contains_arabic_text("Open الفولدر in Antigravity")
    assert not contains_arabic_text("Open the workspace in Antigravity IDE")
    assert not contains_arabic_text("")


def test_transcribe_pcm16_bilingual_and_normalization() -> None:
    settings = Settings(_env_file=None)
    stub = _StubWhisperModel(
        segments=[
            SimpleNamespace(text=" يا جارفيس افتح ", no_speech_prob=0.05, avg_logprob=-0.25),
            SimpleNamespace(text=" Antigravity workspace ", no_speech_prob=0.08, avg_logprob=-0.30),
        ],
        language="ar",
        prob=0.9124,
    )
    stt = BilingualWhisperSTT(settings=settings, model=stub)

    pcm = np.array([16384, -16384, 0, 32767], dtype=np.int16)
    res = stt.transcribe_pcm16(pcm)

    assert stub.last_audio is not None
    assert stub.last_audio.dtype == np.float32
    assert np.isclose(stub.last_audio[0], 0.5, atol=1e-4)
    assert stub.last_kwargs["language"] is None
    assert stub.last_kwargs["multilingual"] is True
    assert stub.last_kwargs["initial_prompt"] == BILINGUAL_INITIAL_PROMPT
    assert res == {
        "text": "يا جارفيس افتح Antigravity workspace",
        "detected_language": "ar",
        "language_probability": 0.912,
        "contains_arabic": True,
    }


def test_transcribe_empty_and_hallucination_filtering() -> None:
    settings = Settings(_env_file=None)
    stub = _StubWhisperModel(
        segments=[
            SimpleNamespace(text="Thank you.", no_speech_prob=0.92, avg_logprob=-1.5),
            SimpleNamespace(text="Thank you.", no_speech_prob=0.20, avg_logprob=-0.2),
        ],
        language="en",
        prob=0.80,
    )
    stt = BilingualWhisperSTT(settings=settings, model=stub)

    assert stt.transcribe_pcm16(np.empty(0, dtype=np.int16))["text"] == ""
    # Near-silent audio + hallucinated phrase is filtered out
    quiet_pcm = np.full(1600, 5, dtype=np.int16)
    res = stt.transcribe_pcm16(quiet_pcm)
    assert res["text"] == ""
    assert not res["contains_arabic"]


def test_decode_audio_bytes_with_ffmpeg_wav_pipe() -> None:
    settings = Settings(_env_file=None)
    stub = _StubWhisperModel(
        segments=[SimpleNamespace(text="check logs", no_speech_prob=0.02, avg_logprob=-0.1)],
        language="en",
        prob=0.99,
    )
    stt = BilingualWhisperSTT(settings=settings, model=stub)

    # Create a 0.2s 16 kHz mono WAV in memory and decode via ffmpeg pipe
    samples = (np.sin(2 * np.pi * 440 * np.arange(3200) / 16000.0) * 12000).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(samples.tobytes())

    res = stt.transcribe_audio_bytes(buf.getvalue(), input_format="wav")
    assert res["text"] == "check logs"
    assert stub.last_audio is not None
    assert len(stub.last_audio) == 3200


def test_code_switched_low_confidence_english_retries_arabic_bilingual() -> None:
    settings = Settings(_env_file=None)

    class _CodeSwitchStubModel:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        def transcribe(self, _audio: np.ndarray, **kwargs):
            self.calls.append(kwargs)
            if kwargs.get("language") is None:
                return iter([SimpleNamespace(text="Jarvis only el GPU", no_speech_prob=0.1, avg_logprob=-0.6)]), SimpleNamespace(
                    language="en", language_probability=0.52
                )
            return iter([SimpleNamespace(text="يا جارفيس قولي الـ GPU usage", no_speech_prob=0.05, avg_logprob=-0.2)]), SimpleNamespace(
                language="ar", language_probability=0.88
            )

    stub = _CodeSwitchStubModel()
    stt = BilingualWhisperSTT(settings=settings, model=stub)
    pcm = np.full(1600, 4000, dtype=np.int16)
    res = stt.transcribe_pcm16(pcm)

    assert len(stub.calls) == 2
    assert res["text"] == "يا جارفيس قولي الـ GPU usage"
    assert res["contains_arabic"] is True
    assert res["detected_language"] == "ar"
