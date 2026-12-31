"""Sounddevice 16 kHz mono microphone capture, resampling fallback, and ring buffer."""

from __future__ import annotations

import logging
import math
import time
from collections import deque
from collections.abc import Callable
from typing import Any

import numpy as np
import sounddevice as sd
from scipy.signal import resample_poly

from backend.config import Settings

logger = logging.getLogger(__name__)

# An unplugged microphone often leaves its stream "open" but silent, so also watch for audio still arriving.
_NO_AUDIO_LIMIT_SEC = 3.0


def list_input_devices(*, refresh: bool = False) -> list[dict[str, Any]]:
    """Return available audio input devices reported by PortAudio/sounddevice."""
    if refresh:
        try:
            sd._terminate()
            sd._initialize()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Failed to refresh PortAudio device list: %s", exc)

    devices = sd.query_devices()
    default_in = sd.default.device[0] if isinstance(sd.default.device, (list, tuple)) else sd.default.device
    inputs: list[dict[str, Any]] = []
    for idx, dev in enumerate(devices):
        if dev.get("max_input_channels", 0) > 0:
            inputs.append(
                {
                    "index": idx,
                    "name": dev.get("name", f"Device {idx}"),
                    "channels": int(dev.get("max_input_channels", 1)),
                    "default_samplerate": float(dev.get("default_samplerate", 16000.0)),
                    "is_default": idx == default_in,
                }
            )
    return inputs


def compute_rms_energy(pcm_int16: np.ndarray) -> float:
    """Compute normalized RMS audio energy in [0.0, 1.0] for int16 PCM samples."""
    if pcm_int16.size == 0:
        return 0.0
    samples_f32 = pcm_int16.astype(np.float32) / 32768.0
    rms = float(np.sqrt(np.mean(samples_f32 * samples_f32)))
    return min(1.0, max(0.0, rms))


class _ChunkResampler:
    """Resamples incoming mono float/int16 chunks to exact target_samples PCM16 blocks."""

    def __init__(self, input_rate: int, output_rate: int, chunk_samples: int) -> None:
        self.input_rate = int(input_rate)
        self.output_rate = int(output_rate)
        self.chunk_samples = int(chunk_samples)
        divisor = math.gcd(self.input_rate, self.output_rate)
        self._up = self.output_rate // divisor
        self._down = self.input_rate // divisor
        self._buffer = np.empty(0, dtype=np.int16)

    def push(self, pcm_int16: np.ndarray) -> list[np.ndarray]:
        """Push mono int16 samples and emit zero or more exact-size target chunks."""
        mono = np.asarray(pcm_int16, dtype=np.int16).reshape(-1)
        if mono.size == 0:
            return []

        if self.input_rate != self.output_rate:
            resampled = resample_poly(mono.astype(np.float32), self._up, self._down)
            mono = np.clip(np.rint(resampled), -32768, 32767).astype(np.int16)

        if self._buffer.size:
            self._buffer = np.concatenate((self._buffer, mono))
        else:
            self._buffer = mono

        chunks: list[np.ndarray] = []
        while self._buffer.size >= self.chunk_samples:
            chunks.append(self._buffer[: self.chunk_samples].copy())
            self._buffer = self._buffer[self.chunk_samples :]
        return chunks

    def reset(self) -> None:
        """Discard buffered partial samples."""
        self._buffer = np.empty(0, dtype=np.int16)


class MicStream:
    """Continuous 16 kHz mono microphone input stream with fallback across any working input."""

    def __init__(
        self,
        settings: Settings,
        on_audio_chunk: Callable[[np.ndarray], None],
        on_energy: Callable[[float], None] | None = None,
        device: int | str | None = None,
        ring_buffer_chunks: int = 125,
    ) -> None:
        self.settings = settings
        self.on_audio_chunk = on_audio_chunk
        self.on_energy = on_energy
        self.preferred_device = device
        self.ring_buffer: deque[np.ndarray] = deque(maxlen=ring_buffer_chunks)

        self._muted = False
        self._stream: sd.InputStream | None = None
        self._active_device: int | str | None = None
        self._active_samplerate: int = settings.MIC_SAMPLE_RATE
        self._resampler: _ChunkResampler | None = None
        self._stream_error: str | None = None
        self._last_audio_at = 0.0

    @property
    def is_running(self) -> bool:
        """True when the underlying PortAudio InputStream is open and active."""
        try:
            return self._stream is not None and bool(self._stream.active)
        except Exception:  # noqa: BLE001 - PortAudio raises once the device behind the stream is gone
            return False

    @property
    def is_healthy(self) -> bool:
        """True while audio is really arriving (muting doesn't count as a fault)."""
        return (
            self.is_running
            and self._stream_error is None
            and time.monotonic() - self._last_audio_at < _NO_AUDIO_LIMIT_SEC
        )

    @property
    def muted(self) -> bool:
        """True when microphone capture is software-muted."""
        return self._muted

    @property
    def active_device(self) -> int | str | None:
        """PortAudio device index/identifier currently in use."""
        return self._active_device

    @property
    def active_samplerate(self) -> int:
        """Hardware sample rate opened on the active microphone stream."""
        return self._active_samplerate

    def set_muted(self, muted: bool) -> bool:
        """Enable or disable software microphone muting."""
        self._muted = bool(muted)
        return self._muted

    def toggle_mute(self) -> bool:
        """Flip software mute state and return the updated flag."""
        self._muted = not self._muted
        return self._muted

    def start(self) -> None:
        """Open the microphone stream on the first working available input device."""
        if self.is_running:
            return
        self.stop()
        self._stream_error = None

        candidates = self._build_candidate_devices()
        last_exc: Exception | None = None

        for dev in candidates:
            dev_info = self._safe_query_device(dev)
            dev_default_sr = int(round(float(dev_info.get("default_samplerate", 16000)))) if dev_info else 16000
            rates_to_try = [self.settings.MIC_SAMPLE_RATE]
            if dev_default_sr != self.settings.MIC_SAMPLE_RATE:
                rates_to_try.append(dev_default_sr)

            for rate in rates_to_try:
                try:
                    self._open_stream(dev, rate)
                    logger.info(
                        "MicStream started on device=%r (%s) at %d Hz -> %d Hz",
                        dev,
                        dev_info.get("name", "system default") if dev_info else "system default",
                        rate,
                        self.settings.MIC_SAMPLE_RATE,
                    )
                    return
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    logger.debug("Mic open failed for device=%r @ %d Hz: %s", dev, rate, exc)

        raise RuntimeError(f"No working audio input device available: {last_exc}") from last_exc

    def stop(self) -> None:
        """Stop and close the active microphone stream."""
        if self._stream is not None:
            try:
                self._stream.stop()
            except Exception:  # noqa: BLE001
                pass
            try:
                self._stream.close()
            except Exception:  # noqa: BLE001
                pass
            self._stream = None
        if self._resampler is not None:
            self._resampler.reset()

    def restart(self, device: int | str | None = None) -> None:
        """Restart the stream (optionally switching to a newly specified device)."""
        if device is not None:
            self.preferred_device = device
        self.stop()
        self.start()

    def recover_if_needed(self) -> bool:
        """Reopen the stream if PortAudio reported an error, stopped, or went silent. Returns True once it works."""
        if self.is_healthy:
            return True
        logger.warning("MicStream inactive or errored (%s); attempting recovery.", self._stream_error)
        try:
            self.stop()  # before the refresh, which shuts PortAudio down under any open stream
            list_input_devices(refresh=True)
            self.start()
            return True
        except Exception as exc:  # noqa: BLE001
            logger.error("MicStream recovery failed: %s", exc)
            return False

    def _build_candidate_devices(self) -> list[int | str | None]:
        candidates: list[int | str | None] = []
        if self.preferred_device is not None:
            candidates.append(self.preferred_device)
        # None lets PortAudio track the current Windows default recording device
        if None not in candidates:
            candidates.append(None)
        for dev in list_input_devices():
            idx = dev["index"]
            if idx not in candidates:
                candidates.append(idx)
        return candidates

    def _safe_query_device(self, device: int | str | None) -> dict[str, Any]:
        try:
            info = sd.query_devices(device, kind="input") if device is None else sd.query_devices(device)
            return dict(info)
        except Exception:  # noqa: BLE001
            return {}

    def _open_stream(self, device: int | str | None, samplerate: int) -> None:
        blocksize = max(
            160,
            int(round(self.settings.MIC_CHUNK_SAMPLES * (samplerate / self.settings.MIC_SAMPLE_RATE))),
        )
        self._resampler = _ChunkResampler(
            input_rate=samplerate,
            output_rate=self.settings.MIC_SAMPLE_RATE,
            chunk_samples=self.settings.MIC_CHUNK_SAMPLES,
        )
        stream = sd.InputStream(
            samplerate=samplerate,
            channels=self.settings.MIC_CHANNELS,
            dtype="int16",
            blocksize=blocksize,
            device=device,
            callback=self._audio_callback,
        )
        self._last_audio_at = time.monotonic()
        stream.start()
        self._stream = stream
        self._active_device = device
        self._active_samplerate = samplerate

    def _audio_callback(
        self,
        indata: np.ndarray,
        _frames: int,
        _time_info: Any,
        status: sd.CallbackFlags,
    ) -> None:
        self._last_audio_at = time.monotonic()
        if status:
            if status.input_overflow:
                logger.debug("MicStream input overflow")
            else:
                self._stream_error = str(status)

        if self._muted:
            if self.on_energy is not None:
                self.on_energy(0.0)
            return

        mono = indata[:, 0] if indata.ndim > 1 else indata.reshape(-1)
        if self._resampler is None:
            return

        for chunk in self._resampler.push(mono):
            self.ring_buffer.append(chunk)
            if self.on_energy is not None:
                self.on_energy(compute_rms_energy(chunk))
            self.on_audio_chunk(chunk)
