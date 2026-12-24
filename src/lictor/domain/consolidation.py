"""The consolidation of the work's design at the end of the run (0.36.0, ADR-0010, point 3).

When nothing is left to implement, the run asks the refactor's agent to close what stays open on
the lines the work wrote since its base: functions above a limit, clones of the work, dead
modules and scratch names. It is verified as a refactor, by the same role and gates; only the
target differs (`RefactorTarget`): the range its scope is drawn from, the commit's subject and
trailers, and where its evidence goes. It is bounded: a few attempts, the budget, and an attempt
applied that closed nothing is the last. It never changes an exit code: what stays open is told.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Final, Literal, get_args

from lictor.domain.open_findings import OpenFinding, findings_of
from lictor.domain.refactor import (
    NOTHING_ADDED,
    REFACTOR_OF_TRAILER,
    Added,
    refactor_subject,
)
from lictor.domain.refactor_scope import CodePaths, RefactorNeed, RefactorScope
from lictor.domain.rewritten import Rewritten

CONSOLIDATION_SUBJECT: Final[str] = "refactor: consolidar el diseño del trabajo"
CONSOLIDATION_TRAILER: Final[str] = "Lictor-Consolidation"
RUN_TRAILER: Final[str] = "Lictor-Run"
# The phase its events carry, and the owner of its evidence under `runs/<run>/`.
CONSOLIDATION: Final[str] = "consolidation"
CONSOLIDATED: Final[str] = "lictor.run.consolidated.v1"
DEFAULT_ATTEMPTS: Final[int] = 2

# How an attempt of the consolidation ended: committed, discarded by the verification or before
# it, or the agent changed nothing.
AttemptOutcome = Literal["applied", "discarded", "unchanged"]
# Why the consolidation stopped: nothing of the work is open; nothing measures the code, or a
# control of it didn't measure HEAD; its attempts are spent; the last one applied closed nothing,
# or what it closed couldn't be measured; the agent changed nothing; or the invocation went past
# its budget.
ConsolidationStop = Literal[
    "nothing",
    "no_measures",
    "unmeasured",
    "spent",
    "closed_none",
    "closed_unmeasured",
    "unchanged",
    "budget",
]
STOPS: Final[frozenset[str]] = frozenset(get_args(ConsolidationStop))


@dataclass(frozen=True)
class RefactorTarget:
    """What a refactor's verification is about: the refactor of a green, or the consolidation.

    `base..head` is the range its scope is drawn from: `parent(green)..green` for a green's
    refactor, `api_base..HEAD` for the consolidation, which also narrows the files it may change
    to those holding a finding (`whole_run`). `subject` and `trailers` make its candidate, and
    `step` names its verification's directory beside the attempt's evidence.
    """

    base: str | None
    head: str
    subject: str
    trailers: tuple[tuple[str, str], ...]
    whole_run: bool = False
    step: str = "refactor-verify"

    @property
    def trailer_map(self) -> dict[str, str]:
        """The candidate's trailers, in their order."""
        return dict(self.trailers)


def green_target(run_id: str, scenario_id: str, green: str, parent: str | None) -> RefactorTarget:
    """The target of the refactor of one green: what that green's commit wrote."""
    return RefactorTarget(
        parent,
        green,
        refactor_subject(scenario_id),
        ((RUN_TRAILER, run_id), (REFACTOR_OF_TRAILER, green)),
    )


def run_target(run_id: str, attempt: int, base: str, head: str) -> RefactorTarget:
    """The target of an attempt of the consolidation: what the work wrote since its base."""
    return RefactorTarget(
        base,
        head,
        CONSOLIDATION_SUBJECT,
        ((RUN_TRAILER, run_id), (CONSOLIDATION_TRAILER, str(attempt))),
        whole_run=True,
        step="verify",
    )


def consolidation_scope(scope: RefactorScope, code: CodePaths) -> RefactorScope:
    """The consolidation's scope, from the scope of everything the work wrote.

    It may change only the code files that hold a finding of the work, and the other places of
    its clones; a shadowed module it may only delete. Each kind closes there: a function is split,
    a clone is taken to a new file, a dead module deleted, a scratch name renamed. Every code
    file of the work would be the risky end-of-run refactor ADR-0010 refuses.
    """
    holding = {
        *(f.file for f in scope.functions),
        *(m.file for m in scope.modules if m.kind == "empty"),
        *scope.scratch,
    }
    files = frozenset(path for path in holding if code.holds(path))
    reached = frozenset(
        o.file for clone in scope.clones for o in clone.occurrences if code.holds(o.file)
    )
    return replace(scope, files=files, clone_files=reached - files)


def consolidation_stop(
    need: RefactorNeed, *, attempt: int, attempts: int, over_budget: bool
) -> ConsolidationStop | None:
    """Why the consolidation makes no further call, or None if it makes one.

    `attempt` is how many attempts it already made. With nothing open, or nothing measured, there
    is no call; then the attempts, and the budget last: past it, the run ends normally.
    """
    match need:
        case "nothing":
            return "nothing"
        case "no_controls":
            return "no_measures"
        case "unmeasured":
            return "unmeasured"
        case "asked":
            pass
    if attempt >= attempts:
        return "spent"
    return "budget" if over_budget else None


def closed_any(asked: Sequence[OpenFinding], left: Sequence[OpenFinding]) -> bool:
    """Whether an applied attempt closed a finding it was asked: applied is not improved (aip
    §17.1). A finding closes when no finding of its key stays; one lowered without reaching its
    limit is still open."""
    keys = {finding.key for finding in left}
    return any(finding.key not in keys for finding in asked)


def applied_stop(
    asked: Sequence[OpenFinding], left: Sequence[OpenFinding] | None
) -> ConsolidationStop | None:
    """Why an applied attempt is the last, or None if the consolidation goes on: it closed
    nothing it was asked, or what stays open after it couldn't be measured (`left` None), which
    claims nothing of what it closed."""
    if left is None:
        return "closed_unmeasured"
    return None if closed_any(asked, left) else "closed_none"


def is_stop(outcome: object) -> bool:
    """Whether the consolidation's state says it stopped: then it makes no further call."""
    return isinstance(outcome, str) and outcome in STOPS


def told_stop(stop: object, attempt: int) -> bool:
    """Whether the terminal and the report tell a stop decided before a call: after an attempt,
    or by the budget. A run with nothing open says nothing there of a consolidation it never
    needed; the journal keeps it all the same (0.38.2)."""
    return attempt > 0 or stop == "budget"


def told_record(data: Mapping[str, object]) -> bool:
    """Whether the terminal and the report tell a `run.consolidated`: every attempt, and a stop
    when `told_stop` tells it."""
    if data.get("outcome") != "stopped":
        return True
    attempt = data.get("attempt")
    return told_stop(data.get("stopped"), attempt if isinstance(attempt, int) else 0)


# How the run's consolidation ended, as `run.finished` tells it (0.38.2, H8 of P7): one of the
# stops decided before a call; `done`, its last attempt ended it; `off`, `lictor.json` turns it
# off; `not_reached`, the run ended before it stopped.
RunConsolidation = Literal[
    "nothing", "no_measures", "unmeasured", "spent", "budget", "done", "off", "not_reached"
]
# The stops `consolidation_stop` decides before a call, which `run.finished` names as they are;
# the rest come from an attempt's own result.
_CALL_STOPS: Final[Mapping[str, RunConsolidation]] = {
    "nothing": "nothing",
    "no_measures": "no_measures",
    "unmeasured": "unmeasured",
    "spent": "spent",
    "budget": "budget",
}


def run_consolidation(outcome: object, *, on: bool) -> RunConsolidation:
    """How the run's consolidation ended, from the state's `consolidation_outcome`."""
    if not on:
        return "off"
    if not is_stop(outcome):
        return "not_reached"
    return _CALL_STOPS.get(str(outcome), "done")


BUDGET_STOP_TEXT: Final[str] = "Consolidación detenida por presupuesto."


def stop_line(outcome: object) -> str:
    """What the run's last line adds on its consolidation: only that the budget stopped it."""
    return BUDGET_STOP_TEXT if outcome == "budget" else ""


_STOP_WORDS: Final[Mapping[str, str]] = {
    "nothing": "nada del trabajo sigue abierto",
    "no_measures": "ningún control mide el código",
    "unmeasured": "un control del código no midió HEAD",
    "spent": "intentos agotados",
    "closed_none": "el último intento aplicado no cerró ningún hallazgo",
    "closed_unmeasured": "no se pudo medir lo que cerró el último intento aplicado",
    "unchanged": "el agente no cambió nada",
    "budget": "detenida por presupuesto",
}
_OUTCOME_WORDS: Final[Mapping[str, str]] = {
    "applied": "aplicado",
    "discarded": "descartado",
    "unchanged": "sin cambios",
}


def stop_text(stop: object) -> str:
    """Why the consolidation stopped, in words."""
    return _STOP_WORDS.get(str(stop), str(stop))


def outcome_text(outcome: object) -> str:
    """How an attempt ended, in words."""
    return _OUTCOME_WORDS.get(str(outcome), str(outcome))


@dataclass(frozen=True)
class ConsolidationRecord:
    """What came of an attempt of the consolidation, or why it stopped, as
    `run.consolidated` tells it.

    `asked` is what the attempt was asked, `open` what stays open after it, measured on what it
    left (HEAD's measures when it left nothing), each with the reason declared for its key.
    """

    attempt: int
    outcome: AttemptOutcome | Literal["stopped"]
    stopped: ConsolidationStop | None = None
    failed_at: str | None = None
    commit: str | None = None
    asked: tuple[OpenFinding, ...] = ()
    open: tuple[OpenFinding, ...] | None = ()
    declared: Mapping[str, str] | None = None
    rewritten: Mapping[str, object] | None = None
    collateral: tuple[str, ...] = ()
    added: Added = NOTHING_ADDED  # the public names it added: told, never judged (S42)
    open_error: str | None = None  # why what it was asked and left couldn't be read (M3)

    def data(self) -> dict[str, object]:
        """The event's data."""
        return {
            "phase": CONSOLIDATION,
            "attempt": self.attempt,
            "outcome": self.outcome,
            "stopped": self.stopped,
            "failed_at": self.failed_at,
            "commit": self.commit,
            "asked": [f.record() for f in self.asked],
            "open": None if self.open is None else [f.record() for f in self.open],
            "declared": dict(self.declared or {}),
            "rewritten": dict(self.rewritten) if self.rewritten is not None else None,
            "collateral": list(self.collateral),
            "added": self.added.record(),
            **({"open_error": self.open_error} if self.open_error else {}),
        }


def consolidation_rule(scope: RefactorScope) -> str:
    """The rule of the consolidation's prompt on where it may work."""
    files = ", ".join(sorted(scope.files)) or "ninguno"
    reached = ", ".join(sorted(scope.clone_files))
    clones = (
        f", y los que comparten con ellos un clon de los que se nombran abajo ({reached})"
        if reached
        else ""
    )
    deletable = ", ".join(sorted(scope.deletable))
    dead = (
        f". Los módulos tapados que se nombran abajo ({deletable}) solo puedes borrarlos, no "
        "editarlos"
        if deletable
        else ""
    )
    return (
        "- Esta consolidación cierra lo que el trabajo dejó abierto. De código solo puedes "
        f"modificar los ficheros con un hallazgo de los que se nombran abajo ({files}){clones}"
        f"{dead}. Puedes crear ficheros nuevos para lo que saques de ellos, y los tests unitarios "
        "pueden seguir al código que muevas. Modificar, mover o borrar cualquier otro fichero de "
        "código que ya exista descarta la consolidación. Si un cambio te obligaría a tocar otro "
        "fichero de código, por ejemplo a quien importa lo que mueves, no hagas ese cambio."
    )


def work_since(ref: str | None, base: str) -> str:
    """How the prompt and the report name the work: since `api.base` or since the run's start."""
    return f"desde `{ref}`" if ref else f"desde `{base[:12]}`"


def previous_failure_text(failure: Mapping[str, object] | None) -> str:
    """What the previous attempt's verification said, for the next one to start from HEAD
    knowing it; bounded as an implementer's retry, by the verification's own condensing."""
    if not failure:
        return ""
    failed_at = failure.get("failed_at") or "la verificación"
    error = str(failure.get("error") or "").strip()
    detail = f":\n{error}" if error else "."
    return (
        f"El intento anterior se descartó en {failed_at}{detail}\nEmpiezas de nuevo desde HEAD: "
        "no repitas lo que lo hizo fallar."
    )


def closed_text(asked: Sequence[OpenFinding], left: Sequence[OpenFinding] | None) -> str:
    """How many findings an applied attempt closed of those it was asked, and how many stay
    open: what stays may include findings it brought, so it is never counted against `asked`."""
    if left is None:
        return "lo que queda, sin medir"
    keys = {finding.key for finding in left}
    closed = sum(1 for finding in asked if finding.key not in keys)
    still = f"{len(left)} {'queda abierto' if len(left) == 1 else 'quedan abiertos'}"
    return f"cerró {closed} de {len(asked)}; {still}"


def _still_text(data: Mapping[str, object]) -> str:
    """What an applied attempt closed of what it was asked, and what stays open; what couldn't
    be read is told unmeasured, with its cause."""
    asked, left = findings_of(data.get("asked")) or (), findings_of(data.get("open"))
    error = data.get("open_error")
    why = f" ({error})" if left is None and isinstance(error, str) and error else ""
    return f"{closed_text(asked, left)}{why}"


# Why an applied attempt was the last, after what it closed (`applied_stop`).
_LAST_WORDS: Final[Mapping[str, str]] = {
    "closed_none": "; no cerró ninguno, y fue el último",
    "closed_unmeasured": "; fue el último, porque no se pudo medir lo que cerró",
}


def consolidation_lines(data: Mapping[str, object]) -> list[str]:
    """What `report.md` says of an attempt of the consolidation, or of why it stopped, from
    its event."""
    outcome, attempt = data.get("outcome"), data.get("attempt")
    if outcome == "stopped":
        return [f"- Terminada: {stop_text(data.get('stopped'))}."]
    head = f"- Intento {attempt}: {outcome_text(outcome)}"
    if outcome != "applied":
        failed_at = data.get("failed_at")
        return [f"{head} ({failed_at})." if failed_at else f"{head}."]
    commit = data.get("commit")
    where = f" en `{commit[:12]}`" if isinstance(commit, str) and commit else ""
    last = _LAST_WORDS.get(str(data.get("stopped")), "")
    return [
        f"{head}{where}; {_still_text(data)}{last}.",
        *Rewritten.of(data.get("rewritten")).report_lines(),
        *Added.of(data.get("added")).report_lines(),
    ]
