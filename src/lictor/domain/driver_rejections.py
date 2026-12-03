"""What stops a fresh driver: its attempts running out, or a conflict it declared (S36, S37).

Each rejected attempt leaves its kind and, when a blocking control rejected it, which ones. Once
the attempts run out, the person reads the cause of every attempt, not only the last: a control
that rejected the first and a red that rejected the second point to two different fixes. The note
on `"driver": false` comes with any control, whichever attempt it rejected.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from lictor.domain.head_controls import driver_controls_note


@dataclass(frozen=True)
class DriverRejection:
    """One rejected attempt of the driver: its number, its kind and the controls behind it."""

    attempt: int
    kind: str
    controls: tuple[str, ...] = ()


# What each kind of rejection says in one line; any other is named as it is.
_KIND_TEXT: Mapping[str, str] = {
    "regla_del_rojo": "el rojo no es válido",
    "impostor": "un test no comprueba lo que devuelven los stubs",
    "sin_prueba": "un escenario nuevo que ya pasa no tiene prueba",
    "sin_escenario": "hay tests de ningún escenario",
    "mapeo": "un test no se pudo asociar a su escenario",
    "suite_caida": "la aceptación no terminó",
    "L0-entorno": "no se pudo preparar el entorno de verificación",
    "especificacion_cambiada": "cambió la especificación de un escenario en verde",
    "L0-supresiones": "añadió supresiones",
    "L0-estado": "cambió lo que el agente no puede tocar",
}


def _line(rejection: DriverRejection) -> str:
    if rejection.kind == "control" and rejection.controls:
        names = ", ".join(f"'{cid}'" for cid in rejection.controls)
        noun = "el control" if len(rejection.controls) == 1 else "los controles"
        return f"- Intento {rejection.attempt}: no pasa {noun} {names}."
    return f"- Intento {rejection.attempt}: {_KIND_TEXT.get(rejection.kind, rejection.kind)}."


def driver_exhausted_reason(
    attempts: int, rejections: Sequence[DriverRejection], last_error: str
) -> str:
    """Why the run stops once the driver's attempts ran out: each attempt's cause, the last
    error, and the note on `"driver": false` if a control rejected any of them."""
    controls = sorted({cid for rejection in rejections for cid in rejection.controls})
    parts = [
        "\n".join([f"Driver rechazado tras {attempts} intentos:", *map(_line, rejections)]),
        f"Último error:\n{last_error.strip()}",
    ]
    if controls:
        parts.append(driver_controls_note(controls))
    return "\n\n".join(parts)


def driver_conflict_reason(conflict: str, error: str) -> str:
    """Why the run stops when a driver that declared a conflict couldn't be sealed (S37)."""
    return (
        f"El driver declara un conflicto: {conflict.strip()}\n"
        f"Su intento no se pudo sellar:\n{error.strip()}"
    )


def unjudged_conflict_reason(conflict: str, error: str) -> str:
    """Why the run stops when a driver that declared a conflict ran out of attempts the
    environment left unjudged: the environment is the cause, and the conflict is still open."""
    return (
        f"{error.strip()}\n\n"
        "El driver declaró además un conflicto, que no se juzgó porque su intento no llegó a "
        f"verificarse: {conflict.strip()}"
    )


def rejections_record(rejections: Sequence[DriverRejection]) -> list[dict[str, object]]:
    """The rejections as the graph's state keeps them."""
    return [
        {"attempt": r.attempt, "kind": r.kind, "controls": list(r.controls)} for r in rejections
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
    if not isinstance(attempt, int) or not isinstance(kind, str) or not isinstance(controls, list):
        return None
    return DriverRejection(attempt, kind, tuple(str(cid) for cid in controls))
