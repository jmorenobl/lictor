"""Why `lictor run` refuses to resume, and how a paused run explains its exit.

The rules themselves live in the domain (`anchor_problems`, `baseline_head_accepted`); these tests
fix the order `cli.py` asks them in and what it accepts besides the anchored head, against a
runtime of doubles: the repro cases prove the same end to end, at a hundred times the cost.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from lictor import cli
from lictor.adapters.store.clock import FixedClock
from lictor.application.seal import hash_file
from lictor.application.usecases.preconditions import (
    PreconditionCheck,
    PreconditionsReport,
    PreconditionsRequest,
)
from lictor.bootstrap import BootstrapResult
from lictor.domain.budget import Budget
from lictor.domain.declared_conflict import (
    conflict_record,
    judge_declaration,
    read_declaration,
    sealed_conflict_note,
)
from lictor.domain.model import Event, PreconditionProblem
from lictor.domain.progress import RunProgress, StatusView
from lictor.domain.rules import ANCHOR_FORMAT, run_outcome
from lictor.domain.run_standing import refusal_text
from lictor.resumption import resume_refusal

HEAD = "a" * 40
MOVED = "b" * 40
VERIFIED = "c" * 40
TREE = "t" * 40
OTHER_TREE = "u" * 40
REPO = "fingerprint-0"


@dataclass
class _Vcs:
    """Only what a resume reads from the repository."""

    head: str = HEAD
    repo: str = REPO
    parents: dict[str, str] = field(default_factory=dict)
    trees: dict[str, str] = field(default_factory=dict)
    changed: list[str] = field(default_factory=list)
    # HEAD's trailers, by key: what a registration on the anchor names (0.33.0).
    trailers: dict[str, list[str]] = field(default_factory=dict)

    def get_head_sha(self) -> str:
        return self.head

    def get_trailers(self, key: str, commit_ref: str | None = None) -> list[str]:
        return list(self.trailers.get(key, []))

    def fingerprint(self) -> str:
        return self.repo

    def parent_of(self, rev: str) -> str:
        return self.parents.get(self.head if rev == "HEAD" else rev, "")

    def get_tree(self, rev: str) -> str:
        return self.trees.get(self.head if rev == "HEAD" else rev, TREE)

    def status(self) -> list[str]:
        return list(self.changed)


@dataclass
class _SpecSource:
    seal_holds: bool = True

    def verify_seal(self, project_root: Path, driver_paths: Sequence[str]) -> bool:
        return self.seal_holds


@dataclass
class _Preconditions:
    problems: tuple[PreconditionProblem, ...] = ()
    requests: list[PreconditionsRequest] = field(default_factory=list)

    def execute(self, request: PreconditionsRequest) -> PreconditionsReport:
        self.requests.append(request)
        return PreconditionsReport(checks=(PreconditionCheck("x", problems=self.problems),))


@dataclass
class _Journal:
    recorded: list[Event] = field(default_factory=list)

    def append(self, event: Event) -> None:
        self.recorded.append(event)

    def events(self, run_id: str | None = None) -> list[Event]:
        return [e for e in self.recorded if run_id is None or e.runid == run_id]


@dataclass
class _Reports:
    """Every rebuild of `report.md`: each pause rebuilds it (P5 of 0.32.0)."""

    runs: list[str | None] = field(default_factory=list)

    def execute(self, request: Any) -> None:
        self.runs.append(request.run_id)


@dataclass
class _Runtime:
    vcs: _Vcs = field(default_factory=_Vcs)
    build_report: _Reports = field(default_factory=_Reports)
    config_hash: str = "config-0"
    spec_source: _SpecSource = field(default_factory=_SpecSource)
    preconditions: _Preconditions = field(default_factory=_Preconditions)
    event_log: _Journal = field(default_factory=_Journal)
    clock: FixedClock = field(default_factory=FixedClock)
    graph_context: SimpleNamespace = field(
        default_factory=lambda: SimpleNamespace(
            paths_driver=["tests/acceptance/"],
            project_root=Path("/proyecto"),
            invocation=SimpleNamespace(begin=lambda *_: None),
        )
    )

    # The commits whose `lictor.json` allows an assertion without a terminal, and whether the
    # tree's says so (0.38.2).
    allowing: frozenset[str] = frozenset()
    in_tree: bool = False

    @property
    def config(self) -> SimpleNamespace:
        return SimpleNamespace(assertion=SimpleNamespace(unattended=self.in_tree))

    def unattended_at(self, rev: str) -> bool:
        return rev in self.allowing

    def as_bootstrap(self) -> BootstrapResult:
        return cast(BootstrapResult, self)

    def stops(self) -> list[dict[str, object]]:
        return [e.data for e in self.event_log.recorded if e.type == "lictor.run.stopped.v1"]


def _anchor(**changes: str) -> dict[str, str]:
    return {"head": HEAD, "seal": "", "repo": REPO, "format": ANCHOR_FORMAT, **changes}


def _values(**changes: Any) -> dict[str, Any]:
    return {"anchor": _anchor(), "config_hash": "config-0", **changes}


UNDO_OR_START_OVER = "Si fuiste tú, deshazlo y relanza, o empieza de nuevo con `lictor run --new`."


def _refusal(
    runtime: _Runtime, root: Path, values: dict[str, Any], pending: str | None = None
) -> str | None:
    """What `lictor run` says when it refuses, for a run launched inside its worktree."""
    refusal = resume_refusal(runtime.as_bootstrap(), root, values, pending)
    return None if refusal is None else refusal_text(refusal, None)


def test_a_run_that_nothing_touched_resumes(tmp_path: Path) -> None:
    assert _refusal(_Runtime(), tmp_path, _values()) is None


def test_a_run_not_yet_anchored_compares_nothing(tmp_path: Path) -> None:
    """Before `preflight` there is no anchor: whoever started the run, nothing to compare."""
    runtime = _Runtime(vcs=_Vcs(head=MOVED, repo="otro"))

    assert _refusal(runtime, tmp_path, {"anchor": {}}) is None


def test_an_anchor_from_an_older_version_is_not_read_as_tampering(tmp_path: Path) -> None:
    runtime = _Runtime(vcs=_Vcs(repo="otro"))
    anchor = _anchor()
    del anchor["format"]

    reason = _refusal(runtime, tmp_path, _values(anchor=anchor))

    assert reason is not None
    assert "versión anterior de Lictor" in reason
    assert "`lictor run --new`" in reason
    assert "fuiste tú" not in reason


def test_changed_control_files_come_first_whatever_else_changed(tmp_path: Path) -> None:
    """They are read without git: nothing that runs git may go before them."""
    runtime = _Runtime(vcs=_Vcs(repo="otro", head=MOVED, changed=["x.py"]))
    runtime.config_hash = "config-1"

    reason = _refusal(runtime, tmp_path, _values())

    assert reason is not None
    assert reason.startswith("cambiaron los ficheros de control de .git")
    assert UNDO_OR_START_OVER in reason


def test_a_changed_configuration_refuses_before_the_repository(tmp_path: Path) -> None:
    runtime = _Runtime(vcs=_Vcs(head=MOVED))
    runtime.config_hash = "config-1"

    reason = _refusal(runtime, tmp_path, _values())

    assert reason is not None
    assert reason.startswith("la configuración cambió a mitad de ejecución")


def test_a_moved_head_is_refused_naming_both_commits(tmp_path: Path) -> None:
    reason = _refusal(_Runtime(vcs=_Vcs(head=MOVED)), tmp_path, _values())

    assert reason == (
        f"HEAD está en {MOVED[:12]} y la ejecución lo dejó en {HEAD[:12]}. {UNDO_OR_START_OVER}"
    )


def test_the_last_verified_candidate_is_accepted_as_head(tmp_path: Path) -> None:
    """A kill between advancing the branch and checkpointing leaves HEAD on the candidate."""
    runtime = _Runtime(vcs=_Vcs(head=VERIFIED))
    verified = _values(last_verify={"candidate": {"sha": VERIFIED}})

    assert _refusal(runtime, tmp_path, verified) is None
    assert _refusal(runtime, tmp_path, _values(last_verify={"candidate": None})) is not None


@pytest.mark.parametrize(
    ("pending", "parent", "tree", "accepted"),
    [
        ("red_check", HEAD, TREE, True),
        ("implement", HEAD, TREE, False),
        ("red_check", VERIFIED, TREE, False),
        ("red_check", HEAD, OTHER_TREE, False),
    ],
)
def test_a_registration_on_the_anchored_head_is_accepted_only_with_red_check_pending(
    tmp_path: Path, pending: str, parent: str, tree: str, accepted: bool
) -> None:
    vcs = _Vcs(head=MOVED, parents={MOVED: parent}, trees={MOVED: tree})

    reason = _refusal(_Runtime(vcs=vcs), tmp_path, _values(), pending)

    assert (reason is None) is accepted


@pytest.mark.parametrize(("sealed", "accepted"), [(False, True), (True, False)])
def test_the_drivers_commit_is_accepted_only_before_sealing(
    tmp_path: Path, sealed: bool, accepted: bool
) -> None:
    """The driver commits inside its node: the checkpoint only knows the tree it was built from."""
    vcs = _Vcs(head=MOVED, trees={MOVED: OTHER_TREE})
    values = _values(attempt_tree=OTHER_TREE, seal_ok=sealed)

    reason = _refusal(_Runtime(vcs=vcs), tmp_path, values)

    assert (reason is None) is accepted


def test_a_driver_tree_other_than_the_attempts_is_refused(tmp_path: Path) -> None:
    vcs = _Vcs(head=MOVED, trees={MOVED: OTHER_TREE})

    assert _refusal(_Runtime(vcs=vcs), tmp_path, _values(attempt_tree=TREE)) is not None


def test_a_seal_file_other_than_the_anchored_one_is_refused(tmp_path: Path) -> None:
    seal = tmp_path / ".lictor" / "seal.json"
    seal.parent.mkdir()
    seal.write_text('{"files": {}}', encoding="utf-8")
    values = _values(anchor=_anchor(seal=hash_file(seal)))
    assert _refusal(_Runtime(), tmp_path, values) is None

    seal.write_text('{"files": {"x": "y"}}', encoding="utf-8")
    reason = _refusal(_Runtime(), tmp_path, values)

    assert reason is not None
    assert ".lictor/seal.json no es el que escribió la ejecución" in reason


def test_a_sealed_spec_or_driver_that_changed_is_refused(tmp_path: Path) -> None:
    runtime = _Runtime(spec_source=_SpecSource(seal_holds=False))

    assert _refusal(runtime, tmp_path, _values(seal_ok=False)) is None
    reason = _refusal(runtime, tmp_path, _values(seal_ok=True))

    assert reason is not None
    assert reason.startswith("la especificación o el driver cambiaron a mitad de ejecución")


def test_uncommitted_changes_are_refused_naming_them(tmp_path: Path) -> None:
    runtime = _Runtime(vcs=_Vcs(changed=["src/a.py", "notas.txt"]))

    reason = _refusal(runtime, tmp_path, _values())

    assert reason is not None
    assert reason.startswith("hay cambios sin confirmar: src/a.py, notas.txt.")


def _snapshot(values: dict[str, Any], *nodes: str, interrupts: Sequence[Any] = ()) -> Any:
    tasks = [SimpleNamespace(interrupts=list(interrupts))] if interrupts else []
    return SimpleNamespace(values=values, next=tuple(nodes), tasks=tasks)


def test_the_resume_guard_refuses_with_10_and_says_why_in_the_journal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runtime = _Runtime(vcs=_Vcs(head=MOVED))

    code = cli._check_resume_guard(runtime.as_bootstrap(), tmp_path, "r1", _snapshot(_values()))

    assert code == 10
    [stop] = runtime.stops()
    assert stop["exit_code"] == 10
    assert str(stop["reason"]).startswith("HEAD está en")
    assert capsys.readouterr().err.startswith("Error: HEAD está en")
    assert runtime.preconditions.requests == [], "a refused run checks nothing else"


def test_the_resume_guard_passes_the_pending_node_to_the_anchor(tmp_path: Path) -> None:
    vcs = _Vcs(head=MOVED, parents={MOVED: HEAD})
    runtime = _Runtime(vcs=vcs)

    snapshot = _snapshot(_values(), "red_check")

    assert cli._check_resume_guard(runtime.as_bootstrap(), tmp_path, "r1", snapshot) is None


@pytest.mark.parametrize(("kind", "code"), [("environment", 40), ("config", 10)])
def test_the_resume_guard_refuses_on_a_precondition_by_who_has_to_fix_it(
    tmp_path: Path, kind: Any, code: int
) -> None:
    runtime = _Runtime(preconditions=_Preconditions((PreconditionProblem(kind, "falta git"),)))

    got = cli._check_resume_guard(runtime.as_bootstrap(), tmp_path, "r1", _snapshot(_values()))

    assert got == code
    assert runtime.stops() == [{"exit_code": code, "reason": "no se puede reanudar: falta git"}]


def test_the_resume_guard_checks_preconditions_without_the_tree_or_a_new_environment(
    tmp_path: Path,
) -> None:
    """The tree was checked with what a crash may leave; the environment is the run's own."""
    runtime = _Runtime()

    assert cli._check_resume_guard(runtime.as_bootstrap(), tmp_path, "r1", _snapshot({})) is None

    [request] = runtime.preconditions.requests
    assert (request.run_id, request.clean_tree, request.environment) == ("r1", False, "none")
    # Only the `attempt` controls' programs: one `check` uses can't stop a resume (ADR-0007).
    assert request.check_stage is False
    assert runtime.stops() == []


def _paused(reason: str | None, detail: str = "") -> Any:
    value = {"reason": reason, "detail": detail} if reason else {"detail": detail}
    return _snapshot({}, "pause", interrupts=[SimpleNamespace(value=value)])


def test_a_run_without_interrupts_has_no_pause_code() -> None:
    runtime = _Runtime()

    assert cli._paused_exit_code(runtime.as_bootstrap(), "r1", _snapshot({}, "verify")) is None
    assert runtime.stops() == []


@pytest.mark.parametrize(
    ("reason", "code", "says"),
    [
        ("branch_blocked", 10, "Ejecución detenida antes de avanzar la rama"),
        ("agent_unavailable", 40, "el agente no está disponible"),
        ("agent_not_started", 40, "no se pudo lanzar el proceso del agente"),
        ("rate_limited", 50, "pausada por límite de cuota"),
        (None, 50, "pausada por límite de cuota"),
        ("budget", 60, "Ejecución pausada por presupuesto"),
    ],
)
def test_a_paused_run_exits_by_why_it_stopped_and_records_it(
    reason: str | None, code: int, says: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """M4 (phase 2 of the audit): a pause says why, in the journal and on stderr; the repro case of
    the quota's stop (`test_m4_rate_limit_stop_is_recorded`) came down to these rows."""
    runtime = _Runtime()

    got = cli._paused_exit_code(runtime.as_bootstrap(), "r1", _paused(reason, "src/a.py cambió"))

    assert got == code
    [stop] = runtime.stops()
    assert stop["exit_code"] == code
    assert says in str(stop["reason"])
    err = capsys.readouterr().err
    assert says in err
    assert "src/a.py cambió" in err


def test_a_budget_pause_before_the_driver_says_so(capsys: pytest.CaptureFixture[str]) -> None:
    """aip §9.1 (0.36.0): no scenario was in course; the driver wasn't called."""
    runtime = _Runtime()
    value = {
        "reason": "budget",
        "detail": "esta invocación lleva 0,05 $",
        "resume_to": "build_driver",
    }
    snapshot = _snapshot({}, "pause", interrupts=[SimpleNamespace(value=value)])

    assert cli._paused_exit_code(runtime.as_bootstrap(), "r1", snapshot) == 60
    [stop] = runtime.stops()
    assert "se detuvo antes de llamar al driver y esta invocación lleva 0,05 $" in stop["reason"]
    assert "terminó el escenario" not in capsys.readouterr().err


def test_a_pause_of_the_persons_harness_names_the_rewritten_command_and_its_remedies(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """0.37.0, §2.4 with C5 and D6: 40, the hook honouring `LICTOR_AGENT_ROLE` first."""
    runtime = _Runtime()
    refusal = {"kind": "rewritten", "asked": "uv run pytest -q", "denied": "rtk uv run pytest -q"}
    value = {"reason": "harness_blocked", "detail": "texto del agente", "refusal": refusal}
    snapshot = _snapshot({}, "pause", interrupts=[SimpleNamespace(value=value)])

    assert cli._paused_exit_code(runtime.as_bootstrap(), "r1", snapshot) == 40
    [stop] = runtime.stops()
    reason = str(stop["reason"])
    assert "reescribió `uv run pytest -q`" in reason
    assert reason.index("LICTOR_AGENT_ROLE") < reason.index("en tus ajustes de usuario")
    assert "una regla en los ajustes del proyecto no se aplica en un run" in reason
    assert "texto del agente" not in capsys.readouterr().err


@pytest.mark.parametrize("reason", ["branch_blocked", "budget", "rate_limited"])
def test_a_pause_after_a_seal_with_a_conflict_tells_it(
    reason: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """F3 of the review: every exit after the seal tells the conflict, the pauses' too."""
    conflict = judge_declaration(
        read_declaration('{"scenarios": ["RIT-003"]}'),
        role="driver",
        pending={"RIT-003"},
        driver_roots=(),
    )
    sealed = {"sealed_conflict": conflict_record(conflict)}
    snapshot = _snapshot(sealed, "pause", interrupts=[SimpleNamespace(value={"reason": reason})])
    runtime = _Runtime()

    cli._paused_exit_code(runtime.as_bootstrap(), "r1", snapshot)

    note = sealed_conflict_note(conflict)
    [stop] = runtime.stops()
    assert str(stop["reason"]).endswith(note)
    assert capsys.readouterr().err.count(note) == 1


def test_a_blocked_branch_keeps_its_detail_in_the_recorded_reason() -> None:
    runtime = _Runtime()

    cli._paused_exit_code(runtime.as_bootstrap(), "r1", _paused("branch_blocked", "README.md"))

    [stop] = runtime.stops()
    assert "README.md" in str(stop["reason"])
    assert "lo verificado se conserva" in str(stop["reason"])


def test_the_commands_budget_goes_over_what_lictor_json_writes() -> None:
    """S61: `--max-cost` and `--max-minutes` change only what they give."""
    written = Budget(cost_usd=5.0, minutes=30)

    assert cli._RunBudget(2.0).over(written) == Budget(2.0, 30)
    assert cli._RunBudget(minutes=10).over(written) == Budget(5.0, 10)
    assert cli._RunBudget().over(written) == written


def test_status_json_gives_the_reasons_of_what_is_still_in_quarantine() -> None:
    """M5 of the code review: the state keeps the reason of a scenario that left (S70)."""
    view = StatusView(
        run_id="r",
        next_nodes=(),
        values={
            "status": {"A": "green", "B": "quarantined"},
            "reasons": {"A": "spec_conflict", "B": "intentos agotados"},
        },
        progress=RunProgress(),
        by_hand=frozenset(),
        max_attempts=3,
        max_driver_attempts=2,
    )

    assert cli._status_payload(view, cli._People())["reasons"] == {"B": "intentos agotados"}


def test_status_json_gives_each_roles_calls_turns_and_cost_by_model() -> None:
    """aip §6.7: the journal's finished calls, by role, model and effort."""
    progress = RunProgress()
    for scenario, data in (
        (None, {"role": "driver", "model": "m-d-1", "effort": "high", "turns": 5, "cost_usd": 1.0}),
        ("A", {"role": "implement", "model": "m-i-1", "turns": 3, "cost_usd": 0.5}),
        ("A", {"role": "refactor", "model": "m-r-1", "turns": 2, "cost_usd": 0.25}),
    ):
        progress.observe(
            Event(
                id="e",
                type="lictor.agent.finished.v1",
                source="lictor/test",
                time="2026-12-15T10:00:00Z",
                runid="r",
                scenarioid=scenario,
                data=data,
            )
        )
    view = StatusView(
        run_id="r",
        next_nodes=(),
        values={},
        progress=progress,
        by_hand=frozenset(),
        max_attempts=3,
        max_driver_attempts=2,
    )

    assert cli._status_payload(view, cli._People())["by_role_model"] == [
        {
            "role": "driver",
            "model": "m-d-1",
            "effort": "high",
            "calls": 1,
            "turns": 5,
            "cost_usd": 1.0,
        },
        {
            "role": "implement",
            "model": "m-i-1",
            "effort": None,
            "calls": 1,
            "turns": 3,
            "cost_usd": 0.5,
        },
        {
            "role": "refactor",
            "model": "m-r-1",
            "effort": None,
            "calls": 1,
            "turns": 2,
            "cost_usd": 0.25,
        },
    ]


def test_m4_a_finished_run_says_its_reason_on_stdout_if_green_and_as_an_error_if_not(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The last line of a run is its reason: a green run says so, any other names what failed.

    Two whole runs of `test_phase2_diagnostics.py` lowered (M4); the reasons are `run_outcome`'s.
    """
    green = run_outcome({"IVA-001": "green", "IVA-002": "green", "IVA-003": "green"}, {})

    assert cli._finished_exit_code({"exit_code": green[0], "exit_reason": green[1]}) == 0
    said = capsys.readouterr()
    assert said.out == "Ejecución completada: 3 escenarios en verde\n"
    assert said.err == ""

    code, reason = run_outcome({"IVA-001": "quarantined"}, {"IVA-001": "intentos agotados"})

    assert cli._finished_exit_code({"exit_code": code, "exit_reason": reason}) == 30
    said = capsys.readouterr()
    assert said.out == ""
    assert said.err == f"Error: {reason}\n"
    assert "IVA-001" in said.err
