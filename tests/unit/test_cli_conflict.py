"""How `lictor run` pauses for a driver sealed with a conflict, and takes a person's decision.

0.32.0, amendment of ADR-0004: the guard first (10), then the decision the pause waits for (11);
the same decision again changes nothing, another one is 10 (N3, N5). Against the doubles of
`test_cli_resume.py`: the repro cases prove the same end to end.
"""

from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from lictor import cli
from lictor.adapters.store.clock import FixedClock
from lictor.application.events import new_event
from lictor.domain.conflict_pause import CONFLICT_DECIDED, Decision
from lictor.domain.declared_conflict import conflict_record, judge_declaration, read_declaration
from lictor.domain.progress import RunProgress, StatusView
from tests.unit.test_cli_resume import MOVED, _Runtime, _snapshot, _values, _Vcs

_SEALED = conflict_record(
    judge_declaration(
        read_declaration('{"scenarios": ["RIT-003", "CON-006"], "reason": "choca"}'),
        role="driver",
        pending={"RIT-003", "SUS-003"},
        driver_roots=(),
    )
)


def _awaiting(**changes: Any) -> dict[str, Any]:
    """The state of a run paused for the conflict its driver was sealed with."""
    return _values(
        agent_signal="sealed_conflict",
        sealed_conflict=_SEALED,
        status={"RIT-003": "pending", "SUS-003": "pending", "CON-006": "green"},
        scenarios=[{"id": "RIT-003"}, {"id": "SUS-003"}, {"id": "CON-006"}],
        **changes,
    )


@dataclass
class _Graph:
    """Records what a resume invokes; the run ends at once, or stands at `then` after it."""

    invoked: list[Any] = field(default_factory=list)
    then: Any = None

    def invoke(self, value: Any, **_: Any) -> None:
        self.invoked.append(value)

    def get_state(self, **_: Any) -> Any:
        if self.then is not None:
            return self.then
        return SimpleNamespace(values={"exit_code": 0, "exit_reason": ""}, next=(), tasks=[])


def _resume(
    runtime: _Runtime,
    root: Path,
    snapshot: Any,
    decision: Decision | None = None,
    then: Any = None,
) -> tuple[int, _Graph]:
    graph = _Graph(then=then)
    answer = cli._Answer(decision)
    code = cli._resume_run(runtime.as_bootstrap(), graph, "r1", root, snapshot, answer)
    return code, graph


def _conflict_snapshot(**changes: Any) -> Any:
    pause = SimpleNamespace(value={"reason": "sealed_conflict"})
    return _snapshot(_awaiting(**changes), "pause", interrupts=[pause])


@pytest.fixture
def named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_run_name", lambda _root: "fase10")


@pytest.mark.usefixtures("named")
def test_the_conflict_pause_exits_11_and_rebuilds_the_report(
    capsys: pytest.CaptureFixture[str],
) -> None:
    runtime = _Runtime()

    got = cli._paused_exit_code(runtime.as_bootstrap(), "r1", _conflict_snapshot())

    assert got == 11
    [stop] = runtime.stops()
    assert stop["pause"] == "sealed_conflict"
    assert stop["pending"] == ["RIT-003"]
    assert stop["conflict"] == _SEALED
    assert runtime.build_report.runs == ["r1"], "every pause rebuilds report.md (P5)"
    err = capsys.readouterr().err
    assert "`lictor run --branch fase10 --conflict dismiss`" in err
    assert "`lictor run --branch fase10 --conflict hold --hold RIT-003`" in err
    assert "--new --branch fase10 --replace" in err
    assert "/proyecto/.lictor/report.md" in err
    assert "El driver declaró" not in err, "the pause says the conflict once, its own way"


def test_the_pause_is_recorded_before_it_is_told(monkeypatch: pytest.MonkeyPatch) -> None:
    """M7 of the code review: `run.stopped` makes the terminal say the `⏸` line, which has to
    head the long text with the commands, not follow it."""
    runtime = _Runtime()
    order: list[str] = []
    monkeypatch.setattr(cli.typer, "echo", lambda *_a, **_k: order.append("echo"))
    monkeypatch.setattr(runtime.event_log, "append", lambda _e: order.append("stopped"))

    cli._paused_exit_code(runtime.as_bootstrap(), "r1", _conflict_snapshot())

    assert order == ["stopped", "echo"]


def test_every_pause_rebuilds_the_report() -> None:
    """P5: the note of 0.31.0 pointed every pause to a report of the run before."""
    runtime = _Runtime()
    snapshot = _snapshot({}, "pause", interrupts=[SimpleNamespace(value={"reason": "budget"})])

    cli._paused_exit_code(runtime.as_bootstrap(), "r1", snapshot)

    assert runtime.build_report.runs == ["r1"]


@pytest.mark.usefixtures("named")
def test_a_resume_without_a_decision_repeats_the_pause_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """M9: no `run.resumed`, no `run.stopped` per try, nothing invoked."""
    runtime = _Runtime()

    code, graph = _resume(runtime, tmp_path, _conflict_snapshot())

    assert code == 11
    assert graph.invoked == []
    assert runtime.event_log.recorded == []
    assert "--conflict dismiss" in capsys.readouterr().err


def test_a_decision_is_the_pauses_answer(tmp_path: Path) -> None:
    runtime = _Runtime()
    decision = Decision("hold", ("RIT-003", "SUS-003"))

    code, graph = _resume(runtime, tmp_path, _conflict_snapshot(), decision)

    assert code == 0
    [command] = graph.invoked
    assert command.resume == {"decision": "hold", "held": ["RIT-003", "SUS-003"]}
    [resumed] = runtime.event_log.recorded
    assert resumed.data["decision"] == {"decision": "hold", "held": ["RIT-003", "SUS-003"]}


def test_a_decision_reaches_a_pause_a_kill_left_without_its_interrupt(tmp_path: Path) -> None:
    """Killed between the red check's checkpoint and the interrupt: it runs up to it first."""
    runtime = _Runtime()
    snapshot = _snapshot(_awaiting(), "pause")

    _, graph = _resume(runtime, tmp_path, snapshot, Decision("dismiss"))

    assert graph.invoked[0] is None
    assert graph.invoked[1].resume == {"decision": "dismiss", "held": []}


@pytest.mark.usefixtures("named")
def test_without_a_decision_a_kill_before_the_interrupt_records_the_pause_as_the_first_launch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """I2 of the code review: it said «Detalle en report.md» of a report nobody built, and its
    journal had no `run.stopped`. It runs up to the interrupt, which spends nothing, and stops."""
    runtime = _Runtime()
    killed = _snapshot(_awaiting(), "pause")

    code, graph = _resume(runtime, tmp_path, killed, then=_conflict_snapshot())

    assert code == 11
    assert graph.invoked == [None], "up to the interrupt, and no answer to it"
    [stop] = runtime.stops()
    assert stop["pause"] == "sealed_conflict"
    assert stop["pending"] == ["RIT-003"]
    assert runtime.build_report.runs == ["r1"]
    assert "`lictor run --branch fase10 --conflict dismiss`" in capsys.readouterr().err


def _decided(decision: Decision) -> Any:
    """The journal's `conflict.decided` of a kill that fell before the decision's checkpoint."""
    return new_event(
        FixedClock(), CONFLICT_DECIDED, "r1", data={**decision.record(), "conflict": _SEALED}
    )


def test_a_decision_only_the_journal_kept_is_applied_again_without_the_option(
    tmp_path: Path,
) -> None:
    """M2: killed after `conflict.decided` and before its checkpoint, the decision was taken."""
    runtime = _Runtime()
    held = Decision("hold", ("RIT-003",))
    runtime.event_log.append(_decided(held))

    code, graph = _resume(runtime, tmp_path, _conflict_snapshot())

    assert code == 0
    [command] = graph.invoked
    assert command.resume == held.record()


def test_another_decision_than_the_one_the_journal_kept_is_10_and_names_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """M2: the journal had `hold` and then `dismiss`; a decision isn't changed."""
    runtime = _Runtime()
    runtime.event_log.append(_decided(Decision("hold", ("RIT-003",))))

    code, graph = _resume(runtime, tmp_path, _conflict_snapshot(), Decision("dismiss"))

    assert code == 10
    assert graph.invoked == []
    assert "(`--conflict hold --hold RIT-003`)" in capsys.readouterr().err
    assert runtime.stops() == [], "M8: it writes nothing; the run still waits with 11"


@pytest.mark.parametrize(
    ("held", "says"),
    [(("ZZZ-001",), "ZZZ-001 no es un escenario"), (("CON-006",), "CON-006 ya está en verde")],
)
def test_holding_what_isnt_pending_is_refused_and_the_pause_stays(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], held: tuple[str, ...], says: str
) -> None:
    runtime = _Runtime()

    code, graph = _resume(runtime, tmp_path, _conflict_snapshot(), Decision("hold", held))

    assert code == 10
    assert graph.invoked == []
    assert says in capsys.readouterr().err
    assert runtime.event_log.recorded == [], "M8: nothing written"


def test_the_guard_goes_before_the_missing_decision(tmp_path: Path) -> None:
    """N5: a moved HEAD is 10 with its remedy, before the 11 that asks for a decision."""
    runtime = _Runtime(vcs=_Vcs(head=MOVED))

    code, graph = _resume(runtime, tmp_path, _conflict_snapshot())

    assert code == 10
    assert graph.invoked == []


def test_the_same_decision_again_after_its_checkpoint_changes_nothing(tmp_path: Path) -> None:
    """N3: whoever relaunches can't know on which side of the checkpoint a kill fell."""
    runtime = _Runtime()
    recorded = {"decision": "hold", "held": ["SUS-003", "RIT-003"]}
    snapshot = _snapshot(_values(conflict_decision=recorded), "implement")

    code, graph = _resume(runtime, tmp_path, snapshot, Decision("hold", ("RIT-003", "SUS-003")))

    assert code == 0
    assert graph.invoked == [None]
    assert "decision" not in runtime.event_log.recorded[0].data


@pytest.mark.parametrize(
    ("recorded", "says"),
    [
        ({"decision": "hold", "held": ["RIT-003", "SUS-003"]}, "--conflict hold --hold RIT-003"),
        (None, "no está pausada por un conflicto del driver"),
    ],
)
def test_another_decision_or_one_with_nothing_to_decide_is_10(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], recorded: Any, says: str
) -> None:
    runtime = _Runtime()
    snapshot = _snapshot(_values(conflict_decision=recorded), "implement")

    code, graph = _resume(runtime, tmp_path, snapshot, Decision("hold", ("RIT-003",)))

    assert code == 10
    assert graph.invoked == []
    assert says in capsys.readouterr().err
    assert runtime.event_log.recorded == [], "M8: a report would say 10 of a run that waits"


def test_status_json_says_what_a_paused_run_waits_for() -> None:
    """M13: `status --json` alone tells why an 11 goes on, and what was held."""
    view = StatusView(
        run_id="r",
        next_nodes=("pause",),
        values=_awaiting(excluded={}),
        progress=RunProgress(),
        by_hand=frozenset(),
        max_attempts=3,
        max_driver_attempts=2,
        name="fase10",
    )

    payload = cli._status_payload(view, cli._People())

    awaiting = payload["awaiting_decision"]
    assert awaiting["pending"] == ["RIT-003"]
    assert awaiting["conflict"] == _SEALED
    assert awaiting["commands"] == [
        "`lictor run --branch fase10 --conflict dismiss`",
        "`lictor run --branch fase10 --conflict hold --hold RIT-003`",
    ]
    assert payload["excluded"] == {}
    done = StatusView(
        run_id="r",
        next_nodes=(),
        values={"excluded": {"RIT-003": "held", "MAX-001": "to_assert"}},
        progress=RunProgress(),
        by_hand=frozenset(),
        max_attempts=3,
        max_driver_attempts=2,
    )
    assert cli._status_payload(done, cli._People())["awaiting_decision"] is None
    assert cli._status_payload(done, cli._People())["excluded"] == {
        "RIT-003": "held",
        "MAX-001": "to_assert",
    }


@pytest.mark.parametrize(
    ("argv", "says"),
    [
        (["--conflict", "dismiss", "--new"], "una ejecución nueva"),
        (["--hold", "RIT-003"], "`--hold` va con `--conflict hold`"),
        (["--conflict", "hold"], "necesita los escenarios"),
        (["--conflict", "seguir"], "es `dismiss` o `hold`"),
        (["--conflict", "dismiss", "--hold", "RIT-003"], "no con `--conflict dismiss`"),
    ],
)
def test_run_refuses_options_that_dont_make_a_decision(
    tmp_path: Path, argv: list[str], says: str
) -> None:

    result = CliRunner().invoke(cli.app, ["run", "--cwd", str(tmp_path), *argv])

    assert result.exit_code == 10
    assert says in result.output
