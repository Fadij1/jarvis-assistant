"""FastAPI application entrypoint, orchestrator lifespan manager, and WebSocket HUD hub."""

from __future__ import annotations

import asyncio
import collections
import contextlib
import json
import logging
import queue
import re
import threading
import time
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlparse

import numpy as np
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from backend.audio.mic_stream import MicStream
from backend.audio.stt_whisper import BilingualWhisperSTT, contains_arabic_text
from backend.audio.tts_engine import JarvisTTSEngine
from backend.audio.wake_word import WakeWordAndVADEngine
from backend.brain.memory import ConversationMemory, PersistentMemoryStore
from backend.brain.router import HybridBrainRouter
from backend.brain.safety_gate import PreExecutionSafetyGate
from backend.brain.vram_guard import VRAMGuard
from backend.bridges.telegram_bot import TelegramBridge
from backend.config import Settings, get_settings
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

        if self._stt_override is None and self.enable_gpu_stt:
            self.stt = await asyncio.to_thread(BilingualWhisperSTT, self.settings, local_files_only=True)

        if self.router is None:
            self.router = HybridBrainRouter(
                settings=self.settings,
                mcp_manager=active_mcp,
                safety_gate=self.safety_gate,
                memory=self.memory,
                fact_store=self.fact_store,
            )

        if self.settings.telegram_enabled:
            if self.telegram_bridge is not None:
                self._telegram_ready = True
            else:
                try:
                    tg = TelegramBridge()
                    await tg.start()
                    self.telegram_bridge = tg
                    self._telegram_ready = True
                except NotImplementedError:
                    logger.info("TelegramBridge not implemented yet; skipping.")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("TelegramBridge startup failed: %s", exc)

        if self.enable_vram_monitor:
            self.vram_guard.start(self.emit_ws_event, interval_sec=3.0)

        if self.enable_audio:
            await self._start_audio_pipeline()

        if self.settings.TTS_PRIMARY_PROVIDER == "kokoro" or self.settings.TTS_FALLBACK_PROVIDER == "kokoro":
            self._spawn_task(self._prewarm_kokoro())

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

    async def _on_state_envelope(self, envelope: StateEventEnvelope) -> None:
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

    def _is_self_echo(self, transcript: str) -> bool:
        """Guard against laptop speaker playback of JARVIS's own voice triggering a follow-up turn."""
        if not self._last_spoken_text or time.monotonic() > self._last_spoken_until:
            return False
        cand_tokens = re.findall(r"[a-z0-9\u0600-\u06FF]+", transcript.lower())
        if len(cand_tokens) < 3:
            return False
        spoken_tokens = set(re.findall(r"[a-z0-9\u0600-\u06FF]+", self._last_spoken_text.lower()))
        if not spoken_tokens:
            return False
        overlap = sum(1 for tok in cand_tokens if tok in spoken_tokens) / len(cand_tokens)
        return overlap >= 0.65

    async def handle_utterance_ready(self, pcm_int16: np.ndarray) -> None:
        """Transcribe completed speech utterance, support follow-up window & keyword barge-in, and speak reply."""
        if self.stt is None:
            raise RuntimeError("BilingualWhisperSTT is not initialized.")

        explicit_wake = getattr(self.wake_engine, "last_utterance_had_explicit_wake", True)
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
                if not has_wake:
                    logger.debug("Ignored non-Jarvis speech while busy: %r", candidate_text)
                    return
                logger.info("Keyword barge-in detected ('Jarvis') during %s: %r", self.state_machine.state.value, candidate_text)
                await self.interrupt_active_turn("keyword_barge_in")

        my_gen = self._turn_generation
        async with self._turn_lock:
            if my_gen != self._turn_generation:
                return
            self._active_turn_task = asyncio.current_task()
            try:
                if explicit_wake:
                    if self.state_machine.state == AssistantState.LISTENING:
                        await self.state_machine.transition_to(AssistantState.THINKING, {"source": "voice"})
                    elif self.state_machine.state != AssistantState.THINKING:
                        await self.state_machine.transition_to(
                            AssistantState.THINKING, {"source": "voice"}, force=True
                        )

                if precomputed_stt is not None:
                    stt_meta = precomputed_stt
                else:
                    async with self._stt_lock:
                        stt_meta = await self.stt.transcribe_pcm16_async(pcm_int16)
                logger.info("STT transcript (explicit_wake=%s): %s", explicit_wake, stt_meta)

                if my_gen != self._turn_generation:
                    return

                user_text = (stt_meta.get("text") or "").strip()
                if not user_text:
                    if self.state_machine.state != AssistantState.IDLE:
                        await self.state_machine.transition_to(
                            AssistantState.IDLE, {"reason": "empty_transcript"}
                        )
                    return

                if not explicit_wake:
                    has_wake, remainder = extract_command_after_wake(user_text)
                    followup_active = self._is_followup_window_active(speech_started_at)
                    if has_wake:
                        logger.info("Keyword wake detected ('Jarvis'): %r", user_text)
                        if not remainder:
                            self._arm_followup_window()
                            if self.state_machine.state == AssistantState.IDLE:
                                await self.state_machine.transition_to(
                                    AssistantState.LISTENING, {"wake_keyword": "jarvis"}
                                )
                            else:
                                await self.state_machine.transition_to(
                                    AssistantState.LISTENING, {"wake_keyword": "jarvis", "barge_in": True}, force=True
                                )
                            if not self.ws_clients:
                                self._spawn_task(self._play_wake_chime())
                            if self.wake_engine is not None:
                                self.wake_engine.trigger_manual_listen()
                            return
                        user_text = remainder
                        stt_meta = {**stt_meta, "text": user_text}
                    elif followup_active:
                        if self._is_self_echo(user_text):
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
            finally:
                if self._active_turn_task is asyncio.current_task():
                    self._active_turn_task = None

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

                turn_res = await self.router.process_turn(
                    clean,
                    stt_meta,
                    source=source,
                    ws_broadcast_fn=self.emit_ws_event,
                    telegram_notify_fn=self._notify_telegram_confirm,
                    progress_narrate_fn=self._narrate_progress,
                )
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
                raise
            finally:
                if self._active_turn_task is asyncio.current_task():
                    self._active_turn_task = None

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
            est_playback_sec = (
                0.0
                if play_locally
                else min(20.0, max(1.0, len(spoken_text.split()) * 0.42))
            )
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

        action = str(msg.get("action") or msg.get("event") or "").upper()
        payload = msg.get("payload") if isinstance(msg.get("payload"), dict) else msg

        if action == "TRIGGER_LISTEN":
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
        if muted is None:
            return self.mic_stream.toggle_mute()
        return self.mic_stream.set_muted(bool(muted))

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
            "vram": orch.vram_guard.get_vram_status_mb(),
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

            active_session = orch._load_active_antigravity_session()
            if active_session is not None:
                session_env = StateEventEnvelope(
                    event=EventType.ANTIGRAVITY_SESSION,
                    state=orch.state_machine.state,
                    payload=active_session,
                )
                await websocket.send_text(session_env.to_json())

            while True:
                raw_msg = await websocket.receive_text()
                await orch.handle_hud_message(raw_msg)
        except WebSocketDisconnect:
            pass
        finally:
            async with orch._ws_lock:
                orch.ws_clients.discard(websocket)

    return fastapi_app


app = create_app()
