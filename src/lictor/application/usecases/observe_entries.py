"""What the red check couldn't tell of the entry points, observed at the run's end (ADR-0029).

A step the red didn't reach (an earlier one failed) says nothing of where it goes in until the
code exists. Once the run has nothing left to implement, the tests of its greens with such a step
run once more, alone, in the impostor's control over HEAD. It only informs: it rejects nothing,
marks nothing and never changes the run's exit. What it couldn't run says nothing, and is no
observation: an environment that had changed, or a service Lictor doesn't start that didn't answer
(ADR-0031), ends the run with 40.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from lictor.application.entry_check import EntryCheck, Observed
from lictor.application.events import new_event
from lictor.application.interface_check import InterfaceCheck, RunBroken
from lictor.application.ports import AuditSink
from lictor.application.run_files import new_step_dir, relative_to_project
from lictor.domain.driver_measures import crowded_record
from lictor.domain.entry_points import EntryOutcome
from lictor.domain.entry_texts import RUN_ENTRIES
from lictor.domain.external_service import ExternalServiceDownError
from lictor.domain.services import check_unanswered, service_uses_record


@dataclass(frozen=True)
class EntriesObserved:
    """How long the observation took, or why it told nothing and is still to be made: the
    environment had changed, or a service Lictor doesn't start didn't answer."""

    duration_ms: int = 0
    unavailable: str | None = None


@dataclass(frozen=True)
class _Asked:
    """An observation: its evidence, the steps still to be told and how long it took."""

    step: Path
    awaited: Mapping[str, Sequence[int]]
    took_ms: int


class ObserveEntries:
    """Observe the greens whose red left a step untold, and tell the journal."""

    def __init__(
        self, check: Callable[[], EntryCheck], audit: AuditSink, project_root: Path
    ) -> None:
        # Built when it is needed: it reads the specification.
        self.check = check
        self.audit = audit
        self.project_root = project_root

    def told(self, run_id: str, head: str) -> bool:
        """Whether this run's journal already has what HEAD showed: a kill fell before the
        checkpoint that keeps it."""
        return any(
            event.type == RUN_ENTRIES and event.data.get("head") == head
            for event in self.audit.event_log.events(run_id=run_id)
        )

    def execute(
        self, run_id: str, head: str, awaited: Mapping[str, Sequence[int]]
    ) -> EntriesObserved:
        """Observe the tests of `awaited`, each with the steps still to be told."""
        began = self.audit.clock.now()
        step = new_step_dir(self.project_root / ".lictor" / "runs" / run_id / "entries")
        check, ids = self.check(), tuple(awaited)
        try:
            ran = check.observe_head(run_id, step, ids)
        except ExternalServiceDownError as silent:
            # No event: `told` would take this HEAD as observed when a resume asks again.
            return EntriesObserved(unavailable=_unanswered(silent))
        if isinstance(ran, RunBroken) and not ran.ran:
            return EntriesObserved(unavailable=ran.reason)
        took = int((self.audit.clock.now() - began).total_seconds() * 1000)
        self._tell(run_id, head, _Asked(step, awaited, took), ran, check.interface)
        return EntriesObserved(took)

    def _tell(
        self,
        run_id: str,
        head: str,
        asked: _Asked,
        ran: Observed | RunBroken,
        interface: InterfaceCheck,
    ) -> None:
        """Write what the run showed; one that told nothing says why, and names no test."""
        problem, outcomes = _shown(ran)
        uses, crowded = interface.service_uses, interface.crowded
        data: dict[str, object] = {
            "head": head,
            "step": relative_to_project(asked.step, self.project_root),
            "scenarios": {sid: outcome.record() for sid, outcome in outcomes.items()},
            "below": [sid for sid, outcome in outcomes.items() if outcome.below],
            "still_unobserved": _still_untold(asked.awaited, outcomes),
            "awaited": {sid: list(steps) for sid, steps in asked.awaited.items()},
            "duration_ms": asked.took_ms,
            "problem": problem or None,
            **({"crowded": crowded_record(crowded)} if crowded else {}),
            **({"services": service_uses_record(uses)} if uses else {}),
        }
        self.audit.event_log.append(new_event(self.audit.clock, RUN_ENTRIES, run_id, data=data))


def _unanswered(silent: ExternalServiceDownError) -> str:
    """The service that kept it from telling anything, as the controls of the run's end say it:
    its log stays in the step's directory."""
    asked = {"la observación de los puntos de entrada": silent.downs[0]}
    return check_unanswered(asked).splitlines()[0].rstrip(".")


def _shown(ran: Observed | RunBroken) -> tuple[str, Mapping[str, EntryOutcome]]:
    """Why the run told nothing, if so, and what it showed of each test otherwise."""
    if isinstance(ran, RunBroken):
        return ran.reason, {}
    return ran.untold, {} if ran.untold else ran.outcomes


def _still_untold(awaited: Iterable[str], outcomes: Mapping[str, EntryOutcome]) -> list[str]:
    return [sid for sid in awaited if sid not in outcomes or outcomes[sid].untold]
