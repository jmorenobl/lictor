"""Which run `lictor run` picks from a person's checkout, and `retire`, `register` and `--branch`.

A real repository and real worktrees, but no graph: `_run_here`, where the run itself starts, is
replaced, and whether a run can go on is told through its checkpoint (`_states`). The repro
cases run the same paths with real runs (`test_v0_3_0_own_worktree.py`, `test_v0_3_0_retire.py`,
`test_phase7_register.py`); these fail when the decision in `cli.py` breaks, in seconds.
"""

import json
import os
import pty
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from lictor import bootstrap, cli, resumption
from lictor.application.run_index import RunEntry, mark_retiring, read_run_index, run_worktree
from lictor.application.usecases.assert_scenarios import (
    AssertionProbe,
    AssertScenarios,
    ProbeError,
    ProbeRequest,
)
from lictor.application.usecases.check_project import CheckProjectResult, ControlFailure
from lictor.application.usecases.check_working_tree import CheckWorkingTree, CheckWorkingTreeResult
from lictor.cli import app
from lictor.domain.assertion import NO_TERMINAL_REFUSED, YES_REFUSED, ProbedTest
from lictor.domain.errors import ConfigError, RunInProgressError
from lictor.domain.rules import ANCHOR_FORMAT
from lictor.domain.services import ServiceDown, service_not_answering

runner = CliRunner()

FEATURE = (
    "Feature: IVA\n"
    "  @IVA-001\n"
    "  Scenario: General\n"
    "    Given un importe de 100\n"
    "    Then el total es 121\n"
)

CONFIG = {
    "profile": "python-uv@0.5",
    "backend": {"kind": "fake", "model": {"implement": "fake-model-1"}},
    "paths": {"writable": ["src/"], "driver": ["tests/"], "protected": ["lictor.json"]},
    "acceptance": {"run": "echo test {out}"},
    "controls": [
        {"id": c, "enabled": False} for c in ("lint", "format", "types", "unit", "coverage")
    ],
    "agent_tools": [],
    "hints": "",
    "gitignore": [],
}


def git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def _repository(root: Path) -> Path:
    root.mkdir()
    git(root, "init", "-b", "master")
    git(root, "config", "user.name", "Test User")
    git(root, "config", "user.email", "test@example.com")
    return root


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A committed project whose configuration loads, with one scenario and no code."""
    root = _repository(tmp_path / "proyecto")
    (root / "lictor.json").write_text(json.dumps(CONFIG), encoding="utf-8")
    (root / ".gitignore").write_text(".lictor/\n", encoding="utf-8")
    (root / "features").mkdir()
    (root / "features" / "iva.feature").write_text(FEATURE, encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "chore: proyecto")
    return root


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Path, str | None]]:
    """Where each run would have started, instead of starting it."""
    calls: list[tuple[Path, str | None]] = []

    def run_here(
        resolved_cwd: Path,
        force_new: bool,
        progress: Any = None,
        run_id: str | None = None,
        **_options: Any,
    ) -> int:
        assert not force_new, "a new worktree never discards a run of its own"
        calls.append((resolved_cwd, run_id))
        return 0

    monkeypatch.setattr(cli, "_run_here", run_here)
    return calls


def _states(monkeypatch: pytest.MonkeyPatch, **by_worktree: Any) -> None:
    """Give each run's checkpoint, by its worktree's name; the rest never started.

    A state is a checkpoint's (`FINISHED`, `PAUSED`), or an exception for one that can't be read.
    Where a run stands is read from the checkpoint alone (`checkpoint_state`), and `status` folds
    it through the graph (`_read_only_state`): both are given the same.
    """

    def state_of(project_root: Path) -> Any:
        state = by_worktree.get(project_root.name)
        if isinstance(state, Exception):
            raise state
        return state

    def read(project_root: Path, run_id: str, runtime: Any = None) -> Any:
        return state_of(project_root)

    def checkpoint(db_path: Path, run_id: str) -> tuple[str, str]:
        try:
            state = state_of(db_path.parent.parent)
        except Exception as exc:
            return "unreadable", str(exc)
        if state is None or not state.values:
            return "none", ""
        return ("finished" if state.values.get("exit_code") is not None else "open"), ""

    monkeypatch.setattr(resumption, "read_only_state", read)
    monkeypatch.setattr(bootstrap, "checkpoint_state", checkpoint)


FINISHED = SimpleNamespace(values={"exit_code": 0}, next=())
PAUSED = SimpleNamespace(values={"exit_code": None, "current": "IVA-001"}, next=("pause",))


def _run(root: Path, *args: str) -> Any:
    return runner.invoke(app, ["run", "--quiet", *args, "--cwd", str(root)])


def _branches(root: Path) -> list[str]:
    return git(root, "branch", "--list", "--format=%(refname:short)").splitlines()


def test_a_new_run_gets_its_own_worktree_and_branch_from_head(
    project: Path, started: list[tuple[Path, str | None]]
) -> None:
    result = _run(project)

    assert result.exit_code == 0, result.output
    [entry] = read_run_index(project)
    assert entry.branch == f"lictor/{entry.run_id}"
    assert entry.worktree == str(run_worktree(project, entry.branch))
    assert started == [(Path(entry.worktree), entry.run_id)]
    assert git(Path(entry.worktree), "rev-parse", "HEAD") == git(project, "rev-parse", "HEAD")
    assert f"Ejecución en la rama {entry.branch}, en {entry.worktree}" in result.stderr
    assert _branches(project) == ["lictor/" + entry.run_id, "master"]


def test_a_run_that_never_started_is_resumed_in_its_worktree(
    project: Path, started: list[tuple[Path, str | None]]
) -> None:
    assert _run(project, "--branch", "iva").exit_code == 0

    result = _run(project)

    assert result.exit_code == 0, result.output
    [entry] = read_run_index(project)
    assert entry.branch == "lictor/iva"
    assert started == [(Path(entry.worktree), entry.run_id)] * 2


def test_a_paused_run_is_resumed_and_a_finished_one_is_not(
    project: Path, started: list[tuple[Path, str | None]], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _run(project, "--branch", "uno").exit_code == 0
    assert _run(project, "--branch", "dos", "--new").exit_code == 0
    _states(monkeypatch, uno=FINISHED, dos=PAUSED)

    assert _run(project).exit_code == 0

    assert started[-1][0].name == "dos"
    assert len(read_run_index(project)) == 2


def test_several_runs_that_can_go_on_are_never_guessed_between(
    project: Path, started: list[tuple[Path, str | None]]
) -> None:
    assert _run(project, "--branch", "uno").exit_code == 0
    assert _run(project, "--branch", "dos", "--new").exit_code == 0

    result = _run(project)

    assert result.exit_code == 10
    assert "hay varias ejecuciones que se pueden reanudar: lictor/dos, lictor/uno" in result.stderr
    assert len(started) == 2

    assert _run(project, "--branch", "uno").exit_code == 0
    assert started[-1][0].name == "uno"


def test_new_starts_beside_a_run_that_can_go_on(
    project: Path, started: list[tuple[Path, str | None]]
) -> None:
    assert _run(project, "--branch", "uno").exit_code == 0

    assert _run(project, "--new").exit_code == 0

    first, second = read_run_index(project)
    assert first.branch == "lictor/uno"
    assert second.branch == f"lictor/{second.run_id}"
    assert started[-1] == (Path(second.worktree), second.run_id)


def test_a_run_whose_worktree_is_gone_is_not_resumed(
    project: Path, started: list[tuple[Path, str | None]]
) -> None:
    assert _run(project, "--branch", "uno").exit_code == 0
    [gone] = read_run_index(project)
    git(project, "worktree", "remove", gone.worktree)

    assert _run(project).exit_code == 0

    assert started[-1][0] != Path(gone.worktree)


def test_a_checkpoint_that_cant_be_read_is_never_resumed_and_is_told(
    project: Path, started: list[tuple[Path, str | None]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """G8 of 0.23.2: it counted as a run to resume, and `retire` asked for a `lictor run`."""
    assert _run(project, "--branch", "uno").exit_code == 0
    _states(monkeypatch, uno=sqlite3.DatabaseError("file is not a database"))

    result = _run(project)
    named = _run(project, "--branch", "uno")

    assert result.exit_code == 0
    assert "su checkpoint no se puede leer (file is not a database)" in result.stderr
    assert "`lictor retire uno`" in result.stderr
    assert [call[0].name for call in started][:1] == ["uno"]
    assert started[1][0].name != "uno", "empieza otra al lado"
    assert named.exit_code == 10
    assert len(started) == 2


@pytest.mark.parametrize(
    ("state", "goes_on"),
    [
        (None, True),
        (SimpleNamespace(values={}, next=()), True),
        (PAUSED, True),
        (FINISHED, False),
    ],
)
def test_lictor_run_resumes_until_the_checkpoint_finished(
    project: Path,
    started: list[tuple[Path, str | None]],
    monkeypatch: pytest.MonkeyPatch,
    state: Any,
    goes_on: bool,
) -> None:
    assert _run(project, "--branch", "uno").exit_code == 0
    _states(monkeypatch, uno=state)

    assert _run(project).exit_code == 0

    assert (started[-1][0].name == "uno") is goes_on


def test_a_bad_branch_name_is_refused_before_anything_is_created(
    project: Path, started: list[tuple[Path, str | None]]
) -> None:
    result = _run(project, "--branch", "a/b")

    assert result.exit_code == 10
    assert "«a/b» no vale como nombre de rama" in result.stderr
    assert read_run_index(project) == []
    assert started == []


def test_a_repository_without_commits_has_nothing_to_start_from(
    tmp_path: Path, started: list[tuple[Path, str | None]]
) -> None:
    root = _repository(tmp_path / "vacio")

    result = _run(root)

    assert result.exit_code == 10
    assert "todavía no tiene ningún commit" in result.stderr
    assert read_run_index(root) == []


def test_an_existing_branch_that_isnt_a_run_is_never_reused(
    project: Path, started: list[tuple[Path, str | None]]
) -> None:
    git(project, "branch", "lictor/iva")

    result = _run(project, "--branch", "iva")

    assert result.exit_code == 10
    assert "ya existe la rama lictor/iva" in result.stderr
    assert read_run_index(project) == []
    assert started == []


def test_what_isnt_committed_stays_in_the_checkout_and_is_said(
    project: Path, started: list[tuple[Path, str | None]]
) -> None:
    (project / "notas.txt").write_text("a medias\n", encoding="utf-8")

    result = _run(project, "--branch", "iva")

    assert result.exit_code == 0, result.output
    assert "Aviso: La ejecución parte del último commit" in result.stderr
    assert "notas.txt" in result.stderr
    [entry] = read_run_index(project)
    assert not (Path(entry.worktree) / "notas.txt").exists()
    assert (project / "notas.txt").is_file()


def test_a_run_held_by_another_process_says_how_to_start_one_beside_it(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def held(*_args: Any, **_kwargs: Any) -> int:
        raise RunInProgressError("Hay otra ejecución en curso.")

    monkeypatch.setattr(cli, "_run_here", held)

    result = _run(project)

    assert result.exit_code == 10
    assert "Hay otra ejecución en curso. Para lanzar otra en paralelo" in result.stderr
    assert "`lictor run --branch <nombre>`" in result.stderr


def _linked_worktree(project: Path) -> Path:
    worktree = project.parent / "a-mano"
    git(project, "worktree", "add", "-q", "-b", "a-mano", str(worktree))
    return worktree


def test_inside_a_linked_worktree_the_run_works_right_there(
    project: Path, started: list[tuple[Path, str | None]]
) -> None:
    worktree = _linked_worktree(project)

    assert _run(worktree).exit_code == 0

    assert started == [(worktree, None)]
    assert read_run_index(project) == []


def test_inside_a_linked_worktree_branch_is_refused(
    project: Path, started: list[tuple[Path, str | None]]
) -> None:
    worktree = _linked_worktree(project)

    result = _run(worktree, "--branch", "iva")

    assert result.exit_code == 10
    assert "ya estás en un worktree enlazado, en la rama a-mano" in result.stderr
    assert started == []


@pytest.fixture
def run_uno(project: Path, started: list[tuple[Path, str | None]]) -> RunEntry:
    """A run created from the checkout on `lictor/uno`, whose run never started."""
    assert _run(project, "--branch", "uno").exit_code == 0
    [entry] = read_run_index(project)
    return entry


@pytest.mark.parametrize("command", ["status", "report", "retire"])
def test_branch_commands_refuse_a_run_this_checkout_didnt_start(
    project: Path, run_uno: RunEntry, command: str
) -> None:
    """It replaces the repro case `test_retire_names_the_runs_it_knows_when_the_name_is_wrong`
    (0.3.0, `test_v0_3_0_retire.py`): the name is looked up before any run is read."""
    args = [command, "otra"] if command == "retire" else [command, "--branch", "otra"]

    result = runner.invoke(app, [*args, "--cwd", str(project)])

    assert result.exit_code == 10
    assert "ninguna ejecución en la rama lictor/otra. Las que tiene: lictor/uno." in result.stderr


@pytest.mark.parametrize("command", ["status", "report", "retire"])
def test_branch_commands_refuse_inside_a_linked_worktree(project: Path, command: str) -> None:
    """It replaces the repro case `test_retire_is_for_the_persons_checkout` (0.3.0,
    `test_v0_3_0_retire.py`), which passed without this refusal: a worktree has no index."""
    worktree = _linked_worktree(project)
    args = [command, "uno"] if command == "retire" else [command, "--branch", "uno"]

    result = runner.invoke(app, [*args, "--cwd", str(worktree)])

    assert result.exit_code == 10
    assert "esto es un worktree enlazado" in result.stderr


def test_branch_commands_refuse_a_bad_name_and_say_none_when_there_is_none(
    project: Path,
) -> None:
    bad = runner.invoke(app, ["status", "--branch", "..", "--cwd", str(project)])
    unknown = runner.invoke(app, ["retire", "uno", "--cwd", str(project)])

    assert bad.exit_code == 10
    assert "no vale como nombre de rama" in bad.stderr
    assert unknown.exit_code == 10
    assert "Las que tiene: ninguna." in unknown.stderr


def test_status_from_the_checkout_tells_each_run_by_its_branch(
    project: Path, run_uno: RunEntry
) -> None:
    assert _run(project, "--branch", "dos", "--new").exit_code == 0
    gone = run_worktree(project, "lictor/tres")
    with (project / ".lictor" / "worktrees.json").open("r+", encoding="utf-8") as index:
        payload = json.load(index)
        payload["runs"].append({"branch": "lictor/tres", "worktree": str(gone), "run_id": "r3"})
        index.seek(0)
        json.dump(payload, index)

    text = runner.invoke(app, ["status", "--cwd", str(project)])
    raw = runner.invoke(app, ["status", "--json", "--cwd", str(project)])
    one = runner.invoke(app, ["status", "--json", "--branch", "dos", "--cwd", str(project)])

    assert text.exit_code == 0, text.output
    headers = [line for line in text.stdout.splitlines() if line.startswith("Rama ")]
    assert headers[0] == f"Rama lictor/uno · {run_uno.worktree}"
    assert headers[1].startswith("Rama lictor/dos · ")
    assert len(headers) == 2, "a run whose worktree is gone isn't shown"
    assert "\n\nRama lictor/dos" in text.stdout
    runs = json.loads(raw.stdout)["runs"]
    assert [(run["branch"], run["run_id"]) for run in runs[:1]] == [("lictor/uno", run_uno.run_id)]
    assert [run["branch"] for run in runs] == ["lictor/uno", "lictor/dos"]
    assert [run["branch"] for run in json.loads(one.stdout)["runs"]] == ["lictor/dos"]


def test_status_without_any_run_says_so(project: Path) -> None:
    result = runner.invoke(app, ["status", "--cwd", str(project)])

    assert result.exit_code == 0
    assert result.stdout == "No hay ninguna ejecución registrada en el proyecto.\n"


def test_report_of_a_branch_is_written_in_its_worktree(project: Path, run_uno: RunEntry) -> None:
    result = runner.invoke(app, ["report", "--branch", "uno", "--cwd", str(project)])

    assert result.exit_code == 0, result.output
    report = Path(run_uno.worktree) / ".lictor" / "report.md"
    assert result.stdout == f"Informe generado en: {report}\n"
    assert report.is_file()
    assert not (project / ".lictor" / "report.md").exists()


def test_report_from_the_checkout_asks_which_run(project: Path, run_uno: RunEntry) -> None:
    """E18 of encina: it wrote a report of the run «». Not even an only one is guessed."""
    only = runner.invoke(app, ["report", "--cwd", str(project)])
    assert _run(project, "--branch", "dos", "--new").exit_code == 0
    both = runner.invoke(app, ["report", "--cwd", str(project)])

    asked = (
        "Error: desde este checkout hay que decir de qué ejecución: `lictor report --branch uno`"
    )
    assert (only.exit_code, only.stderr) == (10, f"{asked}.\n")
    assert (both.exit_code, both.stderr) == (10, f"{asked}, `lictor report --branch dos`.\n")
    assert only.stdout == both.stdout == ""
    assert not list(project.glob(".lictor/**/report.md"))
    assert not (Path(run_uno.worktree) / ".lictor" / "report.md").exists()


def test_report_without_any_run_says_so_and_writes_nothing(project: Path) -> None:
    result = runner.invoke(app, ["report", "--cwd", str(project)])

    assert result.exit_code == 10
    assert result.stderr == "Error: no hay ninguna ejecución registrada en el proyecto.\n"
    assert not list(project.glob(".lictor/**/report.md"))


def test_report_inside_the_worktree_is_of_its_run(project: Path, run_uno: RunEntry) -> None:
    worktree = Path(run_uno.worktree)
    (worktree / ".lictor").mkdir(exist_ok=True)
    (worktree / ".lictor" / "current_run").write_text(f"{run_uno.run_id}\n", encoding="utf-8")

    result = runner.invoke(app, ["report", "--cwd", str(worktree)])

    assert result.exit_code == 0, result.output
    assert (worktree / ".lictor" / "runs" / run_uno.run_id / "report.md").is_file()


def _only_lictor_left(project: Path, worktree: Path) -> None:
    """What a failed `git worktree remove` left in the Go pass: git's entry gone, and the tree
    but `.lictor/`."""
    (worktree / ".lictor").mkdir(exist_ok=True)
    (entry,) = [
        e
        for e in (project / ".git" / "worktrees").iterdir()
        if (e / "gitdir").read_text(encoding="utf-8").strip() == str(worktree / ".git")
    ]
    shutil.rmtree(entry)
    for path in worktree.iterdir():
        if path.name != ".lictor":
            shutil.rmtree(path) if path.is_dir() else path.unlink()


def test_status_tells_a_broken_run_and_goes_on_with_the_rest(
    project: Path, run_uno: RunEntry
) -> None:
    """G8 of 0.23.2: a broken run made the whole listing fail. It replaces the repro cases
    `test_status_tells_a_broken_run_and_goes_on_with_the_rest` and
    `test_status_json_tells_where_a_run_that_cant_go_on_stands` (`test_v0_23_2_retire.py`),
    which broke a finished run's copy the same way."""
    assert _run(project, "--branch", "dos", "--new").exit_code == 0
    worktree = Path(run_uno.worktree)
    _only_lictor_left(project, worktree)

    text = runner.invoke(app, ["status", "--cwd", str(project)])
    raw = runner.invoke(app, ["status", "--json", "--cwd", str(project)])
    report = runner.invoke(app, ["report", "--branch", "uno", "--cwd", str(project)])
    mark_retiring(project, "lictor/uno")
    shutil.rmtree(worktree)
    retiring = runner.invoke(app, ["status", "--cwd", str(project)])

    assert text.exit_code == 0, text.output
    headers = [line for line in text.stdout.splitlines() if line.startswith("Rama ")]
    assert headers[0] == f"Rama lictor/uno · {worktree}"
    assert headers[1].startswith("Rama lictor/dos · ")
    assert "no se puede seguir: git ya no conoce su worktree" in text.stdout
    runs = json.loads(raw.stdout)["runs"]
    assert [(run["branch"], run.get("standing")) for run in runs] == [
        ("lictor/uno", "broken"),
        ("lictor/dos", None),
    ]
    assert "git ya no conoce su worktree" in runs[0]["reason"]
    assert report.exit_code == 10
    assert "Retírala con `lictor retire uno`" in report.stderr
    assert retiring.exit_code == 0, retiring.output
    assert f"Rama lictor/uno · {worktree}" in retiring.stdout
    assert "el retiro quedó a medias: termínalo con `lictor retire uno`" in retiring.stdout


def _retire(project: Path, *args: str) -> Any:
    return runner.invoke(app, ["retire", *args, "--cwd", str(project)])


def test_retire_refuses_a_run_that_can_still_go_on(
    project: Path, run_uno: RunEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _states(monkeypatch, uno=PAUSED)

    result = _retire(project, "uno")

    assert result.exit_code == 10
    assert "se puede reanudar" in result.stderr
    assert "`lictor run --branch uno`" in result.stderr
    assert Path(run_uno.worktree).is_dir()
    assert read_run_index(project) == [run_uno]


def test_retire_removes_a_run_that_never_started(project: Path, run_uno: RunEntry) -> None:
    """G8 of 0.23.2: refusing it asked for a `lictor run` that would have started it, and spent.

    It replaces the repro case `test_a_run_that_never_started_is_retired`
    (`test_v0_23_2_retire.py`), which did the same on a real worktree."""
    result = _retire(project, "uno")

    assert result.exit_code == 0, result.output
    assert not Path(run_uno.worktree).exists()
    assert read_run_index(project) == []


def test_retire_refuses_a_worktree_with_uncommitted_changes(
    project: Path, run_uno: RunEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _states(monkeypatch, uno=FINISHED)
    (Path(run_uno.worktree) / "notas.txt").write_text("x\n", encoding="utf-8")

    result = _retire(project, "uno")

    assert result.exit_code == 10
    assert f"el worktree {run_uno.worktree} tiene cambios sin confirmar: notas.txt" in result.stderr
    assert Path(run_uno.worktree, "notas.txt").is_file()
    assert read_run_index(project) == [run_uno]


def test_retire_removes_a_finished_runs_worktree_and_keeps_its_branch(
    project: Path, run_uno: RunEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _states(monkeypatch, uno=FINISHED)

    result = _retire(project, "uno")

    assert result.exit_code == 0, result.output
    assert not Path(run_uno.worktree).exists()
    assert read_run_index(project) == []
    assert "lictor/uno" in _branches(project)
    assert f"Worktree retirado: {run_uno.worktree}" in result.stdout
    assert "`git branch -d lictor/uno`" in result.stdout


def test_retire_keeps_the_runs_evidence_in_the_checkout_before_removing_it(
    project: Path, run_uno: RunEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _states(monkeypatch, uno=FINISHED)
    lictor = Path(run_uno.worktree) / ".lictor"
    lictor.mkdir(exist_ok=True)
    (lictor / "journal.jsonl").write_text('{"evento": 1}\n', encoding="utf-8")
    (lictor / "report.md").write_text("# Informe\n", encoding="utf-8")
    (lictor / "runs" / run_uno.run_id / "driver").mkdir(parents=True)
    (lictor / "runs" / run_uno.run_id / "driver" / "001-driver.json").write_text("{}", "utf-8")

    result = _retire(project, "uno")

    assert result.exit_code == 0, result.output
    kept = project / ".lictor" / "retired" / f"uno-{run_uno.run_id}"
    assert (kept / "journal.jsonl").read_text(encoding="utf-8") == '{"evento": 1}\n'
    assert (kept / "report.md").read_text(encoding="utf-8") == "# Informe\n"
    assert (kept / "runs" / run_uno.run_id / "driver" / "001-driver.json").is_file()
    assert not (kept / "checkpoints.sqlite").exists()
    assert f"Evidencia guardada en .lictor/retired/uno-{run_uno.run_id}/" in result.stdout
    assert not Path(run_uno.worktree).exists()


def test_retire_removes_nothing_when_the_evidence_cant_be_kept(
    project: Path, run_uno: RunEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _states(monkeypatch, uno=FINISHED)
    (Path(run_uno.worktree) / ".lictor").mkdir(exist_ok=True)
    (Path(run_uno.worktree) / ".lictor" / "report.md").write_text("# Informe\n", "utf-8")

    def fails(*_args: object, **_kwargs: object) -> None:
        raise OSError("disco lleno")

    monkeypatch.setattr("lictor.cli.archive_run_evidence", fails)

    result = _retire(project, "uno")

    assert result.exit_code == 40
    assert "no se ha podido guardar la evidencia" in result.stderr
    assert "disco lleno" in result.stderr
    assert Path(run_uno.worktree).is_dir()
    assert read_run_index(project) == [run_uno]


def test_retire_deletes_an_integrated_branch_when_asked(
    project: Path, run_uno: RunEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _states(monkeypatch, uno=FINISHED)

    result = _retire(project, "uno", "--delete-branch")

    assert result.exit_code == 0, result.output
    assert "lictor/uno" not in _branches(project)
    assert "Rama lictor/uno borrada." in result.stdout


def test_retire_keeps_a_branch_that_isnt_integrated_even_when_asked(
    project: Path, run_uno: RunEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _states(monkeypatch, uno=FINISHED)
    worktree = Path(run_uno.worktree)
    git(worktree, "commit", "-q", "--allow-empty", "-m", "test: sin integrar")

    result = _retire(project, "uno", "--delete-branch")

    assert result.exit_code == 10
    assert "Intégrala primero y bórrala con `git branch -d lictor/uno`" in result.stderr
    assert "lictor/uno" in _branches(project)
    assert not worktree.exists(), "the worktree goes; only the branch stays"
    assert read_run_index(project) == []


def _at_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """`CliRunner` swaps `sys.stdin` on each call; `cli` only asks it whether it is a terminal."""
    terminal = SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(cli, "sys", terminal)


@pytest.mark.parametrize(("answer", "deleted"), [("y\n", True), ("n\n", False)])
def test_retire_at_a_terminal_asks_before_deleting_the_branch(
    project: Path,
    run_uno: RunEntry,
    monkeypatch: pytest.MonkeyPatch,
    answer: str,
    deleted: bool,
) -> None:
    _states(monkeypatch, uno=FINISHED)
    _at_a_terminal(monkeypatch)

    result = runner.invoke(app, ["retire", "uno", "--cwd", str(project)], input=answer)

    assert result.exit_code == 0, result.output
    assert "¿Borro también la rama lictor/uno?" in result.stdout
    assert ("lictor/uno" not in _branches(project)) is deleted


def test_retire_of_a_run_whose_worktree_is_gone_only_drops_it_from_the_index(
    project: Path, run_uno: RunEntry
) -> None:
    git(project, "worktree", "remove", run_uno.worktree)

    result = _retire(project, "uno")

    assert result.exit_code == 0, result.output
    assert read_run_index(project) == []
    assert "Worktree retirado" not in result.stdout


def _register(project: Path, *args: str) -> Any:
    return runner.invoke(app, ["register", *args, "--cwd", str(project)])


UNPROVED = ProbedTest("IVA-001", "unproved", "no_interface_impostor", "test_iva_001")


@pytest.fixture
def probed(monkeypatch: pytest.MonkeyPatch) -> list[ProbedTest]:
    """What the probe finds in HEAD, without running the acceptance: IVA-001's test, unproved."""
    found = [UNPROVED]

    def probe(self: AssertScenarios, request: ProbeRequest) -> AssertionProbe:
        head = self.vcs.get_head_sha()
        return AssertionProbe(head, {t.sid: t for t in found if t.sid in request.classes})

    monkeypatch.setattr(AssertScenarios, "probe", probe)
    return found


def _answered(monkeypatch: pytest.MonkeyPatch, answer: bool | None) -> None:
    """The seam of the answer (0.38.1): what someone at a terminal answers, None without one."""
    monkeypatch.setattr(cli, "_asked_at_terminal", lambda: answer)


@pytest.mark.usefixtures("probed")
def test_register_answered_at_a_terminal_commits_the_assertion_on_top_of_head(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = git(project, "rev-parse", "HEAD")
    _answered(monkeypatch, True)

    result = _register(project, "IVA-001")

    assert result.exit_code == 0, result.output
    assert (
        "- Afirmas que el código de HEAD cumple IVA-001 y su test `test_iva_001` lo comprueba"
        in result.stdout
    )
    sha = git(project, "rev-parse", "HEAD")
    assert git(project, "rev-parse", "HEAD^") == head
    assert f"Afirmados en {sha[:12]}: IVA-001." in result.stdout
    assert "como afirmados en un terminal, con tu identidad de git" in result.stdout
    message = git(project, "log", "-1", "--format=%B")
    assert message.startswith("test(IVA-001): afirmado en un terminal\n")
    assert "Scenario: IVA-001" in message
    assert "Lictor-Asserted-By: Test User <test@example.com>" in message
    assert "Lictor-Asserted-Via: terminal" in message
    assert "Lictor-Run: register-" in message
    assert "momento: lictor register." in message


@pytest.mark.usefixtures("probed")
@pytest.mark.parametrize(
    ("answer", "args", "told"),
    [
        (None, ["--yes"], YES_REFUSED),
        (True, ["--yes"], YES_REFUSED),
        (None, [], NO_TERMINAL_REFUSED),
    ],
    ids=["yes-without-terminal", "yes-at-a-terminal", "no-terminal"],
)
def test_register_asserts_nothing_without_an_answer_at_a_terminal(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    answer: bool | None,
    args: list[str],
    told: str,
) -> None:
    """0.38.1 (P7 H1): `--yes` no longer asserts, and nothing asserts without a terminal."""
    head = git(project, "rev-parse", "HEAD")
    _answered(monkeypatch, answer)

    result = _register(project, "IVA-001", *args)

    assert result.exit_code == 10
    assert "- Afirmas que el código de HEAD cumple IVA-001" in result.stdout
    assert f"Error: {told}" in result.stderr
    assert "No se ha afirmado nada: IVA-001." in result.stderr
    assert git(project, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("args", [[], ["--yes"]], ids=["no-terminal", "yes"])
def test_register_registers_what_the_interface_proved_without_asking(
    project: Path, probed: list[ProbedTest], args: list[str]
) -> None:
    """Said before asking, and kept even if the rest isn't asserted (§6), whatever refused it."""
    probed.append(ProbedTest("IVA-002", "proved", "proved", "test_iva_002"))
    feature = project / "features" / "iva.feature"
    feature.write_text(
        FEATURE + "  @IVA-002\n  Scenario: Reducido\n    Given un importe de 100\n", "utf-8"
    )
    git(project, "commit", "-qam", "feat: IVA-002")
    head = git(project, "rev-parse", "HEAD")

    result = _register(project, "IVA-001", "IVA-002", *args)

    assert result.exit_code == 10
    proved = git(project, "rev-parse", "HEAD")
    assert git(project, "rev-parse", "HEAD^") == head
    assert f"Registrados en {proved[:12]}, probados por la interfaz: IVA-002." in result.stdout
    assert "No se ha afirmado nada: IVA-001." in result.stderr
    message = git(project, "log", "-1", "--format=%B")
    assert "Lictor-Proof: interfaz" in message
    assert "Scenario: IVA-002" in message
    assert "IVA-001" not in message


def test_register_reads_the_delegation_once_before_what_is_proved_moves_head(
    project: Path, probed: list[ProbedTest], monkeypatch: pytest.MonkeyPatch
) -> None:
    """P3 of 0.38.2 and the inverse of mutant 7: the commit `register` reads, and names, is HEAD
    before the commit of what the interface proved."""
    probed.append(ProbedTest("IVA-002", "proved", "proved", "test_iva_002"))
    (project / "features" / "iva.feature").write_text(
        FEATURE + "  @IVA-002\n  Scenario: Reducido\n    Given un importe de 100\n", "utf-8"
    )
    (project / "lictor.json").write_text(
        json.dumps({**CONFIG, "assertion": {"unattended": True}}), encoding="utf-8"
    )
    git(project, "commit", "-qam", "feat: IVA-002, afirmar sin terminal")
    allowing = git(project, "rev-parse", "HEAD")
    _answered(monkeypatch, None)

    result = _register(project, "IVA-001", "IVA-002", "--yes")

    assert result.exit_code == 0, result.output
    proved = git(project, "rev-parse", "HEAD^")
    assert git(project, "rev-parse", "HEAD~2") == allowing
    assert proved != allowing
    assert f"lo permite `lictor.json` del commit `{allowing[:12]}`." in result.stdout
    assert "Lictor-Asserted-Via: unattended" in git(project, "log", "-1", "--format=%B")


@pytest.mark.usefixtures("probed")
def test_register_at_a_terminal_registers_only_on_yes(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = git(project, "rev-parse", "HEAD")
    _at_a_terminal(monkeypatch)

    refused = runner.invoke(app, ["register", "IVA-001", "--cwd", str(project)], input="n\n")

    assert refused.exit_code == 10
    assert git(project, "rev-parse", "HEAD") == head

    agreed = runner.invoke(app, ["register", "IVA-001", "--cwd", str(project)], input="y\n")

    assert agreed.exit_code == 0, agreed.output
    assert git(project, "rev-parse", "HEAD^") == head
    assert "¿Lo afirmas?" in agreed.stderr, "the question goes to stderr"
    assert "Lictor-Asserted-Via: terminal" in git(project, "log", "-1", "--format=%B")


@pytest.mark.usefixtures("probed")
def test_register_lists_every_problem_and_registers_nothing(project: Path) -> None:
    head = git(project, "rev-parse", "HEAD")

    result = _register(project, "IVA-001", "IVA-999")

    assert result.exit_code == 10
    assert "✗ " in result.stderr
    assert "IVA-999" in result.stderr
    assert "No se ha registrado nada." in result.stderr
    assert "Afirmas" not in result.stdout
    assert git(project, "rev-parse", "HEAD") == head


def test_register_without_its_service_from_outside_exits_40(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.39.0 (ADR-0031): nobody can say anything of the scenario, and nothing is registered."""
    down = ProbeError("external_service", "el servicio de fuera 'app' no responde", True)
    monkeypatch.setattr(
        AssertScenarios, "probe", lambda _self, _request: AssertionProbe("h", {}, error=down)
    )
    head = git(project, "rev-parse", "HEAD")

    result = _register(project, "IVA-001")

    assert result.exit_code == 40
    assert "'app' no responde" in result.stderr
    assert "No se ha registrado nada." in result.stderr
    assert git(project, "rev-parse", "HEAD") == head


def test_register_without_a_test_sends_to_the_run(project: Path, probed: list[ProbedTest]) -> None:
    probed[:] = [ProbedTest("IVA-001", "no_test", "no_test")]
    head = git(project, "rev-parse", "HEAD")

    result = _register(project, "IVA-001")

    assert result.exit_code == 10
    assert "✗ IVA-001 no tiene test en HEAD. Si el código ya lo cumple, lanza `lictor run`" in (
        result.stderr
    )
    assert git(project, "rev-parse", "HEAD") == head


def test_register_refuses_while_a_run_can_be_resumed(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = git(project, "rev-parse", "HEAD")
    monkeypatch.setattr(cli, "_resumable_run", lambda _graph, _file: ("r1", PAUSED))

    result = _register(project, "IVA-001")

    assert result.exit_code == 10
    assert "hay una ejecución a medias y registrar movería la rama que ancló" in result.stderr
    assert git(project, "rev-parse", "HEAD") == head


# `lictor register` in a process of its own, whose probe finds IVA-001's test unproved without
# running the acceptance: what the process sees of its input is what is under test.
_REGISTER_PROCESS = """
import sys
from lictor import cli
from lictor.application.usecases.assert_scenarios import AssertionProbe, AssertScenarios
from lictor.domain.assertion import ProbedTest

def probe(self, request):
    found = ProbedTest("IVA-001", "unproved", "no_interface_impostor", "test_iva_001")
    return AssertionProbe(self.vcs.get_head_sha(), {"IVA-001": found})

AssertScenarios.probe = probe
cli.app(["register", "IVA-001", "--cwd", sys.argv[1], *sys.argv[2:]])
"""


def _register_process(project: Path, stdin: int, *args: str) -> subprocess.CompletedProcess[str]:
    # The verification environment doesn't install Lictor: the process imports it from where
    # this one does.
    source = str(Path(cli.__file__).resolve().parents[1])
    return subprocess.run(
        [sys.executable, "-c", _REGISTER_PROCESS, str(project), *args],
        env={**os.environ, "PYTHONPATH": source},
        stdin=stdin,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_register_asserts_only_answered_at_a_real_terminal(project: Path) -> None:
    """0.38.1 (P7 H1), end to end: the process asks at a pseudo-terminal, whose «y» leaves
    `Lictor-Asserted-Via: terminal`; the same process with no terminal in its input exits 10 and
    writes nothing. No double of the seam: `isatty` and the question are the real ones."""
    head = git(project, "rev-parse", "HEAD")

    refused = _register_process(project, subprocess.DEVNULL)

    assert refused.returncode == 10, refused.stderr
    assert NO_TERMINAL_REFUSED in refused.stderr
    assert "¿Lo afirmas?" not in refused.stderr
    assert git(project, "rev-parse", "HEAD") == head

    leader, follower = pty.openpty()
    try:
        os.write(leader, b"y\n")
        answered = _register_process(project, follower)
    finally:
        os.close(follower)
        os.close(leader)

    assert answered.returncode == 0, answered.stderr
    assert "¿Lo afirmas?" in answered.stderr
    assert git(project, "rev-parse", "HEAD^") == head
    message = git(project, "log", "-1", "--format=%B")
    assert "Lictor-Asserted-Via: terminal" in message
    assert "Lictor-Asserted-By: Test User <test@example.com>" in message


def test_register_without_a_terminal_asserts_only_where_heads_commit_allows_it(
    project: Path,
) -> None:
    """0.38.2 (P7-B), end to end, no pseudo-terminal: `register --yes` exits 10 and writes
    nothing until HEAD's `lictor.json` allows it; then it asserts, marked `unattended`, and
    nobody is asked."""
    head = git(project, "rev-parse", "HEAD")

    refused = _register_process(project, subprocess.DEVNULL, "--yes")

    assert refused.returncode == 10, refused.stderr
    assert f"Error: {YES_REFUSED}" in refused.stderr
    assert git(project, "rev-parse", "HEAD") == head

    (project / "lictor.json").write_text(
        json.dumps({**CONFIG, "assertion": {"unattended": True}}), encoding="utf-8"
    )
    git(project, "commit", "-q", "-am", "chore: afirmar sin terminal")
    allowing = git(project, "rev-parse", "HEAD")

    answered = _register_process(project, subprocess.DEVNULL, "--yes")

    assert answered.returncode == 0, answered.stderr
    assert "¿Lo afirmas?" not in answered.stderr
    assert git(project, "rev-parse", "HEAD^") == allowing
    message = git(project, "log", "-1", "--format=%B")
    assert message.startswith("test(IVA-001): afirmado sin terminal\n")
    assert "Lictor-Asserted-Via: unattended" in message
    assert "Lictor-Asserted-By: Test User <test@example.com>" in message
    assert (
        "como afirmados sin terminal, con tu identidad de git; lo permite `lictor.json` del "
        f"commit `{allowing[:12]}`."
    ) in answered.stdout


def test_a_run_can_be_resumed_while_its_checkpoint_has_not_finished(tmp_path: Path) -> None:
    """What `register` asks before moving the branch, read from the graph's checkpoint. With
    `test_register_refuses_while_a_run_can_be_resumed` it replaces the repro case
    `test_a_run_halfway_keeps_its_branch` (`test_phase7_register.py`), a whole run paused by a
    rate limit."""
    current = tmp_path / "current_run"
    states = {
        "vacio": SimpleNamespace(values={}, next=()),
        "pausado": PAUSED,
        "acabado": FINISHED,
        "decidiendo": SimpleNamespace(values={"exit_code": 11}, next=("pause",)),
    }
    graph = SimpleNamespace(get_state=lambda config: states[config["configurable"]["thread_id"]])

    def resumable(run_id: str | None) -> tuple[str, Any] | None:
        if run_id is not None:
            current.write_text(f"{run_id}\n", encoding="utf-8")
        return cli._resumable_run(graph, current)

    assert resumable(None) is None
    assert resumable("") is None
    assert resumable("vacio") is None
    assert resumable("pausado") == ("pausado", PAUSED)
    assert resumable("acabado") is None
    assert resumable("decidiendo") == ("decidiendo", states["decidiendo"])


# One decision for whether a run can go on (0.26.0): what the resume guard objects, asked by `run`,
# `run --new`, `retire` and `status` alike. Each cause is a checkpoint the guard refuses.
CAUSES = {
    "configuracion": (
        {"config_hash": "la-de-antes"},
        "la configuración cambió a mitad de ejecución",
    ),
    "ancla": (
        {},  # `_refused` anchors it on a commit other than the worktree's HEAD
        "y la ejecución lo dejó en ",
    ),
    "sello": ({"seal_ok": True}, "la especificación o el driver cambiaron a mitad de ejecución"),
}


def _refused(cause: str, project: Path) -> SimpleNamespace:
    """A paused run's checkpoint the guard refuses for `cause`; an anchor on a commit of the
    repository other than the worktree's HEAD, as a run leaves it when HEAD moves under it."""
    values, _ = CAUSES[cause]
    if cause == "ancla":
        git(project, "commit", "-q", "--allow-empty", "-m", "chore: otro commit")
        elsewhere = git(project, "rev-parse", "HEAD")
        values = {"anchor": {"head": elsewhere, "seal": "", "format": ANCHOR_FORMAT}}
    return SimpleNamespace(values={**PAUSED.values, **values}, next=PAUSED.next)


@pytest.mark.parametrize("cause", list(CAUSES))
def test_run_refuses_a_run_the_guard_refuses_and_names_the_command_that_replaces_it(
    project: Path,
    run_uno: RunEntry,
    started: list[tuple[Path, str | None]],
    monkeypatch: pytest.MonkeyPatch,
    cause: str,
) -> None:
    _states(monkeypatch, uno=_refused(cause, project))

    result = _run(project, "--branch", "uno")

    assert result.exit_code == 10
    assert "la ejecución de la rama lictor/uno no se puede reanudar: " in result.stderr
    assert CAUSES[cause][1] in result.stderr
    assert "`lictor run --new --branch uno`" in result.stderr
    assert len(started) == 1, "nothing was resumed"


@pytest.mark.parametrize("cause", list(CAUSES))
def test_new_replaces_a_run_the_guard_refuses_keeping_its_evidence(
    project: Path,
    run_uno: RunEntry,
    started: list[tuple[Path, str | None]],
    monkeypatch: pytest.MonkeyPatch,
    cause: str,
) -> None:
    _states(monkeypatch, uno=_refused(cause, project))
    lictor = Path(run_uno.worktree) / ".lictor"
    lictor.mkdir(exist_ok=True)
    (lictor / "journal.jsonl").write_text('{"evento": 1}\n', encoding="utf-8")

    result = _run(project, "--new", "--branch", "uno")

    assert result.exit_code == 0, result.output
    [entry] = read_run_index(project)
    assert entry.branch == "lictor/uno"
    assert entry.run_id != run_uno.run_id
    assert started[-1] == (Path(entry.worktree), entry.run_id)
    kept = project / ".lictor" / "retired" / f"uno-{run_uno.run_id}"
    assert (kept / "journal.jsonl").is_file()
    [line] = [line for line in result.stderr.splitlines() if line.startswith("Reemplazada")]
    assert line.startswith(
        "Reemplazada la ejecución anterior de la rama lictor/uno, que no ha terminado y no se "
        "puede reanudar ("
    )
    assert CAUSES[cause][1] in line
    assert line.endswith(f"; su evidencia está en .lictor/retired/uno-{run_uno.run_id}/.")
    assert result.stdout == ""


@pytest.mark.parametrize("cause", list(CAUSES))
def test_retire_never_sends_to_a_resume_the_guard_refuses(
    project: Path, run_uno: RunEntry, monkeypatch: pytest.MonkeyPatch, cause: str
) -> None:
    _states(monkeypatch, uno=_refused(cause, project))
    (Path(run_uno.worktree) / ".lictor").mkdir(exist_ok=True)
    (Path(run_uno.worktree) / ".lictor" / "report.md").write_text("# Informe\n", "utf-8")

    refused = _retire(project, "uno")

    assert refused.exit_code == 10
    assert "la ejecución de la rama lictor/uno no ha terminado y no se puede reanudar: " in (
        refused.stderr
    )
    assert CAUSES[cause][1] in refused.stderr
    assert "`lictor retire uno --abandon`" in refused.stderr
    assert "`lictor run --new --branch uno`" in refused.stderr
    assert "`lictor run --branch uno`" not in refused.stderr
    assert Path(run_uno.worktree).is_dir()

    abandoned = _retire(project, "uno", "--abandon")

    assert abandoned.exit_code == 0, abandoned.output
    assert not Path(run_uno.worktree).exists()
    assert read_run_index(project) == []
    assert (project / ".lictor" / "retired" / f"uno-{run_uno.run_id}").is_dir()


@pytest.mark.parametrize("cause", list(CAUSES))
def test_status_tells_an_unfinished_run_that_cant_go_on_and_what_follows(
    project: Path, run_uno: RunEntry, monkeypatch: pytest.MonkeyPatch, cause: str
) -> None:
    _states(monkeypatch, uno=_refused(cause, project))

    text = runner.invoke(app, ["status", "--cwd", str(project)])
    raw = runner.invoke(app, ["status", "--json", "--cwd", str(project)])

    assert text.exit_code == 0, text.output
    [state] = [line for line in text.stdout.splitlines() if line.startswith("Estado:")]
    assert state.startswith("Estado: sin terminar, no se puede reanudar: ")
    assert CAUSES[cause][1] in state
    assert state.endswith("; siguiente paso: pausa.")
    [follow] = [line for line in text.stdout.splitlines() if line.startswith("Para seguir:")]
    assert "`lictor run --new --branch uno`" in follow
    [payload] = json.loads(raw.stdout)["runs"]
    assert payload["resumable"] is False
    assert CAUSES[cause][1] in payload["resume_refusal"]


def test_status_and_retire_tell_a_run_that_can_go_on(
    project: Path, run_uno: RunEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _states(monkeypatch, uno=PAUSED)

    text = runner.invoke(app, ["status", "--cwd", str(project)])
    raw = runner.invoke(app, ["status", "--json", "--cwd", str(project)])
    retired = _retire(project, "uno")

    assert "Estado: sin terminar, se puede reanudar; siguiente paso: pausa." in text.stdout
    assert "Para seguir: sigue con `lictor run --branch uno`." in text.stdout
    [payload] = json.loads(raw.stdout)["runs"]
    assert (payload["resumable"], payload["resume_refusal"]) == (True, None)
    assert retired.exit_code == 10
    assert "no ha terminado y se puede reanudar" in retired.stderr
    assert "`lictor run --branch uno`, o abandónala con `lictor retire uno --abandon`" in (
        retired.stderr
    )


def test_a_paused_run_whose_fix_landed_on_the_checkout_starts_over_with_new(
    project: Path,
    run_uno: RunEntry,
    started: list[tuple[Path, str | None]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The case of 0.25.0: a run stopped at its first call, the project fixed `lictor.json` in a
    commit, and no command knew how to leave the run behind. Its branch has no commit of its
    own, and `--new` with the same name starts over from the fix, with no step by hand."""
    _states(monkeypatch, uno=PAUSED)
    fixed = {**CONFIG, "hints": "detalle en docs/hints.md"}
    (project / "lictor.json").write_text(json.dumps(fixed), encoding="utf-8")
    git(project, "commit", "-q", "-am", "fix: hints más cortos")

    result = _run(project, "--new", "--branch", "uno")

    assert result.exit_code == 0, result.output
    [entry] = read_run_index(project)
    assert entry.run_id != run_uno.run_id
    assert started[-1] == (Path(entry.worktree), entry.run_id)
    worktree_config = json.loads((Path(entry.worktree) / "lictor.json").read_text("utf-8"))
    assert worktree_config["hints"] == "detalle en docs/hints.md"
    assert "Reemplazada la ejecución anterior de la rama lictor/uno, que no ha terminado y se " in (
        result.stderr
    )


def test_a_run_whose_configuration_no_longer_loads_is_replaced_as_after_an_upgrade(
    project: Path,
    run_uno: RunEntry,
    started: list[tuple[Path, str | None]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A new version of Lictor may not load what the old one wrote: the run can't go on."""
    _states(monkeypatch, uno=PAUSED)

    def unloadable(_root: Path) -> Any:
        raise ConfigError("el perfil python-uv@0.2 ya no existe en esta versión.")

    monkeypatch.setattr(resumption, "bootstrap_runtime", unloadable)

    retired = _retire(project, "uno")
    replaced = _run(project, "--new", "--branch", "uno")

    assert retired.exit_code == 10
    assert "no se puede reanudar: su configuración ya no carga (el perfil python-uv@0.2 ya no " in (
        retired.stderr
    )
    assert replaced.exit_code == 0, replaced.output
    assert read_run_index(project)[0].run_id != run_uno.run_id


def test_new_refuses_a_branch_with_commits_of_its_own_unless_replace(
    project: Path,
    run_uno: RunEntry,
    started: list[tuple[Path, str | None]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _states(monkeypatch, uno=FINISHED)
    git(Path(run_uno.worktree), "commit", "-q", "--allow-empty", "-m", "feat: un verde")
    tip = git(Path(run_uno.worktree), "rev-parse", "HEAD")

    refused = _run(project, "--new", "--branch", "uno")

    assert refused.exit_code == 10
    assert "la rama lictor/uno es de una ejecución que ha terminado, y tiene 1 commit que " in (
        refused.stderr
    )
    assert "`lictor run --new --branch uno --replace`" in refused.stderr
    assert read_run_index(project) == [run_uno]
    assert git(project, "rev-parse", "lictor/uno") == tip

    replaced = _run(project, "--new", "--branch", "uno", "--replace")

    assert replaced.exit_code == 0, replaced.output
    assert f"Se descartan sus 1 commits propios: el último era {tip[:12]}" in replaced.stderr
    assert git(project, "rev-parse", "lictor/uno") == git(project, "rev-parse", "master")


def test_new_never_replaces_a_worktree_with_uncommitted_changes(
    project: Path, run_uno: RunEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _states(monkeypatch, uno=PAUSED)
    (Path(run_uno.worktree) / "notas.txt").write_text("mías\n", encoding="utf-8")

    result = _run(project, "--new", "--branch", "uno")

    assert result.exit_code == 10
    assert "tiene cambios sin confirmar: notas.txt" in result.stderr
    assert Path(run_uno.worktree, "notas.txt").is_file()
    assert read_run_index(project) == [run_uno]


def test_without_new_a_finished_run_is_not_replaced_and_says_how(
    project: Path, run_uno: RunEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _states(monkeypatch, uno=FINISHED)

    result = _run(project, "--branch", "uno")

    assert result.exit_code == 10
    assert "la ejecución de la rama lictor/uno ha terminado, y no hay nada que reanudar" in (
        result.stderr
    )
    assert "`lictor run --new --branch uno`" in result.stderr
    assert read_run_index(project) == [run_uno]


@pytest.mark.parametrize(
    "args", [["--replace"], ["--replace", "--new"], ["--replace", "--branch", "x"]]
)
def test_replace_goes_only_with_new_and_a_name(project: Path, args: list[str]) -> None:
    result = _run(project, *args)

    assert result.exit_code == 10
    assert "`--replace` reemplaza la ejecución de una rama" in result.stderr
    assert read_run_index(project) == []


def test_a_decision_with_no_run_to_resume_starts_nothing(
    project: Path, started: list[tuple[Path, str | None]]
) -> None:
    """0.32.0: `--conflict` decides on a paused run; it never creates one."""
    result = _run(project, "--conflict", "dismiss")

    assert result.exit_code == 10
    assert "no hay ninguna que reanudar" in result.stderr
    assert started == []
    assert read_run_index(project) == []


def test_a_runs_end_knows_what_its_branch_holds_and_whether_retire_can_remove_it(
    project: Path, started: list[tuple[Path, str | None]]
) -> None:
    """Fable's review of #116: a run with nothing pending says the commits its branch holds that
    the checkout lacks, and offers `lictor retire` only for a worktree of the index."""
    assert _run(project).exit_code == 0
    [entry] = read_run_index(project)
    ours = Path(entry.worktree)
    (ours / "nota.txt").write_text("x\n", encoding="utf-8")
    git(ours, "add", ".")
    git(ours, "commit", "-q", "-m", "chore: nota")
    theirs = project.parent / "mia"
    git(project, "worktree", "add", "-q", "-b", "mia", str(theirs))

    result = bootstrap.bootstrap_runtime(ours).graph_context.result
    other = bootstrap.bootstrap_runtime(theirs).graph_context.result
    plain = bootstrap.bootstrap_runtime(project).graph_context.result

    assert result is not None
    assert other is not None
    assert (result.branch, result.ahead, result.retirable) == (entry.branch, 1, True)
    assert (other.branch, other.worktree, other.ahead, other.retirable) == (
        "mia",
        str(theirs.resolve()),
        0,
        False,
    )
    assert plain is None


@pytest.mark.parametrize(("broken", "code"), [(False, 40), (True, 10)])
def test_check_without_its_service_from_outside_exits_40_unless_something_else_fails(
    project: Path, monkeypatch: pytest.MonkeyPatch, broken: bool, code: int
) -> None:
    """0.39.0 (ADR-0031): what couldn't be judged is no failure of the project's."""
    down = ServiceDown("app", service_not_answering("app", 10, "rechazada"), external=True)
    silent = ControlFailure("acceptance", "block", "no se ejecutó")
    own = [ControlFailure("lint", "block", "mal")] if broken else []
    checked = CheckProjectResult(ok=False, failures=(*own, silent), external={"acceptance": down})
    monkeypatch.setattr(
        CheckWorkingTree, "execute", lambda _self, _req: CheckWorkingTreeResult("HEAD", checked)
    )

    result = runner.invoke(app, ["check", "--cwd", str(project)])

    assert result.exit_code == code, result.output
    told = "No se pudo juzgar acceptance: el servicio de fuera 'app' no responde" in result.stderr
    assert told is not broken
