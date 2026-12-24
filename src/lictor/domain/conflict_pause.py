"""A driver sealed with a conflict on pending scenarios pauses the run; a person decides (0.32.0).

The seal proves that the driver's tests are valid; it can't prove that a pending scenario and
an integrated one can both be met (amendment of 0.32.0 of ADR-0004). So a sealed conflict of
class `scenarios` that leaves a named pending scenario still not green after the red check stops
the run right after the seal, before anything is implemented on it: exit 11, resumable.

Only a person decides, and only on resume: `lictor run --conflict dismiss` goes on as 0.31.0 did;
`--conflict hold --hold <ID>...` keeps those pending scenarios (any of them, not only the named:
the driver may name only one of the affected in its line) out of the run. Correcting the
`.feature` is a new run (`lictor run --new --branch <name> --replace`); at resume, in 0.33.0.

Conflicts of class `rules` and `driver` don't pause: not because the seal refutes them, but by
decision; they keep the note of 0.31.0. `no_id`, `empty` and `unformed` never give 11.

A decision is taken once. The same one given again, at any later node or pause, changes nothing,
and another one is refused with 10, leaving the state as it was: whoever relaunches can't know on
which side of a checkpoint a kill fell. Where it is recorded is the checkpoint, or, when a kill
fell between the decision's event and its checkpoint, the journal's last `conflict.decided` on
that same conflict: the relaunch applies it again, with the same option or none (M2 of the code
review).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Literal

from lictor.domain.declared_conflict import (
    conflict_from_record,
    conflict_subject,
    sealed_conflict_note,
)
from lictor.domain.rules import held_outcome
from lictor.domain.run_standing import decision_commands

ConflictDecision = Literal["dismiss", "hold"]
DECISIONS: Final[tuple[ConflictDecision, ...]] = ("dismiss", "hold")
CONFLICT_DECIDED: Final = "lictor.conflict.decided.v1"
# The agent's signal `red_check` leaves when it pauses for the conflict, and the pause's reason.
SEALED_CONFLICT: Final = "sealed_conflict"

Verdict = Literal["ask", "apply", "go_on", "nothing_to_decide", "differs"]
"""What a resume does with `--conflict`: ask for a decision (11, nothing invoked), apply the one
given, go on (no decision pending, or the same one already taken), or refuse with 10 one given
where there is nothing to decide, or one that differs from the one taken."""


@dataclass(frozen=True)
class Decision:
    """What a person decided on a sealed conflict: go on, or hold some pending scenarios."""

    kind: ConflictDecision
    held: tuple[str, ...] = ()

    def same(self, other: "Decision") -> bool:
        """The same decision: for `hold`, the same set of IDs, in any order (N3)."""
        return self.kind == other.kind and set(self.held) == set(other.held)

    def record(self) -> dict[str, object]:
        """The decision as `Command(resume=…)` carries it and the state and the journal keep it."""
        return {"decision": self.kind, "held": list(self.held)}

    def flags(self) -> str:
        """The options of `lictor run` that give it."""
        if self.kind == "hold":
            return f"--conflict hold --hold {','.join(self.held)}"
        return "--conflict dismiss"

    @staticmethod
    def of(raw: object) -> "Decision | None":
        """Read a decision back; None for anything that isn't one (`Command(resume=True)`)."""
        if not isinstance(raw, Mapping):
            return None
        kind, held = raw.get("decision"), raw.get("held", [])
        if kind not in DECISIONS or not isinstance(held, list):
            return None
        if not all(isinstance(sid, str) for sid in held):
            return None
        ids = split_ids(held)
        if (kind == "hold") != bool(ids):
            return None
        return Decision("hold" if kind == "hold" else "dismiss", ids)


def split_ids(values: Sequence[str]) -> tuple[str, ...]:
    """The IDs `--hold`, `--assert` and `lictor register` take, repeated or separated by commas:
    stripped, once each, in order."""
    found: list[str] = []
    for value in values:
        for part in value.split(","):
            cleaned = part.strip()
            if cleaned and cleaned not in found:
                found.append(cleaned)
    return tuple(found)


def options_problem(conflict: str | None, hold: Sequence[str], *, new: bool) -> str | None:
    """Why `--conflict` and `--hold` can't go together as given; None when they can."""
    if conflict is None:
        return "`--hold` va con `--conflict hold`." if hold else None
    if new:
        return (
            "`--conflict` decide al reanudar una ejecución pausada por un conflicto del driver; "
            "una ejecución nueva (`--new`) no tiene nada que decidir."
        )
    if conflict not in DECISIONS:
        return f"`--conflict` es `dismiss` o `hold`, no `{conflict}`."
    if conflict == "hold" and not split_ids(hold):
        return (
            "`--conflict hold` necesita los escenarios que retiene: `--hold <ID>`, repetido o "
            "con comas."
        )
    if conflict == "dismiss" and hold:
        return "`--hold` va con `--conflict hold`, no con `--conflict dismiss`."
    return None


def decision_of(conflict: str | None, hold: Sequence[str]) -> Decision | None:
    """The decision the options give, once `options_problem` found none; None without one."""
    if conflict == "hold":
        return Decision("hold", split_ids(hold))
    return Decision("dismiss") if conflict == "dismiss" else None


def pausing_ids(sealed: object, status: Mapping[str, str]) -> tuple[str, ...]:
    """The pending scenarios a sealed conflict names that the red check left not green.

    Empty for any class but `scenarios`, and when everything it named passed in the red check as
    a collateral (ADR-0011): that tree refuted it, as F54 judges the implementer's.
    """
    conflict = conflict_from_record(sealed)
    if conflict is None or conflict.kind != "scenarios":
        return ()
    return tuple(sid for sid in conflict.pending_ids if status.get(sid, "pending") != "green")


def awaiting_decision(next_nodes: Sequence[str], values: Mapping[str, object]) -> bool:
    """Whether the run stands at the conflict's pause, waiting for a decision (M4).

    Read from the snapshot, not from its interrupts: a kill between the red check's checkpoint
    and the interrupt leaves `pause` next with no interrupt yet.
    """
    return (
        bool(next_nodes)
        and next_nodes[0] == "pause"
        and (values.get("agent_signal") == SEALED_CONFLICT)
    )


def decision_verdict(awaiting: bool, recorded: Decision | None, given: Decision | None) -> Verdict:
    """What a resume does with the decision given, against the one already recorded.

    A run still at the pause may have one recorded only in the journal (`last_decided`): a kill
    fell before its checkpoint. That one is applied again, given or not, and another is refused.
    """
    if given is not None and recorded is not None and not recorded.same(given):
        return "differs"
    if awaiting:
        return "apply" if given is not None or recorded is not None else "ask"
    if given is not None and recorded is None:
        return "nothing_to_decide"
    return "go_on"


def last_decided(decided: Iterable[Mapping[str, object]], sealed: object) -> Decision | None:
    """The last decision the journal recorded on that sealed conflict, of the data of its
    `conflict.decided` events in order; None when it recorded none."""
    found: Decision | None = None
    for data in decided:
        decision = Decision.of(data)
        if decision is not None and data.get("conflict") == sealed:
            found = decision
    return found


def hold_problem(
    held: Sequence[str], status: Mapping[str, str], scenario_ids: Sequence[str]
) -> str | None:
    """Why those scenarios can't be held: none named, one the spec doesn't have, or one green.

    Any pending scenario may be held, not only those the conflict names (the driver of phase 10
    named one of three in its line, the others only in its prose).
    """
    if not held:
        return "`--conflict hold` necesita al menos un escenario: `--hold <ID>`."
    unknown = [sid for sid in held if sid not in scenario_ids]
    if unknown:
        return f"{', '.join(unknown)} no {_is(unknown)} un escenario de la especificación."
    green = [sid for sid in held if status.get(sid) == "green"]
    if green:
        verb = _is(green, "está", "están")
        return f"{', '.join(green)} ya {verb} en verde: solo se retiene uno pendiente."
    return None


def _is(ids: Sequence[str], one: str = "es", many: str = "son") -> str:
    return one if len(ids) == 1 else many


def problem_text(verdict: Verdict, recorded: Decision | None) -> str:
    """Why a resume refuses the `--conflict` given, and what to do instead."""
    if verdict == "differs" and recorded is not None:
        return (
            "la persona ya decidió sobre el conflicto del driver de esta ejecución "
            f"(`{recorded.flags()}`), y una decisión no se cambia. No se ha tocado nada: relanza "
            "con esa misma, o sin `--conflict`."
        )
    return (
        "esta ejecución no está pausada por un conflicto del driver ni tiene una decisión sobre "
        "uno. No se ha tocado nada: relanza sin `--conflict`."
    )


NO_RUN_TO_DECIDE: Final = (
    "`--conflict` decide al reanudar una ejecución pausada por un conflicto del driver, y no hay "
    "ninguna que reanudar. No se ha tocado nada."
)


def pause_text(sealed: object, pending: Sequence[str], *, name: str | None, report: str) -> str:
    """What the conflict's pause says: what was sealed, and the three ways on (lección 20)."""
    conflict = conflict_from_record(sealed)
    about = f" {conflict_subject(conflict)}" if conflict is not None else ""
    dismiss, hold = decision_commands(name, pending)
    branch = f" --branch {name}" if name else " --branch <nombre>"
    return (
        f"Ejecución detenida antes de implementar nada: el driver se selló con un conflicto"
        f"{about}. Decide y reanuda: {dismiss} (seguir así), o {hold} (retenerlos; puedes "
        "nombrar cualquier pendiente). Para corregir los .feature: haz un commit con la "
        "corrección en tu checkout sin integrar la rama de la ejecución y empieza de nuevo con "
        f"`lictor run --new{branch} --replace`, que juzga de nuevo el driver: el de HEAD tal "
        f"como esté, si nombra todos los pendientes, o uno que escribe el agente. Detalle en "
        f"{report}"
    )


def paused_line(sealed: object) -> str:
    """What the terminal says when the run stops for the conflict."""
    conflict = conflict_from_record(sealed)
    about = f" {conflict_subject(conflict)}" if conflict is not None else ""
    return (
        f"⏸ driver: sellado con un conflicto{about}; se detiene antes de implementar: "
        "decide al reanudar."
    )


def decision_clause(decision: Decision) -> str:
    """What the person did, as a predicate: «decidió seguir», «retuvo X, Y»."""
    if decision.kind == "hold":
        return f"retuvo {', '.join(decision.held)}"
    return "decidió seguir"


def decided_text(decision: Decision) -> str:
    """The person's decision, in a clause: «la persona decidió seguir»."""
    return f"la persona {decision_clause(decision)}"


def decided_line(raw: object) -> str | None:
    """What the terminal says when a resume applies the decision."""
    decision = Decision.of(raw)
    if decision is None:
        return None
    if decision.kind == "hold":
        return (
            f"Conflicto del driver: {decided_text(decision)}; no se implementan ni pasan a verde "
            "como colaterales."
        )
    return f"Conflicto del driver: {decided_text(decision)}; se implementa todo."


def with_decided_conflict(reason: str, sealed: object, decision: object) -> str:
    """The reason of any exit after the seal, with the conflict's note and the person's decision.

    Every exit goes through it, the graph's and the pauses' alike, and it adds the note once.
    """
    conflict = conflict_from_record(sealed)
    if conflict is None or not conflict.visible:
        return reason
    decided = Decision.of(decision)
    note = (
        sealed_conflict_note(conflict, decided_text(decided), decided.held)
        if decided is not None
        else sealed_conflict_note(conflict)
    )
    if note in reason:
        return reason
    return f"{reason.rstrip()}\n{note}" if reason.strip() else note


@dataclass
class HeldScenarios:
    """What `report.md` says of the scenarios a person held (0.32.0, N6 and M16).

    A held scenario keeps its sealed test, and another scenario's code may make it pass: the
    report says from which verified tree, or the person would believe nothing was built on it.
    """

    held: list[str] = field(default_factory=list)
    # Each held scenario whose test passed in a verified tree: the scenario and its commit.
    passed: dict[str, tuple[str, str]] = field(default_factory=dict)

    def decided(self, data: Mapping[str, object]) -> None:
        """The last `conflict.decided` counts: a kill before the checkpoint repeats it."""
        decision = Decision.of(data)
        self.held = list(decision.held) if decision is not None else []

    def verified(self, owner: str, data: Mapping[str, object]) -> None:
        """A passing verification whose tree also met held scenarios: the first one counts."""
        found = data.get("held_passed")
        if not data.get("ok") or not isinstance(found, list):
            return
        commit = data.get("candidate")
        for sid in found:
            if isinstance(sid, str) and sid not in self.passed:
                self.passed[sid] = (owner, commit if isinstance(commit, str) else "")

    def waiting(self, green: Sequence[str]) -> list[str]:
        """The held scenarios still not green: a held one is never turned green by the run."""
        return [sid for sid in self.held if sid not in green]

    def section_lines(self, green: Sequence[str]) -> list[str]:
        """«Retenidos»: each held scenario, and since when its test passes, if it does."""
        waiting = self.waiting(green)
        lines: list[str] = []
        for sid in waiting:
            seen = self.passed.get(sid)
            since = (
                f"; su test pasa desde `{seen[1][:12]}`, el árbol verificado de {seen[0]}"
                if seen is not None
                else "; su test no ha pasado en ningún árbol verificado"
            )
            lines.append(f"- **{sid}**: retenido por la persona{since}")
        return [*lines, f"- {held_outcome(waiting)}"] if lines else []
