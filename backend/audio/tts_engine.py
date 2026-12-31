"""British English TTS engine (edge-tts en-GB-RyanNeural + Kokoro-82M offline fallback)."""

from __future__ import annotations

import asyncio
import base64
import collections
import contextlib
import inspect
import logging
import re
import subprocess
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

from backend.audio._ffmpeg import find_ffmpeg, run_ffmpeg
from backend.config import Settings

logger = logging.getLogger(__name__)

WsBroadcastFn = Callable[[str, dict[str, Any]], Awaitable[None] | None]
ChimeKind = Literal["wake", "confirm", "complete", "error"]

_CHIME_PRESETS: dict[ChimeKind, list[tuple[float, float]]] = {
    "wake": [(523.25, 0.08), (783.99, 0.11)],
    "confirm": [(587.33, 0.10), (880.00, 0.14)],
    "complete": [(659.25, 0.08), (987.77, 0.12)],
    "error": [(392.00, 0.11), (293.66, 0.15)],
}


def _pcm_f32_to_mp3(samples: np.ndarray, sample_rate: int) -> bytes:
    f32 = np.asarray(samples, dtype=np.float32).reshape(-1)
    if f32.size == 0:
        return b""
    return run_ffmpeg(
        [
            "-f",
            "f32le",
            "-ar",
            str(sample_rate),
            "-ac",
            "1",
            "-i",
            "pipe:0",
            "-f",
            "mp3",
            "pipe:1",
        ],
        f32.tobytes(),
    )


def _split_words(text: str) -> list[str]:
    return [w for w in re.findall(r"\S+", text) if w]


class _StreamingMp3Player:
    """Streams incoming MP3 chunks through ffmpeg directly to sounddevice speakers."""

    def __init__(self, sample_rate: int = 24000) -> None:
        self.sample_rate = sample_rate
        self._proc: subprocess.Popen[bytes] | None = None
        self._stream: Any | None = None
        self._reader: threading.Thread | None = None
        self._aborted = threading.Event()
        self._started = False

    def start(self) -> None:
        if self._started:
            return
        import sounddevice as sd

        ffmpeg_exe = find_ffmpeg()
        self._proc = subprocess.Popen(
            [
                ffmpeg_exe,
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "mp3",
                "-i",
                "pipe:0",
                "-ar",
                str(self.sample_rate),
                "-ac",
                "1",
                "-f",
                "s16le",
                "pipe:1",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self._stream = sd.RawOutputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="int16",
            blocksize=2048,
        )
        self._stream.start()
        self._reader = threading.Thread(target=self._pump_stdout, name="jarvis-tts-play", daemon=True)
        self._reader.start()
        self._started = True

    def _pump_stdout(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None and self._stream is not None
        try:
            while not self._aborted.is_set():
                data = self._proc.stdout.read(4096)
                if not data:
                    break
                if len(data) % 2:
                    data += b"\x00"
                self._stream.write(data)
        except Exception:  # noqa: BLE001
            pass

    def feed(self, mp3_bytes: bytes) -> None:
        if self._aborted.is_set() or not mp3_bytes:
            return
        if not self._started:
            self.start()
        if self._proc is not None and self._proc.stdin is not None:
            try:
                self._proc.stdin.write(mp3_bytes)
                self._proc.stdin.flush()
            except Exception:  # noqa: BLE001
                pass

    def finish(self) -> None:
        if not self._started:
            return
        if self._proc is not None and self._proc.stdin is not None:
            with contextlib.suppress(Exception):
                self._proc.stdin.close()
        if self._reader is not None:
            self._reader.join(timeout=30.0)
        self._cleanup()

    def abort(self) -> None:
        self._aborted.set()
        if self._proc is not None:
            with contextlib.suppress(Exception):
                self._proc.kill()
        self._cleanup()

    def _cleanup(self) -> None:
        if self._stream is not None:
            with contextlib.suppress(Exception):
                self._stream.stop()
                self._stream.close()
            self._stream = None
        if self._proc is not None:
            with contextlib.suppress(Exception):
                self._proc.wait(timeout=1.0)
            self._proc = None


# Edge's voice arrives as constant 48 kbit/s MP3, so its length follows from its size
_EDGE_BYTES_PER_SEC = 6000.0


@dataclass
class _SpeechProgress:
    """How much of a reply has been spoken so far, across the main and the backup voice."""

    audio_bytes: int = 0
    duration_sec: float = 0.0
    word_count: int = 0
    resume_at: int = 0  # position in the text after the last word that was fully sent
    started_at: float | None = None

    def add_audio(self, size: int, seconds: float) -> None:
        if self.started_at is None:
            self.started_at = time.monotonic()
        self.audio_bytes += size
        self.duration_sec += seconds

    @property
    def playback_left_sec(self) -> float:
        """How long a listener that started with the first chunk still has to go."""
        if self.started_at is None:
            return 0.0
        return max(0.0, self.duration_sec - (time.monotonic() - self.started_at))


class JarvisTTSEngine:
    """Streams British English speech and word-level timing metadata to the HUD."""

    def __init__(
        self,
        settings: Settings,
        *,
        communicate_factory: Callable[..., Any] | None = None,
        kokoro_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.settings = settings
        self.voice = settings.TTS_EDGE_VOICE
        self.rate = settings.TTS_EDGE_RATE
        self.pitch = settings.TTS_EDGE_PITCH
        self.kokoro_voice = settings.KOKORO_VOICE

        self._communicate_factory = communicate_factory
        self._kokoro_factory = kokoro_factory
        self._kokoro: Any | None = None
        self._kokoro_lock = asyncio.Lock()
        self._cancel_event = asyncio.Event()
        self._cancel_count = 0
        self._active_player: _StreamingMp3Player | None = None

    def cancel(self) -> None:
        """Abort any active TTS synthesis/streaming or local audio playback immediately."""
        self._cancel_event.set()
        self._cancel_count += 1
        if self._active_player is not None:
            self._active_player.abort()
        try:
            import sounddevice as sd

            sd.stop()
        except Exception:  # noqa: BLE001
            pass

    async def stream_to_hud(
        self,
        text: str,
        ws_broadcast_fn: WsBroadcastFn,
        *,
        play_locally: bool = False,
    ) -> dict[str, Any]:
        """Stream synthesized MP3 chunks and WordBoundary events over WebSocket."""
        self._cancel_event.clear()
        clean_text = text.strip()
        if not clean_text:
            await self._emit(ws_broadcast_fn, "TTS_STREAM_END", {"cancelled": False, "provider": "none"})
            return {"provider": "none", "cancelled": False, "audio_bytes": 0, "word_count": 0}

        provider_used = self.settings.TTS_PRIMARY_PROVIDER
        progress = _SpeechProgress()
        cancelled = False

        try:
            if self.settings.TTS_PRIMARY_PROVIDER == "kokoro":
                cancelled = await self._stream_kokoro(
                    clean_text,
                    ws_broadcast_fn,
                    progress,
                    play_locally=play_locally,
                )
                provider_used = "kokoro"
            else:
                try:
                    cancelled = await self._stream_edge_tts(
                        clean_text,
                        ws_broadcast_fn,
                        progress,
                        play_locally=play_locally,
                    )
                    provider_used = "edge-tts"
                except Exception as exc:  # noqa: BLE001
                    if self._cancel_event.is_set():
                        cancelled = True
                    else:
                        # Carry on from where the first voice stopped instead of starting over
                        rest = clean_text[progress.resume_at :].lstrip(" \t\n.,;:!?)\"'")
                        logger.warning("edge-tts failed (%s); Kokoro-82M takes over from %r.", exc, rest[:40])
                        if any(ch.isalnum() for ch in rest):
                            cancelled = await self._stream_kokoro(
                                rest,
                                ws_broadcast_fn,
                                progress,
                                play_locally=play_locally,
                            )
                            provider_used = "kokoro"
        finally:
            await self._emit(
                ws_broadcast_fn,
                "TTS_STREAM_END",
                {"cancelled": cancelled, "provider": provider_used},
            )

        return {
            "provider": provider_used,
            "cancelled": cancelled,
            "audio_bytes": progress.audio_bytes,
            "word_count": progress.word_count,
            "duration_sec": round(progress.duration_sec, 2),
            "playback_left_sec": round(progress.playback_left_sec, 2),
        }

    async def synthesize_mp3_bytes(self, text: str) -> bytes:
        """Synthesize complete MP3 bytes (used for headless callers and OGG conversion)."""
        chunks = bytearray()

        async def _collect(event: str, payload: dict[str, Any]) -> None:
            if event == "TTS_AUDIO_CHUNK":
                chunks.extend(base64.b64decode(payload["audio_b64"]))

        await self.stream_to_hud(text, _collect, play_locally=False)
        return bytes(chunks)

    async def synthesize_ogg_bytes(self, text: str) -> bytes:
        """Synthesize speech as Telegram-ready OGG/Opus audio bytes."""
        mp3_bytes = await self.synthesize_mp3_bytes(text)
        if not mp3_bytes:
            return b""
        return await asyncio.to_thread(
            run_ffmpeg,
            [
                "-f",
                "mp3",
                "-i",
                "pipe:0",
                "-c:a",
                "libopus",
                "-b:a",
                "32k",
                "-f",
                "ogg",
                "pipe:1",
            ],
            mp3_bytes,
        )

    def generate_chime_mp3(self, kind: ChimeKind = "wake") -> bytes:
        """Synthesize a subtle dual-tone UI chime encoded as MP3 bytes."""
        sample_rate = 24000
        notes = _CHIME_PRESETS[kind]
        segments: list[np.ndarray] = []
        for freq, dur_sec in notes:
            n_samples = int(sample_rate * dur_sec)
            t = np.arange(n_samples, dtype=np.float32) / sample_rate
            tone = np.sin(2.0 * np.pi * freq * t) * 0.18
            fade = min(n_samples // 4, int(sample_rate * 0.015))
            if fade > 0:
                env = np.ones(n_samples, dtype=np.float32)
                env[:fade] = np.linspace(0.0, 1.0, fade, dtype=np.float32)
                env[-fade:] = np.linspace(1.0, 0.0, fade, dtype=np.float32)
                tone *= env
            segments.append(tone.astype(np.float32))
        return _pcm_f32_to_mp3(np.concatenate(segments), sample_rate)

    def play_audio_locally(
        self, audio_bytes: bytes, input_format: str = "mp3", *, cancel_count: int | None = None
    ) -> None:
        """Play compressed audio bytes through the default speakers using sounddevice."""
        # Only a cancel() after this sound was requested stops it, not the interruption that came before it
        requested_at = self._cancel_count if cancel_count is None else cancel_count
        if not audio_bytes or self._cancel_count != requested_at:
            return
        import sounddevice as sd

        pcm_bytes = run_ffmpeg(
            [
                "-f",
                input_format,
                "-i",
                "pipe:0",
                "-ar",
                "24000",
                "-ac",
                "1",
                "-f",
                "s16le",
                "pipe:1",
            ],
            audio_bytes,
        )
        pcm = np.frombuffer(pcm_bytes, dtype=np.int16)
        if pcm.size == 0 or self._cancel_count != requested_at:
            return
        sd.play(pcm, samplerate=24000, blocking=False)
        sd.wait()

    async def play_audio_locally_async(self, audio_bytes: bytes, input_format: str = "mp3") -> None:
        """Play audio locally without blocking the asyncio event loop."""
        await asyncio.to_thread(
            self.play_audio_locally, audio_bytes, input_format, cancel_count=self._cancel_count
        )

    async def _stream_edge_tts(
        self,
        text: str,
        ws_broadcast_fn: WsBroadcastFn,
        progress: _SpeechProgress,
        *,
        play_locally: bool = False,
    ) -> bool:
        """Speak `text` with Edge's online voice. Returns True if it was cancelled."""
        communicate = self._build_communicate(text)
        cancelled = False
        announced: collections.deque[tuple[float, int]] = collections.deque()  # (word ends at, position in text)
        text_pos = 0

        player: _StreamingMp3Player | None = _StreamingMp3Player(24000) if play_locally else None
        if player is not None:
            self._active_player = player
            await asyncio.to_thread(player.start)

        try:
            async for chunk in communicate.stream():
                if self._cancel_event.is_set():
                    cancelled = True
                    break
                chunk_type = chunk.get("type")
                if chunk_type == "audio":
                    data: bytes = chunk["data"]
                    progress.add_audio(len(data), len(data) / _EDGE_BYTES_PER_SEC)
                    while announced and announced[0][0] <= progress.duration_sec:
                        progress.resume_at = announced.popleft()[1]
                    if player is not None:
                        await asyncio.to_thread(player.feed, data)
                    b64_audio = base64.b64encode(data).decode("ascii")
                    await self._emit(
                        ws_broadcast_fn,
                        "TTS_AUDIO_CHUNK",
                        {"audio_b64": b64_audio, "format": "mp3"},
                    )
                elif chunk_type == "WordBoundary":
                    progress.word_count += 1
                    offset_ms = round(float(chunk["offset"]) / 10000.0, 1)
                    duration_ms = round(float(chunk["duration"]) / 10000.0, 1)
                    found = text.find(chunk["text"], text_pos)
                    if found >= 0:
                        text_pos = found + len(chunk["text"])
                        announced.append(((offset_ms + duration_ms) / 1000.0, text_pos))
                    await self._emit(
                        ws_broadcast_fn,
                        "TTS_WORD_BOUNDARY",
                        {
                            "word": chunk["text"],
                            "offset_ms": offset_ms,
                            "duration_ms": duration_ms,
                        },
                    )
        finally:
            if player is not None:
                if cancelled or self._cancel_event.is_set():
                    player.abort()
                else:
                    await asyncio.to_thread(player.finish)
                self._active_player = None

        return cancelled

    def _build_communicate(self, text: str) -> Any:
        if self._communicate_factory is not None:
            return self._communicate_factory(
                text=text,
                voice=self.voice,
                rate=self.rate,
                pitch=self.pitch,
                boundary="WordBoundary",
            )
        import edge_tts

        return edge_tts.Communicate(
            text=text,
            voice=self.voice,
            rate=self.rate,
            pitch=self.pitch,
            boundary="WordBoundary",
        )

    async def _get_kokoro(self) -> Any:
        if self._kokoro is not None:
            return self._kokoro
        async with self._kokoro_lock:
            if self._kokoro is not None:
                return self._kokoro
            if self._kokoro_factory is not None:
                self._kokoro = await asyncio.to_thread(self._kokoro_factory)
            else:
                from kokoro_onnx import Kokoro

                model_path = str(self.settings.KOKORO_MODEL_PATH)
                voices_path = str(self.settings.KOKORO_VOICES_PATH)
                self._kokoro = await asyncio.to_thread(Kokoro, model_path, voices_path)
            return self._kokoro

    async def _stream_kokoro(
        self,
        text: str,
        ws_broadcast_fn: WsBroadcastFn,
        progress: _SpeechProgress,
        *,
        play_locally: bool = False,
    ) -> bool:
        """Speak `text` with the offline voice. Returns True if it was cancelled."""
        already_spoken_ms = progress.duration_sec * 1000.0
        kokoro = await self._get_kokoro()
        stream: AsyncIterator[tuple[np.ndarray, int]] = kokoro.create_stream(
            text,
            voice=self.kokoro_voice,
            speed=1.0,
            lang="en-gb",
        )

        pcm_segments: list[np.ndarray] = []
        sample_rate = 24000
        cancelled = False

        async for samples, sr in stream:
            if self._cancel_event.is_set():
                cancelled = True
                break
            sample_rate = int(sr)
            f32 = np.asarray(samples, dtype=np.float32).reshape(-1)
            if f32.size == 0:
                continue
            pcm_segments.append(f32)

            play_task: asyncio.Task[Any] | None = None
            if play_locally:
                import sounddevice as sd

                sd.play(f32, sample_rate, blocking=False)
                play_task = asyncio.create_task(asyncio.to_thread(sd.wait))

            mp3_chunk = await asyncio.to_thread(_pcm_f32_to_mp3, f32, sample_rate)
            if mp3_chunk:
                progress.add_audio(len(mp3_chunk), len(f32) / sample_rate)
                b64_audio = base64.b64encode(mp3_chunk).decode("ascii")
                await self._emit(
                    ws_broadcast_fn,
                    "TTS_AUDIO_CHUNK",
                    {"audio_b64": b64_audio, "format": "mp3"},
                )
            if play_task is not None:
                await play_task

        if not cancelled and pcm_segments:
            total_samples = sum(len(seg) for seg in pcm_segments)
            total_ms = (total_samples / sample_rate) * 1000.0
            words = _split_words(text)
            if words:
                step_ms = total_ms / len(words)
                for idx, word in enumerate(words):
                    progress.word_count += 1
                    await self._emit(
                        ws_broadcast_fn,
                        "TTS_WORD_BOUNDARY",
                        {
                            "word": word,
                            "offset_ms": round(already_spoken_ms + idx * step_ms, 1),
                            "duration_ms": round(step_ms, 1),
                        },
                    )

        return cancelled

    async def _emit(
        self,
        ws_broadcast_fn: WsBroadcastFn,
        event: str,
        payload: dict[str, Any],
    ) -> None:
        result = ws_broadcast_fn(event, payload)
        if inspect.isawaitable(result):
            await result
