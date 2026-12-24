"""An attempt repairs the one before it, after a gate that ran nothing of it (0.39.0, ADR-0025).

Some L0 gates judge a tree by reading it, and the agent has no command that checks them before it
ends: an attempt rejected there may be whole but for a comment. The next attempt then works on a
copy of the rejected tree, with the rejection as its errand. After anything else it starts from
HEAD: a control or the acceptance ran the tree, and the agent had the command to know.

No verdict changes: every attempt is judged whole, against HEAD, whatever its copy came from.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Final

from lictor.domain.driver_repair import (
    FROM_HEAD,
    HEAD_WHY,
    ONLY_DISCARDED,
    UNCHANGED,
    RepairBase,
    base_from_record,
    bounded_ids,
)

# A closed list: a new gate starts from HEAD until someone decides otherwise. Never `L0-estado`
# nor `L0-entorno`: what changed outside the copy may be the tree's doing.
KEPT_GATES: Final = frozenset({"L0-supresiones", "L0-rutas"})
# The prefix of the keys the graph's state keeps the base under (`RepairBase.record`).
IMPLEMENT_BASE: Final = "implement"
# How a call ends without finishing its work, though its tree is judged.
_CUT_STATUSES: Final = frozenset({"max_turns", "timeout"})

_AFTER_SUPPRESSIONS: Final = (
    "Quita cada supresión arreglando lo que tapaba: no la cambies por otra forma de callar la "
    "herramienta. Conserva lo demás y vuelve a pasar tus comprobaciones."
)
_AFTER_ROUTES: Final = (
    "Lo que queda puede depender de lo descartado: ajústalo para que funcione sin ello, y vuelve "
    "a pasar tus comprobaciones."
)
_AFTER_A_CUT: Final = (
    "El intento se cortó antes de acabar: termina el escenario y corrige además lo que se dice "
    "arriba."
)


def base_after_verify(
    failed_at: str | None,
    tree: str | None,
    head_tree: str,
    discarded: Sequence[str] = (),
    *,
    started_from: str | None = None,
) -> RepairBase:
    """The base a rejected attempt leaves for the next one.

    `tree` is the attempt's without what Lictor `discarded` from it. It is kept only after one of
    `KEPT_GATES`, and never when it is HEAD's or the one its own copy `started_from`: a repair
    that changed nothing over its base repairs nothing, and would be repeated as it is.
    With something `discarded`, that was all it changed, and the reason says so.
    """
    if failed_at not in KEPT_GATES:
        return FROM_HEAD
    if tree is None or tree in (head_tree, started_from):
        return RepairBase(reason=ONLY_DISCARDED if discarded else UNCHANGED)
    return RepairBase(tree=tree, discarded=tuple(discarded), head=head_tree)


def with_status(base: RepairBase, status: str | None) -> RepairBase:
    """The base knowing whether its own attempt was cut: a later call that spends no attempt
    changes the run's last status, never what the kept tree is."""
    return replace(base, cut=base.tree is not None and status in _CUT_STATUSES)


def implement_record(base: RepairBase) -> dict[str, object]:
    """What the graph's state keeps of the implementer's base."""
    return {
        **base.record(IMPLEMENT_BASE),
        "implement_base_cut": base.cut,
        "implement_base_head": base.head,
    }


def implement_base(state: Mapping[str, object]) -> RepairBase:
    """The implementer's base the graph's state keeps."""
    base = base_from_record(state, IMPLEMENT_BASE)
    head = state.get("implement_base_head")
    if base.tree is None:
        return base
    return replace(
        base,
        cut=state.get("implement_base_cut") is True,
        head=head if isinstance(head, str) else None,
    )


def repair_lines(base: RepairBase, failed_at: str, error: str) -> str:
    """What the next attempt hears of the one it repairs, or of why its copy starts from HEAD.

    Nothing without a base asked for: the prompt then says what it always did. An attempt
    that was cut has more to do than what the gate says.
    """
    if base.tree is None:
        why = HEAD_WHY.get(base.reason or "")
        if why is None:
            return ""
        return (
            f"Tu copia parte del proyecto tal como está, sin nada del intento anterior, porque "
            f"{why}: implementa el escenario de nuevo.\n\n"
            f"El intento anterior falló en {failed_at}:\n{error}"
        )
    left = (
        f", sin lo que Lictor descartó porque no puedes escribirlo "
        f"({bounded_ids(base.discarded, noun='rutas')})"
        if base.discarded
        else ""
    )
    after = _AFTER_ROUTES if failed_at == "L0-rutas" else _AFTER_SUPPRESSIONS
    return (
        f"Tu copia tiene tu intento anterior tal como lo dejaste{left}: no lo rehagas. Lictor lo "
        f"rechazó en {failed_at} antes de ejecutar nada:\n{error}\n\n"
        f"{_AFTER_A_CUT if base.cut else after} Lictor verifica el intento entero de nuevo."
    )


@dataclass
class RepairsTold:
    """Which attempts of the journal repair another, for the terminal and the report."""

    _gates: dict[tuple[str, int], str] = field(default_factory=dict)
    _repairs: dict[tuple[str, int], int] = field(default_factory=dict)

    def started(self, sid: str | None, data: Mapping[str, object]) -> None:
        """An `agent.started`: a call made again may not repair what the one before did."""
        attempt, repairs = data.get("attempt"), data.get("repairs")
        if sid is None or data.get("role") != "implement" or not isinstance(attempt, int):
            return
        self._repairs.pop((sid, attempt), None)
        if isinstance(repairs, int):
            self._repairs[sid, attempt] = repairs

    def verified(self, sid: str | None, data: Mapping[str, object]) -> None:
        """A `verify.finished`: the gate that rejected an attempt, which its repair names."""
        attempt, failed_at = data.get("attempt"), data.get("failed_at")
        if sid is None or data.get("role") != "implement" or not isinstance(attempt, int):
            return
        if isinstance(failed_at, str):
            self._gates[sid, attempt] = failed_at

    def note(self, sid: str | None, data: Mapping[str, object]) -> str:
        """«; repara el intento 1, rechazado en L0-supresiones» for an event of an attempt that
        repairs another; nothing for any other, the refactor of its green included."""
        attempt = data.get("attempt")
        if sid is None or data.get("role") != "implement" or not isinstance(attempt, int):
            return ""
        repairs = self._repairs.get((sid, attempt))
        if repairs is None:
            return ""
        gate = self._gates.get((sid, repairs))
        return f"; repara el intento {repairs}" + (f", rechazado en {gate}" if gate else "")
