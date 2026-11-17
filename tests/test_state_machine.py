"""Unit tests for backend.state_machine.JarvisStateMachine and event envelopes."""

from __future__ import annotations

import json

import pytest

from backend.state_machine import (
    AssistantState,
    EventType,
    InvalidStateTransitionError,
    JarvisStateMachine,
    StateEventEnvelope,
)


@pytest.mark.asyncio
async def test_voice_and_tool_approval_lifecycle() -> None:
    sm = JarvisStateMachine()
    events: list[StateEventEnvelope] = []
    sm.subscribe(events.append)

    assert sm.state == AssistantState.IDLE

    env1 = await sm.transition_to(AssistantState.LISTENING, {"source": "wake_word"})
    assert env1 is not None
    assert env1.event == EventType.STATE_CHANGE
    assert env1.state == AssistantState.LISTENING
    assert env1.payload["previous_state"] == "IDLE"

    await sm.transition_to(AssistantState.THINKING)
    await sm.transition_to(AssistantState.PRE_EXECUTION_CONFIRM, {"tool": "send_email"})
    await sm.transition_to(AssistantState.EXECUTING_TOOL)
    await sm.transition_to(AssistantState.SPEAKING)
    await sm.transition_to(AssistantState.IDLE)

    assert sm.state == AssistantState.IDLE
    assert [e.state for e in events] == [
        AssistantState.LISTENING,
        AssistantState.THINKING,
        AssistantState.PRE_EXECUTION_CONFIRM,
        AssistantState.EXECUTING_TOOL,
        AssistantState.SPEAKING,
        AssistantState.IDLE,
    ]


@pytest.mark.asyncio
async def test_direct_text_prompt_and_barge_in_transitions() -> None:
    sm = JarvisStateMachine()
    await sm.transition_to(AssistantState.THINKING, {"source": "hud_text"})
    await sm.transition_to(AssistantState.SPEAKING)
    # Barge-in directly from SPEAKING -> LISTENING
    env = await sm.transition_to(AssistantState.LISTENING, {"reason": "barge_in"})
    assert env is not None
    assert sm.state == AssistantState.LISTENING
    assert sm.previous_state == AssistantState.SPEAKING


@pytest.mark.asyncio
async def test_invalid_transition_and_noop_same_state() -> None:
    sm = JarvisStateMachine()
    # Same-state transition is a no-op
    assert await sm.transition_to(AssistantState.IDLE) is None

    with pytest.raises(InvalidStateTransitionError):
        await sm.transition_to(AssistantState.SPEAKING)

    assert sm.state == AssistantState.IDLE


@pytest.mark.asyncio
async def test_emit_event_json_contract_and_subscriber_isolation() -> None:
    sm = JarvisStateMachine()
    received: list[dict] = []

    def broken_listener(_env: StateEventEnvelope) -> None:
        raise RuntimeError("disconnected websocket")

    async def healthy_listener(env: StateEventEnvelope) -> None:
        received.append(json.loads(env.to_json()))

    sm.subscribe(broken_listener)
    sm.subscribe(healthy_listener)

    await sm.transition_to(AssistantState.THINKING)
    await sm.emit_event(EventType.TRANSCRIPT_FINAL, {"text": "Hello Jarvis", "contains_arabic": False})

    assert len(received) == 2
    transcript_msg = received[1]
    assert set(transcript_msg.keys()) == {"event", "state", "timestamp", "payload"}
    assert transcript_msg["event"] == "TRANSCRIPT_FINAL"
    assert transcript_msg["state"] == "THINKING"
    assert transcript_msg["payload"]["text"] == "Hello Jarvis"

    # Recovery from any state back to IDLE
    await sm.reset_to_idle("watchdog")
    assert sm.state == AssistantState.IDLE
