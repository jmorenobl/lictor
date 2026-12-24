"""What `doctor` and a new run say of the entry points before anything is spent (0.39.0).

Every point that runs in process has to be seen entering on HEAD, by a green or by the test base
(ADR-0030): otherwise its `enters` may not be the call the tests make, and every driver would be
judged by it. The rest is told: how many scenarios name each point, the literals that name
nothing, the greens that go in beneath, and the points only a service of the person's carries.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from lictor.domain.entry_points import (
    EntryFacts,
    EntryOutcome,
    EntryPoint,
    NamedStep,
    ScenarioStep,
    leading_space_literals,
    named_steps,
    unmatched_literals,
)
from lictor.domain.services import Declared, external

ENTRIES_CHECK: Final = "Puntos de entrada"
_GREENS: Final = "verdes"
_BASE: Final = "base"
_BOTH: Final = "ambos"


@dataclass(frozen=True)
class Seen:
    """Who saw each point enter (`verdes`, `base` or `ambos`), and the state of each point in
    process nobody did: "" when no test was observed at all."""

    by: Mapping[str, str]
    unseen: Mapping[str, str]


def entered_points(facts: Iterable[EntryFacts]) -> frozenset[str]:
    """Every point some test entered, from any step or from outside of all: a test of the base
    has no steps, and an entry from a Given shows as well what the tests call."""
    return frozenset(found.entry for seen in facts for found in seen.entered)


def seen_entering(
    states: Mapping[str, str],
    greens_entered: Collection[str],
    base_entered: Collection[str],
    points: Sequence[EntryPoint],
) -> Seen:
    """Which points in process some test entered on HEAD, and how the others were observed."""
    by: dict[str, str] = {}
    unseen: dict[str, str] = {}
    for point in points:
        if not point.in_process:
            continue
        green, base = point.id in greens_entered, point.id in base_entered
        if green or base:
            by[point.id] = _BOTH if green and base else _GREENS if green else _BASE
        else:
            unseen[point.id] = states.get(point.id, "")
    return Seen(by, unseen)


def seen_by_base(by: Mapping[str, object]) -> tuple[str, ...]:
    """The points the base entered, of a `Seen.by` read back from the journal."""
    return tuple(point for point, who in by.items() if who in (_BASE, _BOTH))


def entry_start_problems(seen: Seen, points: Sequence[EntryPoint]) -> tuple[str, ...]:
    """Why each point nobody was seen entering can't be used, by how it was observed."""
    return tuple(
        _unseen(point, seen.unseen[point.id]) for point in points if point.id in seen.unseen
    )


def _unseen(point: EntryPoint, state: str) -> str:
    module, _, name = str(point.enters).partition(":")
    told = {
        "sin_nombre": f"`{point.id}`: `{module}` se cargó y no tiene `{name}`",
        "sin_cargar": f"`{point.id}`: ningún test importa `{module}`",
        "fija": (
            f"`{point.id}`: `{module}:{name}` no se puede observar: no es una función ni un método "
            "escrito en esa clase. Si es un objeto que se llama o el método de una instancia, "
            "declara el método de su clase; si la clase lo hereda, el de la clase que lo escribe; "
            "si no, la función que lo llama"
        ),
        "envuelta": (
            f"`{point.id}`: ningún test de HEAD entra por él: o `enters` no es lo que llaman los "
            "tests, o falta un test de base que lo recorra"
        ),
    }
    none = f"ningún test de HEAD entra por `{point.id}`: falta un test de base que lo recorra"
    return told.get(state, none)


def rest_note(tests: int, unseen: Sequence[str]) -> str:
    """Why the greens that name no point were observed too; nothing if none ran now."""
    if not tests:
        return ""
    who = "el verde que no nombra" if tests == 1 else f"los {tests} verdes que no nombran"
    points = " ni ".join(f"`{point}`" for point in unseen)
    them = "él" if len(unseen) == 1 else "ellos"
    return f" ({who} ninguno, porque nadie que nombre {points} entra por {them})"


def only_asserts(point: EntryPoint, services: Sequence[Declared]) -> bool:
    """Whether only services Lictor doesn't start carry the point: its scenarios can be asserted
    over what is deployed, never turned green by a commit."""
    ours = {service.id for service in external(services)}
    return not point.in_process and bool(point.needs) and ours.issuperset(point.needs)


@dataclass(frozen=True)
class EntryStart:
    """The entry points as the specification of the checkout names them."""

    points: tuple[EntryPoint, ...]
    steps: Mapping[str, tuple[ScenarioStep, ...]]
    pending: Collection[str]

    def detail(self) -> str:
        """How many scenarios name each point and how many of them wait, how many name none, and
        how many Then steps hold a literal."""
        named = {sid: named_steps(steps, self.points) for sid, steps in self.steps.items()}
        none = sum(not found for found in named.values())
        thens = sum(n.step.kind == "then" for found in named.values() for n in found)
        told = [self._point(point, _naming(named, point.id)) for point in self.points]
        told.append(f"{none} no {'nombra' if none == 1 else 'nombran'} ninguno")
        return f"{'; '.join(told)}. Entonces que casan con un literal: {thens}."

    def _point(self, point: EntryPoint, named: Sequence[str]) -> str:
        where = "" if point.in_process else " (fuera del proceso)"
        waiting = sum(sid in self.pending for sid in named)
        left = f" ({waiting} {'pendiente' if waiting == 1 else 'pendientes'})" if waiting else ""
        count = (
            "1 escenario lo nombra" if len(named) == 1 else f"{len(named)} escenarios lo nombran"
        )
        return f"`{point.id}`{where}: {count}{left}"

    def warnings(
        self, services: Sequence[Declared], acceptance_needs: Collection[str]
    ) -> tuple[str, ...]:
        """What of the declaration names nothing, and the points no commit can turn green. What
        «Servicios» already says of a service the acceptance needs isn't said again."""
        unmatched = [
            f"El literal '{literal}' de `{entry}` no nombra ningún paso"
            for entry, literal in unmatched_literals(self.steps.values(), self.points)
        ]
        spaced = [
            f"El literal '{literal}' de `{entry}` empieza por un espacio: no casa con el "
            "principio de un paso"
            for entry, literal in leading_space_literals(self.points)
        ]
        outside = [
            _asserted(point, told=set(point.needs) <= set(acceptance_needs))
            for point in self.points
            if only_asserts(point, services)
        ]
        return (*unmatched, *spaced, *outside)


def _naming(named: Mapping[str, Sequence[NamedStep]], point_id: str) -> list[str]:
    """The scenarios with a step that names the point."""
    return [sid for sid, steps in named.items() if any(point_id in s.entries for s in steps)]


def _asserted(point: EntryPoint, *, told: bool) -> str:
    carried = " y ".join(f"`{need}`" for need in point.needs)
    verb = "lo llevan" if len(point.needs) > 1 else "lo lleva"
    line = (
        f"`{point.id}` {verb} {carried}, que Lictor no arranca: sus escenarios solo se pueden "
        "afirmar sobre lo desplegado."
    )
    if told:
        return line
    return (
        f"{line} Para un verde nuevo, lo que ejecuta el commit tiene que arrancarlo Lictor: un "
        "servicio con `start` que lo despliegue desde el clon."
    )


def below_ids(outcomes: Mapping[str, EntryOutcome]) -> list[str]:
    """The greens with a step that names a point and goes in beneath it."""
    return [sid for sid, outcome in outcomes.items() if outcome.below]


def below_warnings(
    outcomes: Mapping[str, EntryOutcome], points: Sequence[EntryPoint]
) -> tuple[str, ...]:
    """A line per point that greens name without going in through it, with the first step of each
    one: they stay green, and only a new driver that shares the step pays for it."""
    lines: list[str] = []
    for point in points:
        found = {
            sid: step.named.step.line
            for sid, outcome in outcomes.items()
            for step in reversed(outcome.having("por_debajo"))
            if point.in_process and point.id in step.named.entries
        }
        if not found:
            continue
        one = len(found) == 1
        where = ", ".join(f"{sid} (línea {line})" for sid, line in found.items())
        lines.append(
            f"{len(found)} {'verde nombra' if one else 'verdes nombran'} `{point.id}` y no "
            f"{'entra' if one else 'entran'} por él: {where}. Un driver nuevo que comparta ese "
            "paso tendrá que reescribirlo."
        )
    return tuple(lines)


def point_record(point: EntryPoint) -> dict[str, object]:
    """A point as `run.started` keeps it."""
    return {
        "id": point.id,
        "form": point.form,
        "in_process": point.in_process,
        "enters": str(point.enters) if point.enters is not None else None,
        "needs": list(point.needs),
    }
