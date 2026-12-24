"""The driver's retry repairs its attempt (second part of 0.33.0, ADR-0025, point 7).

A rejected attempt leaves its tree for the next call, whose copy holds it, and the prompt tells
what to repair. The next call starts from HEAD instead, and the prompt says why, when the state of
the run or the verification environment changed while the attempt was judged (`L0-estado`,
`L0-entorno`), when it changed nothing over HEAD, when its copy couldn't be read, or when git no
longer has its tree.

Every attempt is judged whole and from scratch: the scenarios the last judged attempt accepted are
told as information, never kept as a verdict. The L0 gates still cut: a tree L0 rejected gets no
red check, so its repair is told only what L0 found, and what it accepted is the last judged
attempt's.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from lictor.domain.driver_rejections import DriverRejection, attempt_name, last_judged
from lictor.domain.driver_verdict import DriverJudgement, regressions, verdict_of

HeadReason = Literal[
    "manipulacion",
    "entorno",
    "sin_cambios",
    "solo_descartes",
    "ilegible",
    "ausente",
    "head_movido",
    "judged",
]

TAMPERED: Final = "manipulacion"
ENVIRONMENT: Final = "entorno"
UNCHANGED: Final = "sin_cambios"
# Everything the attempt changed was a path its role may not write (the implementer's, 0.39.0).
ONLY_DISCARDED: Final = "solo_descartes"
UNREADABLE: Final = "ilegible"
GONE: Final = "ausente"
# HEAD isn't the one the attempt was made over: its tree would undo what came after (0.39.0).
MOVED: Final = "head_movido"
# HEAD's driver as it is, judged with no agent call (attempt 0, 0.36.0): the copy of HEAD is the
# attempt it repairs, though git keeps no tree of its own for it.
JUDGED: Final = "judged"
_REASONS: Final[tuple[HeadReason, ...]] = (
    TAMPERED,
    ENVIRONMENT,
    UNCHANGED,
    ONLY_DISCARDED,
    UNREADABLE,
    GONE,
    MOVED,
    JUDGED,
)

# The rejections whose tree is not kept, and why: the state of the run changed outside the copy,
# or the verification environment did. `L0-entorno` can't tell an environment the tree's code
# changed while it ran from one that changed before: either way the tree is not trusted (N1).
_HEAD_GATES: Final[Mapping[str, HeadReason]] = {"L0-estado": TAMPERED, "L0-entorno": ENVIRONMENT}
# Problems of the whole driver that a repair may need to redo a whole file for (M7).
WHOLE_DRIVER_KINDS: Final = frozenset({"mapeo", "suite_caida"})
# The room for each list of IDs the block names: the rest are counted (M6).
IDS_MAX_CHARS: Final = 600


@dataclass(frozen=True)
class RepairBase:
    """What a role's next call starts from: the attempt's tree, or HEAD and why."""

    tree: str | None = None
    reason: HeadReason | None = None
    # What Lictor took out of the attempt's tree: paths the role may not write (N2).
    discarded: tuple[str, ...] = ()
    # Only the implementer's (0.39.0): whether the attempt ran out of turns or time, and the tree
    # of the HEAD it was made over.
    cut: bool = False
    head: str | None = None

    @property
    def holds_attempt(self) -> bool:
        """Whether the copy holds the attempt it repairs: its tree, or HEAD's judged driver."""
        return self.tree is not None or self.reason == JUDGED

    def record(self, prefix: str = "driver") -> dict[str, object]:
        """What the graph's state keeps of it, under the keys of the call it is for."""
        return {
            f"{prefix}_base_tree": self.tree,
            f"{prefix}_head_reason": self.reason,
            f"{prefix}_base_discarded": list(self.discarded),
        }


# No attempt to repair: the first call, or one whose base the state no longer has.
FROM_HEAD: Final = RepairBase()


def base_after_red(
    failed_at: str | None,
    tree: str | None,
    head_tree: str,
    discarded: Sequence[str] = (),
    *,
    judged_head: bool = False,
) -> RepairBase:
    """The base a red check's rejection leaves: its tree, unless the state of the run or the
    environment changed while it was judged, or it is HEAD's. `discarded` is what Lictor took
    out of it. `judged_head` says the red check judged HEAD's driver with no agent call
    (attempt 0): the copy of HEAD is then the attempt to repair, not a start over.

    Any other `L0-*` rejection keeps it: the repair fixes what L0 found over the same tree.
    """
    gate = _HEAD_GATES.get(failed_at or "")
    if gate is not None:
        return RepairBase(reason=gate)
    if judged_head:
        return RepairBase(reason=JUDGED)
    if tree is None or tree == head_tree:
        return RepairBase(reason=UNCHANGED)
    return RepairBase(tree=tree, discarded=tuple(discarded))


def base_after_call(failed_at: str | None) -> RepairBase:
    """The base after a call rejected before any red check: the state of the run changed, or its
    copy couldn't be read. Either way nothing of it is kept."""
    return RepairBase(reason=TAMPERED if failed_at == "L0-estado" else UNREADABLE)


def base_from_record(state: Mapping[str, object], prefix: str = "driver") -> RepairBase:
    """The base the graph's state keeps; anything it can't read starts from HEAD."""
    tree, reason = state.get(f"{prefix}_base_tree"), state.get(f"{prefix}_head_reason")
    discarded = state.get(f"{prefix}_base_discarded")
    kept = tree if isinstance(tree, str) and tree else None
    return RepairBase(
        tree=kept,
        reason=next((r for r in _REASONS if r == reason), None),
        discarded=(
            tuple(str(path) for path in discarded)
            if kept is not None and isinstance(discarded, list)
            else ()
        ),
    )


# Why the copy starts over, told without git (the prompt says the copy has none) and without
# blaming the agent for what it can't do: `error_for_agent` is neutral for the same reason.
HEAD_WHY: Final[Mapping[str, str]] = {
    TAMPERED: "el estado de la ejecución cambió fuera de tu copia",
    ENVIRONMENT: "el entorno de verificación cambió fuera de tu copia",
    UNCHANGED: "el intento anterior no cambió nada",
    ONLY_DISCARDED: "todo lo que cambió eran rutas que no puedes escribir y Lictor lo descartó",
    UNREADABLE: "no se pudo leer lo que dejó el intento anterior",
    GONE: "lo que dejó el intento anterior ya no se conserva",
    MOVED: "el proyecto cambió después del intento anterior",
}


def bounded_ids(
    ids: Sequence[str], max_chars: int = IDS_MAX_CHARS, noun: str = "escenarios"
) -> str:
    """The IDs that fit in `max_chars`, and how many more there are."""
    shown: list[str] = []
    used = 0
    for index, sid in enumerate(ids):
        if used + len(sid) + 2 > max_chars:
            more = len(ids) - index
            return f"{', '.join(shown)} y {more} más" if shown else f"{more} {noun}"
        shown.append(sid)
        used += len(sid) + 2
    return ", ".join(shown)


def _from_line(base: RepairBase) -> str:
    if base.reason == JUDGED:
        return (
            "Tu copia tiene el driver del proyecto, que Lictor ya juzgó sin llamar a ningún "
            "agente: repáralo. Corrige lo que se dice abajo y conserva lo demás; Lictor vuelve a "
            "juzgar el driver entero."
        )
    if base.tree is not None:
        left = (
            f", sin lo que Lictor descartó porque no puedes escribirlo "
            f"({bounded_ids(base.discarded, noun='rutas')})"
            if base.discarded
            else ""
        )
        return (
            f"Tu copia tiene el driver del intento anterior tal como lo dejó{left}: repáralo. "
            "Corrige lo que se dice abajo y conserva lo demás; Lictor vuelve a juzgar el driver "
            "entero."
        )
    why = HEAD_WHY.get(base.reason or "")
    because = f", porque {why}" if why else ""
    return (
        f"Tu copia parte del proyecto tal como está, sin nada del intento anterior{because}: "
        "escribe el driver."
    )


def _accepted_line(judged: DriverRejection) -> str:
    if not judged.accepted:
        return ""
    return (
        f"En {attempt_name(judged.attempt)} el rojo aceptó los tests de "
        f"{bounded_ids(judged.accepted)}. Es información, no un veredicto que se conserve: cada "
        "intento se juzga entero, y un test aceptado que deje de serlo es una regresión."
    )


def _to_assert(judged: DriverRejection | None) -> list[str]:
    if judged is None:
        return []
    return [sid for sid, kind in judged.tests if verdict_of(kind) == "to_assert"]


def _to_assert_line(base: RepairBase, ids: Sequence[str]) -> str:
    """The tests a person decides: kept as they are in the attempt's copy; in one that starts
    over they may not be there, and whatever is written is judged again (I1)."""
    if not ids:
        return ""
    named = bounded_ids(ids)
    if base.holds_attempt:
        return f"No cambies los tests de {named}: los decide una persona."
    return (
        f"Lictor no pudo probar los tests de {named} y los dejaba a una persona: si tu copia no "
        "los tiene, escríbelos de nuevo; Lictor vuelve a juzgarlos."
    )


def _whole_line(base: RepairBase, last: DriverRejection, kept: bool) -> str:
    if not base.holds_attempt or last.kind not in WHOLE_DRIVER_KINDS:
        return ""
    but = ", sin cambiar esos tests" if kept else ""
    return (
        "El problema es de todo el driver: si hace falta, rehaz un fichero entero en vez de "
        f"repararlo{but}."
    )


def _failed_line(base: RepairBase) -> str:
    """Whose error follows: HEAD's driver, judged with no agent, or the agent's last attempt."""
    return (
        "El driver del proyecto falló:" if base.reason == JUDGED else "El intento anterior falló:"
    )


def repair_block(base: RepairBase, rejections: Sequence[DriverRejection], error: str) -> str:
    """What the next call hears of the attempt it repairs, or of why it starts from HEAD.

    `rejections` are the run's, the last the one it follows; what was accepted and what a person
    decides come from the last judged one (N5). The error already lists each test with its cause,
    the regressions first, bounded per test and in total; the lists here are bounded each
    (`IDS_MAX_CHARS`).
    """
    last = rejections[-1] if rejections else None
    judged = last_judged(rejections)
    to_assert = _to_assert(judged)
    lines = [
        _from_line(base),
        _accepted_line(judged) if judged is not None else "",
        f"{_failed_line(base)}\n{error}" if error.strip() else "",
        _to_assert_line(base, to_assert),
        _whole_line(base, last, bool(to_assert)) if last is not None else "",
    ]
    return "\n\n".join(line for line in lines if line)


def repair_measure(
    from_tree: str | None,
    files_changed: int | None,
    accepted_before: Sequence[str],
    judgement: DriverJudgement | None,
) -> dict[str, object]:
    """What `lictor.driver.measured.v1` says of the attempt as a repair (0.33.0).

    `from_tree` is the tree it repaired (None: a whole attempt from HEAD). `files_changed` is how
    many paths it changed over its base: that tree, or for a whole attempt HEAD's (its parent's
    when HEAD is already this attempt's commit); None only without a tree. Then what the attempt
    before accepted, what this one accepts, and the regressions, the tests the attempt before
    accepted and this one no longer does: what deciding `max_driver_attempts` needs, against
    whole attempts. An attempt rejected before its tests were judged (`mapeo`, `suite_caida`,
    `sin_escenario`, `L0-*`) accepts nothing it can be counted on: `accepted_after` and
    `regressions` are None.
    """
    return {
        "from_tree": from_tree,
        "files_changed": files_changed,
        "accepted_before": len(accepted_before),
        "accepted_after": None if judgement is None else len(judgement.accepted),
        "regressions": None if judgement is None else list(regressions(judgement, accepted_before)),
    }
