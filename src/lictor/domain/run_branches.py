"""Which branch a run works on, which run `lictor run` resumes, and what to say about both.

Every run gets a worktree and a branch of its own (ADR-0005): the result is a branch the person
integrates, never a commit on the branch they were on.
"""

import re
from collections.abc import Sequence

RUN_BRANCH_PREFIX = "lictor/"
# One path component: it also names the worktree's directory, so no `/` and no `..`.
_BRANCH_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_LISTED_PATHS = 5


def branch_name_problem(name: str) -> str | None:
    """Say why a name given with `--branch` can't name a run's branch, or None if it can."""
    if _BRANCH_NAME.fullmatch(name) and ".." not in name and not name.endswith((".", ".lock")):
        return None
    return (
        f"«{name}» no vale como nombre de rama: usa letras, números, «.», «_» o «-», "
        "empezando por una letra o un número, sin «/» ni «..»."
    )


def run_branch(name: str | None, run_id: str) -> str:
    """Name the branch of a run: the one given, or the run's own id."""
    return f"{RUN_BRANCH_PREFIX}{name or run_id}"


def resume_choice(pending: Sequence[str], wanted: str | None) -> tuple[str | None, str | None]:
    """Pick, among the branches whose run can go on, the one to resume, or say why none.

    With `--branch` only that one counts, and none means a new run. Without it, a single one is
    resumed and several have to be told apart: guessing would spend on the wrong one.
    """
    if wanted is not None:
        return (wanted if wanted in pending else None), None
    if len(pending) == 1:
        return pending[0], None
    if len(pending) > 1:
        return None, (
            f"hay varias ejecuciones que se pueden reanudar: {', '.join(sorted(pending))}. "
            "No se ha tocado nada: elige una con `lictor run --branch <nombre>`, o empieza otra "
            "con `lictor run --new`."
        )
    return None, None


def integration_hint(branch: str, worktree: str) -> str:
    """Tell where the result is and how it gets in: always a step of the person's own."""
    return (
        f"El resultado está en la rama {branch}, en `{worktree}`: intégralo con "
        f"`git merge {branch}` o con una pull request."
    )


def empty_branch_hint(branch: str, worktree: str, *, ahead: int, retirable: bool) -> str:
    """Tell that a run which wrote nothing added no commit to its branch (0.36.0).

    Only the fact: the branch may still hold commits the checkout lacks (an earlier run's, or the
    person's), and then they are to be integrated. `lictor retire` is offered only for a worktree
    of the checkout's index: any other was made by the person, and retire wouldn't find it.
    """
    said = f"Esta ejecución no ha añadido commits a la rama {branch}, en `{worktree}`."
    if ahead:
        commits, them = (
            ("1 commit", "intégralo") if ahead == 1 else (f"{ahead} commits", "intégralos")
        )
        said += (
            f" La rama tiene {commits} que tu checkout no tiene: {them} con "
            f"`git merge {branch}` o con una pull request."
        )
    if retirable:
        name = branch.removeprefix(RUN_BRANCH_PREFIX)
        then = "Después, " if ahead else ""
        retire = f"`lictor retire {name}` retira el worktree."
        said += f" {then}{retire}"
    return said


def unseen_commits_note(count: int, source: str, name: str) -> str:
    """What a resume says of the commits its checkout's branch gained after the run started (S29).

    The run works in a worktree of its own, from the commit it started on: a resume goes on there,
    and taking a fix of the person means a new run, which `--new --branch` makes in one step.
    """
    commits = "1 commit" if count == 1 else f"{count} commits"
    return (
        f"la rama {source} tiene {commits} que la ejecución {RUN_BRANCH_PREFIX}{name} no ve: se "
        "reanuda sobre el último commit que tenía al empezar. Si son arreglos que necesita, "
        f"empieza otra con `lictor run --new --branch {name}`, que la reemplaza y guarda su "
        "evidencia."
    )


def uncommitted_left_out(paths: Sequence[str]) -> str:
    """Warn that what isn't committed stays in the checkout: the run starts from the last commit."""
    shown = ", ".join(paths[:_LISTED_PATHS])
    rest = len(paths) - _LISTED_PATHS
    more = f" y {rest} más" if rest > 0 else ""
    return (
        "La ejecución parte del último commit, así que lo que no has confirmado se queda "
        f"en tu checkout y no entra en ella: {shown}{more}."
    )
