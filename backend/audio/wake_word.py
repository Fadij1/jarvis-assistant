"""CPU wake-word detection (openWakeWord) and Silero VAD utterance segmentation."""

from __future__ import annotations

import asyncio
import collections
import inspect
import logging
import threading
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import numpy as np

from backend.config import Settings

logger = logging.getLogger(__name__)

WakeCallback = Callable[[float], Awaitable[None] | None]
UtteranceCallback = Callable[[np.ndarray], Awaitable[None] | None]


class WakeWordAndVADEngine:
    """Detects wake word on CPU ONNX Runtime and segments speech via Silero VAD."""

    def __init__(
        self,
        settings: Settings,
        on_wake_detected: WakeCallback,
        on_utterance_ready: UtteranceCallback,
        loop: asyncio.AbstractEventLoop | None = None,
        *,
        wake_model: Any | None = None,
        vad_model: Any | None = None,
        barge_in_cooldown_sec: float = 0.4,
        wake_on_vad: bool = False,
        on_wake_timeout: Callable[[], Any] | None = None,
    ) -> None:
        self.settings = settings
        self.on_wake_detected = on_wake_detected
        self.on_utterance_ready = on_utterance_ready
        self.on_wake_timeout = on_wake_timeout
        self.loop = loop
        self.barge_in_cooldown_sec = barge_in_cooldown_sec
        self.wake_on_vad = wake_on_vad

        if wake_model is not None:
            self.oww = wake_model
        else:
            import openwakeword
            import openwakeword.utils
            from openwakeword.model import Model as WakeWordModel

            models_dir = Path(openwakeword.__file__).resolve().parent / "resources" / "models"
            target_onnx = models_dir / f"{settings.WAKE_WORD_MODEL}.onnx"
            if not target_onnx.is_file():
                openwakeword.utils.download_models(model_names=[settings.WAKE_WORD_MODEL])

            self.oww = WakeWordModel(
                wakeword_models=[settings.WAKE_WORD_MODEL],
                inference_framework="onnx",
            )

        if vad_model is not None:
            self.vad = vad_model
        else:
            from openwakeword.vad import VAD

            self.vad = VAD(n_threads=1)

        # ~0.4 second pre-roll buffer (5 chunks x 80 ms @ 16 kHz = 400 ms)
        self.preroll_buffer: collections.deque[np.ndarray] = collections.deque(maxlen=5)
        # The audio thread feeds chunks while the event loop starts and cancels captures
        self._lock = threading.RLock()
        self._recent_vad_probs: collections.deque[float] = collections.deque(maxlen=12)
        self.active_utterance: list[np.ndarray] = []
        self.is_capturing_utterance = False
        self.silence_ms = 0.0

        self._is_speaking = False
        self._speaking_ended_at = 0.0
        self._last_wake_score = 0.0
        self._speech_onset_frames = 0
        self._awaiting_initial_speech = False
        self._initial_wait_ms = 0.0
        self.last_utterance_had_explicit_wake = False
        self.last_utterance_trigger = "vad"  # what started the capture: "wake_word", "manual" or "vad"
        self.last_utterance_started_at = 0.0
        self._agc_gain = 1.0

    def _normalize_chunk(self, pcm: np.ndarray) -> np.ndarray:
        """Apply smooth automatic gain control so quiet normal speech triggers VAD & wake word cleanly."""
        peak = float(np.max(np.abs(pcm))) / 32768.0
        if peak >= 0.004:
            target_gain = min(12.0, max(1.0, 0.45 / peak))
            # Fast attack for incoming quiet voice, gentle release so gain doesn't pump noise
            alpha = 0.65 if target_gain >= self._agc_gain else 0.25
            self._agc_gain = self._agc_gain + alpha * (target_gain - self._agc_gain)
        else:
            self._agc_gain = max(1.0, self._agc_gain * 0.85)

        if self._agc_gain <= 1.05:
            return pcm
        boosted = np.clip(pcm.astype(np.float32) * self._agc_gain, -32768.0, 32767.0)
        return boosted.astype(np.int16)

    @property
    def effective_wake_threshold(self) -> float:
        """Return elevated wake threshold during TTS playback + cooldown to block echo self-triggers."""
        in_cooldown = (
            self._speaking_ended_at > 0.0
            and (time.monotonic() - self._speaking_ended_at) < self.barge_in_cooldown_sec
        )
        if self._is_speaking or in_cooldown:
            return max(self.settings.WAKE_WORD_THRESHOLD + 0.15, 0.70)
        return self.settings.WAKE_WORD_THRESHOLD

    def set_speaking(self, is_speaking: bool) -> None:
        """Notify engine whether TTS audio is actively playing on speakers."""
        was_speaking = self._is_speaking
        self._is_speaking = bool(is_speaking)
        if was_speaking and not self._is_speaking:
            self._speaking_ended_at = time.monotonic()

    def trigger_manual_listen(self) -> None:
        """Start capturing an utterance immediately (for HUD Alt+Space or push-to-talk)."""
        with self._lock:
            if self.is_capturing_utterance and self.last_utterance_had_explicit_wake:
                return
            # If background sound was already being recorded, keep only its last moments and start afresh,
            # so what the user says next counts as a command instead of being ignored with the noise.
            recent = self.active_utterance if self.is_capturing_utterance else list(self.preroll_buffer)
            self.active_utterance = recent[-(self.preroll_buffer.maxlen or 5):]
            self.is_capturing_utterance = True
            self.last_utterance_had_explicit_wake = True
            self.last_utterance_trigger = "manual"
            self._awaiting_initial_speech = True
            self._initial_wait_ms = 0.0
            self._speech_onset_frames = 0
            self.silence_ms = 0.0
            self.oww.reset()

    @property
    def is_hearing_speech(self) -> bool:
        """True while the user is mid-sentence, as opposed to waiting for them to start."""
        return self.is_capturing_utterance and not self._awaiting_initial_speech

    def cancel_utterance(self) -> None:
        """Abort the current utterance capture without emitting on_utterance_ready."""
        with self._lock:
            self.is_capturing_utterance = False
            self.last_utterance_had_explicit_wake = False
            self._awaiting_initial_speech = False
            self._initial_wait_ms = 0.0
            self._speech_onset_frames = 0
            self.silence_ms = 0.0
            self.active_utterance = []
            self._recent_vad_probs.clear()
            self.oww.reset()
            if hasattr(self.vad, "reset_states"):
                self.vad.reset_states()

    def predict_vad_prob(self, pcm_int16: np.ndarray) -> float:
        """Run Silero VAD on an int16 PCM chunk and return speech probability in [0.0, 1.0]."""
        n_samples = len(pcm_int16)
        frame_size = 640 if n_samples % 640 == 0 else (320 if n_samples % 320 == 0 else n_samples)
        return float(self.vad.predict(pcm_int16, frame_size=frame_size))

    def process_pcm16_chunk(self, pcm_int16: np.ndarray, vad_prob: float | None = None) -> float:
        """Process one 16 kHz mono int16 chunk through wake-word and VAD segmentation.

        Uses AGC-boosted audio only for VAD/wake-word detection while keeping clean un-pumped
        raw PCM in the utterance buffer so Whisper STT receives distortion-free consonants.
        """
        with self._lock:
            return self._process_chunk(pcm_int16, vad_prob)

    def _process_chunk(self, pcm_int16: np.ndarray, vad_prob: float | None) -> float:
        raw_pcm = np.asarray(pcm_int16, dtype=np.int16).reshape(-1)
        if raw_pcm.size == 0:
            return 0.0
        detect_pcm = self._normalize_chunk(raw_pcm)

        prob = self.predict_vad_prob(detect_pcm) if vad_prob is None else float(vad_prob)

        if not self.is_capturing_utterance:
            self.preroll_buffer.append(raw_pcm.copy())
            self._recent_vad_probs.append(prob)
            raw_prediction = self.oww.predict(detect_pcm)
            prediction = raw_prediction[0] if isinstance(raw_prediction, tuple) else raw_prediction
            score = float(prediction.get(self.settings.WAKE_WORD_MODEL, 0.0))
            self._last_wake_score = score

            recent_speech_vad = max(self._recent_vad_probs, default=0.0)
            vad_gate = min(self.settings.VAD_SPEECH_THRESHOLD, 0.25)
            if score >= self.effective_wake_threshold and recent_speech_vad >= vad_gate:
                self.is_capturing_utterance = True
                self.last_utterance_had_explicit_wake = True
                self.last_utterance_trigger = "wake_word"
                self.last_utterance_started_at = time.monotonic()
                self._speech_onset_frames = 0
                self.silence_ms = 0.0
                self.active_utterance = list(self.preroll_buffer)
                self._recent_vad_probs.clear()
                self.oww.reset()
                self._dispatch_callback(self.on_wake_detected, score)
                return score

            in_cooldown = (
                self._speaking_ended_at > 0.0
                and (time.monotonic() - self._speaking_ended_at) < self.barge_in_cooldown_sec
            )
            if self.wake_on_vad and not self._is_speaking and not in_cooldown:
                if prob >= self.settings.VAD_SPEECH_THRESHOLD:
                    self._speech_onset_frames += 1
                else:
                    self._speech_onset_frames = 0
                if self._speech_onset_frames >= 2:
                    self.is_capturing_utterance = True
                    self.last_utterance_had_explicit_wake = False
                    self.last_utterance_trigger = "vad"
                    self.last_utterance_started_at = time.monotonic()
                    self._speech_onset_frames = 0
                    self.silence_ms = 0.0
                    self.active_utterance = list(self.preroll_buffer)
                    self._recent_vad_probs.clear()
                    self.oww.reset()
            return score

        self.active_utterance.append(raw_pcm.copy())
        chunk_duration_ms = (len(raw_pcm) / self.settings.MIC_SAMPLE_RATE) * 1000.0
        if self._awaiting_initial_speech:
            if prob >= self.settings.VAD_SPEECH_THRESHOLD:
                self._awaiting_initial_speech = False
                self.last_utterance_started_at = time.monotonic()
                self.silence_ms = 0.0
            else:
                self._initial_wait_ms += chunk_duration_ms
                if self._initial_wait_ms >= 2500.0:
                    # Timed out waiting for follow-up speech after bare wake chime
                    self.cancel_utterance()
                    if self.on_wake_timeout is not None:
                        cb = self.on_wake_timeout
                        if inspect.iscoroutinefunction(cb) and self.loop is not None:
                            asyncio.run_coroutine_threadsafe(cb(), self.loop)
                        elif callable(cb):
                            cb()
                    return self._last_wake_score
        elif prob < self.settings.VAD_SPEECH_THRESHOLD:
            self.silence_ms += chunk_duration_ms
        else:
            self.silence_ms = 0.0

        total_samples = sum(len(chunk) for chunk in self.active_utterance)
        total_seconds = total_samples / self.settings.MIC_SAMPLE_RATE
        if (
            (not self._awaiting_initial_speech and self.silence_ms >= self.settings.VAD_SILENCE_DURATION_MS)
            or total_seconds >= self.settings.MAX_UTTERANCE_SECONDS
        ):
            full_pcm = np.concatenate(self.active_utterance, axis=0)
            self.is_capturing_utterance = False
            self._awaiting_initial_speech = False
            self._initial_wait_ms = 0.0
            self.silence_ms = 0.0
            self.active_utterance = []
            self._recent_vad_probs.clear()
            self.oww.reset()
            if hasattr(self.vad, "reset_states"):
                self.vad.reset_states()
            self._dispatch_callback(self.on_utterance_ready, full_pcm)

        return self._last_wake_score

    def _dispatch_callback(self, callback: Callable[..., Any], arg: Any) -> None:
        if inspect.iscoroutinefunction(callback):
            if self.loop is None:
                raise RuntimeError("Async callback requires an event loop in WakeWordAndVADEngine.")
            asyncio.run_coroutine_threadsafe(callback(arg), self.loop)
            return

        result = callback(arg)
        if inspect.iscoroutine(result):
            if self.loop is None:
                raise RuntimeError("Coroutine callback requires an event loop in WakeWordAndVADEngine.")
            asyncio.run_coroutine_threadsafe(result, self.loop)
        elif inspect.isawaitable(result):
            if self.loop is None:
                raise RuntimeError("Awaitable callback requires an event loop in WakeWordAndVADEngine.")

            async def _await_result(awaitable: Awaitable[Any]) -> Any:
                return await awaitable

            asyncio.run_coroutine_threadsafe(_await_result(result), self.loop)
