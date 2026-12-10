"""What `report.md` tells of the person's tests that wait for a scenario (ADR-0026).

Read from the journal: `run.started` has what waited on HEAD before the run, `run.finished` what
still waits at its end and what the probe's second run held there; `verify.finished`,
`driver.sealed`, `driver.checked` and the events of a green registered at the end (proved or
asserted) keep each second run before a green without its implementer (`waited`). A run that
didn't reach its end tells what waits from its start, without the greens.
"""

from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field

from lictor.domain.person_tests import WaitingTest, held_text, waits_from_record

TITLE = "Tests de la persona"


@dataclass
class PersonTestsReport:
    """What the journal says of the person's tests that wait, gathered event by event."""

    start: tuple[WaitingTest, ...] = ()
    end: tuple[WaitingTest, ...] | None = None
    held_at_end: dict[str, str] = field(default_factory=dict)
    second_runs: list[str] = field(default_factory=list)

    def started(self, data: Mapping[str, object]) -> None:
        self.start = waits_from_record(data.get("person_waits"))

    def finished(self, data: Mapping[str, object]) -> None:
        if "person_waits" in data:
            self.end = waits_from_record(data.get("person_waits"))
        held = data.get("waited_at_end")
        if isinstance(held, Mapping):
            self.held_at_end = {str(sid): str(why) for sid, why in held.items()}

    def second_run(self, where: str, raw: object) -> None:
        """A second run's record (`WaitedProof.record`), where it ran; None ran nothing. One that
        proved several greens registered at the end is told by each of their events: once."""
        line = second_run_line(where, raw)
        if line is not None and line not in self.second_runs:
            self.second_runs.append(line)

    def lines(self, greens: Collection[str]) -> list[str]:
        """Per control, what still waits and how many stopped waiting; then the second runs."""
        source = self.end if self.end is not None else self.start
        still = [test for test in source if test.scenario not in greens]
        lines = [
            _control_line(control, still, self.start)
            for control in sorted({test.control for test in (*self.start, *still)})
        ]
        lines += self.second_runs
        lines += [
            f"- **{sid}**, al final: no se pidió afirmarlo; {held_text(why)}."
            for sid, why in sorted(self.held_at_end.items())
        ]
        return lines


def _control_line(control: str, still: Iterable[WaitingTest], start: Iterable[WaitingTest]) -> str:
    mine = _of(control, still)
    gone = len({test.identity for test in _of(control, start)} - {test.identity for test in mine})
    parts = [_still_text(mine)]
    if gone:
        stopped = "dejó" if gone == 1 else "dejaron"
        parts.append(f"{_cases(gone)} {stopped} de esperar en esta ejecución")
    return f"- **{control}**: {'; '.join(parts)}."


def _of(control: str, waits: Iterable[WaitingTest]) -> list[WaitingTest]:
    return [test for test in waits if test.control == control]


def _still_text(mine: Iterable[WaitingTest]) -> str:
    waiting = Counter(test.scenario for test in mine)
    told = ", ".join(f"{_cases(count)} a {sid}" for sid, count in sorted(waiting.items()))
    return f"siguen esperando {told}" if told else "ninguno sigue esperando"


def _cases(count: int) -> str:
    return "1 caso" if count == 1 else f"{count} casos"


def second_run_line(where: str, raw: object) -> str | None:
    """What one second run proved and held, and why; None for a record that isn't one."""
    if not isinstance(raw, Mapping):
        return None
    candidates, held = raw.get("candidates"), raw.get("held")
    if not isinstance(candidates, list) or not isinstance(held, Mapping):
        return None
    told = "; ".join(_proof_parts(candidates, held)) or "nada que probar"
    evidence = raw.get("evidence")
    where_from = f"; `{evidence}`" if isinstance(evidence, str) and evidence else ""
    return f"- Segunda pasada {where}: {told}{where_from}."


def _proof_parts(candidates: Iterable[object], held: Mapping[object, object]) -> list[str]:
    proved = [str(sid) for sid in candidates if sid not in held]
    parts = [f"probó {', '.join(proved)}"] if proved else []
    return parts + [f"retuvo {sid} ({held_text(str(why))})" for sid, why in sorted(held.items())]
