"""What the red check couldn't tell of the entry points, observed at the run's end (ADR-0029).

A step the red didn't reach (an earlier one failed) says nothing of where it goes in until the
code exists. Once the run has nothing left to implement, the tests of its greens with such a step
run once more, alone, in the impostor's control over HEAD. It only informs: it rejects nothing,
marks nothing and never changes the run's exit.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from lictor.application.entry_check import EntryCheck
from lictor.application.events import new_event
from lictor.application.interface_check import RunBroken
from lictor.application.ports import AuditSink
from lictor.application.run_files import new_step_dir, relative_to_project
from lictor.domain.driver_measures import crowded_record
from lictor.domain.entry_points import EntryOutcome
from lictor.domain.entry_texts import RUN_ENTRIES
from lictor.domain.services import service_uses_record


@dataclass(frozen=True)
class EntriesObserved:
    """How long the observation took, or why it never ran: the environment had changed."""

    duration_ms: int = 0
    unavailable: str | None = None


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
        ran = check.observe_head(run_id, step, ids)
        if isinstance(ran, RunBroken) and not ran.ran:
            return EntriesObserved(unavailable=ran.reason)
        took = int((self.audit.clock.now() - began).total_seconds() * 1000)
        problem = ran.reason if isinstance(ran, RunBroken) else ran.untold
        outcomes: Mapping[str, EntryOutcome] = (
            {} if isinstance(ran, RunBroken) or problem else ran.outcomes
        )
        uses, crowded = check.interface.service_uses, check.interface.crowded
        data: dict[str, object] = {
            "head": head,
            "step": relative_to_project(step, self.project_root),
            "scenarios": {sid: outcome.record() for sid, outcome in outcomes.items()},
            "below": [sid for sid, outcome in outcomes.items() if outcome.below],
            "still_unobserved": [sid for sid in ids if sid not in outcomes or outcomes[sid].untold],
            "awaited": {sid: list(steps) for sid, steps in awaited.items()},
            "duration_ms": took,
            "problem": problem or None,
            **({"crowded": crowded_record(crowded)} if crowded else {}),
            **({"services": service_uses_record(uses)} if uses else {}),
        }
        self.audit.event_log.append(new_event(self.audit.clock, RUN_ENTRIES, run_id, data=data))
        return EntriesObserved(took)
