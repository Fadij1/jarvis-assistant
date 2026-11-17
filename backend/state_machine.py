"""Deterministic asynchronous state machine for JARVIS.

Planned States:
- IDLE
- LISTENING
- THINKING
- EXECUTING_TOOL
- PRE_EXECUTION_CONFIRM
- SPEAKING

TODO: Implement AssistantState enum, StateMachine transitions, and WebSocket event envelope broadcasting.
"""

from enum import Enum


class AssistantState(str, Enum):
    """Lifecycle states of the JARVIS orchestrator."""

    IDLE = "IDLE"
    LISTENING = "LISTENING"
    THINKING = "THINKING"
    EXECUTING_TOOL = "EXECUTING_TOOL"
    PRE_EXECUTION_CONFIRM = "PRE_EXECUTION_CONFIRM"
    SPEAKING = "SPEAKING"


class JarvisStateMachine:
    """Manages state transitions and broadcasts WebSocket event envelopes."""

    def __init__(self) -> None:
        self.state = AssistantState.IDLE

    async def transition_to(self, new_state: AssistantState, payload: dict | None = None) -> None:
        """Transition to a new state and notify subscribers."""
        raise NotImplementedError("TODO: Implement state transitions in backend/state_machine.py")
