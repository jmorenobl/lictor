"""Quarantine use case for handling scenarios that failed or were conflicted."""

from dataclasses import dataclass
from typing import Literal

from lictor.application.events import new_event
from lictor.application.ports import Clock, EventLog
from lictor.domain.model import ScenarioId

QuarantineReason = Literal[
    "intentos agotados", "spec_conflict", "driver_sospechoso", "driver_declarado", "sin_cambios"
]


@dataclass(frozen=True)
class QuarantineRequest:
    """Request payload for Quarantine use case."""

    scenario_id: str | ScenarioId
    run_id: str
    reason: QuarantineReason
    details: str | None = None
    # Every attempt that reached the acceptance failed as the red did (S69): a fact for the passes.
    same_as_red: bool = False
    # The idle attempts in a row it ended with, and the end of the agent's last answer when the
    # last attempt was idle: shown to the person, never read for a decision (0.36.0).
    idle_attempts: int = 0
    answer: str | None = None


@dataclass(frozen=True)
class QuarantineResult:
    """Result payload for Quarantine use case."""

    scenario_id: str
    reason: QuarantineReason


class Quarantine:
    """Use case to quarantine a scenario, whose attempts never reached the project."""

    def __init__(self, event_log: EventLog, clock: Clock) -> None:
        self.event_log = event_log
        self.clock = clock

    def execute(self, request: QuarantineRequest) -> QuarantineResult:
        """Append CloudEvent and return result."""
        sid_str = str(request.scenario_id)

        event = new_event(
            self.clock,
            "lictor.scenario.quarantined.v1",
            request.run_id,
            scenario_id=sid_str,
            data={
                "reason": request.reason,
                "details": request.details or "",
                "last_error": request.details or "",
                "same_as_red": request.same_as_red,
                **({"idle_attempts": request.idle_attempts} if request.idle_attempts else {}),
                **({"answer": request.answer} if request.answer is not None else {}),
            },
        )
        self.event_log.append(event)

        return QuarantineResult(scenario_id=sid_str, reason=request.reason)
