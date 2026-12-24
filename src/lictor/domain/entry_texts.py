"""What Lictor says of the entry points: to the driver's agent when a test goes in beneath the one
its step names, and to the person at the seal and at the run's end (0.39.0, ADR-0029).

The terminal's lines are rebuilt from the events' records, never from a text they kept.
"""

from collections.abc import Mapping, Sequence
from typing import Final

from lictor.domain.entry_points import UNTOLD, EntryOutcome, EntryPoint, StepFinding

# What the run's end observed of the steps its red check didn't reach.
RUN_ENTRIES: Final = "lictor.run.entries.v1"
_KEYWORD: Final[Mapping[str, str]] = {"when": "Cuando", "then": "Entonces"}
_ENTERS: Final = ("entra", "entra_antes")


def entry_text(outcome: EntryOutcome, points: Sequence[EntryPoint]) -> str:
    """Why a test's steps don't enter through the point they name, and what to change, a line
    each: what the driver's agent reads."""
    enters = {point.id: str(point.enters) for point in points if point.in_process}
    return "\n".join(_below_text(step, enters) for step in outcome.having("por_debajo"))


def _below_text(finding: StepFinding, enters: Mapping[str, str]) -> str:
    step = finding.named.step
    wanted = [entry for entry in finding.named.entries if entry in enters]
    calls = " ni a ".join(f"`{enters[entry]}`" for entry in wanted)
    names = " y ".join(f"`{entry}`" for entry in wanted)
    one = len(wanted) == 1
    named = f"nombra {'el punto' if one else 'los puntos'} de entrada {names}"
    head = f"el paso «{_KEYWORD[step.kind]} {step.text}» (línea {step.line}) {named}"
    through = "él" if one else "uno de ellos"
    call = "Llámalo" if one else "Llama a uno de ellos"
    if step.kind == "then":
        return (
            f"{head} y ni él ni un paso anterior entran por {through}: ninguna llamada que "
            f"el driver hace en ellos es a {calls}. {call} desde el paso, o comprueba lo que "
            "devolvió un paso que lo llamó."
        )
    denied = "no entra por él" if one else "no entra por ninguno"
    return (
        f"{head} y {denied}: ninguna llamada que el driver hace en ese paso es a {calls}. {call} "
        "desde ese paso."
    )


def sealed_lines(sealed: Mapping[str, object]) -> list[str]:
    """What the terminal says of a seal's entry points, each count only if there is any; nothing
    of a seal without them."""
    if "unobserved" not in sealed:
        return []
    outside = names_in(sealed.get("outside"))
    parts = _sealed_counts(sealed.get("entered"), names_in(sealed.get("unobserved")), outside)
    counted = [f"Puntos de entrada: {', '.join(parts)}."] if parts else []
    return counted + [
        f"⚠ {sid} nombra un punto de entrada fuera del proceso: su verde no probará ese paso."
        for sid in outside
    ]


def _sealed_counts(raw: object, unobserved: Sequence[str], outside: Sequence[str]) -> list[str]:
    """How many tests enter, wait for the run's end and name a point outside; no zero."""
    entered = raw if isinstance(raw, Mapping) else {}
    count = sum(1 for sid, ids in entered.items() if ids and sid not in unobserved)
    told = (
        (count, "entra" if count == 1 else "entran"),
        (len(unobserved), "por observar al final"),
        (len(outside), "fuera del proceso"),
    )
    return [f"{number} {what}" for number, what in told if number]


def end_lines(told: Mapping[str, object]) -> list[str]:
    """What the terminal says of the observation at the run's end: the steps the red check
    didn't reach that enter, and each one that doesn't or is still to be told."""
    if problem := told.get("problem"):
        return [f"⚠ Puntos de entrada: no se pudieron observar al final: {problem}"]
    awaited, scenarios = told.get("awaited"), told.get("scenarios")
    reached = 0
    lines: list[str] = []
    for sid, record in (scenarios if isinstance(scenarios, Mapping) else {}).items():
        waiting = awaited.get(sid, ()) if isinstance(awaited, Mapping) else ()
        for step in steps_in(record):
            reached += step.get("index") in waiting and step.get("finding") in _ENTERS
            lines += _end_warning(str(sid), step)
    if not reached:
        return lines
    entered = (
        "el paso que el rojo no alcanzó entra"
        if reached == 1
        else f"los {reached} pasos que el rojo no alcanzó entran"
    )
    return [f"Puntos de entrada: {entered}.", *lines]


def _end_warning(sid: str, step: Mapping[str, object]) -> list[str]:
    line, finding = step.get("line"), step.get("finding")
    if finding == "por_debajo":
        entries, outside = names_in(step.get("entries")), names_in(step.get("outside"))
        named = " ni por ".join(f"`{entry}`" for entry in entries if entry not in outside)
        return [f"⚠ {sid} no entra por {named} en el paso de la línea {line}."]
    if finding in UNTOLD:
        return [f"⚠ {sid}: el paso de la línea {line} sigue sin observarse."]
    return []


def steps_in(record: object) -> list[Mapping[str, object]]:
    """The steps of an outcome's record (`EntryOutcome.record`); none from anything else."""
    steps = record.get("steps") if isinstance(record, Mapping) else None
    return [step for step in steps if isinstance(step, Mapping)] if isinstance(steps, list) else []


def names_in(value: object) -> list[str]:
    """The names of a list read from the journal; none from anything else."""
    return [str(name) for name in value] if isinstance(value, list) else []
