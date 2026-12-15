"""What stops a fresh driver: its attempts running out, or a conflict it declared (S36, S37).

Each rejected attempt leaves its kind and, when a blocking control rejected it, which ones. Once
the attempts run out, the person reads the cause of every attempt, not only the last: a control
that rejected the first and a red that rejected the second point to two different fixes. The note
on `"driver": false` comes with any control, whichever attempt it rejected.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from lictor.domain.declared_conflict import DeclaredConflict, conflict_text
from lictor.domain.driver_verdict import SCENARIOS_KIND, kind_text
from lictor.domain.head_controls import driver_controls_note


@dataclass(frozen=True)
class DriverRejection:
    """One rejected attempt of the driver: its number, its kind and the controls behind it."""

    attempt: int
    kind: str
    controls: tuple[str, ...] = ()
    # A conflict it declared that didn't stop it, as `rejection_note` tells it (N1).
    declared: str | None = None
    # Each test that kept it from the seal, with its kind (0.33.0), and those it accepted: the
    # next attempt tells what it no longer accepts first.
    tests: tuple[tuple[str, str], ...] = ()
    accepted: tuple[str, ...] = ()


# What each kind of rejection says in one line; any other is named as it is.
_KIND_TEXT: Mapping[str, str] = {
    "regla_del_rojo": "el rojo no es válido",
    "paso_sin_definir": "un paso del Gherkin no tiene definición",
    "impostor": "el impostor no pudo juzgar los tests",
    "sin_escenario": "hay tests de ningún escenario",
    "mapeo": "un test no se pudo asociar a su escenario",
    "suite_caida": "la aceptación no terminó",
    "L0-entorno": "no se pudo preparar el entorno de verificación",
    "L0-supresiones": "añadió supresiones",
    "L0-estado": "cambió lo que el agente no puede tocar",
    SCENARIOS_KIND: "hay tests que el rojo no acepta",
}


# The attempt that judges HEAD's driver as it is, before any agent call (0.36.0).
HEAD_ATTEMPT = 0


HEAD_DRIVER: Final = "driver de HEAD (sin agente)"


def attempt_label(attempt: object, *, capital: bool = False) -> str:
    """An attempt as a list names it, without an article: attempt 0 is HEAD's driver, judged
    with no agent; `capital` for one that opens a line."""
    label = HEAD_DRIVER if attempt == HEAD_ATTEMPT else f"intento {attempt}"
    return label[0].upper() + label[1:] if capital else label


def attempt_name(attempt: object) -> str:
    """How an attempt is named in a sentence: «el driver de HEAD (sin agente)», «el intento 2»."""
    return f"el {attempt_label(attempt)}"


def _line(rejection: DriverRejection) -> str:
    if rejection.kind == "control" and rejection.controls:
        names = ", ".join(f"'{cid}'" for cid in rejection.controls)
        noun = "el control" if len(rejection.controls) == 1 else "los controles"
        cause = f"no pasa {noun} {names}"
    else:
        cause = _KIND_TEXT.get(rejection.kind, rejection.kind)
    declared = f" ({rejection.declared})" if rejection.declared else ""
    tests = "; ".join(f"{sid}: {kind_text(kind)}" for sid, kind in rejection.tests)
    each = f"\n  {tests}." if tests else ""
    return f"- {attempt_label(rejection.attempt, capital=True)}: {cause}{declared}.{each}"


def driver_exhausted_reason(
    attempts: int, rejections: Sequence[DriverRejection], last_error: str
) -> str:
    """Why the run stops once the driver's attempts ran out: each attempt's cause, the last
    error, and the note on `"driver": false` if a control rejected any of them."""
    controls = sorted({cid for rejection in rejections for cid in rejection.controls})
    parts = [
        "\n".join([_exhausted_headline(attempts, rejections), *map(_line, rejections)]),
        f"Último error:\n{last_error.strip()}",
    ]
    if controls:
        parts.append(driver_controls_note(controls))
    return "\n\n".join(parts)


def _exhausted_headline(attempts: int, rejections: Sequence[DriverRejection]) -> str:
    """How many attempts the agent spent, and whether HEAD's driver was judged before them."""
    spent = "1 intento" if attempts == 1 else f"{attempts} intentos"
    head = any(r.attempt == HEAD_ATTEMPT for r in rejections)
    return f"Driver rechazado tras {spent}{' y el driver de HEAD' if head else ''}:"


def driver_conflict_reason(conflict: DeclaredConflict, error: str) -> str:
    """Why the run stops when a driver that declared a conflict couldn't be sealed (S37)."""
    return (
        f"El driver declara un conflicto {conflict_text(conflict)}\n"
        f"Su intento no se pudo sellar:\n{error.strip()}"
    )


def unjudged_conflict_reason(conflict: DeclaredConflict, error: str) -> str:
    """Why the run stops when a driver that declared a conflict ran out of attempts the
    environment left unjudged: the environment is the cause, and the conflict is still open."""
    return (
        f"{error.strip()}\n\n"
        "El driver declaró además un conflicto, que no se juzgó porque su intento no llegó a "
        f"verificarse: {conflict_text(conflict)}"
    )


def rejections_record(rejections: Sequence[DriverRejection]) -> list[dict[str, object]]:
    """The rejections as the graph's state keeps them."""
    return [
        {
            "attempt": r.attempt,
            "kind": r.kind,
            "controls": list(r.controls),
            **({"declared": r.declared} if r.declared else {}),
            **({"tests": dict(r.tests)} if r.tests else {}),
            **({"accepted": list(r.accepted)} if r.accepted else {}),
        }
        for r in rejections
    ]


def rejections_from_record(raw: object) -> tuple[DriverRejection, ...]:
    """The rejections the state kept; none if it can't be read, which only loses the list."""
    if not isinstance(raw, list):
        return ()
    found = [_rejection(item) for item in raw]
    return tuple(r for r in found if r is not None) if None not in found else ()


def _rejection(item: object) -> DriverRejection | None:
    if not isinstance(item, Mapping):
        return None
    attempt, kind, controls = item.get("attempt"), item.get("kind"), item.get("controls", [])
    declared = item.get("declared")
    if not isinstance(attempt, int) or not isinstance(kind, str) or not isinstance(controls, list):
        return None
    if declared is not None and not isinstance(declared, str):
        return None
    judged = _judged_tests(item)
    if judged is None:
        return None
    return DriverRejection(attempt, kind, tuple(str(cid) for cid in controls), declared, *judged)


def _judged_tests(
    item: Mapping[str, object],
) -> tuple[tuple[tuple[str, str], ...], tuple[str, ...]] | None:
    """Each test that kept an attempt from the seal, with its kind, and those it accepted."""
    tests, accepted = item.get("tests", {}), item.get("accepted", [])
    if not isinstance(tests, Mapping) or not isinstance(accepted, list):
        return None
    return (
        tuple((str(sid), str(why)) for sid, why in tests.items()),
        tuple(str(sid) for sid in accepted),
    )


def last_judged(rejections: Sequence[DriverRejection]) -> DriverRejection | None:
    """The last rejection the red check judged test by test.

    An `L0-*` gate or a rejected call judges no test: what a repair is measured and told against
    is what the last judged attempt accepted, not the nothing an L0 rejection in between left.
    """
    return next((r for r in reversed(rejections) if r.tests or r.accepted), None)


def accepted_before(rejections: Sequence[DriverRejection]) -> tuple[str, ...]:
    """The tests the last judged attempt accepted: an attempt that no longer does regresses."""
    judged = last_judged(rejections)
    return judged.accepted if judged is not None else ()
