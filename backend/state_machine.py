"""Deterministic asynchronous state machine and WebSocket event hub for JARVIS."""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import Awaitable, Callable
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class AssistantState(str, Enum):
    """Lifecycle states of the JARVIS orchestrator."""

    IDLE = "IDLE"
    LISTENING = "LISTENING"
    THINKING = "THINKING"
    EXECUTING_TOOL = "EXECUTING_TOOL"
    PRE_EXECUTION_CONFIRM = "PRE_EXECUTION_CONFIRM"
    SPEAKING = "SPEAKING"


class EventType(str, Enum):
    """Standardized server-to-client WebSocket event names."""

    STATE_CHANGE = "STATE_CHANGE"
    TRANSCRIPT_PARTIAL = "TRANSCRIPT_PARTIAL"
    TRANSCRIPT_FINAL = "TRANSCRIPT_FINAL"
    TTS_AUDIO_CHUNK = "TTS_AUDIO_CHUNK"
    TTS_WORD_BOUNDARY = "TTS_WORD_BOUNDARY"
    TTS_STREAM_END = "TTS_STREAM_END"
    VISUAL_CANVAS_UPDATE = "VISUAL_CANVAS_UPDATE"
    CONFIRMATION_REQUIRED = "CONFIRMATION_REQUIRED"
    TOOL_STATUS = "TOOL_STATUS"
    SYSTEM_METRICS = "SYSTEM_METRICS"
    ANTIGRAVITY_REPORT = "ANTIGRAVITY_REPORT"
    ANTIGRAVITY_SESSION = "ANTIGRAVITY_SESSION"
    SESSION_UPDATE = "SESSION_UPDATE"
    MODEL_STATUS = "MODEL_STATUS"


class InvalidStateTransitionError(ValueError):
    """Raised when an invalid orchestrator state transition is requested."""


class StateEventEnvelope(BaseModel):
    """JSON contract emitted over /ws/hud for every state change and streaming event."""

    event: EventType
    state: AssistantState
    timestamp: float = Field(default_factory=time.time)
    payload: dict[str, Any] = Field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize the envelope to a JSON-compatible dictionary."""
        return self.model_dump(mode="json")

    def to_json(self) -> str:
        """Serialize the envelope to a compact JSON string."""
        return self.model_dump_json()


VALID_TRANSITIONS: dict[AssistantState, frozenset[AssistantState]] = {
    AssistantState.IDLE: frozenset({AssistantState.LISTENING, AssistantState.THINKING}),
    AssistantState.LISTENING: frozenset({AssistantState.THINKING, AssistantState.IDLE}),
    AssistantState.THINKING: frozenset(
        {
            AssistantState.LISTENING,
            AssistantState.EXECUTING_TOOL,
            AssistantState.PRE_EXECUTION_CONFIRM,
            AssistantState.SPEAKING,
            AssistantState.IDLE,
        }
    ),
    AssistantState.PRE_EXECUTION_CONFIRM: frozenset(
        {
            AssistantState.EXECUTING_TOOL,
            AssistantState.THINKING,
            AssistantState.IDLE,
        }
    ),
    AssistantState.EXECUTING_TOOL: frozenset(
        {
            AssistantState.LISTENING,
            AssistantState.THINKING,
            AssistantState.PRE_EXECUTION_CONFIRM,
            AssistantState.SPEAKING,
            AssistantState.IDLE,
        }
    ),
    AssistantState.SPEAKING: frozenset({AssistantState.IDLE, AssistantState.LISTENING}),
}

EventListener = Callable[[StateEventEnvelope], Awaitable[None] | None]


class JarvisStateMachine:
    """Thread/task-safe deterministic state machine broadcasting WebSocket envelopes."""

    def __init__(self, initial_state: AssistantState = AssistantState.IDLE) -> None:
        self._state = initial_state
        self._previous_state: AssistantState | None = None
        self._lock = asyncio.Lock()
        self._subscribers: list[EventListener] = []

    @property
    def state(self) -> AssistantState:
        """Current orchestrator state."""
        return self._state

    @property
    def previous_state(self) -> AssistantState | None:
        """Previous orchestrator state before the most recent transition."""
        return self._previous_state

    def subscribe(self, listener: EventListener) -> None:
        """Register an async or sync callback to receive StateEventEnvelope updates."""
        if listener not in self._subscribers:
            self._subscribers.append(listener)

    def unsubscribe(self, listener: EventListener) -> None:
        """Remove a previously registered listener callback."""
        if listener in self._subscribers:
            self._subscribers.remove(listener)

    async def transition_to(
        self,
        new_state: AssistantState,
        payload: dict[str, Any] | None = None,
        *,
        force: bool = False,
    ) -> StateEventEnvelope | None:
        """Validate and perform a state transition, notifying all subscribers.

        Returns None without broadcasting when already in `new_state` and `force=False`.
        """
        async with self._lock:
            if new_state == self._state and not force:
                return None

            allowed = VALID_TRANSITIONS.get(self._state, frozenset())
            if not force and new_state not in allowed:
                raise InvalidStateTransitionError(
                    f"Illegal state transition: {self._state.value} -> {new_state.value}"
                )

            prev = self._state
            self._previous_state = prev
            self._state = new_state

            envelope_payload = {"previous_state": prev.value, **(payload or {})}
            envelope = StateEventEnvelope(
                event=EventType.STATE_CHANGE,
                state=new_state,
                payload=envelope_payload,
            )
            listeners = list(self._subscribers)

        await self._broadcast(envelope, listeners)
        return envelope

    async def emit_event(
        self,
        event_type: EventType | str,
        payload: dict[str, Any] | None = None,
    ) -> StateEventEnvelope:
        """Broadcast a non-transition event stamped with the current state."""
        resolved_type = event_type if isinstance(event_type, EventType) else EventType(event_type)
        async with self._lock:
            envelope = StateEventEnvelope(
                event=resolved_type,
                state=self._state,
                payload=dict(payload or {}),
            )
            listeners = list(self._subscribers)

        await self._broadcast(envelope, listeners)
        return envelope

    async def reset_to_idle(self, reason: str = "reset") -> StateEventEnvelope | None:
        """Safely recover from any active state back to IDLE."""
        return await self.transition_to(
            AssistantState.IDLE,
            payload={"reason": reason},
            force=True,
        )

    async def _broadcast(
        self,
        envelope: StateEventEnvelope,
        listeners: list[EventListener],
    ) -> None:
        """Deliver an envelope to each listener while isolating individual failures."""
        for listener in listeners:
            try:
                result = listener(envelope)
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:  # noqa: BLE001
                logger.warning("StateMachine subscriber %r failed: %s", listener, exc)
