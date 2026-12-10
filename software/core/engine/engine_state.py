from __future__ import annotations

from enum import Enum


class EngineState(Enum):
    OPEN = "open"
    RUNNING = "running"
    STOPPING = "stopping"
    CLOSED = "closed"


ALLOWED_ENGINE_STATE_TRANSITIONS: dict[EngineState, frozenset[EngineState]] = {
    EngineState.OPEN: frozenset({EngineState.RUNNING, EngineState.STOPPING, EngineState.CLOSED}),
    EngineState.RUNNING: frozenset({EngineState.OPEN, EngineState.STOPPING, EngineState.CLOSED}),
    EngineState.STOPPING: frozenset({EngineState.CLOSED}),
    EngineState.CLOSED: frozenset(),
}


def validate_engine_state_transition(current: EngineState, target: EngineState) -> EngineState:
    if target is current:
        return target
    allowed = ALLOWED_ENGINE_STATE_TRANSITIONS[current]
    if target not in allowed:
        raise RuntimeError(f"非法的 AsyncRuntimeEngine 状态跃迁：{current.value} -> {target.value}")
    return target


__all__ = [
    "ALLOWED_ENGINE_STATE_TRANSITIONS",
    "EngineState",
    "validate_engine_state_transition",
]
