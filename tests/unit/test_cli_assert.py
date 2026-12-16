"""How `lictor run` pauses for a person's assertion at the end, and takes it (0.33.0).

The rows of the table of idempotence, against the doubles of `test_cli_resume.py` and the graph's
of `test_cli_conflict.py`; the repro cases prove the same end to end.
"""

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from typer.testing import CliRunner

from lictor import cli
from lictor.application.events import new_event
from lictor.domain.assertion import (
    ASSERTION_DECIDED,
    NO_RUN_TO_ASSERT,
    AssertionDecision,
    decided_record,
)
from lictor.domain.conflict_pause import Decision
from lictor.domain.declared_conflict import (
    conflict_record,
    judge_declaration,
    read_declaration,
    sealed_conflict_note,
)
from lictor.domain.progress import RunProgress, StatusView, describe_status
from tests.unit.test_cli_conflict import _conflict_snapshot, _Graph
from tests.unit.test_cli_resume import _Runtime, _snapshot, _values, _Vcs

ANA = "Ana <ana@example.com>"
PROBE = {
    "head": "h1",
    "ids": {
        "B": {"test": "test_b", "outcome": "unproved", "kind": "no_interface_impostor"},
        "C": {"test": "test_c", "outcome": "unproved", "kind": "respecified"},
        "D": {"test": "test_d", "outcome": "proved", "kind": "proved"},
    },
}


@dataclass
class _Person(_Vcs):
    def committer_identity(self) -> str:
        return ANA


def _runtime() -> _Runtime:
    return _Runtime(vcs=_Person())


def _awaiting(**changes: Any) -> dict[str, Any]:
    waiting = {
        "agent_signal": "awaiting_assertion",
        "assertion_probe": PROBE,
        "status": {"A": "green", "B": "pending", "C": "pending", "D": "green"},
        "excluded": {"B": "to_assert", "C": "to_assert"},
    }
    return _values(**{**waiting, **changes})


def _paused(**changes: Any) -> Any:
    pause = SimpleNamespace(value={"reason": "awaiting_assertion"})
    return _snapshot(_awaiting(**changes), "pause", interrupts=[pause])


def _assert(
    asserted: list[str] | None = None, *, no_assert: bool = False, yes: bool = True
) -> cli._Answer:
    return cli._Answer(None, cli._Assertion.of(asserted, no_assert=no_assert, yes=yes))


def _resume(
    runtime: _Runtime, root: Path, snapshot: Any, answer: cli._Answer | None = None
) -> tuple[int, _Graph]:
    graph = _Graph()
    code = cli._resume_run(runtime.as_bootstrap(), graph, "r1", root, snapshot, answer)
    return code, graph


@pytest.fixture(autouse=True)
def named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_run_name", lambda _root: "f10")


def test_the_assertion_pause_exits_11_and_says_both_ways_on(
    capsys: pytest.CaptureFixture[str],
) -> None:
    runtime = _runtime()

    got = cli._paused_exit_code(runtime.as_bootstrap(), "r1", _paused())

    assert got == 11
    [stop] = runtime.stops()
    assert (stop["pause"], stop["waiting"]) == ("awaiting_assertion", ["B", "C"])
    assert runtime.build_report.runs == ["r1"]
    err = capsys.readouterr().err
    assert "`lictor run --branch f10 --assert B,C` (con `--yes` sin terminal)" in err
    assert "`lictor run --branch f10 --no-assert`" in err
    assert (
        "- C: afirmarías que solo cambió la redacción de C; su test `test_c` sigue pasando." in err
    )


def test_the_assertion_pause_tells_the_sealed_conflict_and_what_else_is_left(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """N7: as every exit after the seal, it says the conflict the driver was sealed with; and
    what is quarantined isn't «todo lo demás hecho»."""
    conflict = judge_declaration(
        read_declaration('{"scenarios": ["A"]}'), role="driver", pending={"A"}, driver_roots=()
    )
    status = {"A": "green", "B": "pending", "C": "pending", "D": "green", "Q": "quarantined"}
    snapshot = _paused(sealed_conflict=conflict_record(conflict), status=status)
    runtime = _runtime()

    cli._paused_exit_code(runtime.as_bootstrap(), "r1", snapshot)

    note = sealed_conflict_note(conflict)
    [stop] = runtime.stops()
    assert str(stop["reason"]).endswith(note)
    err = capsys.readouterr().err
    assert err.count(note) == 1
    assert "con lo demás terminado (en cuarentena: Q; la respuesta no los cambia" in err


def test_another_pause_names_what_is_left_to_assert_unasked(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """M10: a budget's pause before the end says the run will ask then."""
    runtime = _runtime()
    budget = SimpleNamespace(value={"reason": "budget", "detail": "gastó 1 $"})
    values = _values(status={"A": "pending", "B": "pending"}, excluded={"B": "to_assert"})

    cli._paused_exit_code(
        runtime.as_bootstrap(), "r1", _snapshot(values, "pause", interrupts=[budget])
    )

    assert "Sin preguntar todavía: B." in capsys.readouterr().err


def test_a_resume_without_an_answer_repeats_the_pause_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runtime = _runtime()

    code, graph = _resume(runtime, tmp_path, _paused())

    assert code == 11
    assert graph.invoked == []
    assert runtime.event_log.recorded == []
    assert "--assert B,C" in capsys.readouterr().err


def test_an_assertion_is_the_pauses_answer_and_names_who(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runtime = _runtime()

    code, graph = _resume(runtime, tmp_path, _paused(), _assert(["B"]))

    assert code == 0
    [command] = graph.invoked
    assert command.resume == {"asserted": ["B"], "declined": [], "by": ANA}
    [resumed] = runtime.event_log.recorded
    assert resumed.data["assertion"] == {"asserted": ["B"], "declined": [], "by": ANA}
    out = capsys.readouterr().out
    assert "- Afirmas que el código de HEAD cumple B y su test `test_b` lo comprueba" in out
    assert "Quedan sin afirmar: C." in out


def test_no_assert_decides_none(tmp_path: Path) -> None:
    code, graph = _resume(_runtime(), tmp_path, _paused(), _assert(no_assert=True))

    assert code == 0
    [command] = graph.invoked
    assert command.resume == {"asserted": [], "declined": [], "by": ""}


def test_ids_that_dont_wait_are_10_and_write_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runtime = _runtime()

    code, graph = _resume(runtime, tmp_path, _paused(), _assert(["D"]))

    assert code == 10
    assert graph.invoked == []
    assert runtime.event_log.recorded == []
    assert "D no espera afirmación en esta ejecución; la esperan B, C." in capsys.readouterr().err


def test_without_a_terminal_only_yes_asserts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runtime = _runtime()

    code, graph = _resume(runtime, tmp_path, _paused(), _assert(["B"], yes=False))

    assert code == 10
    assert graph.invoked == []
    err = capsys.readouterr().err
    assert "Sin terminal para confirmarlo: vuelve a lanzarlo con --yes." in err
    assert "No se ha afirmado nada: la pausa sigue." in err


def test_the_journals_decision_answers_a_pause_a_kill_left_before_its_checkpoint(
    tmp_path: Path,
) -> None:
    """Applied again, given or not, without asking again."""
    runtime = _runtime()
    decided = decided_record(AssertionDecision(("B",), ("C",), ANA), "h1", ["B", "C"])
    runtime.event_log.append(new_event(runtime.clock, ASSERTION_DECIDED, "r1", data=decided))

    code, graph = _resume(runtime, tmp_path, _paused(), _assert())

    assert code == 0
    [command] = graph.invoked
    assert command.resume == {"asserted": ["B"], "declined": ["C"], "by": ANA}


def test_another_assertion_than_the_journals_is_10(tmp_path: Path) -> None:
    runtime = _runtime()
    decided = decided_record(AssertionDecision(("B",), ("C",), ANA), "h1", ["B", "C"])
    runtime.event_log.append(new_event(runtime.clock, ASSERTION_DECIDED, "r1", data=decided))

    code, graph = _resume(runtime, tmp_path, _paused(), _assert(no_assert=True))

    assert code == 10
    assert graph.invoked == []


def test_the_same_assertion_after_its_checkpoint_changes_nothing(tmp_path: Path) -> None:
    """A kill after deciding: the run stands at `commit_assertions`, the same command again."""
    recorded = {"asserted": ["B"], "declined": ["C"], "by": ANA}
    snapshot = _snapshot(_awaiting(assertion_decision=recorded), "commit_assertions")

    code, graph = _resume(_runtime(), tmp_path, snapshot, _assert(["B"]))

    assert code == 0
    assert graph.invoked == [None]


def test_an_assertion_before_the_run_waits_for_one_is_10(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """M11: still implementing; it will ask at the end."""
    code, graph = _resume(_runtime(), tmp_path, _snapshot(_values(), "implement"), _assert(["B"]))

    assert code == 10
    assert graph.invoked == []
    assert "el run aún no espera afirmación" in capsys.readouterr().err


def test_an_assertion_at_the_conflicts_pause_is_10(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, graph = _resume(_runtime(), tmp_path, _conflict_snapshot(), _assert(["B"]))

    assert code == 10
    assert graph.invoked == []
    assert "el run espera la decisión del conflicto del driver" in capsys.readouterr().err


def test_the_conflicts_decision_already_taken_leaves_the_assertion_pause(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """M7: the same `--conflict` again at the assertion's pause changes nothing: 11."""
    recorded = {"decision": "dismiss", "held": []}
    snapshot = _paused(conflict_decision=recorded)

    code, graph = _resume(_runtime(), tmp_path, snapshot, cli._Answer(Decision("dismiss", ())))

    assert code == 11
    assert graph.invoked == []
    assert "--assert B,C" in capsys.readouterr().err


def test_another_conflicts_decision_at_the_assertion_pause_is_10(tmp_path: Path) -> None:
    code, graph = _resume(_runtime(), tmp_path, _paused(), cli._Answer(Decision("dismiss", ())))

    assert code == 10
    assert graph.invoked == []


@pytest.mark.parametrize(
    ("args", "told"),
    [
        (["--assert", "B", "--new"], "una ejecución nueva (`--new`) no tiene nada que afirmar"),
        (["--assert", "B", "--no-assert"], "`--assert` y `--no-assert` no van juntos."),
        (["--assert", "B", "--conflict", "dismiss"], "`--assert` y `--conflict` no van juntos"),
        (["--no-assert", "--new"], "una ejecución nueva"),
    ],
)
def test_options_that_cant_go_together_create_nothing(
    tmp_path: Path, args: list[str], told: str
) -> None:
    result = CliRunner().invoke(cli.app, ["run", *args, "--cwd", str(tmp_path)])

    assert result.exit_code == 10
    assert told in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_an_assertion_with_no_run_to_answer_is_10() -> None:
    """The finished run's row of the table: nothing is created."""
    answer = cli._Answer(None, cli._Assertion(("B",)))

    assert answer.refusal() == NO_RUN_TO_ASSERT
    assert cli._Answer(Decision("dismiss", ())).refusal() is not None
    assert cli._Answer().refusal() is None


def test_status_json_names_each_test_waiting_and_why() -> None:
    view = StatusView(
        run_id="r1",
        next_nodes=["pause"],
        values=_awaiting(),
        progress=RunProgress(),
        by_hand=frozenset(),
        asserted=frozenset({"A"}),
        max_attempts=3,
        max_driver_attempts=2,
    )

    payload = cli._status_payload(view, [])

    assert payload["awaiting_assertion"] == [
        {"id": "B", "test": "test_b", "why": "el perfil no tiene impostor de la interfaz"},
        {
            "id": "C",
            "test": "test_c",
            "why": "cambió su especificación, y nada distingue un código que ya cumple la nueva "
            "de un test que no detecta el cambio",
        },
    ]
    assert payload["asserted_by_person"] == ["A"]
    done = StatusView("r1", [], {"status": {}}, RunProgress(), frozenset(), 3, 2)
    assert cli._status_payload(done, [])["awaiting_assertion"] is None


def test_status_names_the_person_tests_that_still_wait() -> None:
    """ADR-0026: `status --json` gives them by class name, and plain `status` a line."""
    waits = {
        "B": [{"control": "personas", "classname": "tests.p.test_b", "name": "test_b"}],
        "A": [{"control": "personas", "classname": "tests.p.test_a", "name": "test_a"}],
    }
    values = {
        "status": {"A": "green", "B": "pending"},
        "person_waits": waits,
        "person_held": {"B": "falla"},
    }
    view = StatusView("r1", [], values, RunProgress(), frozenset(), 3, 2)

    payload = cli._status_payload(view, [])

    assert payload["person_tests"] == [
        {"classname": "tests.p.test_b", "control": "personas", "waits": "B", "held": "falla"}
    ]
    assert "Tests de la persona: 1 módulo esperan a B" in describe_status(view)
    none = StatusView("r1", [], {"status": {}}, RunProgress(), frozenset(), 3, 2)
    assert cli._status_payload(none, [])["person_tests"] == []
    assert not any(line.startswith("Tests de la persona") for line in describe_status(none))


def _with_run_stage(vcs: object, values: dict[str, Any]) -> str:
    runtime = SimpleNamespace(graph_context=SimpleNamespace(vcs=vcs))
    return cli._with_run_stage_failure(cast(Any, runtime), "En pausa.", values)


def test_a_later_pause_tells_the_failure_of_the_runs_end_over_heads_tree() -> None:
    """0.38.0: a pause after `verify_run` says what failed at the run's end, once, while HEAD
    keeps the tree it was checked over; over another tree it says nothing of it."""
    record = {"head": "h1", "tree": "t1", "blocked": ["lint"], "reasons": {}, "step": "s"}
    vcs = SimpleNamespace(get_head_sha=lambda: "h1", get_tree=lambda _rev: "t1")

    told = _with_run_stage(vcs, {"run_stage": record})

    assert told.startswith("En pausa.")
    assert told.count("Falla lint") == 1
    assert _with_run_stage(vcs, {"run_stage": record, "x": 1}) == told
    moved = SimpleNamespace(get_head_sha=lambda: "h2", get_tree=lambda _rev: "t2")
    assert _with_run_stage(moved, {"run_stage": record}) == "En pausa."


def test_a_pause_without_the_runs_end_asks_git_nothing() -> None:
    class _NoGit:
        def __getattr__(self, name: str) -> Any:
            raise AssertionError(name)

    assert _with_run_stage(_NoGit(), {"status": {}}) == "En pausa."
