"""When each control runs: in every attempt, once at the run's end, or only in `lictor check`
(ADR-0007, amendment of 0.38.0).

A `check` control never runs in a run, so the run names it twice and never per attempt: in
`report.md`, from `run.started`, and in one sentence of the final reason. A `run` control runs
once, at the run's end: an exit before it names it as unchecked, and its failure is told in the
same sentence. This module decides which controls go where and what that sentence says.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from lictor.domain.run_branches import empty_branch_hint, integration_hint

Stage = Literal["attempt", "run", "check"]
ATTEMPT: Stage = "attempt"
RUN: Stage = "run"
CHECK: Stage = "check"

# The check at the run's end, once over its HEAD (amendment of 0.38.0).
RUN_VERIFIED = "lictor.run.verified.v1"

_RANK: Mapping[Stage, int] = {ATTEMPT: 0, RUN: 1, CHECK: 2}


def stage_rank(stage: Stage) -> int:
    """The order of the moments: `attempt` < `run` < `check`. A reader runs at its read
    control's moment or later, never before (ADR-0008, amendment of 0.38.0)."""
    return _RANK[stage]


def spoken_list(names: Sequence[str]) -> str:
    """Join names as Spanish says them: «a», «a y b», «a, b y c»."""
    if len(names) <= 1:
        return "".join(names)
    return f"{', '.join(names[:-1])} y {names[-1]}"


def _run_group(run_ids: Sequence[str]) -> str:
    if len(run_ids) == 1:
        return f"{spoken_list(run_ids)}, que corre al final del run"
    return f"{spoken_list(run_ids)}, que corren al final del run"


def _check_group(check_ids: Sequence[str]) -> str:
    if len(check_ids) == 1:
        return f"{spoken_list(check_ids)}, que solo corre en `lictor check`"
    return f"{spoken_list(check_ids)}, que solo corren en `lictor check`"


def left_unchecked(check_ids: Sequence[str], run_ids: Sequence[str] = ()) -> str:
    """«Queda sin comprobar a, que corre al final del run, y b, que solo corre…», in the number
    of the controls it names: the `run` ones this exit didn't execute, then the `check` ones."""
    groups = [
        *([_run_group(run_ids)] if run_ids else []),
        *([_check_group(check_ids)] if check_ids else []),
    ]
    verb = "Queda" if len(run_ids) + len(check_ids) == 1 else "Quedan"
    return f"{verb} sin comprobar {', y '.join(groups)}"


def _failed_clause(run_failed: Sequence[str]) -> str:
    """«Falla unit, que corre al final del run: el trabajo está en su rama y ningún escenario
    se culpa.»"""
    verb = "Falla" if len(run_failed) == 1 else "Fallan"
    return (
        f"{verb} {_run_group(run_failed)}: el trabajo está en su rama y ningún escenario se culpa."
    )


def _fix_word(run_failed: Sequence[str]) -> str:
    return "Arréglalo" if len(run_failed) == 1 else "Arréglalos"


def run_stage_failed(run_failed: Sequence[str]) -> str:
    """What a run says of the `run` controls that fail at its end (exit 20, or with it)."""
    return f"{_failed_clause(run_failed)} {_fix_word(run_failed)} antes de integrar."


def committed_greens(status: Mapping[str, str], green_at_load: Sequence[str]) -> bool:
    """Whether the run committed a green: implemented, collateral or registered again.

    A scenario green when the spec loaded was green from before: its commit isn't this run's.
    """
    before = set(green_at_load)
    return any(st == "green" and sid not in before for sid, st in status.items())


def check_stage_note(
    check_ids: Sequence[str], branch: str = "", worktree: str = "", run_ids: Sequence[str] = ()
) -> str:
    """What is left to check after a run that didn't reach the end of a linked worktree.

    With a branch, the run stopped early in a linked worktree: what it committed is there, and
    `lictor check` anywhere else would verify something else.
    """
    where = f" en `{worktree}`, donde está la rama {branch}," if branch else ""
    return f"{left_unchecked(check_ids, run_ids)}: ejecútalo{where} antes de integrar."


def integration_with_check_stage(
    branch: str, worktree: str, check_ids: Sequence[str], run_ids: Sequence[str] = ()
) -> str:
    """`integration_hint` with what is left to check, and where to check it."""
    return (
        f"El resultado está en la rama {branch}, en `{worktree}`. "
        f"{left_unchecked(check_ids, run_ids)}: "
        "ejecútalo en ese worktree, o deja que lo haga la CI de la pull request, antes de "
        "integrarlo con "
        f"`git merge {branch}` o con una pull request."
    )


def integration_with_run_failed(
    branch: str, worktree: str, run_failed: Sequence[str], check_ids: Sequence[str] = ()
) -> str:
    """The end of a linked worktree whose `run` controls fail: never an invitation to merge."""
    fix = f"{_fix_word(run_failed)} en ese worktree antes de integrarlo."
    left = f" {left_unchecked(check_ids)}: ejecútalo también allí." if check_ids else ""
    return (
        f"El resultado está en la rama {branch}, en `{worktree}`. "
        f"{_failed_clause(run_failed)} {fix}{left}"
    )


def person_check_controls_note(check_ids: Sequence[str], fixed: Collection[str] = ()) -> str:
    """What `doctor` says, with ✓, of the controls `lictor.json` leaves to `lictor check`.

    A control reaches `check` because the profile declares it or because the person wrote
    `"stage": "check"`: there is no third way, so the decision is already written (0.38.2). The
    sentence that matters is told where the person can act: at the end of each run. `fixed` are
    those that can't run at the run's end (the API's, `stage_problems`): `run` isn't offered
    for them.
    """
    if len(check_ids) == 1:
        told = (
            f"{spoken_list(check_ids)} solo corre en `lictor check`, como dice tu lictor.json "
            '(`"stage": "check"`): un run no lo ejecuta, y protege lo que integras si tu CI '
            "ejecuta `lictor check`."
        )
    else:
        told = (
            f"{spoken_list(check_ids)} solo corren en `lictor check`, como dice tu lictor.json "
            '(`"stage": "check"`): un run no los ejecuta, y protegen lo que integras si tu CI '
            "ejecuta `lictor check`."
        )
    return f"{told}{_run_offer(check_ids, fixed)}"


def _run_offer(check_ids: Sequence[str], fixed: Collection[str]) -> str:
    """«Con "stage": "run" correría una vez al final del run», for those that could."""
    movable = [cid for cid in check_ids if cid not in fixed]
    if not movable:
        return ""
    verb = "correría" if len(movable) == 1 else "correrían"
    who = "" if len(movable) == len(check_ids) else f", {spoken_list(movable)}"
    return f' Con `"stage": "run"`{who} {verb} una vez al final del run.'


def moment_detail(
    check_ids: Sequence[str],
    profile_ids: Collection[str],
    run_ids: Sequence[str],
    fixed: Collection[str] = (),
) -> str:
    """What `doctor`'s «Momento de los controles» says, always with ✓ (0.38.2): the controls of
    the run's end, then the `check` ones the profile declares, then those `lictor.json` writes."""
    theirs = [cid for cid in check_ids if cid in profile_ids]
    yours = [cid for cid in check_ids if cid not in profile_ids]
    notes = [
        *([run_controls_note(run_ids)] if run_ids else []),
        *([profile_check_controls_note(theirs)] if theirs else []),
        *([person_check_controls_note(yours, fixed)] if yours else []),
    ]
    return " ".join(notes)


def profile_check_controls_note(check_ids: Sequence[str]) -> str:
    """What `doctor` says, with ✓, when only the profile's own controls run in `lictor check`.

    The profile decided their moment (as a control that runs the whole suite), not the person,
    so it is no warning: a fact of every project of the profile.
    """
    if len(check_ids) == 1:
        return (
            f"{spoken_list(check_ids)} solo corre en `lictor check`, como lo declara el perfil: "
            "un run no lo ejecuta, y protege lo que integras si tu CI ejecuta `lictor check`."
        )
    return (
        f"{spoken_list(check_ids)} solo corren en `lictor check`, como lo declara el perfil: un "
        "run no los ejecuta, y protegen lo que integras si tu CI ejecuta `lictor check`."
    )


def run_controls_note(run_ids: Sequence[str]) -> str:
    """What `doctor` says, with ✓, of the controls of the run's end: the run executes them."""
    if len(run_ids) == 1:
        return (
            f"{spoken_list(run_ids)} corre una vez al final del run, sobre su último HEAD: el "
            "agente no lo ve en cada intento y, si falla, ningún escenario se culpa."
        )
    return (
        f"{spoken_list(run_ids)} corren una vez al final del run, sobre su último HEAD: el "
        "agente no los ve en cada intento y, si fallan, ningún escenario se culpa."
    )


def with_sentence(reason: str, sentence: str) -> str:
    """Add a sentence to a reason, which may or may not end with its own full stop.

    A reason that already ends with it stays as it is: `report` finishes again with the reason
    of a node that had already finished.
    """
    if reason.endswith(sentence):
        return reason
    if not reason:
        return sentence
    return f"{reason.rstrip().removesuffix('.')}. {sentence}"


@dataclass(frozen=True)
class ResultBranch:
    """The branch of a linked worktree, where a run leaves its result, and whether it ended."""

    branch: str
    worktree: str
    reached_end: bool
    # The run wrote nothing: no agent was called and it added no commit to its branch (0.36.0).
    empty: bool = False
    # The commits of the branch its checkout's HEAD doesn't reach, and whether the worktree is in
    # the checkout's index of runs, so `lictor retire` can remove it (0.36.0).
    ahead: int = 0
    retirable: bool = False


@dataclass(frozen=True)
class RunControls:
    """What an exit tells of the `run` controls: those that failed over HEAD's tree at the run's
    end, and those it didn't execute over a tree the run changed (amendment of 0.38.0)."""

    failed: tuple[str, ...] = ()
    unchecked: tuple[str, ...] = ()


NO_RUN_CONTROLS = RunControls()


def final_reason(
    reason: str,
    *,
    check_ids: Sequence[str],
    committed: bool,
    result: ResultBranch | None = None,
    run: RunControls = NO_RUN_CONTROLS,
) -> str:
    """The reason a run ends with, telling what is left to check and how the result gets in.

    A run that reached its end in a linked worktree gets `integration_hint`, with the sentence on
    the `check` controls fused into it; one that stopped early there gets only that sentence,
    naming the worktree. The sentence on the `check` controls only comes when the run committed a
    green: without commits nothing is left to check. `run.unchecked` are the `run` controls this
    exit didn't execute over a tree the run changed; `run.failed`, those that failed at its end,
    told with any exit code (amendment of 0.38.0). Everything is one closing, added once: `report`
    finishes again with the reason of a node that already finished, and it stays as it was.
    """
    checks = list(check_ids) if committed else []
    if result is not None and result.reached_end:
        return with_sentence(reason, _end_hint(result, checks, run))
    closing = _early_closing(result, checks, run)
    return with_sentence(reason, closing) if closing else reason


def _early_closing(result: ResultBranch | None, checks: Sequence[str], run: RunControls) -> str:
    """What an exit before the run's end closes with: what fails at its end, and what is left to
    check and where; empty with neither."""
    closing = [run_stage_failed(run.failed)] if run.failed else []
    if checks or run.unchecked:
        branch, worktree = (result.branch, result.worktree) if result is not None else ("", "")
        closing.append(check_stage_note(checks, branch, worktree, run.unchecked))
    return " ".join(closing)


def _end_hint(result: ResultBranch, checks: Sequence[str], run: RunControls) -> str:
    """How the branch of a run that reached its end gets in: nothing to bring when it did
    nothing, not before what fails at its end is fixed, after what is left to check, or as is."""
    if result.empty:
        return empty_branch_hint(
            result.branch, result.worktree, ahead=result.ahead, retirable=result.retirable
        )
    if run.failed:
        return integration_with_run_failed(result.branch, result.worktree, run.failed, checks)
    if checks or run.unchecked:
        return integration_with_check_stage(result.branch, result.worktree, checks, run.unchecked)
    return integration_hint(result.branch, result.worktree)
