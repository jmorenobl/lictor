"""The check at the run's end: when it is due, what blocks it, and what it suggests (ADR-0007,
amendment of 0.38.0).

A `run` control runs once, after the last scenario and the consolidation, over the HEAD of the
run's branch. It is due only when the run changed the tree the start contract already judged,
and that tree isn't verified yet: an empty commit (a collateral, an assertion) changes nothing a
control runs. Its failure blames no scenario and retires no green: the run ends with 20.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from lictor.domain.controls import CommandControl, Control, ReaderControl
from lictor.domain.progress import duration_text
from lictor.domain.stages import ATTEMPT

# What the run's end blocks with when what ran can't be believed: the state or the environment
# changed under it. Every control that ran is blocked then, the measuring ones too.
TAMPERED_REASON = "manipuló el estado de la ejecución mientras corría"
ENVIRONMENT_REASON = "el entorno de verificación quedó cambiado tras ejecutarlo"


def run_stage_due(
    run_ids: Sequence[str], start_tree: str | None, head_tree: str, verified_tree: str | None
) -> bool:
    """Whether the check at the run's end runs: there are `run` controls, the run changed the
    tree the start contract judged, and that tree isn't verified yet.

    Without the tree of the start (a state from before the run began) nothing says what changed,
    and nothing runs: the start contract runs them before a new run.
    """
    if not run_ids or start_tree is None:
        return False
    return head_tree not in (start_tree, verified_tree)


def run_stage_pending(
    run_ids: Sequence[str], start_tree: str | None, head_tree: str, verified_tree: str | None
) -> tuple[str, ...]:
    """The `run` controls an exit leaves unchecked: the same rule that runs them (invariant 6)."""
    return tuple(run_ids) if run_stage_due(run_ids, start_tree, head_tree, verified_tree) else ()


def run_stage_unavailable(changed: str) -> str:
    """Why the controls of the run's end didn't run: the environment changed since the last
    verification, before any of them did (exit 40). No control is to blame."""
    return (
        f"Los controles del final del run no se ejecutaron: {changed}. Ninguno tiene la culpa, "
        "y el trabajo está en su rama."
    )


def run_stage_waits_problem(control_id: str, scenarios: Sequence[str]) -> str:
    """Why a `run` control can't hold a person's test that waits for a scenario: that test is
    part of the scenario's green, which only an attempt gives (ADR-0026)."""
    named = sorted(dict.fromkeys(scenarios))
    joined = ", ".join(named[:-1]) + f" y {named[-1]}" if len(named) > 1 else "".join(named)
    return (
        f"El control {control_id} tiene tests que esperan a {joined}: déjalo en `attempt`, o pon "
        "esos tests en un control de `attempt`."
    )


@dataclass(frozen=True)
class RunStageVerdict:
    """What the check at the run's end blocks with: the controls, in the order of the
    configuration, and why each one."""

    blocked: tuple[str, ...] = ()
    reasons: Mapping[str, str] = field(default_factory=dict)


def spoiled_reason(*, tampered: bool, environment: str | None) -> str | None:
    """Why nothing of the check at the run's end can be believed, if anything: the state changed
    while it ran, or the environment was left changed."""
    if tampered:
        return TAMPERED_REASON
    return f"{ENVIRONMENT_REASON}: {environment}" if environment else None


def run_stage_blocked(
    failed: Mapping[str, str],
    waits: Mapping[str, Sequence[str]],
    *,
    ran: Sequence[str],
    order: Sequence[str],
    spoiled: str | None = None,
) -> RunStageVerdict:
    """What blocks at the run's end.

    `failed` are the blocking controls that failed, with why; `waits`, the scenarios each `run`
    control found a person's test waiting for, which it can't hold. A state changed while they
    ran, or an environment left changed (`spoiled_reason`), blocks every control that ran:
    nothing of that run can be believed, the measuring ones' included.
    """
    reasons: dict[str, str] = {}
    for control_id, scenarios in waits.items():
        if scenarios:
            reasons[control_id] = run_stage_waits_problem(control_id, scenarios)
    for control_id, why in failed.items():
        reasons.setdefault(control_id, why)
    if spoiled is not None:
        for control_id in ran:
            reasons[control_id] = spoiled
    blocked = tuple(cid for cid in order if cid in reasons)
    return RunStageVerdict(blocked, {cid: reasons[cid] for cid in blocked})


def run_stage_record(head: str, tree: str, verdict: RunStageVerdict, step: str) -> dict[str, Any]:
    """What the state keeps of the check at the run's end: over which HEAD and tree, what
    blocked and why, and where its reports are."""
    return {
        "head": head,
        "tree": tree,
        "blocked": list(verdict.blocked),
        "reasons": dict(verdict.reasons),
        "step": step,
    }


def run_stage_failed_ids(record: Mapping[str, Any] | None, head_tree: str) -> tuple[str, ...]:
    """The `run` controls that failed over HEAD's tree: what every exit and pause after the
    check at the run's end tells. A check of another tree says nothing of this one."""
    if not record or record.get("tree") != head_tree:
        return ()
    blocked = record.get("blocked")
    return tuple(str(cid) for cid in blocked) if isinstance(blocked, list) else ()


# The suggestion: Lictor proposes with the run's measure; the person decides.

MIN_VERIFICATIONS = 10
MIN_TOTAL_MS = 60_000
MIN_SHARE = 0.05


@dataclass(frozen=True)
class ControlRuns:
    """What a run measured of a control: its executions, how long they took and how many of
    them failed."""

    control_id: str
    runs: int
    total_ms: int
    failed: int


@dataclass(frozen=True)
class StageSuggestion:
    """An `attempt` control the run's measure says could run at its end."""

    control_id: str
    runs: int
    total_ms: int

    @property
    def text(self) -> str:
        each = duration_text(self.total_ms // max(self.runs, 1))
        return (
            f"{self.control_id} tardó {each} \N{MULTIPLICATION SIGN} {self.runs} ejecuciones "
            f'({duration_text(self.total_ms)}) y no falló en ninguna: con `"stage": "run"` '
            "correría una vez al final. Si entonces falla, ningún escenario se culpa y lo arreglas "
            "tú."
        )


def _movable(control: Control, controls: Sequence[Control], waited: Collection[str]) -> bool:
    """A command control of the attempt that nothing of the attempt reads, where no person's
    test waits, without `agent_fix` nor `min_score`, and not the API's."""
    if not isinstance(control, CommandControl) or control.stage != ATTEMPT:
        return False
    read = any(isinstance(c, ReaderControl) and c.reads == control.id for c in controls)
    return (
        not read
        and control.id not in waited
        and control.agent_fix is None
        and control.min_score is None
        and control.report != "api"
    )


def stage_suggestions(
    controls: Sequence[Control],
    measured: Sequence[ControlRuns],
    *,
    verifications: int,
    verify_ms: int,
    waited: Collection[str] = (),
) -> tuple[StageSuggestion, ...]:
    """The `attempt` controls the run's measure says could move to `run`: movable, never failed
    in a run of at least ten verifications, and heavy (a minute and 5 % of the verification)."""
    if verifications < MIN_VERIFICATIONS:
        return ()
    by_id = {runs.control_id: runs for runs in measured}
    found: list[StageSuggestion] = []
    for control in controls:
        runs = by_id.get(control.id)
        if runs is None or runs.failed or not _movable(control, controls, waited):
            continue
        if runs.total_ms < MIN_TOTAL_MS or runs.total_ms < MIN_SHARE * verify_ms:
            continue
        found.append(StageSuggestion(control.id, runs.runs, runs.total_ms))
    return tuple(found)
