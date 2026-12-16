"""What `report.md` tells of the controls of the run's end (ADR-0007, amendment of 0.38.0), and
of the `attempt` controls the run's measure says could move there.

Read from the journal: `run.started` lists the `run` controls (a journal without the field had
none, and says nothing), and each `run.verified` is one execution of them over a HEAD. After a
kill the node runs again: the last event is the result, and both executions took their time.
"""

from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from lictor.domain.controls import Control
from lictor.domain.progress import duration_text
from lictor.domain.results import (
    RecordedControl,
    RecordedExecuted,
    RecordedJudged,
    RecordedNotExecuted,
    RecordedRead,
    RecordedSkipped,
    recorded_controls,
)
from lictor.domain.run_stage import ControlRuns, stage_suggestions

TITLE = "Controles del final del run"


def failed(recorded: RecordedControl) -> bool:
    """Whether a control's result in a verification is a failure: anything but a pass or a
    skip, a state it changed included."""
    match recorded:
        case RecordedSkipped():
            return False
        case RecordedNotExecuted():
            return True
        case RecordedExecuted(judgement=RecordedJudged() as judged):
            return not judged.passed
        case RecordedExecuted():
            return True
        case RecordedRead() as read:
            return not read.passed
        case _:
            return False


@dataclass
class RunStageReport:
    """What the journal says of the run's end and of each control's executions, gathered event
    by event."""

    listed: list[str] | None = None
    last: Mapping[str, Any] | None = None
    executions: int = 0
    # What the exit left unchecked of them, as `run.finished` says it: None while the run hasn't
    # finished; empty, nothing was left (they passed, failed, or the tree never changed).
    unchecked: list[str] | None = None
    verifications: int = 0
    failures: Counter[str] = field(default_factory=Counter)

    def started(self, data: Mapping[str, object], line: Any) -> None:
        """`run.started`: the `run` controls, each as `line` writes it; none without the field."""
        listed = data.get("run_controls")
        if isinstance(listed, list):
            self.listed = [line(c) for c in listed if isinstance(c, dict)]

    def verified(self, data: Mapping[str, Any]) -> None:
        """One execution of the run's end: the last one is the result."""
        self.last = data
        self.executions += 1

    def finished(self, data: Mapping[str, object]) -> None:
        """`run.finished`: the `run` controls the exit left unchecked over a tree it changed."""
        left = data.get("run_unchecked")
        self.unchecked = [str(cid) for cid in left] if isinstance(left, list) else None

    def verification(self, controls: Mapping[str, RecordedControl]) -> None:
        """A verification of the run (an attempt, a refactor, the consolidation): what failed."""
        self.verifications += 1
        self.failures.update(cid for cid, recorded in controls.items() if failed(recorded))

    def lines(self) -> list[str]:
        """The section: each control as the last execution left it, or why none ran.

        Why none ran is a fact of the exit, never read off its code: a run that ends with
        nothing left unchecked didn't change the tree its start checked, whatever it exits with.
        """
        if self.listed is None:
            return []
        if self.last is None:
            why = (
                "No hizo falta: el run no cambió el árbol que comprobó al empezar."
                if self.unchecked == []
                else "No se ejecutaron: el run paró antes de su final."
            )
            return [*self.listed, f"- *{why}*"]
        reasons = self.last.get("reasons")
        blocked = reasons if isinstance(reasons, Mapping) else {}
        head = str(self.last.get("head") or "")[:12]
        lines = [f"Sobre `{head}`, en `{self.last.get('step', '')}`:"]
        for control_id, recorded in recorded_controls(self.last.get("controls")).items():
            lines.append(_control_line(control_id, recorded, blocked))
        if self.unchecked:
            lines.append(
                "- *El árbol cambió después de esa ejecución: sobre el último HEAD quedan sin "
                "comprobar.*"
            )
        if self.executions > 1:
            lines.append(
                f"- *Se ejecutaron {self.executions} veces sobre el mismo árbol: el run se cortó "
                "antes de guardar la primera. Cuenta la última.*"
            )
        return lines

    def suggestions(
        self,
        controls: Sequence[Control],
        runs: Mapping[str, Sequence[int]],
        waited: Collection[str],
    ) -> list[str]:
        """The `attempt` controls the run's measure says could run at its end."""
        verify_ms = sum(sum(ms) for ms in runs.values())
        measured = [
            ControlRuns(cid, len(ms), sum(ms), self.failures[cid]) for cid, ms in runs.items()
        ]
        found = stage_suggestions(
            controls,
            measured,
            verifications=self.verifications,
            verify_ms=verify_ms,
            waited=waited,
        )
        return [f"- {suggestion.text}" for suggestion in found]


def _control_line(control_id: str, recorded: RecordedControl, blocked: Mapping[str, Any]) -> str:
    if control_id in blocked:
        return f"- **{control_id}**: falla, {blocked[control_id]}"
    took = (
        f", {duration_text(recorded.ran.duration_ms)}"
        if isinstance(recorded, RecordedExecuted)
        else ""
    )
    if isinstance(recorded, RecordedSkipped):
        return f"- **{control_id}**: omitido, {recorded.reason}"
    if failed(recorded):
        return f"- **{control_id}**: fallo, en medición{took}"
    return f"- **{control_id}**: correcto{took}"
