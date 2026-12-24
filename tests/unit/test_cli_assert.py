"""How `lictor run` pauses for a person's assertion at the end, and takes it (0.33.0).

The rows of the table of idempotence, against the doubles of `test_cli_resume.py` and the graph's
of `test_cli_conflict.py`; the repro cases prove the same end to end.
"""

import os
import shutil
import subprocess
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from typer.testing import CliRunner

from lictor import cli
from lictor.application.events import new_event
from lictor.application.spec_history import GreenRecord
from lictor.application.usecases.assert_scenarios import AssertionProbe
from lictor.application.usecases.register_scenarios import RegistrationPlan
from lictor.domain.assertion import (
    AGENT_NOTE,
    ASSERTION_DECIDED,
    DELEGATED_AGENT_NOTE,
    NO_RUN_TO_ASSERT,
    NO_TERMINAL_REFUSED,
    UNATTENDED_YES,
    YES_REFUSED,
    AssertionDecision,
    Delegation,
    ProbedTest,
    confirmation_refusal,
    decided_record,
    terminal_only_text,
)
from lictor.domain.conflict_pause import Decision
from lictor.domain.declared_conflict import (
    conflict_record,
    judge_declaration,
    read_declaration,
    sealed_conflict_note,
)
from lictor.domain.model import Event
from lictor.domain.progress import RunProgress, StatusView, describe_status
from tests.unit.test_cli_conflict import _conflict_snapshot, _Graph
from tests.unit.test_cli_resume import HEAD, _Runtime, _snapshot, _values, _Vcs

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
    asserted: list[str] | None = None, *, no_assert: bool = False, yes: bool = False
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


@dataclass
class _Terminal:
    """The seam of the answer (0.38.1): what someone at a terminal answers, None without one;
    and how many times they were asked."""

    answer: bool | None = True
    asked: int = 0

    def __call__(self) -> bool | None:
        self.asked += 1
        return self.answer


@pytest.fixture(autouse=True)
def terminal(monkeypatch: pytest.MonkeyPatch) -> _Terminal:
    seam = _Terminal()
    monkeypatch.setattr(cli, "_asked_at_terminal", seam)
    return seam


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
    assert "La persona afirma en su terminal con `lictor run --branch f10 --assert B,C`" in err
    assert "`lictor run --branch f10 --no-assert`" in err
    assert AGENT_NOTE in err
    assert "--yes" not in err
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


def test_an_assertion_answered_at_a_terminal_is_the_pauses_answer_with_who_and_how(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], terminal: _Terminal
) -> None:
    runtime = _runtime()

    code, graph = _resume(runtime, tmp_path, _paused(), _assert(["B"]))

    assert code == 0
    assert terminal.asked == 1
    told = {"asserted": ["B"], "declined": [], "by": ANA, "via": "terminal"}
    [command] = graph.invoked
    assert command.resume == told
    [resumed] = runtime.event_log.recorded
    assert resumed.data["assertion"] == told
    out = capsys.readouterr().out
    assert "- Afirmas que el código de HEAD cumple B y su test `test_b` lo comprueba" in out
    assert "Quedan sin afirmar: C." in out


@pytest.mark.parametrize("yes", [False, True], ids=["no-assert", "no-assert-yes"])
def test_no_assert_decides_none_without_asking(
    tmp_path: Path, terminal: _Terminal, yes: bool
) -> None:
    """Review of P7-A, C6: where nothing is asserted the option that no longer asserts does
    nothing and isn't refused (ADR-0025, amendment for 0.38.1, point 2)."""
    terminal.answer = None
    code, graph = _resume(_runtime(), tmp_path, _paused(), _assert(no_assert=True, yes=yes))

    assert code == 0
    assert terminal.asked == 0
    [command] = graph.invoked
    assert command.resume == {"asserted": [], "declined": [], "by": "", "via": ""}


def test_ids_that_dont_wait_are_10_and_write_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runtime = _runtime()

    code, graph = _resume(runtime, tmp_path, _paused(), _assert(["D"]))

    assert code == 10
    assert graph.invoked == []
    assert runtime.event_log.recorded == []
    assert "D no espera afirmación en esta ejecución; la esperan B, C." in capsys.readouterr().err


@dataclass(frozen=True)
class _Refused:
    """A way an assertion is refused: what the terminal answers, `--yes`, whether it was asked,
    and what the refusal says (nothing beyond «nada afirmado» for a «n»)."""

    answer: bool | None
    yes: bool
    asked: int
    told: str | None


@pytest.mark.parametrize(
    "case",
    [
        _Refused(None, yes=True, asked=0, told=YES_REFUSED),
        _Refused(None, yes=False, asked=1, told=NO_TERMINAL_REFUSED),
        _Refused(False, yes=False, asked=1, told=None),
        _Refused(True, yes=True, asked=0, told=YES_REFUSED),
    ],
    ids=["yes-without-terminal", "no-terminal", "terminal-says-no", "yes-at-a-terminal"],
)
def test_only_a_yes_answered_at_a_terminal_asserts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], terminal: _Terminal, case: _Refused
) -> None:
    """0.38.1 (P7 H1): `--yes` no longer asserts, with a terminal or without one, and nothing
    asserts without one: 10, the journal without `assertion.decided`, the pause goes on."""
    terminal.answer = case.answer
    runtime = _runtime()

    code, graph = _resume(runtime, tmp_path, _paused(), _assert(["B"], yes=case.yes))

    assert code == 10
    assert terminal.asked == case.asked
    assert graph.invoked == []
    assert runtime.event_log.recorded == []
    err = capsys.readouterr().err
    assert "No se ha afirmado nada: la pausa sigue." in err
    if case.told is not None:
        assert f"Error: {case.told}" in err


def test_the_question_goes_to_stderr_and_only_at_a_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The seam itself: no terminal in the input, no question; at one, «¿Lo afirmas?» on stderr,
    so a redirected stdout doesn't hide it."""
    monkeypatch.undo()
    asked: list[dict[str, Any]] = []

    def confirm(text: str, **options: Any) -> bool:
        asked.append({"text": text, **options})
        return True

    monkeypatch.setattr(cli.typer, "confirm", confirm)
    monkeypatch.setattr(cli, "sys", SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: False)))

    assert cli._asked_at_terminal() is None
    assert asked == []

    monkeypatch.setattr(cli, "sys", SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: True)))

    assert cli._asked_at_terminal() is True
    assert asked == [{"text": "¿Lo afirmas?", "default": False, "err": True}]


@pytest.mark.parametrize("command", ["run", "register"])
def test_the_help_doesnt_offer_yes(command: str) -> None:
    """Still recognised, so an older skill hears why; never offered."""
    result = CliRunner().invoke(cli.app, [command, "--help"])

    assert result.exit_code == 0
    assert "--yes" not in result.stdout


def test_the_journals_decision_answers_a_pause_a_kill_left_before_its_checkpoint(
    tmp_path: Path,
) -> None:
    """Applied again, given or not, without asking again."""
    runtime = _runtime()
    decision = AssertionDecision(("B",), ("C",), ANA, "terminal")
    decided = decided_record(decision, "h1", ["B", "C"])
    runtime.event_log.append(new_event(runtime.clock, ASSERTION_DECIDED, "r1", data=decided))

    code, graph = _resume(runtime, tmp_path, _paused(), _assert())

    assert code == 0
    [command] = graph.invoked
    assert command.resume == decision.record()


def test_another_assertion_than_the_journals_is_10(tmp_path: Path) -> None:
    runtime = _runtime()
    decision = AssertionDecision(("B",), ("C",), ANA, "terminal")
    decided = decided_record(decision, "h1", ["B", "C"])
    runtime.event_log.append(new_event(runtime.clock, ASSERTION_DECIDED, "r1", data=decided))

    code, graph = _resume(runtime, tmp_path, _paused(), _assert(no_assert=True))

    assert code == 10
    assert graph.invoked == []


def test_a_journals_decision_without_how_is_asked_again_at_the_terminal(
    tmp_path: Path, terminal: _Terminal
) -> None:
    """Review of P7-A, C3: 0.38.0 wrote `assertion.decided` and a kill fell before its
    checkpoint. That decision says nothing of how, so it isn't the recorded one: the same
    `--assert B` asks at the terminal and applies with `via: terminal`, and `--no-assert` isn't
    refused as another decision."""
    runtime = _runtime()
    decided = decided_record(AssertionDecision(("B",), ("C",), ANA), "h1", ["B", "C"])
    runtime.event_log.append(new_event(runtime.clock, ASSERTION_DECIDED, "r1", data=decided))

    code, graph = _resume(runtime, tmp_path, _paused(), _assert(["B"]))

    assert code == 0
    assert terminal.asked == 1
    [command] = graph.invoked
    assert command.resume == {"asserted": ["B"], "declined": [], "by": ANA, "via": "terminal"}
    code, graph = _resume(runtime, tmp_path, _paused(), _assert(no_assert=True))
    assert code == 0
    assert graph.invoked[0].resume["asserted"] == []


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

    payload = cli._status_payload(view, cli._People())

    assert payload["awaiting_assertion"] == [
        {"id": "B", "test": "test_b", "why": "el perfil no tiene impostor de la interfaz"},
        {
            "id": "C",
            "test": "test_c",
            "why": "cambió su especificación, y nada distingue un código que ya cumple la nueva "
            "de un test que no detecta el cambio",
        },
    ]
    assert payload["asserted"] == []
    people = cli._People(asserted=({"id": "A", "by": ANA, "via": "terminal"},))
    assert cli._status_payload(view, people)["asserted"] == [
        {"id": "A", "by": ANA, "via": "terminal"}
    ]
    assert "asserted_by_person" not in payload
    done = StatusView("r1", [], {"status": {}}, RunProgress(), frozenset(), 3, 2)
    assert cli._status_payload(done, cli._People())["awaiting_assertion"] is None


def test_status_gives_the_outcome_of_each_scenarios_entry_points() -> None:
    """ADR-0029: null in a project without entry points."""
    progress = RunProgress()
    view = StatusView("r1", [], {"status": {}}, progress, frozenset(), 3, 2)
    assert cli._status_payload(view, cli._People())["entry_points"] is None

    progress.observe(
        Event(
            id="1",
            type="lictor.driver.checked.v1",
            source="t",
            time="2026-12-24T10:00:00Z",
            data={"unobserved": ["A"], "outside": ["B"]},
        )
    )
    told = cli._status_payload(view, cli._People())["entry_points"]
    assert told == {"A": "sin_medir", "B": "fuera"}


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

    payload = cli._status_payload(view, cli._People())

    assert payload["person_tests"] == [
        {"classname": "tests.p.test_b", "control": "personas", "waits": "B", "held": "falla"}
    ]
    assert "Tests de la persona: 1 módulo esperan a B" in describe_status(view)
    none = StatusView("r1", [], {"status": {}}, RunProgress(), frozenset(), 3, 2)
    assert cli._status_payload(none, cli._People())["person_tests"] == []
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


def test_status_tells_each_asserted_green_with_who_and_how() -> None:
    """0.38.1: `asserted` gives git's identity and how the answer arrived; `via` None for a
    green asserted before 0.38.1, which carries no `Lictor-Asserted-Via`."""
    records = {
        "A": GreenRecord("a", None, "r1", ANA, "terminal"),
        "B": GreenRecord("b", None, "r1", ANA),
        "C": GreenRecord("c", None),
        "D": GreenRecord("d", None, "r1"),
        "X": GreenRecord("x", None, "r1", ANA, "unattended"),
    }
    runtime = SimpleNamespace(spec_history=SimpleNamespace(records=lambda: records))

    asserted, people = cli._greens_of_people(cast(Any, runtime))

    assert asserted == {"A", "B", "X"}
    # 0.38.2: only the green its trailer says was asserted without a terminal is told apart;
    # the one answered at a terminal and the one before 0.38.1 stay out.
    assert people == cli._People(
        by_hand=("C",),
        asserted=(
            {"id": "A", "by": ANA, "via": "terminal"},
            {"id": "B", "by": ANA, "via": None},
            {"id": "X", "by": ANA, "via": "unattended"},
        ),
        unattended=("X",),
    )


# --- 0.38.2 (P7-B): without a terminal, where the commit the run started from allows it -------

START = "s0000000000001"


def _delegating(
    *, allowing: frozenset[str] = frozenset({START}), in_tree: bool = False
) -> _Runtime:
    """A run started from `START`, whose `lictor.json` allows (by default) an assertion without
    a terminal; HEAD is another commit, as after the run's own commits."""
    runtime = _runtime()
    runtime.allowing, runtime.in_tree = allowing, in_tree
    return runtime


def _started(**changes: Any) -> Any:
    return _paused(started_at=START, **changes)


@pytest.mark.parametrize("at_terminal", [None, True, False], ids=["none", "yes", "no"])
def test_with_the_key_the_option_asserts_without_asking(
    tmp_path: Path, terminal: _Terminal, at_terminal: bool | None
) -> None:
    """The key allows, the option asks: nobody is asked, with a terminal or without one, and the
    record says so (mutants 2 and 6)."""
    terminal.answer = at_terminal
    runtime = _delegating()

    code, graph = _resume(runtime, tmp_path, _started(), _assert(["B"], yes=True))

    assert code == 0
    assert terminal.asked == 0
    [command] = graph.invoked
    assert command.resume == {"asserted": ["B"], "declined": [], "by": ANA, "via": "unattended"}


def test_with_the_key_and_without_the_option_nothing_is_asserted_without_a_terminal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], terminal: _Terminal
) -> None:
    """Mutant 12: the key alone asserts nothing; the refusal names the way the commit allows."""
    terminal.answer = None
    runtime = _delegating()

    code, graph = _resume(runtime, tmp_path, _started(), _assert(["B"]))

    assert code == 10
    assert graph.invoked == []
    assert runtime.event_log.recorded == []
    err = capsys.readouterr().err
    assert (
        f"Error: {confirmation_refusal('refused_no_terminal', Delegation('allowed', START))}" in err
    )
    assert UNATTENDED_YES in err


def test_with_the_key_a_terminal_still_asks_without_the_option(
    tmp_path: Path, terminal: _Terminal
) -> None:
    code, graph = _resume(_delegating(), tmp_path, _started(), _assert(["B"]))

    assert code == 0
    assert terminal.asked == 1
    assert graph.invoked[0].resume["via"] == "terminal"


@dataclass(frozen=True)
class _Unallowed:
    """A run whose start doesn't allow an assertion without a terminal, and what it names."""

    allowing: frozenset[str]
    in_tree: bool
    started_at: str | None
    names_the_tree: bool


@pytest.mark.parametrize(
    "case",
    [
        _Unallowed(frozenset(), in_tree=True, started_at=START, names_the_tree=True),
        _Unallowed(frozenset({HEAD}), in_tree=False, started_at=START, names_the_tree=False),
        _Unallowed(frozenset({START}), in_tree=False, started_at=None, names_the_tree=False),
    ],
    ids=["only-in-the-tree", "only-at-head", "no-start"],
)
def test_only_the_commit_the_run_started_from_allows(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], terminal: _Terminal, case: _Unallowed
) -> None:
    """Mutant 1 (the key read from the tree), in the run's path, and mutant 7 (HEAD read instead
    of the start): `--yes` is refused, with the reason, and nothing is written."""
    terminal.answer = None
    runtime = _delegating(allowing=case.allowing, in_tree=case.in_tree)
    values = {} if case.started_at is None else {"started_at": case.started_at}

    code, graph = _resume(runtime, tmp_path, _paused(**values), _assert(["B"], yes=True))

    assert code == 10
    assert graph.invoked == []
    assert runtime.event_log.recorded == []
    err = capsys.readouterr().err
    assert f"Error: {YES_REFUSED}" in err
    assert UNATTENDED_YES not in err
    told = "pero el commit del que salió este run (`s00000000000`) no: en este run no cuenta"
    assert (told in err) is case.names_the_tree


def test_a_journals_decision_without_a_terminal_counts_only_where_allowed(
    tmp_path: Path, terminal: _Terminal
) -> None:
    """Mutant 8: a kill left an `unattended` decision before its checkpoint. Where the start
    allows it, it is applied again without asking; where it doesn't, it is no decision and the
    terminal is asked."""
    decided = decided_record(AssertionDecision(("B",), ("C",), ANA, "unattended"), "h1", ["B", "C"])
    allowed = _delegating()
    allowed.event_log.append(new_event(allowed.clock, ASSERTION_DECIDED, "r1", data=decided))

    code, graph = _resume(allowed, tmp_path, _started(), _assert(["B"]))

    assert (code, terminal.asked) == (0, 0)
    assert graph.invoked[0].resume["via"] == "unattended"

    refused = _delegating(allowing=frozenset())
    refused.event_log.append(new_event(refused.clock, ASSERTION_DECIDED, "r1", data=decided))
    code, graph = _resume(refused, tmp_path, _started(), _assert(["B"]))

    assert (code, terminal.asked) == (0, 1)
    assert graph.invoked[0].resume["via"] == "terminal"


def test_the_allowed_pause_names_the_way_and_tells_the_agent_to_check_first(
    capsys: pytest.CaptureFixture[str],
) -> None:
    runtime = _delegating()

    assert cli._paused_exit_code(runtime.as_bootstrap(), "r1", _started()) == 11

    err = capsys.readouterr().err
    assert (
        "o quien ella delegó: `lictor.json` en `s00000000000` permite afirmar sin terminal" in err
    )
    assert UNATTENDED_YES in err
    assert DELEGATED_AGENT_NOTE in err
    assert AGENT_NOTE not in err


def test_without_the_key_the_pause_is_0381s(capsys: pytest.CaptureFixture[str]) -> None:
    """The same pause with a start whose `lictor.json` doesn't allow it, and with none."""
    texts = []
    for values in ({"started_at": START}, {}):
        runtime = _runtime()
        cli._paused_exit_code(runtime.as_bootstrap(), "r1", _paused(**values))
        texts.append(capsys.readouterr().err)

    assert texts[0] == texts[1]
    assert "--yes" not in texts[0]
    assert AGENT_NOTE in texts[0]


LATER = "l0000000000009"


def test_a_key_committed_in_the_checkout_after_the_start_is_named_and_doesnt_count(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    terminal: _Terminal,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P2: the person allows it in their checkout and commits it after the run started. It
    doesn't count for this run, and the refusal says why, without the option."""
    terminal.answer = None
    monkeypatch.setattr(cli, "_checkout_head", lambda _root: LATER)
    runtime = _delegating(allowing=frozenset({LATER}))

    code, graph = _resume(runtime, tmp_path, _started(), _assert(["B"], yes=True))

    assert (code, graph.invoked) == (10, [])
    err = capsys.readouterr().err
    sentence = (
        "`lictor.json` en `l00000000000` permite afirmar sin terminal, pero este run no salió de "
        "ese commit: aquí no cuenta. Responde en un terminal, o empieza otro run desde ese commit."
    )
    assert f"Error: {YES_REFUSED} {sentence}" in err
    monkeypatch.setattr(cli, "_checkout_head", lambda _root: START)
    cli._paused_exit_code(_delegating(allowing=frozenset()).as_bootstrap(), "r1", _started())
    assert "este run no salió" not in capsys.readouterr().err, "its own start is no later commit"


def _git(root: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Ana",
        "GIT_AUTHOR_EMAIL": "ana@example.com",
        "GIT_COMMITTER_NAME": "Ana",
        "GIT_COMMITTER_EMAIL": "ana@example.com",
    }
    git = shutil.which("git") or "git"
    done = subprocess.run(
        [git, *args], cwd=root, check=True, capture_output=True, text=True, env=env
    )
    return done.stdout.strip()


def test_the_checkouts_head_is_read_only_from_a_linked_worktree(tmp_path: Path) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    _git(checkout, "init", "-q", "-b", "main")
    assert cli._checkout_head(checkout) == ""
    (checkout / "a.txt").write_text("a\n", encoding="utf-8")
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-q", "-m", "a")
    worktree = tmp_path / "wt"
    _git(checkout, "worktree", "add", "-q", "-b", "lictor/x", str(worktree))
    (checkout / "b.txt").write_text("b\n", encoding="utf-8")
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-q", "-m", "b")

    assert cli._checkout_head(worktree) == _git(checkout, "rev-parse", "HEAD")
    assert cli._checkout_head(checkout) == ""


# A scenario anyone the person delegated may assert, and one only a terminal does (0.39.0).
KINDS = {"U": "no_interface_impostor", "T": "interface_final:pasa_con_otro_valor"}


class _Registering:
    """`register_scenarios` with scenarios left to assert: what it registers is recorded."""

    def __init__(self, asked: str = "U") -> None:
        self.executed: list[tuple[list[str], str]] = []
        tests = {kind: ProbedTest(kind, "unproved", KINDS[kind], f"test_{kind}") for kind in asked}
        self.plan_given = RegistrationPlan(AssertionProbe(HEAD, tests, notes=("Lo que vio.",)), ANA)

    def plan(self, scenarios: list[str], run_id: str) -> Any:
        return self.plan_given

    def register_proved(self, plan: Any) -> None:
        return None

    def execute(self, plan: Any, via: str) -> str:
        self.executed.append((plan.unproved, via))
        return "e" * 40


def _registers_with(
    monkeypatch: pytest.MonkeyPatch,
    registering: "_Registering",
    unattended_at: Callable[[str], bool],
) -> None:
    """`register` on a project whose tree allows an assertion without a terminal, with no terminal
    in the input: `unattended_at` says which commit does."""
    runtime = SimpleNamespace(
        config=SimpleNamespace(assertion=SimpleNamespace(unattended=True)),
        unattended_at=unattended_at,
        vcs=SimpleNamespace(get_head_sha=lambda: HEAD),
        register_scenarios=registering,
        clock=SimpleNamespace(generate_run_id=lambda: "r1"),
        graph_context=None,
    )
    monkeypatch.setattr(cli, "bootstrap_runtime", lambda cwd: runtime)
    monkeypatch.setattr(cli, "create_graph", lambda *args, **kwargs: None)
    monkeypatch.setattr(cli, "get_sqlite_saver", lambda path: None)
    monkeypatch.setattr(cli, "exclusive_run", lambda *args: nullcontext())
    monkeypatch.setattr(cli, "_resumable_run", lambda graph, path: None)
    monkeypatch.setattr(cli, "sys", SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: False)))


def test_register_reads_the_key_from_heads_commit_never_the_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `lictor.json` git ignores, or one `git status` doesn't show, leaves a clean tree with the
    key and HEAD without it: `--yes` is refused as in 0.38.1, and nothing is asserted (C2)."""
    registering = _Registering()
    read: list[str] = []

    def unattended_at(rev: str) -> bool:
        read.append(rev)
        return False

    _registers_with(monkeypatch, registering, unattended_at)

    result = CliRunner().invoke(cli.app, ["register", "U", "--yes", "--cwd", str(tmp_path)])

    assert result.exit_code == 10
    assert f"Error: {YES_REFUSED}\n" in result.stderr
    assert registering.executed == []
    assert read == [HEAD]


def test_the_pause_for_a_service_from_outside_exits_40_and_names_it(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """0.39.0 (ADR-0031): the text is the pause's own, and the journal keeps which service."""
    runtime = _runtime()
    detail = "Ejecución detenida: el servicio de fuera 'app' no responde."
    pause = SimpleNamespace(
        value={"reason": "external_service", "detail": detail, "service": "app"}
    )
    snapshot = _snapshot(_values(agent_signal="external_service"), "pause", interrupts=[pause])

    assert cli._paused_exit_code(runtime.as_bootstrap(), "r1", snapshot) == 40

    [stop] = runtime.stops()
    assert (stop["pause"], stop["service"], stop["exit_code"]) == ("external_service", "app", 40)
    assert detail in capsys.readouterr().err


@pytest.mark.parametrize(
    ("asked", "code", "registered"),
    [("U", 0, ["U"]), ("UT", 10, ["U"]), ("T", 10, [])],
    ids=["none-held", "one-held", "only-the-held"],
)
def test_register_without_a_terminal_leaves_out_what_only_a_terminal_asserts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    asked: str,
    code: int,
    registered: list[str],
) -> None:
    """0.39.0: with HEAD allowing it the rest is registered, and the exit says one wasn't."""
    registering = _Registering(asked)
    _registers_with(monkeypatch, registering, lambda rev: rev == HEAD)

    result = CliRunner().invoke(
        cli.app, ["register", ",".join(asked), "--yes", "--cwd", str(tmp_path)]
    )

    assert result.exit_code == code
    assert registering.executed == ([(registered, "unattended")] if registered else [])
    assert result.stdout.startswith("Lo que vio.\n")
    assert (terminal_only_text("T", "register") in result.stderr) is ("T" in asked)
    assert "U no se afirma" not in result.stderr
    assert ("Afirmados en" in result.stdout) is bool(registered)
    assert "Aun así afirmas" not in result.stdout, "nobody asserts what the option leaves out"


# B passes with other values of its scenario; C is any other a person may delegate.
_ONLY_AT_A_TERMINAL = {
    **PROBE,
    "ids": {
        **cast(dict[str, Any], PROBE["ids"]),
        "B": {"test": "test_b", "outcome": "unproved", "kind": KINDS["T"]},
    },
}


def test_the_option_asserts_the_rest_and_says_the_next_run_will_ask(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], terminal: _Terminal
) -> None:
    """The first ending: something is asserted, so the pause closes without B."""
    snapshot = _started(assertion_probe=_ONLY_AT_A_TERMINAL)

    code, graph = _resume(_delegating(), tmp_path, snapshot, _assert(["B", "C"], yes=True))

    assert (code, terminal.asked) == (0, 0)
    [command] = graph.invoked
    assert command.resume["asserted"] == ["C"]
    assert command.resume["via"] == "unattended"
    told = capsys.readouterr()
    assert terminal_only_text("B", "closed") in told.err
    assert "Quedan sin afirmar: B." in told.out
    assert "la pausa sigue" not in told.err


def test_the_option_with_nothing_else_to_assert_leaves_the_pause_as_it_was(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], terminal: _Terminal
) -> None:
    """The second: 10, nothing written, and no empty decision nobody gave."""
    runtime = _delegating()
    snapshot = _started(assertion_probe=_ONLY_AT_A_TERMINAL)

    code, graph = _resume(runtime, tmp_path, snapshot, _assert(["B"], yes=True))

    assert (code, terminal.asked, graph.invoked) == (10, 0, [])
    assert runtime.event_log.recorded == []
    assert terminal_only_text("B", "paused") in capsys.readouterr().err


def test_what_isnt_asserted_isnt_refused_either(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snapshot = _started(assertion_probe=_ONLY_AT_A_TERMINAL)

    code, _ = _resume(_delegating(), tmp_path, snapshot, _assert(["C"], yes=True))

    assert code == 0
    assert "no se afirma sin terminal" not in capsys.readouterr().err


def test_a_terminal_asserts_both_after_reading_the_fact_first(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], terminal: _Terminal
) -> None:
    snapshot = _started(assertion_probe=_ONLY_AT_A_TERMINAL)

    code, graph = _resume(_delegating(), tmp_path, snapshot, _assert(["B", "C"]))

    assert (code, terminal.asked) == (0, 1)
    assert graph.invoked[0].resume["asserted"] == ["B", "C"]
    assert "- Con otro valor en lugar de alguno de los de su escenario" in capsys.readouterr().out


def test_the_journals_decision_without_a_terminal_on_such_a_test_is_asked_again(
    tmp_path: Path, terminal: _Terminal
) -> None:
    decided = decided_record(AssertionDecision(("B",), ("C",), ANA, "unattended"), "h1", ["B", "C"])
    runtime = _delegating()
    runtime.event_log.append(new_event(runtime.clock, ASSERTION_DECIDED, "r1", data=decided))
    snapshot = _started(assertion_probe=_ONLY_AT_A_TERMINAL)

    code, graph = _resume(runtime, tmp_path, snapshot, _assert(["B"]))

    assert (code, terminal.asked) == (0, 1)
    assert graph.invoked[0].resume["via"] == "terminal"
