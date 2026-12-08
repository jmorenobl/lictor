"""Where a run of the index stands, and what `run` and `retire` may do with it (G8 of 0.23.2).

A run started from a person's checkout lives in a worktree of its own (ADR-0005). Before 0.23.2
one boolean said whether it could go on, and a worktree it couldn't read counted as one that
could: `retire` refused a worktree half removed and asked for a `lictor run` that would have spent.
Here every case has a name, decided from facts read without the project's configuration, and what
can't be read is never resumed.

The facts come from the checkout, which is the only one that can tell a worktree git forgot (a
`git worktree remove` that failed halfway, which deletes git's own entry anyway) from one whose
checkout moved (which `git worktree repair` fixes): seen from the worktree both have a `.git` that
points nowhere.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

from lictor.domain.run_branches import RUN_BRANCH_PREFIX

Link = Literal["linked", "unlinked", "orphan"]
"""How git knows the worktree: both ends point to each other, only git's entry is left (`git
worktree repair` fixes it), or git has no entry for it."""

Checkpoint = Literal["none", "open", "finished", "unreadable"]
"""What the run's checkpoint says: nothing yet, a run that goes on, one that finished, or bytes
that can't be read."""

Standing = Literal["retiring", "gone", "goes_on", "unlinked", "not_started", "finished", "broken"]

EntryKind = Literal["file", "dir", "link"]

LeftoversKnown = Literal["branch", "no_branch", "unmarked"]
"""What Lictor knows of what a worktree git forgot still holds: `retire` marked it and the branch
says what was git's to remove, it marked it but the branch is gone, or it never marked it."""

_WHY: dict[LeftoversKnown, str] = {
    "branch": "No son de la rama: si son ignorados que git iba a borrar con el worktree, "
    "bórralos tú.",
    "no_branch": "La rama ya no existe, así que Lictor no puede saber qué era suyo: revísalos y "
    "bórralos tú.",
    "unmarked": "Lictor no dejó este retiro a medias, así que no sabe si son tuyos: revísalos y "
    "bórralos tú.",
}

_LISTED = 5
_LICTOR_DIR = ".lictor"
_GIT_POINTER = ".git"
_CHECKPOINT_STANDING: dict[Checkpoint, Standing] = {
    "none": "not_started",
    "open": "goes_on",
    "finished": "finished",
    "unreadable": "broken",
}


@dataclass(frozen=True)
class WorktreeFacts:
    """What is known of a run's worktree, none of it read through the project's configuration.

    `held` is whether another process holds the worktree's lock; `retire`, which holds it itself,
    passes False. `problem` says why the checkpoint can't be read, when it can't.
    """

    exists: bool
    retiring: bool = False
    held: bool = False
    link: Link = "linked"
    checkpoint: Checkpoint = "none"
    problem: str = ""


def run_standing(facts: WorktreeFacts) -> Standing:
    """Name where a run stands; the order is what decides when several facts apply."""
    if facts.retiring:
        return "retiring"
    if not facts.exists:
        return "gone"
    if facts.held:
        return "goes_on"
    if facts.link == "orphan":
        return "broken"
    if facts.link == "unlinked":
        return "unlinked"
    return _CHECKPOINT_STANDING[facts.checkpoint]


def counts_for_resume(facts: WorktreeFacts) -> bool:
    """Whether `lictor run` picks it among the runs it may resume.

    An unlinked one that hadn't finished counts so that choosing it refuses with what fixes it:
    otherwise `lictor run` without `--branch` would start another run, and spend.
    """
    standing = run_standing(facts)
    if standing == "unlinked":
        return facts.checkpoint != "finished"
    return standing in ("goes_on", "not_started")


Remedy = Literal["undo_or_start_over", "start_over", "commit_or_discard"]
"""What lifts a refusal to resume: undoing what changed (or starting over), only starting over,
or deciding on what isn't committed."""


@dataclass(frozen=True)
class ResumeRefusal:
    """Why a run whose checkpoint is open can't go on: what changed under it, and what lifts it."""

    cause: str
    remedy: Remedy


# What a paused run waits for from a person (0.32.0, 0.33.0).
Awaiting = Literal["conflict", "assertion"]


@dataclass(frozen=True)
class Resumption:
    """Whether a run can go on: where it stands, and what the resume guard objects (0.26.0).

    Before 0.26.0 `run`, `run --new`, `retire` and `status` each decided it their own way, and sent
    the person from one to the other: `retire` called resumable a run the guard would refuse.
    """

    standing: Standing
    refusal: ResumeRefusal | None = None
    held: bool = False  # another process runs it now
    # It paused for a person: for the conflict its driver was sealed with, which `--conflict`
    # resumes (0.32.0), or for the assertion of what Lictor couldn't prove, which `--assert` or
    # `--no-assert` resume (0.33.0).
    awaiting: Awaiting | None = None

    @property
    def resumable(self) -> bool:
        return self.standing in ("goes_on", "not_started") and not self.held and not self.refusal


def run_command(name: str | None, *, new: bool = False) -> str:
    """The `lictor run` that resumes this run, or starts one over it, as the person types it."""
    flags = (" --new" if new else "") + (f" --branch {name}" if name else "")
    return f"`lictor run{flags}`"


def decision_commands(name: str | None, pending: Sequence[str] = ()) -> tuple[str, str]:
    """The two `lictor run` that decide on a sealed conflict: go on, and hold (0.32.0)."""
    run = run_command(name).rstrip("`")
    ids = ",".join(pending) if pending else "<ID>"
    return f"{run} --conflict dismiss`", f"{run} --conflict hold --hold {ids}`"


def assertion_commands(name: str | None, waiting: Sequence[str] = ()) -> tuple[str, str]:
    """The two `lictor run` that answer the assertion's pause: assert, and leave pending."""
    run = run_command(name).rstrip("`")
    ids = ",".join(waiting) if waiting else "<ID>"
    return f"{run} --assert {ids}`", f"{run} --no-assert`"


def _decide(name: str | None, awaiting: Awaiting | None = "conflict") -> str:
    if awaiting == "assertion":
        asserted, declined = assertion_commands(name)
        return f"afirma con {asserted} o deja pendiente con {declined}"
    dismiss, hold = decision_commands(name)
    return f"decide con {dismiss} o con {hold}"


def _paused_for(awaiting: Awaiting | None) -> str:
    """What a paused run waits for, as a clause."""
    if awaiting == "assertion":
        return "espera que una persona afirme lo que Lictor no pudo probar"
    return "su driver se selló con un conflicto y espera tu decisión"


def refusal_advice(refusal: ResumeRefusal, name: str | None) -> str:
    """What lifts a refusal, naming the run when it has a name; lowercase, without a stop."""
    start_over = run_command(name, new=True)
    if refusal.remedy == "undo_or_start_over":
        return f"si fuiste tú, deshazlo y relanza, o empieza de nuevo con {start_over}"
    if refusal.remedy == "start_over":
        return f"empieza de nuevo con {start_over}"
    return f"confírmalos o descártalos y vuelve a lanzar {run_command(name)}"


def refusal_text(refusal: ResumeRefusal, name: str | None) -> str:
    """Why a resume is refused, and what to do: what `lictor run` says when it refuses."""
    advice = refusal_advice(refusal, name)
    if refusal.remedy == "undo_or_start_over":
        return f"{refusal.cause}. {advice[0].upper()}{advice[1:]}."
    return f"{refusal.cause}. No se ha tocado nada: {advice}."


def retire_refusal(verdict: Resumption, *, name: str, branch: str) -> str:
    """Why `retire` leaves a run that hasn't finished, never sending to a resume that fails."""
    if verdict.refusal is None and verdict.awaiting:
        return (
            f"la ejecución de la rama {branch} está pausada: {_paused_for(verdict.awaiting)}. No "
            f"se ha tocado nada: {_decide(name, verdict.awaiting)}, o abandónala con "
            f"`lictor retire {name} --abandon`, que guarda su evidencia."
        )
    if verdict.refusal is None:
        return (
            f"la ejecución de la rama {branch} no ha terminado y se puede reanudar. No se ha "
            f"tocado nada: termínala con {run_command(name)}, o abandónala con "
            f"`lictor retire {name} --abandon`, que guarda su evidencia."
        )
    if verdict.refusal.remedy == "commit_or_discard":
        return (
            f"la ejecución de la rama {branch} no ha terminado y su worktree tiene cambios sin "
            f"confirmar ({verdict.refusal.cause}). No se ha tocado nada: confírmalos o "
            "descártalos allí y vuelve a lanzar."
        )
    return (
        f"la ejecución de la rama {branch} no ha terminado y no se puede reanudar: "
        f"{verdict.refusal.cause}. No se ha tocado nada: abandónala con "
        f"`lictor retire {name} --abandon`, que guarda su evidencia, o reemplázala por una nueva "
        f"con {run_command(name, new=True)}."
    )


def _where(verdict: Resumption, name: str) -> str:
    """Where a run of the index stands, as a clause: «que …»."""
    if verdict.held:
        return "está en curso en otro proceso"
    if verdict.standing == "finished":
        return "ha terminado"
    if verdict.standing == "not_started":
        return "no llegó a empezar"
    if verdict.standing == "gone":
        return "ya no tiene worktree"
    return _unfinished(verdict, name)


def _unfinished(verdict: Resumption, name: str) -> str:
    """Where an unfinished run stands: refused, waiting for a decision, or resumable."""
    if verdict.refusal is not None:
        return f"no ha terminado y no se puede reanudar ({verdict.refusal.cause})"
    if verdict.awaiting == "assertion":
        return f"está pausada al final y {_paused_for('assertion')} ({_decide(name, 'assertion')})"
    if verdict.awaiting:
        return f"está pausada por un conflicto de su driver y espera una decisión ({_decide(name)})"
    return f"no ha terminado y se puede reanudar con {run_command(name)}"


def nothing_to_resume(verdict: Resumption, *, name: str) -> str:
    """What `run --branch` says of a run of the index it can't resume: finished, or gone."""
    return (
        f"la ejecución de la rama {RUN_BRANCH_PREFIX}{name} {_where(verdict, name)}, y no hay "
        f"nada que reanudar. No se ha tocado nada: empieza otra en su lugar con "
        f"{run_command(name, new=True)}, que la reemplaza guardando su evidencia, o retírala "
        f"con `lictor retire {name}`."
    )


def replace_refusal(verdict: Resumption, *, name: str, own: int) -> str:
    """Why `run --new --branch` doesn't replace a run whose branch holds commits of its own."""
    commits = (
        "1 commit que ninguna otra rama tiene"
        if own == 1
        else (f"{own} commits que ninguna otra rama tiene")
    )
    # A run paused for its driver's conflict is replaced to fix the `.feature`: integrating its
    # branch would bring the driver sealed on the contradiction (M9 of the code review of 0.32.0).
    first = (
        "para corregir los .feature, haz un commit con la corrección en tu checkout sin integrar "
        "esta rama y reemplázala"
        if verdict.awaiting == "conflict" and verdict.refusal is None
        else "intégralos y vuelve a lanzar, o reemplázala"
    )
    return (
        f"la rama {RUN_BRANCH_PREFIX}{name} es de una ejecución que {_where(verdict, name)}, y "
        f"tiene {commits}. No se ha tocado nada: {first} con "
        f"`lictor run --new --branch {name} --replace`, que los descarta (su evidencia se "
        "guarda antes)."
    )


def replaced_line(verdict: Resumption, *, name: str, own: int, tip: str, kept: str | None) -> str:
    """The one line `run --new --branch` says when it replaces a run of the index."""
    where = f"; su evidencia está en {kept}" if kept else ""
    lost = (
        f" Se descartan sus {own} commits propios: el último era {tip[:12]}, y "
        f"`git branch <nombre> {tip[:12]}` lo recupera mientras git no lo recoja."
        if own
        else ""
    )
    return (
        f"Reemplazada la ejecución anterior de la rama {RUN_BRANCH_PREFIX}{name}, que "
        f"{_where(verdict, name)}{where}.{lost}"
    )


def foreign_target(branch: str, worktree: str, branch_exists: bool) -> str:
    """Why a new run can't take a name: something there isn't any run of this checkout's."""
    if branch_exists:
        return (
            f"ya existe la rama {branch}, y no es de ninguna ejecución de este checkout. No se ha "
            "tocado nada: elige otro nombre con `--branch`, o bórrala tú si ya no la quieres "
            f"(`git branch -d {branch}`)."
        )
    return (
        f"ya existe el directorio {worktree}, que no es el worktree de ninguna ejecución de este "
        "checkout. No se ha tocado nada: elige otro nombre con `--branch`, o quítalo tú si ya no "
        "lo quieres."
    )


def resumption_lines(verdict: Resumption, name: str | None) -> tuple[str, str]:
    """How `status` names an unfinished run, and the command that follows."""
    if verdict.held:
        return "sin terminar, en curso en otro proceso", "espera a que termine"
    if verdict.refusal is not None:
        return (
            f"sin terminar, no se puede reanudar: {verdict.refusal.cause}",
            refusal_advice(verdict.refusal, name),
        )
    if verdict.awaiting == "assertion":
        return "pausada al final, espera tu afirmación", _decide(name, "assertion")
    if verdict.awaiting:
        return "pausada, espera tu decisión sobre el conflicto del driver", _decide(name)
    return "sin terminar, se puede reanudar", f"sigue con {run_command(name)}"


def broken_reason(facts: WorktreeFacts) -> str:
    """Why a run can't go on, in one phrase."""
    if facts.link == "orphan":
        return "git ya no conoce su worktree"
    return f"su checkpoint no se puede leer ({facts.problem})"


def standing_note(
    standing: Standing, facts: WorktreeFacts, *, name: str, worktree: str, checkout: str
) -> str | None:
    """What `run`, `status` and `report` say of a run they can't go on with, or None."""
    branch = f"{RUN_BRANCH_PREFIX}{name}"
    if standing == "retiring":
        return (
            f"la ejecución de la rama {branch} se estaba retirando y el retiro quedó a medias: "
            f"termínalo con `lictor retire {name}`."
        )
    if standing == "unlinked":
        return unlinked_note(branch, worktree, checkout)
    if standing == "broken":
        return (
            f"la ejecución de la rama {branch} no se puede seguir: {broken_reason(facts)} "
            f"({worktree}). Retírala con `lictor retire {name}`."
        )
    return None


def unlinked_note(branch: str, worktree: str, checkout: str) -> str:
    """Git still has the worktree, but its `.git` no longer points back: one step repairs it."""
    return (
        f"el worktree de la rama {branch} ({worktree}) ya no está enlazado con el repositorio "
        "(¿se movió el checkout o se borró su .git?). No se ha tocado nada: arréglalo con "
        f"`git -C {checkout} worktree repair {worktree}` y vuelve a lanzar."
    )


def foreign_leftovers(
    entries: Sequence[tuple[str, EntryKind]], tracked: Collection[str] | None
) -> list[str]:
    """What is left in a worktree git forgot that may not be Lictor's to delete, topmost first.

    `entries` are every path under the worktree, relative to it. `.lictor/` is Lictor's, and a
    `.git` file is the pointer git left (a `.git` directory is someone's repository). With
    `tracked`, the paths of the run's branch, `retire` had marked the run after finding its tree
    clean, so what the branch has is what git was removing; without it nothing else is Lictor's.
    """
    allowed = _branch_paths(tracked) if tracked is not None else {}
    foreign: list[str] = []
    for path, kind in sorted(entries):
        if _lictors(path, kind) or any(path.startswith(f"{shown}/") for shown in foreign):
            continue
        if allowed.get(path) != (kind == "dir"):
            foreign.append(path)
    return foreign


def _lictors(path: str, kind: EntryKind) -> bool:
    """`.lictor/` and the `.git` file git leaves pointing to its entry."""
    own = path == _LICTOR_DIR or path.startswith(f"{_LICTOR_DIR}/")
    return own or (path == _GIT_POINTER and kind == "file")


def _branch_paths(tracked: Collection[str]) -> dict[str, bool]:
    """Each path of the branch and each directory holding one, telling directories apart."""
    found = {path: False for path in tracked}
    for path in tracked:
        # The last parent of a relative path is `.`, which names no directory of the branch.
        found |= {str(parent): True for parent in list(PurePosixPath(path).parents)[:-1]}
    return found


def leftovers_problem(worktree: str, foreign: Sequence[str], known: LeftoversKnown) -> str:
    """Why `retire` leaves a worktree git forgot as it is: something in it may be the person's."""
    shown = ", ".join(foreign[:_LISTED])
    more = f" y {len(foreign) - _LISTED} más" if len(foreign) > _LISTED else ""
    return (
        f"git ya no conoce el worktree {worktree}, y en él queda {shown}{more}. {_WHY[known]} No "
        "se ha tocado nada: después vuelve a lanzar `lictor retire`."
    )
