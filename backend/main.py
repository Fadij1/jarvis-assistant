"""FastAPI application entrypoint, orchestrator lifespan manager, and WebSocket HUD hub."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import queue
import re
import threading
import time
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import numpy as np
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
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


class MuteRequest(BaseModel):
    """Optional explicit mute toggle payload for POST /api/mute."""

    muted: bool | None = None


class AntigravityReportRequest(BaseModel):
    """Completion report sent by Google Antigravity IDE upon finishing a delegated task."""

    task_id: str | None = None
    task_title: str | None = None
    workspace: str = ""
    status: str = "COMPLETED"
    summary: str
    changed_files: list[str] = Field(default_factory=list)
    steps_completed: list[str] = Field(default_factory=list)
    model_used: str | None = None
    run_command: str | None = None
    result_url: str | None = None
    output_preview: str | None = None
    next_steps: str | None = None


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
                    tg = TelegramBridge(
                        settings=self.settings,
                        router=self.router,
                        stt=self.stt,
                        safety_gate=self.safety_gate,
                        ws_broadcast_fn=self.emit_ws_event,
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

        if self.enable_audio:
            await self._start_audio_pipeline()

        if self.settings.TTS_PRIMARY_PROVIDER == "kokoro" or self.settings.TTS_FALLBACK_PROVIDER == "kokoro":
            self._spawn_task(self._prewarm_kokoro())

        if self._mcp_ready:
            self._spawn_task(self._watch_antigravity_tasks())
            self._spawn_task(self._watch_reminders())
            self._spawn_task(self._watch_web_monitors())
            self._spawn_task(self._watch_proactive_assistant())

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
                on_listen_timeout=self._handle_listen_timeout,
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

    async def _handle_listen_timeout(self) -> None:
        """Reset HUD state cleanly from LISTENING back to IDLE when manual listen hears silence."""
        if self.state_machine.state == AssistantState.LISTENING and not self._turn_lock.locked():
            await self.state_machine.transition_to(AssistantState.IDLE, {"reason": "listen_timeout"})

    async def _play_wake_chime(self) -> None:
        try:
            chime = await asyncio.to_thread(self.tts.generate_chime_mp3, "wake")
            await self.tts.play_audio_locally_async(chime, input_format="mp3")
        except Exception:  # noqa: BLE001
            pass

    async def handle_utterance_ready(self, pcm_int16: np.ndarray) -> None:
        """Transcribe completed speech utterance, support keyword barge-in during THINKING/SPEAKING, and speak reply."""
        if self.stt is None:
            raise RuntimeError("BilingualWhisperSTT is not initialized.")

        explicit_wake = getattr(self.wake_engine, "last_utterance_had_explicit_wake", True)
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
                    if not has_wake:
                        logger.debug("Ignored non-Jarvis speech: %r", user_text)
                        return
                    logger.info("Keyword wake detected ('Jarvis'): %r", user_text)
                    if not remainder:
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

    async def _speak_response(self, spoken_text: str) -> None:
        if not spoken_text.strip():
            await self.state_machine.reset_to_idle("empty_speech")
            return

        if self.state_machine.state != AssistantState.SPEAKING:
            await self.state_machine.transition_to(
                AssistantState.SPEAKING,
                {"text": spoken_text, "spoken_response": spoken_text},
                force=self.state_machine.state not in (AssistantState.THINKING, AssistantState.EXECUTING_TOOL),
            )

        if self.wake_engine is not None:
            self.wake_engine.set_speaking(True)

        try:
            async with self._ws_lock:
                play_locally = len(self.ws_clients) == 0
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
            await self.state_machine.transition_to(AssistantState.IDLE)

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

        elif action == "CANCEL_LISTEN":
            if self.wake_engine is not None:
                self.wake_engine.cancel_utterance()
            if self.state_machine.state == AssistantState.LISTENING:
                await self.state_machine.transition_to(AssistantState.IDLE, {"reason": "listen_cancelled"})

        elif action == "AUDIO_COMMAND":
            b64_pcm = str(payload.get("pcm16_b64") or "").strip()
            if b64_pcm and self.stt is not None:
                import base64

                try:
                    raw_bytes = base64.b64decode(b64_pcm)
                    pcm = np.frombuffer(raw_bytes, dtype=np.int16).copy()
                    if self.wake_engine is not None:
                        self.wake_engine.cancel_utterance()
                        self.wake_engine.last_utterance_had_explicit_wake = True
                    if pcm.size >= 1600:
                        self._spawn_task(self.handle_utterance_ready(pcm))
                    elif self.state_machine.state == AssistantState.LISTENING:
                        await self.state_machine.transition_to(AssistantState.IDLE, {"reason": "short_audio"})
                except Exception as exc:  # noqa: BLE001
                    logger.warning("AUDIO_COMMAND decode failed: %s", exc)
                    await self.state_machine.reset_to_idle("audio_decode_error")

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
            await self.emit_ws_event("TOOL_STATUS", {"tool": "microphone", "muted": new_muted})

        elif action == "RESET_MEMORY":
            self.memory.clear()
            await self.emit_ws_event("TOOL_STATUS", {"tool": "memory", "status": "cleared"})

    def set_mic_muted(self, muted: bool | None = None) -> bool:
        """Toggle or explicitly set microphone mute state."""
        if self.mic_stream is None:
            return False
        if muted is None:
            return self.mic_stream.toggle_mute()
        return self.mic_stream.set_muted(bool(muted))

    async def handle_antigravity_report(self, report: AntigravityReportRequest) -> dict[str, Any]:
        """Broadcast an Antigravity task report, record it to memory, open result URL if present, and speak it if idle."""
        payload = report.model_dump(mode="json")
        saved_session: dict[str, Any] | None = None
        if report.workspace:
            saved_session = self._mark_workspace_reported(report.workspace)
        await self.emit_ws_event(EventType.ANTIGRAVITY_REPORT.value, payload)
        await self._emit_antigravity_session_completion(report, saved_session)

        if report.result_url and self.enable_audio:
            clean_url = report.result_url.strip()
            if clean_url.startswith(("http://", "https://", "file://")):
                with contextlib.suppress(Exception):
                    webbrowser.open(clean_url, new=2)

        workspace_label = report.workspace or "the project"
        self.memory.add_exchange(
            f"Antigravity IDE status update for {workspace_label}.",
            report.summary,
            source="antigravity",
        )

        spoken_now = False
        if self.state_machine.state == AssistantState.IDLE and not self._turn_lock.locked():
            spoken_now = True
            self._spawn_task(self._speak_antigravity_summary(report.summary))

        return {"status": "RECEIVED", "spoken": spoken_now, "ws_clients": len(self.ws_clients)}

    async def _emit_antigravity_session_completion(
        self,
        report: AntigravityReportRequest,
        saved_session: dict[str, Any] | None,
    ) -> None:
        """Emit a final SESSION_UPDATE completing pending Antigravity build/run/brief steps."""
        session = dict(saved_session) if isinstance(saved_session, dict) else {
            "session_id": report.task_id or "antigravity",
            "app_target": "Antigravity IDE",
            "prompt": report.task_title or "Antigravity IDE build task",
            "workspace": report.workspace or None,
            "backend_used": "ANTIGRAVITY",
            "model_used": report.model_used or "Antigravity IDE Agent",
            "started_at": time.time(),
            "steps": [],
            "show_popup": True,
        }
        steps: list[dict[str, Any]] = [
            s for s in (session.get("steps") or [])
            if isinstance(s, dict) and s.get("id") not in ("ag_build", "ag_run", "ag_brief")
        ]
        now_ts = time.time()
        ag_model = report.model_used or "Antigravity IDE Agent"
        if report.steps_completed:
            for item_text in report.steps_completed[:8]:
                steps.append(
                    {
                        "id": f"ag_sub_{len(steps) + 1}",
                        "index": len(steps) + 1,
                        "title": str(item_text)[:70],
                        "detail": str(item_text),
                        "status": "completed",
                        "model": ag_model,
                        "tool": "antigravity_agent",
                        "timestamp": now_ts,
                    }
                )
        else:
            steps.append(
                {
                    "id": "ag_build",
                    "index": len(steps) + 1,
                    "title": "Antigravity Agent builds & verifies project",
                    "detail": f"Built {len(report.changed_files)} file(s)" if report.changed_files else "Completed build",
                    "status": "completed",
                    "model": ag_model,
                    "tool": "antigravity_agent",
                    "timestamp": now_ts,
                }
            )
        steps.append(
            {
                "id": "ag_run",
                "index": len(steps) + 1,
                "title": "Run project & capture result",
                "detail": (
                    f"Running via {report.run_command} ({report.result_url})"
                    if report.result_url
                    else (report.output_preview or report.run_command or "Executed project cleanly")
                ),
                "status": "completed",
                "model": ag_model,
                "tool": "antigravity_run_project",
                "timestamp": now_ts,
            }
        )
        steps.append(
            {
                "id": "ag_brief",
                "index": len(steps) + 1,
                "title": "Deliver final brief & summary",
                "detail": report.summary,
                "status": "completed",
                "model": session.get("model_used") or ag_model,
                "tool": None,
                "timestamp": now_ts,
            }
        )
        session.update(
            {
                "status": "COMPLETED" if str(report.status).upper() != "ERROR" else "ERROR",
                "what_happened": report.summary,
                "what_is_next": report.next_steps or "Complete — Project built, executed & briefed",
                "steps": steps,
                "changed_files": list(report.changed_files or session.get("changed_files") or []),
                "result_url": report.result_url or session.get("result_url"),
                "output_preview": report.output_preview or session.get("output_preview"),
                "show_popup": True,
            }
        )
        await self.emit_ws_event(EventType.SESSION_UPDATE.value, session)

    def _mark_workspace_reported(self, workspace_path: str) -> dict[str, Any] | None:
        watched_file = REPO_ROOT / "backend" / "data" / "watched_tasks.json"
        if not watched_file.is_file():
            return None
        try:
            target_norm = str(Path(workspace_path).expanduser().resolve())
            entries = json.loads(watched_file.read_text(encoding="utf-8"))
            if not isinstance(entries, list):
                return None
            matched_session: dict[str, Any] | None = None
            changed = False
            for item in entries:
                if isinstance(item, dict) and item.get("workspace") == target_norm:
                    if isinstance(item.get("session_payload"), dict):
                        matched_session = item["session_payload"]
                    if not item.get("reported"):
                        item["reported"] = True
                        changed = True
            if changed:
                watched_file.write_text(json.dumps(entries, indent=2), encoding="utf-8")
            return matched_session
        except Exception:  # noqa: BLE001
            return None

    async def _watch_antigravity_tasks(self) -> None:
        """Poll dispatched Antigravity workspaces for live file changes and `.jarvis_summary.json`."""
        watched_file = REPO_ROOT / "backend" / "data" / "watched_tasks.json"
        last_seen_files: dict[str, list[str]] = {}
        while True:
            await asyncio.sleep(2.5)
            if not watched_file.is_file():
                continue
            try:
                entries = json.loads(watched_file.read_text(encoding="utf-8"))
                if not isinstance(entries, list):
                    continue
                for item in entries:
                    if not isinstance(item, dict) or item.get("reported"):
                        continue
                    ws_raw = str(item.get("workspace") or "").strip()
                    if not ws_raw:
                        continue
                    ws_dir = Path(ws_raw)
                    summary_file = ws_dir / ".jarvis_summary.json"
                    dispatched_at = float(item.get("dispatched_at") or 0.0)
                    if summary_file.is_file() and summary_file.stat().st_mtime >= dispatched_at:
                        raw_summary = json.loads(summary_file.read_text(encoding="utf-8", errors="replace"))
                        if isinstance(raw_summary, dict) and raw_summary.get("summary"):
                            raw_summary.setdefault("workspace", str(ws_dir))
                            raw_summary.setdefault("task_title", item.get("task_title") or ws_dir.name)
                            report = AntigravityReportRequest.model_validate(raw_summary)
                            await self.handle_antigravity_report(report)
                            continue

                    # Live file-creation progress updates while Antigravity builds
                    if ws_dir.is_dir() and isinstance(item.get("session_payload"), dict):
                        cur_files = sorted(
                            p.relative_to(ws_dir).as_posix()
                            for p in ws_dir.rglob("*")
                            if p.is_file()
                            and not any(part.startswith(".") or part in ("node_modules", "__pycache__") for part in p.relative_to(ws_dir).parts)
                        )[:15]
                        if cur_files and cur_files != last_seen_files.get(ws_raw):
                            last_seen_files[ws_raw] = cur_files
                            sess = dict(item["session_payload"])
                            sess["changed_files"] = cur_files
                            sess["what_happened"] = f"Antigravity created/updated {len(cur_files)} file(s): {', '.join(cur_files[:4])}"
                            for step in sess.get("steps") or []:
                                if isinstance(step, dict) and step.get("id") == "ag_build":
                                    step["detail"] = sess["what_happened"]
                            await self.emit_ws_event(EventType.SESSION_UPDATE.value, sess)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("Antigravity task watcher iteration warning: %s", exc)

    async def _watch_reminders(self) -> None:
        """Poll backend/data/reminders.json and announce due reminders via HUD and TTS."""
        reminders_file = REPO_ROOT / "backend" / "data" / "reminders.json"
        while True:
            await asyncio.sleep(3.0)
            if not reminders_file.is_file():
                continue
            try:
                items = json.loads(reminders_file.read_text(encoding="utf-8"))
                if not isinstance(items, list):
                    continue
                now_ts = time.time()
                due_messages: list[str] = []
                changed = False
                for item in items:
                    if not isinstance(item, dict) or item.get("triggered"):
                        continue
                    due_at = float(item.get("due_at") or 0.0)
                    msg = str(item.get("message") or "").strip()
                    if due_at > 0 and now_ts >= due_at and msg:
                        item["triggered"] = True
                        changed = True
                        due_messages.append(msg)
                if changed:
                    reminders_file.write_text(json.dumps(items, indent=2), encoding="utf-8")
                for msg in due_messages:
                    spoken = f"Sir, reminder: {msg}."
                    await self.emit_ws_event(
                        EventType.TOOL_STATUS.value,
                        {"tool": "reminder", "status": "TRIGGERED", "message": msg},
                    )
                    if self.state_machine.state == AssistantState.IDLE and not self._turn_lock.locked():
                        self._spawn_task(self._speak_antigravity_summary(spoken))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("Reminder watcher warning: %s", exc)

    async def _speak_antigravity_summary(self, summary: str) -> None:
        async with self._turn_lock:
            try:
                await self._speak_response(summary)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed speaking Antigravity summary: %s", exc)
                await self.state_machine.reset_to_idle("antigravity_speech_error")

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
                        if self.telegram_bridge is not None and getattr(self.telegram_bridge, "_app", None) is not None and self.settings.TELEGRAM_ALLOWED_CHAT_ID:
                            try:
                                await self.telegram_bridge._app.bot.send_message(
                                    chat_id=self.settings.TELEGRAM_ALLOWED_CHAT_ID,
                                    text=f"Monitor Alert ({item.get('name')}):\n{item.get('diff_summary')}\n{item.get('url')}",
                                )
                            except Exception:  # noqa: BLE001
                                pass
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("Web monitor watcher warning: %s", exc)

    async def _watch_proactive_assistant(self) -> None:
        """Proactively follow up on overdue tasks/deadlines, execute auto-approved routines, and prepare briefings."""
        import datetime as dt
        from backend.brain.planner_engine import ProactivePlannerStore

        last_digest_slot = ""
        while True:
            try:
                await asyncio.sleep(60.0)
                now_dt = dt.datetime.now()
                today_iso = now_dt.date().isoformat()
                hhmm = now_dt.strftime("%H:%M")

                store = ProactivePlannerStore()
                try:
                    # 1. Run previously auto-approved routines when their trigger_time arrives
                    for rtn in store.list_routines():
                        if rtn["auto_approved"] and rtn["last_run_date"] != today_iso and rtn["trigger_time"] == hhmm:
                            store.mark_routine_ran(rtn["id"], today_iso)
                            ntf = store.push_notification(
                                f"Approved Routine: {rtn['name']}",
                                f"Executing approved steps: {', '.join(rtn['steps'][:4])}",
                                category="routine",
                            )
                            await self.emit_ws_event("NOTIFICATION", {**ntf, "unread_count": store.unread_notifications_count()})
                            if self.router is not None and not self._turn_lock.locked():
                                self._spawn_task(self.handle_user_text(f"Execute approved routine '{rtn['name']}': " + "; ".join(rtn["steps"]), source="routine"))

                    # 2. Prepare proactive morning (08:00) & evening (20:00) overdue/deadline checks once per slot
                    slot_key = f"{today_iso}_{'am' if now_dt.hour == 8 else ('pm' if now_dt.hour == 20 else '')}"
                    if now_dt.hour in (8, 20) and last_digest_slot != slot_key:
                        last_digest_slot = slot_key
                        overdue = [
                            t for t in store.list_tasks(status_filter="pending")
                            if t.get("due_date") and t["due_date"] < today_iso
                        ]
                        conflicts = store.detect_conflicts(today_iso)
                        if overdue or conflicts:
                            msg_parts = []
                            if overdue:
                                msg_parts.append(f"{len(overdue)} unfinished overdue task(s)")
                            if conflicts:
                                msg_parts.append(f"{len(conflicts)} calendar conflict(s) today")
                            ntf = store.push_notification(
                                "Proactive Schedule Check",
                                f"Detected {', '.join(msg_parts)}. Open PLANNER or ask JARVIS to reschedule.",
                                category="deadline",
                            )
                            await self.emit_ws_event("NOTIFICATION", {**ntf, "unread_count": store.unread_notifications_count()})
                finally:
                    store.close()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.debug("Proactive watcher warning: %s", exc)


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
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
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

    @fastapi_app.get("/api/memory")
    async def api_get_memory(project: str | None = None) -> dict[str, Any]:
        return {
            "facts": orch.fact_store.get_all_facts(project=project),
            "projects": orch.fact_store.get_projects(),
            "today_summary": orch.fact_store.get_daily_summary(),
            "daily_summaries": orch.fact_store.list_daily_summaries(limit=7),
            "total_turns": orch.fact_store.total_turns_count(),
        }

    @fastapi_app.post("/api/memory/facts")
    async def api_upsert_fact(body: dict[str, Any]) -> dict[str, Any]:
        ok = orch.fact_store.upsert_fact(
            key=str(body.get("key") or ""),
            value=str(body.get("value") or ""),
            category=str(body.get("category") or "general"),
            project=str(body.get("project") or "global"),
            compute_embedding=True,
        )
        return {"status": "ok" if ok else "error"}

    @fastapi_app.delete("/api/memory/facts/{fact_key}")
    async def api_delete_fact(fact_key: str) -> dict[str, Any]:
        deleted = orch.fact_store.delete_fact(fact_key)
        return {"status": "ok" if deleted else "not_found", "deleted": deleted}

    @fastapi_app.get("/api/memory/search")
    async def api_search_memory(q: str = "", project: str | None = None) -> dict[str, Any]:
        return orch.fact_store.semantic_search(q, project=project, include_conversations=True, limit=10)

    @fastapi_app.post("/api/memory/daily-summary")
    async def api_daily_summary(body: dict[str, Any] | None = None) -> dict[str, Any]:
        date_str = str((body or {}).get("date") or "").strip() or None
        return orch.fact_store.generate_daily_summary(date_str=date_str, force_refresh=True)

    @fastapi_app.get("/api/agents")
    async def api_agents_overview() -> dict[str, Any]:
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
    async def api_create_custom_agent(body: dict[str, Any]) -> dict[str, Any]:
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

    @fastapi_app.get("/api/memory/history")
    async def api_memory_history(limit: int = 30) -> dict[str, Any]:
        return {"turns": orch.fact_store.get_recent_turns(limit=max(1, min(100, limit)))}

    @fastapi_app.get("/api/planner")
    async def api_planner_overview(date: str = "") -> dict[str, Any]:
        import datetime as dt
        from backend.brain.planner_engine import ProactivePlannerStore

        target_day = date.strip() or dt.date.today().isoformat()
        store = ProactivePlannerStore()
        try:
            return {
                "date": target_day,
                "events": store.list_events(),
                "tasks": store.list_tasks(),
                "goals": store.list_goals(),
                "routines": store.list_routines(),
                "conflicts": store.detect_conflicts(target_day),
            }
        finally:
            store.close()

    @fastapi_app.post("/api/planner/events")
    async def api_planner_add_event(body: dict[str, Any]) -> dict[str, Any]:
        from backend.brain.planner_engine import ProactivePlannerStore

        store = ProactivePlannerStore()
        try:
            return store.add_event(
                title=str(body.get("title") or ""),
                event_date=str(body.get("event_date") or ""),
                start_time=str(body.get("start_time") or "09:00"),
                end_time=str(body.get("end_time") or ""),
                location=str(body.get("location") or ""),
                attendees=str(body.get("attendees") or ""),
            )
        finally:
            store.close()

    @fastapi_app.post("/api/planner/tasks")
    async def api_planner_add_task(body: dict[str, Any]) -> dict[str, Any]:
        from backend.brain.planner_engine import ProactivePlannerStore

        store = ProactivePlannerStore()
        try:
            return store.add_task(
                title=str(body.get("title") or ""),
                priority=str(body.get("priority") or "medium"),
                due_date=str(body.get("due_date") or ""),
            )
        finally:
            store.close()

    @fastapi_app.patch("/api/planner/tasks/{task_id}")
    async def api_planner_patch_task(task_id: str, body: dict[str, Any]) -> dict[str, Any]:
        from backend.brain.planner_engine import ProactivePlannerStore

        store = ProactivePlannerStore()
        try:
            return store.update_task(
                task_id,
                status=str(body.get("status") or ""),
                priority=str(body.get("priority") or ""),
                due_date=str(body.get("due_date") or ""),
            )
        finally:
            store.close()

    @fastapi_app.post("/api/planner/goals")
    async def api_planner_upsert_goal(body: dict[str, Any]) -> dict[str, Any]:
        from backend.brain.planner_engine import ProactivePlannerStore

        store = ProactivePlannerStore()
        try:
            return store.upsert_goal(
                title=str(body.get("title") or ""),
                target_date=str(body.get("target_date") or ""),
                progress_percent=int(body.get("progress_percent") or 0),
                goal_id=str(body.get("goal_id") or ""),
            )
        finally:
            store.close()

    @fastapi_app.post("/api/planner/reschedule")
    async def api_planner_reschedule(body: dict[str, Any] | None = None) -> dict[str, Any]:
        from backend.brain.planner_engine import ProactivePlannerStore

        store = ProactivePlannerStore()
        try:
            return store.reschedule_unfinished_tasks(reason=str((body or {}).get("reason") or "User triggered reschedule"))
        finally:
            store.close()

    @fastapi_app.get("/api/notifications")
    async def api_notifications_list() -> dict[str, Any]:
        from backend.brain.planner_engine import ProactivePlannerStore

        store = ProactivePlannerStore()
        try:
            return {
                "unread_count": store.unread_notifications_count(),
                "notifications": store.list_notifications(40),
            }
        finally:
            store.close()

    @fastapi_app.post("/api/notifications/read")
    async def api_notifications_mark_read() -> dict[str, Any]:
        from backend.brain.planner_engine import ProactivePlannerStore

        store = ProactivePlannerStore()
        try:
            marked = store.mark_notifications_read()
            return {"marked_read": marked, "unread_count": 0}
        finally:
            store.close()

    @fastapi_app.get("/api/files")
    async def api_files_browse(path: str = "") -> dict[str, Any]:
        roots = [str(Path(r).expanduser().resolve()) for r in orch.settings.ALLOWLISTED_FOLDERS if Path(r).expanduser().is_dir()]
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
    async def api_files_preview(path: str) -> dict[str, Any]:
        from backend.brain.knowledge_base import extract_document_data

        target = Path(path.strip()).expanduser().resolve()
        if not orch.safety_gate.is_within_allowlisted_folder(target) or not target.is_file():
            return {"status": "ERROR", "error": "File is outside allowlisted folders or missing."}
        data = extract_document_data(target)
        return {"status": data.get("status"), "name": target.name, "preview": str(data.get("text") or "")[:6000], "error": data.get("error")}

    @fastapi_app.get("/api/study")
    async def api_study_overview() -> dict[str, Any]:
        from backend.brain.study_engine import StudyAssistantStore

        st = StudyAssistantStore()
        try:
            return {
                "lectures": st.list_lectures(),
                "progress": st.track_progress_and_weak_topics("summary"),
            }
        finally:
            st.close()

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
