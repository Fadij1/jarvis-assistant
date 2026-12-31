"""FastAPI application entrypoint, orchestrator lifespan manager, and WebSocket HUD hub."""

from __future__ import annotations

import asyncio
import collections
import contextlib
import json
import logging
import os
import queue
import re
import subprocess
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import numpy as np
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from backend.audio.mic_stream import MicStream
from backend.audio.stt_whisper import BilingualWhisperSTT, contains_arabic_text
from backend.audio.tts_engine import JarvisTTSEngine
from backend.audio.wake_word import WakeWordAndVADEngine
from backend.brain.memory import ConversationMemory, PersistentMemoryStore
from backend.brain.router import HybridBrainRouter
from backend.brain.safety_gate import PreExecutionSafetyGate
from backend.brain.session_tracker import explain_failure
from backend.brain.vram_guard import VRAMGuard
from backend.bridges.telegram_bot import TelegramBridge
from backend.config import REPO_ROOT, Settings, get_settings
from backend.mcp_client.manager import MCPClientPool
from backend.state_machine import AssistantState, EventType, JarvisStateMachine, StateEventEnvelope

logger = logging.getLogger(__name__)

_WAKE_KEYWORD_RE = re.compile(
    r"(?:^|(?<=[\s,،.?!]))(?:hey\s+|hi\s+|يا\s*)?"
    r"(?:\b(?:jarvis|jarves|garvis|jarfis|jervis|jarvus|jarvice)\b|"
    r"جارفيس|جارفس|جرفيس|جرفس|جورس|جارفز|جرافيس|يارفيس|جيرفيس|شارفيس)",
    flags=re.IGNORECASE,
)


def extract_command_after_wake(text: str) -> tuple[bool, str]:
    """Return (has_wake_keyword, remainder_command) for VAD-captured utterances."""
    clean = text.strip()
    if not clean:
        return False, ""
    if not _WAKE_KEYWORD_RE.search(clean):
        return False, ""
    remainder = _WAKE_KEYWORD_RE.sub("", clean, count=1).lstrip(" ,.?!؟:-،\t\n").rstrip(" ,،\t\n")
    return True, remainder


_WAKE_FILLERS = {"hey", "hi", "ok", "okay", "yo", "يا"}

# How long after a bare "Hey Jarvis" the next sentence still counts as the question
_BARE_WAKE_WINDOW_SEC = 10.0
# Longer than the wake engine's own 2.5 second wait for speech to start
_LISTEN_PATIENCE_SEC = 4.0


def is_bare_wake(text: str) -> bool:
    """Return True when the user only called JARVIS ("Hey, Jarvis.") and hasn't asked anything yet."""
    words = re.findall(r"\w+", _WAKE_KEYWORD_RE.sub(" ", text).lower())
    return all(word in _WAKE_FILLERS for word in words)


class MuteRequest(BaseModel):
    """Optional explicit mute toggle payload for POST /api/mute."""

    muted: bool | None = None


class AntigravityReportRequest(BaseModel):
    """Completion report sent by Google Antigravity IDE/CLI upon finishing a delegated task."""

    task_id: str | None = None
    task_title: str = ""
    workspace: str = ""
    model: str = ""
    effort: str = ""
    status: str = "COMPLETED"
    summary: str
    changed_files: list[str] = Field(default_factory=list)
    next_steps: str | None = None


class AntigravitySessionUpdateRequest(BaseModel):
    """Silent Antigravity active session & task checklist update for the HUD partition."""

    active: bool = False
    project_name: str = ""
    workspace_path: str = ""
    model: str = ""
    model_id: str = ""
    effort: str = ""
    conversation_id: str = ""
    started_at: float = 0.0
    updated_at: float = 0.0
    tasks: list[dict[str, Any]] = Field(default_factory=list)


def _is_allowed_ws_origin(origin: str | None) -> bool:
    """Allow native clients (no Origin), Tauri desktop origins, and localhost dev servers."""
    if not origin:
        return True
    parsed = urlparse(origin)
    if parsed.scheme == "tauri" and parsed.hostname == "localhost":
        return True
    if parsed.scheme in ("http", "https") and parsed.hostname in (
        "localhost",
        "127.0.0.1",
        "tauri.localhost",
    ):
        return True
    return False


class JarvisOrchestrator:
    """Coordinates audio capture, wake/VAD, CUDA STT, cloud LLM, TTS, MCP tools, and HUD WebSockets."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        state_machine: JarvisStateMachine | None = None,
        safety_gate: PreExecutionSafetyGate | None = None,
        vram_guard: VRAMGuard | None = None,
        memory: ConversationMemory | None = None,
        fact_store: PersistentMemoryStore | None = None,
        stt: Any | None = None,
        tts: JarvisTTSEngine | None = None,
        router: HybridBrainRouter | None = None,
        mcp_pool: Any | None = None,
        telegram_bridge: Any | None = None,
        mic_stream: MicStream | None = None,
        wake_engine: WakeWordAndVADEngine | None = None,
        enable_audio: bool = True,
        enable_gpu_stt: bool = True,
        enable_vram_monitor: bool = True,
    ) -> None:
        self.settings = settings or get_settings()
        self.state_machine = state_machine or JarvisStateMachine()
        self.safety_gate = safety_gate or PreExecutionSafetyGate(
            high_risk_tools=self.settings.HIGH_RISK_TOOLS,
            timeout_sec=self.settings.CONFIRMATION_TIMEOUT_SECONDS,
            allowlisted_folders=self.settings.ALLOWLISTED_FOLDERS,
        )
        self.vram_guard = vram_guard or VRAMGuard(self.settings)
        self.fact_store = fact_store or PersistentMemoryStore(db_path=self.settings.MEMORY_DB_PATH)
        self.memory = memory or ConversationMemory(
            persist_path=self.settings.MEMORY_PERSIST_PATH,
            store=self.fact_store,
        )
        self.tts = tts or JarvisTTSEngine(self.settings)

        self._stt_override = stt
        self.stt: Any = stt
        self._router_override = router
        self.router: HybridBrainRouter | None = router
        self.mcp_pool: Any = mcp_pool
        self.telegram_bridge: Any = telegram_bridge
        self._mic_override = mic_stream
        self.mic_stream: MicStream | None = mic_stream
        self._wake_override = wake_engine
        self.wake_engine: WakeWordAndVADEngine | None = wake_engine

        self.enable_audio = enable_audio
        self.enable_gpu_stt = enable_gpu_stt
        self.enable_vram_monitor = enable_vram_monitor

        self.ws_clients: set[WebSocket] = set()
        self._ws_lock = asyncio.Lock()
        self._turn_lock = asyncio.Lock()
        self._stt_lock = asyncio.Lock()
        self._turn_generation = 0
        self._active_turn_task: asyncio.Task[Any] | None = None
        self._conversation_expires_at: float = 0.0
        self._last_spoken_text: str = ""
        self._last_spoken_until: float = 0.0
        self._bare_wake_at: float = 0.0
        self._utterances_in_flight = 0
        self._listen_epoch = 0
        self._due_reminders: collections.deque[str] = collections.deque()
        self._announced_reminders: set[str] = set()
        self._voice_problem: str | None = None
        self._mic_check_sec = 5.0
        self._reminder_check_sec = 3.0
        self._pending_antigravity_reports: collections.deque[AntigravityReportRequest] = collections.deque()
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._mcp_ready = False
        self._telegram_ready = False

        self._audio_queue: queue.Queue[np.ndarray | None] = queue.Queue(maxsize=64)
        self._audio_worker: threading.Thread | None = None
        self._stop_audio_worker = threading.Event()

    async def startup(self) -> None:
        """Initialize orchestrator subsystems on FastAPI startup."""
        backend_logger = logging.getLogger("backend")
        if not backend_logger.handlers:
            handler = logging.StreamHandler()
            handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
            backend_logger.addHandler(handler)
        backend_logger.setLevel(getattr(logging, self.settings.LOG_LEVEL, logging.INFO))

        self._loop = asyncio.get_running_loop()
        self.state_machine.subscribe(self._on_state_envelope)

        for warning in self.settings.validate_startup_paths():
            logger.warning(warning)

        # Initialize optional Phase 2 MCP pool & Telegram bridge if implemented
        active_mcp: Any = None
        if self.mcp_pool is not None:
            active_mcp = self.mcp_pool
            self._mcp_ready = True
        else:
            try:
                pool = MCPClientPool(
                    settings=self.settings,
                    safety_gate=self.safety_gate,
                    state_machine=self.state_machine,
                )
                await pool.initialize()
                self.mcp_pool = pool
                active_mcp = pool
                self._mcp_ready = True
            except NotImplementedError:
                logger.info("MCPClientPool not implemented yet; running in Phase 1 standalone mode.")
            except Exception as exc:  # noqa: BLE001
                logger.warning("MCPClientPool initialization failed: %s", exc)

        # Voice is optional: without a microphone or speech model, JARVIS still answers typed and Telegram requests
        if self._stt_override is None and self.enable_gpu_stt:
            try:
                self.stt = await asyncio.to_thread(BilingualWhisperSTT, self.settings, local_files_only=True)
            except Exception as exc:  # noqa: BLE001
                logger.error("Speech recognition failed to load; continuing without voice input: %s", exc)
                self._voice_problem = (
                    "Speech recognition couldn't load, so JARVIS can't hear you. Typing still works. "
                    "Run scripts/doctor.py to see why."
                )

        if self.router is None:
            self.router = HybridBrainRouter(
                settings=self.settings,
                mcp_manager=active_mcp,
                safety_gate=self.safety_gate,
                memory=self.memory,
                fact_store=self.fact_store,
                emit_session_updates=True,
            )

        if self.settings.telegram_enabled:
            if self.telegram_bridge is not None:
                self._telegram_ready = True
            else:
                try:
                    tg = TelegramBridge(
                        settings=self.settings,
                        router=self.router,
                        stt=self.stt,
                        safety_gate=self.safety_gate,
                        ws_broadcast_fn=self.emit_ws_event,
                        state_machine=self.state_machine,
                        turn_lock=self._turn_lock,
                    )
                    await tg.start()
                    self.telegram_bridge = tg
                    self._telegram_ready = True
                except NotImplementedError:
                    logger.info("TelegramBridge not implemented yet; skipping.")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("TelegramBridge startup failed: %s", exc)

        if self.enable_vram_monitor:
            self.vram_guard.start(self.emit_ws_event, interval_sec=3.0)

        if self.enable_audio and self.stt is not None:
            try:
                await self._start_audio_pipeline()
            except Exception as exc:  # noqa: BLE001
                logger.error("Voice input could not start; continuing without it: %s", exc)
                self._voice_problem = (
                    "No microphone found. Plug one in and JARVIS will pick it up. Typing still works."
                    if self.wake_engine is not None
                    else "Wake word detection couldn't load, so JARVIS can't hear you. Typing still works."
                )
            self._spawn_task(self._watch_microphone())

        if self.settings.TTS_PRIMARY_PROVIDER == "kokoro" or self.settings.TTS_FALLBACK_PROVIDER == "kokoro":
            self._spawn_task(self._prewarm_kokoro())

        if self._mcp_ready:
            self._spawn_task(self._watch_reminders())
            self._spawn_task(self._watch_web_monitors())

    async def _prewarm_kokoro(self) -> None:
        try:
            kokoro = await self.tts._get_kokoro()
            async for _ in kokoro.create_stream(
                "Ready.",
                voice=self.settings.KOKORO_VOICE,
                speed=1.0,
                lang="en-gb",
            ):
                break
            logger.info("Kokoro-82M TTS pre-warmed (%s).", self.settings.KOKORO_VOICE)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Kokoro pre-warm skipped: %s", exc)

    async def shutdown(self) -> None:
        """Gracefully stop background tasks, audio capture, VRAM guard, and bridges."""
        self.tts.cancel()
        self._stop_audio_worker.set()
        for request_id in list(self.safety_gate.pending_confirmations):
            self.safety_gate.resolve(request_id, False)  # a request still waiting would hold up the exit
        with contextlib.suppress(queue.Full):
            self._audio_queue.put_nowait(None)

        if self.mic_stream is not None:
            self.mic_stream.stop()
        if self._audio_worker is not None and self._audio_worker.is_alive():
            self._audio_worker.join(timeout=2.0)

        for task in list(self._background_tasks):
            task.cancel()
        if self._background_tasks:
            await asyncio.gather(*self._background_tasks, return_exceptions=True)

        await self.vram_guard.stop()

        if self._mcp_ready and self.mcp_pool is not None:
            with contextlib.suppress(Exception):
                await self.mcp_pool.close()
        if self._telegram_ready and self.telegram_bridge is not None:
            with contextlib.suppress(Exception):
                await self.telegram_bridge.stop()

        self.state_machine.unsubscribe(self._on_state_envelope)
        with contextlib.suppress(Exception):
            self.fact_store.close()

    async def _start_audio_pipeline(self) -> None:
        if self._loop is None:
            return
        if self.wake_engine is None:
            self.wake_engine = await asyncio.to_thread(
                WakeWordAndVADEngine,
                self.settings,
                self.handle_wake_detected,
                self.handle_utterance_ready,
                self._loop,
                wake_on_vad=True,
                on_wake_timeout=self.handle_wake_timeout,
            )

        self._stop_audio_worker.clear()
        self._audio_worker = threading.Thread(
            target=self._audio_worker_loop,
            name="jarvis-wake-vad",
            daemon=True,
        )
        self._audio_worker.start()

        if self.mic_stream is None:
            self.mic_stream = MicStream(
                settings=self.settings,
                on_audio_chunk=self._enqueue_audio_chunk,
            )
        self.mic_stream.start()

    def _enqueue_audio_chunk(self, chunk: np.ndarray) -> None:
        try:
            self._audio_queue.put_nowait(chunk)
        except queue.Full:
            with contextlib.suppress(queue.Empty):
                self._audio_queue.get_nowait()
            with contextlib.suppress(queue.Full):
                self._audio_queue.put_nowait(chunk)

    def _audio_worker_loop(self) -> None:
        while not self._stop_audio_worker.is_set():
            try:
                chunk = self._audio_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if chunk is None or self.wake_engine is None:
                continue
            try:
                self.wake_engine.process_pcm16_chunk(chunk)
            except Exception as exc:  # noqa: BLE001
                logger.warning("WakeWordAndVADEngine chunk error: %s", exc)

    async def emit_ws_event(self, event_name: str, payload: dict[str, Any]) -> None:
        """Emit an event through the state machine to all connected HUD subscribers."""
        await self.state_machine.emit_event(event_name, payload)

    async def _set_voice_problem(self, problem: str | None) -> None:
        """Tell the HUD when JARVIS stops or starts being able to hear."""
        if problem == self._voice_problem:
            return
        self._voice_problem = problem
        await self.emit_ws_event(
            EventType.TOOL_STATUS.value,
            {"tool": "microphone", "status": "UNAVAILABLE" if problem else "READY", "voice_problem": problem},
        )

    async def _watch_microphone(self) -> None:
        """Notice an unplugged or missing microphone and pick it up again when it returns."""
        delay = self._mic_check_sec
        while True:
            await asyncio.sleep(delay)
            mic = self.mic_stream
            if self._stop_audio_worker.is_set():
                return
            if mic is None:
                continue
            if getattr(mic, "is_healthy", True):
                delay = self._mic_check_sec
                await self._set_voice_problem(None)
                continue
            if self.state_machine.state == AssistantState.SPEAKING:
                continue  # reopening the audio system would cut him off mid-sentence
            if self._voice_problem is None:
                if self.wake_engine is not None:
                    self.wake_engine.cancel_utterance()
                await self._set_voice_problem(
                    "The microphone stopped working. JARVIS will reconnect as soon as it's back. Typing still works."
                )
            try:
                recovered = await asyncio.to_thread(mic.recover_if_needed)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Microphone recovery error: %s", exc)
                recovered = False
            if recovered:
                logger.info("Microphone is working again.")
                delay = self._mic_check_sec
                await self._set_voice_problem(None)
            else:
                delay = min(self._mic_check_sec * 6, delay * 1.5)

    async def _end_stuck_listening(self, epoch: int) -> None:
        """Leave LISTENING if no speech arrives, for example because the mic is muted or missing."""
        started = time.monotonic()
        longest = _LISTEN_PATIENCE_SEC + float(self.settings.MAX_UTTERANCE_SECONDS)
        while True:
            await asyncio.sleep(0.25)
            if epoch != self._listen_epoch or self.state_machine.state != AssistantState.LISTENING:
                return
            elapsed = time.monotonic() - started
            mic_live = self.mic_stream is not None and not self.mic_stream.muted
            hearing = mic_live and bool(getattr(self.wake_engine, "is_hearing_speech", False))
            if elapsed < _LISTEN_PATIENCE_SEC or (hearing and elapsed < longest) or self._turn_lock.locked():
                continue
            if self.wake_engine is not None:
                self.wake_engine.cancel_utterance()
            await self.state_machine.reset_to_idle("listen_timeout")
            return

    async def _on_state_envelope(self, envelope: StateEventEnvelope) -> None:
        if envelope.event == EventType.STATE_CHANGE and envelope.state == AssistantState.LISTENING:
            self._listen_epoch += 1
            self._spawn_task(self._end_stuck_listening(self._listen_epoch))
        raw_json = envelope.to_json()
        async with self._ws_lock:
            clients = list(self.ws_clients)
        if not clients:
            return

        stale: list[WebSocket] = []
        for ws in clients:
            try:
                await ws.send_text(raw_json)
            except Exception:  # noqa: BLE001
                stale.append(ws)
        if stale:
            async with self._ws_lock:
                for ws in stale:
                    self.ws_clients.discard(ws)

    async def _notify_telegram_confirm(self, payload: dict[str, Any]) -> None:
        if self._telegram_ready and self.telegram_bridge is not None:
            with contextlib.suppress(Exception):
                await self.telegram_bridge.notify_confirmation(payload)

    def _spawn_task(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    async def interrupt_active_turn(self, reason: str = "interrupted") -> int:
        """Cancel any in-flight thinking/tool/speaking turn immediately and advance generation."""
        self._turn_generation += 1
        new_gen = self._turn_generation
        self.tts.cancel()
        if self.wake_engine is not None:
            self.wake_engine.set_speaking(False)

        active = self._active_turn_task
        current = asyncio.current_task()
        if active is not None and active is not current and not active.done():
            logger.info("Interrupting active turn (%s, generation=%d)", reason, new_gen)
            active.cancel()
            with contextlib.suppress(BaseException):
                await asyncio.wait_for(asyncio.gather(active, return_exceptions=True), timeout=0.6)
        self._active_turn_task = None
        return new_gen

    async def handle_wake_detected(self, score: float) -> None:
        """React to wake-word trigger (transition IDLE/SPEAKING/THINKING/EXECUTING_TOOL -> LISTENING)."""
        current_state = self.state_machine.state
        logger.info("Wake word detected (score=%.3f, current_state=%s)", score, current_state.value)
        if current_state in (
            AssistantState.SPEAKING,
            AssistantState.THINKING,
            AssistantState.EXECUTING_TOOL,
        ):
            await self.interrupt_active_turn("wake_barge_in")
            await self.state_machine.transition_to(
                AssistantState.LISTENING,
                {"wake_score": round(score, 3), "barge_in": True},
                force=self.state_machine.state not in (AssistantState.IDLE, AssistantState.SPEAKING, AssistantState.THINKING, AssistantState.EXECUTING_TOOL),
            )
        elif current_state == AssistantState.IDLE:
            await self.state_machine.transition_to(
                AssistantState.LISTENING,
                {"wake_score": round(score, 3)},
            )
        elif current_state == AssistantState.LISTENING and self._turn_lock.locked():
            await self.interrupt_active_turn("wake_barge_in")

        if not self.ws_clients:
            self._spawn_task(self._play_wake_chime())

    async def handle_wake_timeout(self) -> None:
        """Return from LISTENING -> IDLE when a manual/wake chime receives no follow-up speech."""
        if self.state_machine.state == AssistantState.LISTENING and not self._turn_lock.locked():
            await self.state_machine.reset_to_idle("wake_timeout")

    async def _ensure_idle_on_turn_exit(self, my_gen: int) -> None:
        """Guarantee no turn ever leaves the HUD stuck in THINKING/EXECUTING_TOOL."""
        if (
            my_gen == self._turn_generation
            and self.state_machine.state in (
                AssistantState.THINKING,
                AssistantState.EXECUTING_TOOL,
            )
        ):
            await self.state_machine.reset_to_idle("turn_cleanup")

    async def _play_wake_chime(self) -> None:
        try:
            chime = await asyncio.to_thread(self.tts.generate_chime_mp3, "wake")
            await self.tts.play_audio_locally_async(chime, input_format="mp3")
        except Exception:  # noqa: BLE001
            pass

    def _arm_followup_window(self, extra_playback_sec: float = 0.0) -> float:
        """Keep conversation active without requiring 'Jarvis' for CONVERSATION_FOLLOWUP_TIMEOUT_SECONDS."""
        timeout = float(self.settings.CONVERSATION_FOLLOWUP_TIMEOUT_SECONDS)
        if timeout > 0.0:
            self._conversation_expires_at = time.monotonic() + max(0.0, extra_playback_sec) + timeout
        else:
            self._conversation_expires_at = 0.0
        return timeout

    def _disarm_followup_window(self) -> None:
        """Require calling 'Jarvis' again on the next voice utterance."""
        self._conversation_expires_at = 0.0

    def _is_followup_window_active(self, speech_started_at: float | None = None) -> bool:
        """Return True if the user began speaking within the active post-reply silence window."""
        if self._conversation_expires_at <= 0.0:
            return False
        ref_time = speech_started_at if speech_started_at is not None else time.monotonic()
        return ref_time <= self._conversation_expires_at

    def _is_self_echo(self, transcript: str, speech_started_at: float | None = None) -> bool:
        """Guard against laptop speaker playback of JARVIS's own voice triggering a follow-up turn."""
        heard_at = time.monotonic() if speech_started_at is None else speech_started_at
        if not self._last_spoken_text or heard_at > self._last_spoken_until:
            return False
        cand_tokens = re.findall(r"[a-z0-9\u0600-\u06FF]+", transcript.lower())
        if len(cand_tokens) < 3:
            return False
        spoken_tokens = set(re.findall(r"[a-z0-9\u0600-\u06FF]+", self._last_spoken_text.lower()))
        if not spoken_tokens:
            return False
        overlap = sum(1 for tok in cand_tokens if tok in spoken_tokens) / len(cand_tokens)
        return overlap >= 0.65

    def _continues_bare_wake(self, speech_started_at: float) -> bool:
        """Return True for the question that follows a bare "Hey Jarvis" after a pause."""
        return self._bare_wake_at > 0.0 and 0.0 <= speech_started_at - self._bare_wake_at <= _BARE_WAKE_WINDOW_SEC

    async def _listen_for_command(self, wake_started_at: float) -> None:
        """The user only said "Hey Jarvis": keep listening for what they want."""
        # Set before anything awaits, because the question may already be waiting for this turn to end
        self._bare_wake_at = wake_started_at
        self._arm_followup_window()
        if self.state_machine.state != AssistantState.LISTENING:
            await self.state_machine.transition_to(AssistantState.LISTENING, {"wake_keyword": "jarvis"}, force=True)
        if not self.ws_clients:
            self._spawn_task(self._play_wake_chime())
        # Skip this if the question has started or been recorded already, so none of it is thrown away
        already_talking = self._utterances_in_flight > 1 or getattr(self.wake_engine, "is_capturing_utterance", False)
        if self.wake_engine is not None and not already_talking:
            self.wake_engine.trigger_manual_listen()

    async def handle_utterance_ready(self, pcm_int16: np.ndarray) -> None:
        """Transcribe completed speech utterance, support follow-up window & keyword barge-in, and speak reply."""
        self._utterances_in_flight += 1
        try:
            await self._process_utterance(pcm_int16)
        finally:
            self._utterances_in_flight -= 1

    async def _process_utterance(self, pcm_int16: np.ndarray) -> None:
        if self.stt is None:
            raise RuntimeError("BilingualWhisperSTT is not initialized.")

        explicit_wake = getattr(self.wake_engine, "last_utterance_had_explicit_wake", True)
        trigger = getattr(self.wake_engine, "last_utterance_trigger", "manual" if explicit_wake else "vad")
        wake_started = float(getattr(self.wake_engine, "last_utterance_started_at", 0.0) or 0.0)
        if self.wake_engine is not None and hasattr(self.wake_engine, "last_utterance_started_at"):
            self.wake_engine.last_utterance_started_at = 0.0
        if wake_started > 0.0:
            speech_started_at = wake_started
        else:
            utterance_dur = len(pcm_int16) / max(1, int(self.settings.MIC_SAMPLE_RATE))
            speech_started_at = time.monotonic() - min(
                utterance_dur, float(self.settings.MAX_UTTERANCE_SECONDS)
            )
        precomputed_stt: dict[str, Any] | None = None

        # Check whether this utterance interrupts an in-flight THINKING/EXECUTING/SPEAKING turn.
        if self._turn_lock.locked() or self.state_machine.state in (
            AssistantState.THINKING,
            AssistantState.EXECUTING_TOOL,
            AssistantState.SPEAKING,
        ):
            if explicit_wake:
                await self.interrupt_active_turn("explicit_wake_barge_in")
            else:
                async with self._stt_lock:
                    stt_check: dict[str, Any] = await self.stt.transcribe_pcm16_async(pcm_int16)
                precomputed_stt = stt_check
                candidate_text = (stt_check.get("text") or "").strip()
                has_wake, _remainder = extract_command_after_wake(candidate_text)
                if has_wake:
                    logger.info(
                        "Keyword barge-in detected ('Jarvis') during %s: %r",
                        self.state_machine.state.value,
                        candidate_text,
                    )
                    await self.interrupt_active_turn("keyword_barge_in")
                elif not self._continues_bare_wake(speech_started_at):
                    logger.debug("Ignored non-Jarvis speech while busy: %r", candidate_text)
                    return
                # Otherwise "busy" was only us working out that the user had said "Hey Jarvis": this is the question

        my_gen = self._turn_generation
        async with self._turn_lock:
            if my_gen != self._turn_generation:
                return
            self._active_turn_task = asyncio.current_task()
            answered = False
            try:
                if explicit_wake:
                    if self.state_machine.state == AssistantState.LISTENING:
                        await self.state_machine.transition_to(AssistantState.THINKING, {"source": "voice"})
                    elif self.state_machine.state != AssistantState.THINKING:
                        await self.state_machine.transition_to(
                            AssistantState.THINKING, {"source": "voice"}, force=True
                        )
                elif self._is_followup_window_active(speech_started_at) and self.state_machine.state == AssistantState.IDLE:
                    await self.state_machine.transition_to(AssistantState.THINKING, {"source": "voice_followup"})

                if precomputed_stt is not None:
                    stt_meta = precomputed_stt
                else:
                    async with self._stt_lock:
                        stt_meta = await self.stt.transcribe_pcm16_async(pcm_int16)
                logger.info("STT transcript (explicit_wake=%s): %s", explicit_wake, stt_meta)

                if my_gen != self._turn_generation:
                    return

                user_text = (stt_meta.get("text") or "").strip()
                # Too little of "Hey Jarvis" can be left to transcribe, but the wake word itself was heard
                heard_only_name = is_bare_wake(user_text) if user_text else trigger == "wake_word"
                if explicit_wake and heard_only_name:
                    await self._listen_for_command(speech_started_at)
                    return
                if not user_text:
                    if self.state_machine.state != AssistantState.IDLE:
                        await self.state_machine.transition_to(
                            AssistantState.IDLE, {"reason": "empty_transcript"}
                        )
                    return

                if not explicit_wake:
                    has_wake, remainder = extract_command_after_wake(user_text)
                    followup_active = self._is_followup_window_active(speech_started_at) or self._continues_bare_wake(
                        speech_started_at
                    )
                    if has_wake:
                        logger.info("Keyword wake detected ('Jarvis'): %r", user_text)
                        if heard_only_name:
                            await self._listen_for_command(speech_started_at)
                            return
                        user_text = remainder
                        stt_meta = {**stt_meta, "text": user_text}
                    elif followup_active:
                        if self._is_self_echo(user_text, speech_started_at):
                            logger.debug("Ignored speaker echo during follow-up window: %r", user_text)
                            return
                        logger.info("Follow-up conversation utterance accepted without wake word: %r", user_text)
                    else:
                        self._disarm_followup_window()
                        logger.debug("Ignored non-Jarvis speech (follow-up window expired): %r", user_text)
                        return

                    if self.state_machine.state in (AssistantState.IDLE, AssistantState.LISTENING):
                        await self.state_machine.transition_to(AssistantState.THINKING, {"source": "voice"})
                    else:
                        await self.state_machine.transition_to(
                            AssistantState.THINKING, {"source": "voice"}, force=True
                        )

                self._bare_wake_at = 0.0
                await self.state_machine.emit_event(EventType.TRANSCRIPT_FINAL, stt_meta)

                if self.router is None:
                    raise RuntimeError("HybridBrainRouter is not initialized.")

                turn_res = await self.router.process_turn(
                    user_text,
                    stt_meta,
                    source="voice",
                    ws_broadcast_fn=self.emit_ws_event,
                    telegram_notify_fn=self._notify_telegram_confirm,
                    progress_narrate_fn=self._narrate_progress,
                )
                answered = True
                if my_gen != self._turn_generation:
                    return
                await self._speak_response(turn_res["spoken_response"])
            except asyncio.CancelledError:
                logger.info("Active voice turn cancelled due to interruption.")
                raise
            except Exception as exc:  # noqa: BLE001
                logger.exception("Voice turn failed: %s", exc)
                if my_gen == self._turn_generation:
                    await self.state_machine.reset_to_idle(f"voice_error: {exc}")
                    if not answered:
                        await self._speak_failure(exc)
            finally:
                if self._active_turn_task is asyncio.current_task():
                    self._active_turn_task = None
                await self._ensure_idle_on_turn_exit(my_gen)

    async def handle_user_text(self, text: str, *, source: str = "hud_text") -> dict[str, Any]:
        """Process a direct text prompt (from HUD or API) and speak/stream the response."""
        clean = text.strip()
        if not clean:
            return {"spoken_response": "", "hud_canvas": {"mode": "NONE"}}

        if self._turn_lock.locked():
            await self.interrupt_active_turn("text_override")

        my_gen = self._turn_generation
        async with self._turn_lock:
            if my_gen != self._turn_generation:
                return {"spoken_response": "", "hud_canvas": {"mode": "NONE"}}
            self._active_turn_task = asyncio.current_task()
            answered = False
            try:
                if self.state_machine.state == AssistantState.SPEAKING:
                    self.tts.cancel()
                    if self.wake_engine is not None:
                        self.wake_engine.set_speaking(False)
                    await self.state_machine.reset_to_idle("text_override")

                if self.state_machine.state == AssistantState.IDLE:
                    await self.state_machine.transition_to(AssistantState.THINKING, {"source": source})
                else:
                    await self.state_machine.transition_to(
                        AssistantState.THINKING, {"source": source}, force=True
                    )

                stt_meta = {"text": clean, "contains_arabic": contains_arabic_text(clean), "source": source}
                await self.state_machine.emit_event(EventType.TRANSCRIPT_FINAL, stt_meta)

                if self.router is None:
                    raise RuntimeError("HybridBrainRouter is not initialized.")

                self._bare_wake_at = 0.0
                turn_res = await self.router.process_turn(
                    clean,
                    stt_meta,
                    source=source,
                    ws_broadcast_fn=self.emit_ws_event,
                    telegram_notify_fn=self._notify_telegram_confirm,
                    progress_narrate_fn=self._narrate_progress,
                )
                answered = True
                if my_gen != self._turn_generation:
                    return turn_res
                await self._speak_response(turn_res["spoken_response"])
                return turn_res
            except asyncio.CancelledError:
                logger.info("Active text turn cancelled due to interruption.")
                return {"spoken_response": "", "hud_canvas": {"mode": "NONE"}}
            except Exception as exc:  # noqa: BLE001
                logger.exception("Text turn failed: %s", exc)
                if my_gen == self._turn_generation:
                    await self.state_machine.reset_to_idle(f"text_error: {exc}")
                    if not answered:
                        await self._speak_failure(exc)
                raise
            finally:
                if self._active_turn_task is asyncio.current_task():
                    self._active_turn_task = None
                await self._ensure_idle_on_turn_exit(my_gen)

    async def _speak_failure(self, exc: Exception) -> None:
        """Say that a request failed, so someone who isn't looking at the HUD isn't left waiting."""
        try:
            await self._speak_response(explain_failure(exc))
        except Exception as speech_exc:  # noqa: BLE001
            logger.warning("Could not speak the failure message: %s", speech_exc)
            await self.state_machine.reset_to_idle("failure_speech_error")

    async def _narrate_progress(self, cue_text: str) -> None:
        """Speak a brief, interruptible status update mid-turn for major workflows like Antigravity."""
        clean = cue_text.strip()
        if not clean:
            return
        await self.state_machine.transition_to(
            AssistantState.SPEAKING,
            {"text": clean, "spoken_response": clean, "progress_cue": True},
            force=True,
        )
        if self.wake_engine is not None:
            self.wake_engine.set_speaking(True)
        try:
            async with self._ws_lock:
                play_locally = len(self.ws_clients) == 0
            logger.info("Progress narration (%s): %s", "local+ws" if play_locally else "ws", clean)
            await self.tts.stream_to_hud(
                clean,
                self.emit_ws_event,
                play_locally=play_locally,
            )
        finally:
            if self.wake_engine is not None:
                self.wake_engine.set_speaking(False)

        if self.state_machine.state == AssistantState.SPEAKING:
            await self.state_machine.transition_to(
                AssistantState.THINKING, {"progress_cue_done": True}, force=True
            )

    async def _speak_response(self, spoken_text: str) -> None:
        if not spoken_text.strip():
            await self.state_machine.reset_to_idle("empty_speech")
            self._drain_pending_antigravity_reports()
            return

        if self.state_machine.state != AssistantState.SPEAKING:
            await self.state_machine.transition_to(
                AssistantState.SPEAKING,
                {"text": spoken_text, "spoken_response": spoken_text},
                force=self.state_machine.state not in (AssistantState.THINKING, AssistantState.EXECUTING_TOOL),
            )

        if self.wake_engine is not None:
            self.wake_engine.set_speaking(True)

        play_locally = True
        tts_summary: dict[str, Any] = {}
        try:
            async with self._ws_lock:
                play_locally = len(self.ws_clients) == 0
            self._last_spoken_text = spoken_text
            logger.info("Speaking (%s): %s", "local+ws" if play_locally else "ws", spoken_text)
            tts_summary = await self.tts.stream_to_hud(
                spoken_text,
                self.emit_ws_event,
                play_locally=play_locally,
            )
            logger.info("TTS finished: %s", tts_summary)
        finally:
            if self.wake_engine is not None:
                self.wake_engine.set_speaking(False)

        if self.state_machine.state == AssistantState.SPEAKING:
            # The HUD is still playing what was just sent, and until it's done he can hear himself
            est_playback_sec = 0.0
            if not play_locally:
                measured = (tts_summary or {}).get("playback_left_sec")
                est_playback_sec = max(1.0, len(spoken_text.split()) * 0.42) if measured is None else float(measured)
            self._last_spoken_until = time.monotonic() + est_playback_sec + 1.0
            followup_timeout = self._arm_followup_window(extra_playback_sec=est_playback_sec)
            idle_payload: dict[str, Any] = {}
            if followup_timeout > 0.0:
                idle_payload["followup_timeout_sec"] = followup_timeout
            await self.state_machine.transition_to(AssistantState.IDLE, idle_payload or None)
            self._drain_pending_antigravity_reports()

    async def handle_hud_message(self, raw_message: str) -> None:
        """Process inbound JSON commands sent from the HUD over /ws/hud."""
        try:
            msg = json.loads(raw_message)
        except json.JSONDecodeError:
            logger.debug("Ignored invalid JSON over /ws/hud: %r", raw_message)
            return
        if not isinstance(msg, dict):
            logger.debug("Ignored a message over /ws/hud that isn't an object: %r", raw_message)
            return

        action = str(msg.get("action") or msg.get("event") or "").upper()
        payload = msg.get("payload") if isinstance(msg.get("payload"), dict) else msg

        if action == "TRIGGER_LISTEN" and self._voice_problem is not None:
            logger.info("Ignored a request to listen: %s", self._voice_problem)

        elif action == "TRIGGER_LISTEN":
            if self.state_machine.state in (
                AssistantState.SPEAKING,
                AssistantState.THINKING,
                AssistantState.EXECUTING_TOOL,
            ):
                await self.interrupt_active_turn("hud_hotkey_barge_in")
                await self.state_machine.transition_to(
                    AssistantState.LISTENING,
                    {"source": "hud_hotkey", "barge_in": True},
                    force=self.state_machine.state not in (AssistantState.IDLE, AssistantState.SPEAKING, AssistantState.THINKING, AssistantState.EXECUTING_TOOL),
                )
            elif self.state_machine.state == AssistantState.IDLE:
                await self.state_machine.transition_to(AssistantState.LISTENING, {"source": "hud_hotkey"})
            if self.wake_engine is not None:
                self.wake_engine.trigger_manual_listen()

        elif action == "TEXT_PROMPT":
            text = str(payload.get("text", "")).strip()
            if text:
                self._spawn_task(self.handle_user_text(text, source="hud_text"))

        elif action == "CONFIRM_RESPONSE":
            req_id = str(payload.get("request_id", ""))
            approved = bool(payload.get("approved", False))
            self.safety_gate.resolve(req_id, approved)

        elif action == "INTERRUPT_SPEECH":
            self.tts.cancel()
            if self.wake_engine is not None:
                self.wake_engine.set_speaking(False)
            if self.state_machine.state == AssistantState.SPEAKING:
                await self.state_machine.transition_to(AssistantState.IDLE, {"reason": "interrupted"})

        elif action == "TOGGLE_MUTE":
            muted_val = payload.get("muted") if "muted" in payload else None
            new_muted = self.set_mic_muted(muted_val)
            if new_muted:
                self._disarm_followup_window()
                await self.handle_wake_timeout()
            await self.emit_ws_event("TOOL_STATUS", {"tool": "microphone", "muted": new_muted})

        elif action == "TTS_PLAYBACK_ENDED":
            # Browser finished playing TTS out loud: start the exact silence countdown now!
            if self.state_machine.state == AssistantState.IDLE and self._conversation_expires_at > 0.0:
                self._last_spoken_until = time.monotonic() + 0.6
                self._arm_followup_window(extra_playback_sec=0.0)

        elif action == "RESET_MEMORY":
            self.memory.clear()
            await self.emit_ws_event("TOOL_STATUS", {"tool": "memory", "status": "cleared"})

        elif action == "CLOSE_ANTIGRAVITY_SESSION":
            await self.close_antigravity_session()

    def set_mic_muted(self, muted: bool | None = None) -> bool:
        """Toggle or explicitly set microphone mute state."""
        if self.mic_stream is None:
            return False
        now_muted = self.mic_stream.toggle_mute() if muted is None else self.mic_stream.set_muted(bool(muted))
        if now_muted and self.wake_engine is not None:
            self.wake_engine.cancel_utterance()  # don't finish half a sentence after unmuting
        return now_muted

    def _load_active_antigravity_session(self) -> dict[str, Any] | None:
        """Read the persisted temporary Antigravity session JSON if active."""
        session_path = self.settings.ANTIGRAVITY_TASKS_PATH.parent / "antigravity_session.json"
        if not session_path.is_file():
            return None
        try:
            data = json.loads(session_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("active"):
                return data
        except Exception:  # noqa: BLE001
            return None
        return None

    async def handle_antigravity_session_update(
        self,
        session: AntigravitySessionUpdateRequest,
    ) -> dict[str, Any]:
        """Broadcast an Antigravity session/checklist update silently to the HUD (no TTS)."""
        payload = session.model_dump(mode="json")
        await self.emit_ws_event(EventType.ANTIGRAVITY_SESSION.value, payload)
        return {
            "status": "UPDATED",
            "active": session.active,
            "tasks_count": len(session.tasks),
            "ws_clients": len(self.ws_clients),
        }

    async def close_antigravity_session(self) -> dict[str, Any]:
        """Clear temporary Antigravity session & draft files and hide the HUD checklist partition."""
        base_dir = self.settings.ANTIGRAVITY_TASKS_PATH.parent
        with contextlib.suppress(Exception):
            (base_dir / "antigravity_session.json").unlink(missing_ok=True)
        with contextlib.suppress(Exception):
            (base_dir / "antigravity_draft.json").unlink(missing_ok=True)

        closed_payload = AntigravitySessionUpdateRequest(active=False).model_dump(mode="json")
        await self.emit_ws_event(EventType.ANTIGRAVITY_SESSION.value, closed_payload)
        return {"status": "CLOSED", "active": False, "ws_clients": len(self.ws_clients)}

    async def handle_antigravity_report(self, report: AntigravityReportRequest) -> dict[str, Any]:
        """Broadcast an Antigravity task report; update silently unless it is good news (COMPLETED/SUCCESS), which is spoken aloud."""
        payload = report.model_dump(mode="json")
        await self.emit_ws_event(EventType.ANTIGRAVITY_REPORT.value, payload)

        workspace_label = report.workspace or "the project"
        compact_mem_summary = " ".join(report.summary.replace("`", "").replace("*", "").split())[:380]
        self.memory.add_exchange(
            f"Antigravity status update for {workspace_label}.",
            compact_mem_summary,
            source="antigravity",
        )

        is_good_news = report.status.strip().upper() in ("COMPLETED", "SUCCESS")
        spoken_now = False
        queued = False
        if is_good_news:
            if self.state_machine.state == AssistantState.IDLE and not self._turn_lock.locked():
                spoken_now = True
                self._spawn_task(self._speak_antigravity_summary(report))
            else:
                # Never interrupt the user mid-conversation; announce politely once IDLE
                self._pending_antigravity_reports.append(report)
                queued = True

        return {
            "status": "RECEIVED",
            "good_news": is_good_news,
            "spoken": spoken_now,
            "queued": queued,
            "ws_clients": len(self.ws_clients),
        }

    def _drain_pending_antigravity_reports(self) -> None:
        if not self._pending_antigravity_reports:
            return
        if self.state_machine.state != AssistantState.IDLE:
            return
        next_report = self._pending_antigravity_reports.popleft()
        self._spawn_task(self._speak_antigravity_summary(next_report))

    async def _speak_antigravity_summary(self, report: AntigravityReportRequest) -> None:
        my_gen = self._turn_generation
        async with self._turn_lock:
            self._active_turn_task = asyncio.current_task()
            try:
                spoken_text = report.summary
                if self.router is not None and hasattr(self.router, "summarize_antigravity_report"):
                    spoken_text = await self.router.summarize_antigravity_report(
                        report.model_dump(mode="json")
                    )
                await self._speak_response(spoken_text)
            except asyncio.CancelledError:
                logger.info("Antigravity summary announcement interrupted by user.")
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed speaking Antigravity summary: %s", exc)
                await self.state_machine.reset_to_idle("antigravity_speech_error")
            finally:
                if self._active_turn_task is asyncio.current_task():
                    self._active_turn_task = None
                await self._ensure_idle_on_turn_exit(my_gen)

    async def _speak_text_aloud(self, text: str) -> None:
        my_gen = self._turn_generation
        async with self._turn_lock:
            self._active_turn_task = asyncio.current_task()
            try:
                await self._speak_response(text)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed speaking alert text: %s", exc)
                await self.state_machine.reset_to_idle("alert_speech_error")
            finally:
                if self._active_turn_task is asyncio.current_task():
                    self._active_turn_task = None
                await self._ensure_idle_on_turn_exit(my_gen)

    async def _collect_due_reminders(self, reminders_file: Path) -> None:
        """Show newly due reminders in the HUD and queue them to be spoken."""
        items = json.loads(reminders_file.read_text(encoding="utf-8"))
        if not isinstance(items, list):
            return
        now_ts = time.time()
        due_messages: list[str] = []
        changed = False
        for item in items:
            if not isinstance(item, dict) or item.get("triggered"):
                continue
            due_at = float(item.get("due_at") or 0.0)
            msg = str(item.get("message") or "").strip()
            if not msg or due_at <= 0 or now_ts < due_at:
                continue
            item["triggered"] = changed = True
            reminder_key = f"{item.get('id')}|{due_at}|{msg}"
            if reminder_key not in self._announced_reminders:
                self._announced_reminders.add(reminder_key)
                due_messages.append(msg)
        for msg in due_messages:
            self._due_reminders.append(msg)
            await self.emit_ws_event(
                EventType.TOOL_STATUS.value,
                {"tool": "reminder", "status": "TRIGGERED", "message": msg},
            )
        if changed:
            # Swap the file in one step so a reader never sees half of it
            temp_file = reminders_file.with_suffix(".tmp")
            temp_file.write_text(json.dumps(items, indent=2), encoding="utf-8")
            os.replace(temp_file, reminders_file)

    async def _watch_reminders(self) -> None:
        """Poll backend/data/reminders.json and announce due reminders via HUD and TTS."""
        reminders_file = REPO_ROOT / "backend" / "data" / "reminders.json"
        while True:
            await asyncio.sleep(self._reminder_check_sec)
            try:
                if reminders_file.is_file():
                    await self._collect_due_reminders(reminders_file)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("Reminder watcher warning: %s", exc)
            # Anything that came due while he was busy waits here until he's free
            if self._due_reminders and self.state_machine.state == AssistantState.IDLE and not self._turn_lock.locked():
                messages = [msg.rstrip(" .") for msg in self._due_reminders]
                self._due_reminders.clear()
                self._spawn_task(self._speak_text_aloud(f"Sir, a reminder: {'. Also, '.join(messages)}."))

    async def _watch_web_monitors(self) -> None:
        """Periodically check monitored websites & competitors for updates."""
        from backend.brain.research_engine import WebMonitorStore

        while True:
            try:
                await asyncio.sleep(60.0)
                store = WebMonitorStore()
                try:
                    results = await store.check_due_monitors()
                finally:
                    store.close()
                for item in results:
                    if isinstance(item, dict) and item.get("changed"):
                        await self.emit_ws_event(
                            EventType.TOOL_STATUS.value,
                            {
                                "tool": "web_monitor",
                                "status": "CHANGED",
                                "name": item.get("name"),
                                "url": item.get("url"),
                                "diff_summary": item.get("diff_summary"),
                            },
                        )
                        if (
                            self.telegram_bridge is not None
                            and getattr(self.telegram_bridge, "_app", None) is not None
                            and self.settings.TELEGRAM_ALLOWED_CHAT_ID
                        ):
                            with contextlib.suppress(Exception):
                                await self.telegram_bridge._app.bot.send_message(
                                    chat_id=self.settings.TELEGRAM_ALLOWED_CHAT_ID,
                                    text=f"Monitor Alert ({item.get('name')}):\n{item.get('diff_summary')}\n{item.get('url')}",
                                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("Web monitor watcher warning: %s", exc)


def create_app(orchestrator: JarvisOrchestrator | None = None) -> FastAPI:
    """Create and configure the FastAPI orchestrator application."""
    orch = orchestrator or JarvisOrchestrator()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await orch.startup()
        try:
            yield
        finally:
            await orch.shutdown()

    fastapi_app = FastAPI(
        title="J.A.R.V.I.S. Orchestrator",
        version="1.0.0",
        lifespan=lifespan,
    )
    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "http://localhost:3001",
            "tauri://localhost",
            "http://tauri.localhost",  # the desktop app on Windows
            "https://tauri.localhost",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # A hostile site can point its own domain at 127.0.0.1 to look local, so check the name it used too.
    host = orch.settings.JARVIS_HOST
    if host not in ("0.0.0.0", "::"):
        fastapi_app.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=["127.0.0.1", "localhost", "testserver", host],
        )

    @fastapi_app.middleware("http")
    async def block_other_websites(request: Request, call_next: Any) -> Any:
        """Stop websites open in the user's browser from operating JARVIS (native clients send no Origin)."""
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            cross_site = request.headers.get("sec-fetch-site", "").lower() == "cross-site"
            if not _is_allowed_ws_origin(origin) or (origin is None and cross_site):
                logger.warning("Blocked %s %s from website %s", request.method, request.url.path, origin)
                return JSONResponse({"detail": "This website isn't allowed to control JARVIS."}, status_code=403)
        return await call_next(request)

    fastapi_app.state.orchestrator = orch

    @fastapi_app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "state": orch.state_machine.state.value,
            "ws_clients": len(orch.ws_clients),
        }

    @fastapi_app.get("/api/status")
    async def api_status() -> dict[str, Any]:
        return {
            "state": orch.state_machine.state.value,
            "muted": orch.mic_stream.muted if orch.mic_stream is not None else False,
            "mic_device": orch.mic_stream.active_device if orch.mic_stream is not None else None,
            "mic_samplerate": orch.mic_stream.active_samplerate if orch.mic_stream is not None else None,
            "ws_clients": len(orch.ws_clients),
            "mcp_ready": orch._mcp_ready,
            "telegram_ready": orch._telegram_ready,
            "voice_problem": orch._voice_problem,
            "vram": orch.vram_guard.get_vram_status_mb(),
            "model_status": getattr(orch.router, "last_model_status", None) if orch.router is not None else None,
            "persistent_facts_count": orch.fact_store.fact_count(),
            "config": orch.settings.safe_summary(),
        }

    @fastapi_app.post("/api/mute")
    async def api_mute(body: MuteRequest | None = None) -> dict[str, bool]:
        new_muted = orch.set_mic_muted(body.muted if body is not None else None)
        await orch.emit_ws_event("TOOL_STATUS", {"tool": "microphone", "muted": new_muted})
        return {"muted": new_muted}

    @fastapi_app.post("/api/antigravity/report")
    async def api_antigravity_report(report: AntigravityReportRequest) -> dict[str, Any]:
        return await orch.handle_antigravity_report(report)

    @fastapi_app.post("/api/antigravity/session")
    async def api_antigravity_session(session: AntigravitySessionUpdateRequest) -> dict[str, Any]:
        return await orch.handle_antigravity_session_update(session)

    # The routes below are plain functions on purpose: they read files, databases or the network, and FastAPI
    # runs plain functions in a thread. As "async def" they would freeze JARVIS, voice included, until done.
    @fastapi_app.get("/api/memory")
    def api_get_memory(project: str | None = None) -> dict[str, Any]:
        return {
            "facts": orch.fact_store.get_all_facts(project=project),
            "projects": orch.fact_store.get_projects(),
            "today_summary": orch.fact_store.get_daily_summary(),
            "daily_summaries": orch.fact_store.list_daily_summaries(limit=7),
            "total_turns": orch.fact_store.total_turns_count(),
        }

    @fastapi_app.post("/api/memory/facts")
    def api_upsert_fact(body: dict[str, Any]) -> dict[str, Any]:
        ok = orch.fact_store.upsert_fact(
            key=str(body.get("key") or ""),
            value=str(body.get("value") or ""),
            category=str(body.get("category") or "general"),
            project=str(body.get("project") or "global"),
            compute_embedding=True,
        )
        return {"status": "ok" if ok else "error"}

    @fastapi_app.delete("/api/memory/facts/{fact_key}")
    def api_delete_fact(fact_key: str, project: str | None = None) -> dict[str, Any]:
        deleted = orch.fact_store.delete_fact(fact_key, project)
        return {"status": "ok" if deleted else "not_found", "deleted": deleted}

    @fastapi_app.get("/api/memory/search")
    def api_search_memory(q: str = "", project: str | None = None) -> dict[str, Any]:
        return orch.fact_store.semantic_search(q, project=project, include_conversations=True, limit=10)

    @fastapi_app.post("/api/memory/daily-summary")
    def api_daily_summary(body: dict[str, Any] | None = None) -> dict[str, Any]:
        date_str = str((body or {}).get("date") or "").strip() or None
        return orch.fact_store.generate_daily_summary(date_str=date_str, force_refresh=True)

    @fastapi_app.get("/api/memory/history")
    def api_memory_history(limit: int = 30) -> dict[str, Any]:
        return {"turns": orch.fact_store.get_recent_turns(limit=max(1, min(100, limit)))}

    @fastapi_app.get("/api/agents")
    def api_agents_overview() -> dict[str, Any]:
        from backend.brain.agents import AgentOrchestratorStore
        from backend.brain.research_engine import WebMonitorStore

        ag_store = AgentOrchestratorStore()
        mon_store = WebMonitorStore()
        try:
            return {
                "agents": [
                    {"name": a["name"], "role": a["role"], "builtin": a["builtin"], "tools": a["tools"]}
                    for a in ag_store.list_agents()
                ],
                "tasks": ag_store.list_tasks(limit=25),
                "messages": ag_store.list_messages(limit=30),
                "monitors": mon_store.list_monitors(),
                "monitor_events": mon_store.recent_events(15),
            }
        finally:
            ag_store.close()
            mon_store.close()

    @fastapi_app.post("/api/agents/custom")
    def api_create_custom_agent(body: dict[str, Any]) -> dict[str, Any]:
        from backend.brain.agents import AgentOrchestratorStore

        ag_store = AgentOrchestratorStore()
        try:
            return ag_store.create_custom_agent(
                name=str(body.get("name") or ""),
                role=str(body.get("role") or ""),
                system_prompt=str(body.get("system_prompt") or ""),
                allowed_tools=body.get("allowed_tools") if isinstance(body.get("allowed_tools"), list) else None,
            )
        finally:
            ag_store.close()

    @fastapi_app.post("/api/agents/monitors/check")
    async def api_check_monitors_now() -> dict[str, Any]:
        from backend.brain.research_engine import WebMonitorStore

        mon_store = WebMonitorStore()
        try:
            monitors = mon_store.list_monitors()
            results = [await mon_store.check_monitor(m["id"]) for m in monitors]
            return {"checked": len(results), "results": results}
        finally:
            mon_store.close()

    @fastapi_app.get("/api/files")
    def api_files_browse(path: str = "") -> dict[str, Any]:
        roots = [
            str(Path(r).expanduser().resolve())
            for r in orch.settings.ALLOWLISTED_FOLDERS
            if Path(r).expanduser().is_dir()
        ]
        target = Path(path.strip()).expanduser().resolve() if path.strip() else (Path(roots[0]) if roots else REPO_ROOT)
        if not orch.safety_gate.is_within_allowlisted_folder(target) or not target.is_dir():
            target = Path(roots[0]) if roots else REPO_ROOT
        entries = []
        for item in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:120]:
            if item.name.startswith(".") or item.name in ("node_modules", "__pycache__", ".venv"):
                continue
            try:
                sz = item.stat().st_size if item.is_file() else 0
            except OSError:
                sz = 0
            entries.append({"name": item.name, "path": str(item), "is_dir": item.is_dir(), "size_bytes": sz})
        return {"roots": roots, "current_path": str(target), "entries": entries}

    @fastapi_app.get("/api/files/preview")
    def api_files_preview(path: str) -> dict[str, Any]:
        from backend.brain.knowledge_base import extract_document_data

        target = Path(path.strip()).expanduser().resolve()
        if not orch.safety_gate.is_within_allowlisted_folder(target) or not target.is_file():
            return {"status": "ERROR", "error": "File is outside allowlisted folders or missing."}
        try:
            data = extract_document_data(target)
        except Exception as exc:  # noqa: BLE001
            logger.info("Preview of %s failed: %s", target.name, exc)
            return {"status": "ERROR", "name": target.name, "error": "This file is damaged or password protected."}
        return {
            "status": data.get("status"),
            "name": target.name,
            "preview": str(data.get("text") or "")[:6000],
            "error": data.get("error"),
        }

    @fastapi_app.get("/api/reminders")
    async def api_reminders_list() -> dict[str, Any]:
        reminders_file = REPO_ROOT / "backend" / "data" / "reminders.json"
        items: list[dict[str, Any]] = []
        if reminders_file.is_file():
            with contextlib.suppress(Exception):
                raw = json.loads(reminders_file.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    items = [r for r in raw if isinstance(r, dict)]
        pending = [r for r in items if not r.get("triggered")]
        return {"pending_count": len(pending), "pending": pending[:10]}

    def _query_autostart_enabled() -> bool:
        if os.name != "nt":
            return False
        script = REPO_ROOT / "scripts" / "register_autostart.ps1"
        if not script.is_file():
            return False
        try:
            proc = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script),
                    "-Status",
                ],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return "ENABLED" in (proc.stdout or "").upper()
        except Exception:  # noqa: BLE001
            return False

    @fastapi_app.get("/api/autostart")
    async def api_autostart_status() -> dict[str, Any]:
        enabled = await asyncio.to_thread(_query_autostart_enabled)
        return {"enabled": enabled, "task_name": "JarvisPersonalAssistant"}

    @fastapi_app.post("/api/autostart/toggle")
    async def api_autostart_toggle(body: dict[str, Any] | None = None) -> dict[str, Any]:
        if os.name != "nt":
            return {"status": "ERROR", "enabled": False, "error": "Windows autostart is only supported on Windows."}
        script = REPO_ROOT / "scripts" / "register_autostart.ps1"
        if not script.is_file():
            return {"status": "ERROR", "enabled": False, "error": f"Missing {script}"}
        current = await asyncio.to_thread(_query_autostart_enabled)
        desired = bool(body["enabled"]) if isinstance(body, dict) and "enabled" in body else (not current)
        args = [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
        ]
        if not desired:
            args.append("-Unregister")
        proc = await asyncio.to_thread(
            subprocess.run,
            args,
            capture_output=True,
            text=True,
            timeout=12,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        enabled_now = await asyncio.to_thread(_query_autostart_enabled)
        return {
            "status": "ok" if proc.returncode == 0 else "error",
            "enabled": enabled_now,
            "message": (proc.stdout or proc.stderr or "").strip(),
        }

    @fastapi_app.websocket("/ws/hud")
    async def ws_hud(websocket: WebSocket) -> None:
        origin = websocket.headers.get("origin")
        if not _is_allowed_ws_origin(origin):
            await websocket.close(code=1008)
            return

        await websocket.accept()
        async with orch._ws_lock:
            orch.ws_clients.add(websocket)

        try:
            initial = StateEventEnvelope(
                event=EventType.STATE_CHANGE,
                state=orch.state_machine.state,
                payload={"connected": True},
            )
            await websocket.send_text(initial.to_json())

            if orch.router is not None and getattr(orch.router, "last_model_status", None):
                model_env = StateEventEnvelope(
                    event=EventType.MODEL_STATUS,
                    state=orch.state_machine.state,
                    payload=orch.router.last_model_status,
                )
                await websocket.send_text(model_env.to_json())

            active_session = orch._load_active_antigravity_session()
            if active_session is not None:
                session_env = StateEventEnvelope(
                    event=EventType.ANTIGRAVITY_SESSION,
                    state=orch.state_machine.state,
                    payload=active_session,
                )
                await websocket.send_text(session_env.to_json())

            while True:
                try:
                    raw_msg = await websocket.receive_text()
                except KeyError:
                    continue  # binary data, which the HUD never sends
                try:
                    await orch.handle_hud_message(raw_msg)
                except Exception as exc:  # noqa: BLE001 - one bad message mustn't cost the HUD its connection
                    logger.warning("Could not handle a HUD message: %s", exc)
        except WebSocketDisconnect:
            pass
        finally:
            async with orch._ws_lock:
                orch.ws_clients.discard(websocket)

    return fastapi_app


app = create_app()
