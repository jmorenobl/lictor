"""0.23.2, G8 and G7: `retire` finishes what a failed removal left, and never resumes it.

In the Go pass a module cache without write permission made `git worktree remove` fail halfway:
git deleted its own entry and part of the tree, and `retire` then read a worktree without its
`lictor.json` as a run that goes on, asking for a `lictor run` that would have spent. What a
failed removal leaves isn't fixed (git stops at the first failure of each directory, in `readdir`
order), so these cases build each shape by hand instead of relying on what git leaves.

Each starts from a copy of a finished run (`finished_run`) and breaks it. A run that never started
is retired in `test_retire_removes_a_run_that_never_started` (`tests/integration/test_cli_runs.py`).
"""

import json
import os
import shutil
from pathlib import Path

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import empty_checkpoint
from typer.testing import CliRunner, Result

from lictor.application.run_index import mark_retiring, read_run_index
from lictor.cli import app
from lictor.orchestration.graph import get_sqlite_saver
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    Agent,
    Outcome,
    git,
    require,
    run_from_checkout,
    write,
)

ROOT_IGNORES_PERMISSIONS = pytest.mark.skipif(
    os.geteuid() == 0,
    reason="root borra dentro de un directorio sin escritura: no prueba nada",
)


def _lictor(*args: str) -> Result:
    return CliRunner().invoke(app, list(args))


def _git_forgets(root: Path, worktree: Path) -> None:
    """What `git worktree remove` does even when it fails: it deletes its own entry."""
    (entry,) = [
        e
        for e in (root / ".git" / "worktrees").iterdir()
        if (e / "gitdir").read_text(encoding="utf-8").strip() == str(worktree / ".git")
    ]
    shutil.rmtree(entry)


def _only_lictor_left(root: Path, worktree: Path) -> None:
    """The shape the pass left: git's entry gone, the tree gone but `.lictor/`."""
    _git_forgets(root, worktree)
    for path in worktree.iterdir():
        if path.name != ".lictor":
            shutil.rmtree(path) if path.is_dir() else path.unlink()


def _run_files(worktree: Path) -> dict[str, bytes | None]:
    """The run's files and the checkpoint's bytes, without what SQLite adds to read it."""
    lictor_dir = worktree / ".lictor"
    return {
        path.name: path.read_bytes() if path.name == "checkpoints.sqlite" else None
        for path in lictor_dir.iterdir()
        if not path.name.endswith(("-shm", "-wal"))
    }


def _read_only_cache(worktree: Path, env: str = "verify-env") -> Path:
    module = worktree / ".lictor" / env / "gomod" / "example.com" / "dep@v1.0.0"
    module.mkdir(parents=True)
    (module / "dep.go").write_text("package dep\n", encoding="utf-8")
    module.chmod(0o555)
    module.parent.chmod(0o555)
    return module


@pytest.mark.mechanism("commands/retire-broken")
def test_the_worktree_the_go_pass_left_is_retired_not_resumed(
    finished_run: tuple[Path, Path],
) -> None:
    root, worktree = finished_run
    _only_lictor_left(root, worktree)

    result = _lictor("retire", "iva", "--delete-branch", "--cwd", str(root))

    assert result.exit_code == 10, result.output  # the branch isn't integrated: it stays
    assert "se puede reanudar" not in result.output
    assert not worktree.exists()
    assert read_run_index(root) == []
    assert (root / ".lictor" / "retired").is_dir(), "su evidencia se guarda"
    assert "lictor/iva" in git(root, "branch", "--list")


@pytest.mark.mechanism("resume/one-decision")
def test_a_run_that_cant_go_on_is_never_resumed(
    finished_run: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    root, worktree = finished_run
    _only_lictor_left(root, worktree)
    agent = Agent()

    assert run_from_checkout(root, agent, branch="iva") == Outcome(10)
    assert run_from_checkout(root, agent, branch="iva", new=True) == Outcome(10)

    assert agent.calls == []
    told = capsys.readouterr().err
    assert "git ya no conoce su worktree" in told
    assert "`lictor retire iva`" in told
    assert "ya existe la rama" not in told


@pytest.mark.mechanism("commands/status")
def test_status_tells_a_broken_run_and_goes_on_with_the_rest(
    finished_run: tuple[Path, Path],
) -> None:
    root, worktree = finished_run
    require(run_from_checkout(root, Agent(), branch="otra") == Outcome(0), "otro run")
    _only_lictor_left(root, worktree)

    result = _lictor("status", "--cwd", str(root))

    assert result.exit_code == 0, result.output
    assert "Rama lictor/iva" in result.output
    assert "no se puede seguir: git ya no conoce su worktree" in result.output
    assert "Rama lictor/otra" in result.output
    report = _lictor("report", "--branch", "iva", "--cwd", str(root))
    assert report.exit_code == 10
    assert "lictor retire iva" in report.output


@pytest.mark.mechanism("commands/retire-broken", pr=True)
def test_a_marked_retire_finishes_even_with_the_projects_files_left(
    finished_run: tuple[Path, Path],
) -> None:
    """B2: git stopped halfway, leaving its `.git` file, files of the branch and `.lictor/`."""
    root, worktree = finished_run
    mark_retiring(root, "lictor/iva")
    _git_forgets(root, worktree)

    result = _lictor("retire", "iva", "--cwd", str(root))

    assert result.exit_code == 0, result.output
    assert not worktree.exists()
    assert read_run_index(root) == []


@pytest.mark.mechanism("commands/retire-broken")
def test_unmarked_files_of_the_project_are_left_to_the_person(
    finished_run: tuple[Path, Path],
) -> None:
    root, worktree = finished_run
    _git_forgets(root, worktree)
    write(worktree, "notas.txt", "mías\n")

    result = _lictor("retire", "iva", "--cwd", str(root))

    assert result.exit_code == 10, result.output
    assert "features" in result.output, "sin marca, ni lo de la rama es de Lictor"
    assert "Lictor no dejó este retiro a medias" in result.output
    assert "No se ha tocado nada" in result.output
    assert (worktree / "notas.txt").is_file()
    assert (worktree / ".lictor" / "checkpoints.sqlite").is_file()
    assert [run.branch for run in read_run_index(root)] == ["lictor/iva"]


@pytest.mark.mechanism("commands/retire-broken")
def test_a_marked_retire_leaves_what_the_branch_doesnt_have(
    finished_run: tuple[Path, Path],
) -> None:
    root, worktree = finished_run
    mark_retiring(root, "lictor/iva")
    _git_forgets(root, worktree)
    write(worktree, "notas.txt", "mías\n")

    result = _lictor("retire", "iva", "--cwd", str(root))

    assert result.exit_code == 10, result.output
    assert "notas.txt" in result.output
    assert "No son de la rama" in result.output
    assert (worktree / "notas.txt").is_file()


@ROOT_IGNORES_PERMISSIONS
@pytest.mark.mechanism("commands/retire-broken")
def test_a_read_only_cache_in_the_environment_doesnt_stop_retire(
    finished_run: tuple[Path, Path],
) -> None:
    """G7: Go leaves its module cache read-only, and `git worktree remove` failed on it."""
    root, worktree = finished_run
    _read_only_cache(worktree)

    result = _lictor("retire", "iva", "--cwd", str(root))

    assert result.exit_code == 0, result.output
    assert not worktree.exists()
    assert str(worktree) not in git(root, "worktree", "list")
    assert read_run_index(root) == []


@ROOT_IGNORES_PERMISSIONS
@pytest.mark.mechanism("commands/retire-broken")
def test_a_read_only_cache_in_doctors_kept_environment_doesnt_stop_retire(
    finished_run: tuple[Path, Path],
) -> None:
    """0.24.0, G5: a `doctor` run inside the worktree keeps its environment there, Go's module
    cache included; `retire` removes it as it removes the run's, or G7 would come back."""
    root, worktree = finished_run
    _read_only_cache(worktree, "doctor-env/env")

    result = _lictor("retire", "iva", "--cwd", str(root))

    assert result.exit_code == 0, result.output
    assert not worktree.exists()


@pytest.mark.mechanism("commands/retire-broken")
def test_a_run_paused_under_another_id_is_not_retired(finished_run: tuple[Path, Path]) -> None:
    """C1: a resume goes on with what `current_run` names, not with the index's id."""
    root, worktree = finished_run
    lictor_dir = worktree / ".lictor"
    saver = get_sqlite_saver(lictor_dir / "checkpoints.sqlite")
    paused = empty_checkpoint()
    paused["channel_values"] = {"run_id": "otro", "current": "IVA-001"}
    config: RunnableConfig = {"configurable": {"thread_id": "otro", "checkpoint_ns": ""}}
    saver.put(config, paused, {}, {})
    saver.conn.close()
    (lictor_dir / "current_run").write_text("otro", encoding="utf-8")

    result = _lictor("retire", "iva", "--cwd", str(root))

    assert result.exit_code == 10, result.output
    assert "lictor run --branch iva" in result.output
    assert worktree.is_dir()


@pytest.mark.mechanism("commands/retire-broken")
def test_a_moved_checkout_asks_for_a_repair_and_touches_nothing(
    finished_run: tuple[Path, Path],
) -> None:
    """B1: the worktree's `.git` points to the checkout's old place; `git worktree repair` fixes
    it.

    Reading the checkpoint may create SQLite's `-shm` and `-wal` beside it (`read_only_sqlite_saver`
    says so): a run whose process ended has none, and they hold nothing of the run's."""
    root, worktree = finished_run
    moved = root.rename(root.with_name("movido"))
    before = _run_files(worktree)

    result = _lictor("retire", "iva", "--cwd", str(moved))

    assert result.exit_code == 10, result.output
    assert f"git -C {moved} worktree repair {worktree}" in result.output.replace("\n", "")
    assert _run_files(worktree) == before
    git(moved, "worktree", "repair", str(worktree))
    assert _lictor("retire", "iva", "--cwd", str(moved)).exit_code == 0
    assert not worktree.exists()


@pytest.mark.mechanism("commands/retire-broken")
def test_a_worktree_git_refuses_to_remove_stays_marked_and_retire_finishes_it_later(
    finished_run: tuple[Path, Path],
) -> None:
    """V7: a locked worktree is refused by git for good, until the person unlocks it."""
    root, worktree = finished_run
    git(root, "worktree", "lock", str(worktree))

    refused = _lictor("retire", "iva", "--cwd", str(root))

    assert refused.exit_code == 40, refused.output
    assert "vuelve a lanzar `lictor retire iva`" in refused.output
    assert [run.retiring for run in read_run_index(root)] == [True]
    assert worktree.is_dir()
    git(root, "worktree", "unlock", str(worktree))
    assert _lictor("retire", "iva", "--cwd", str(root)).exit_code == 0
    assert not worktree.exists()


@pytest.mark.mechanism("commands/status")
def test_status_json_tells_where_a_run_that_cant_go_on_stands(
    finished_run: tuple[Path, Path],
) -> None:
    """P1 and P6 of the PR's review: a run retired halfway without its directory is listed too."""
    root, worktree = finished_run
    _only_lictor_left(root, worktree)

    broken = json.loads(_lictor("status", "--json", "--cwd", str(root)).stdout)["runs"]
    mark_retiring(root, "lictor/iva")
    shutil.rmtree(worktree)
    retiring = _lictor("status", "--cwd", str(root))

    assert [(run["branch"], run["standing"]) for run in broken] == [("lictor/iva", "broken")]
    assert "git ya no conoce su worktree" in broken[0]["reason"]
    assert retiring.exit_code == 0
    assert "Rama lictor/iva" in retiring.output
    assert "el retiro quedó a medias: termínalo con `lictor retire iva`" in retiring.output


@pytest.mark.mechanism("commands/retire-broken")
def test_a_marked_retire_whose_branch_is_gone_says_so(finished_run: tuple[Path, Path]) -> None:
    """V3: without its branch Lictor can't know what was git's to remove."""
    root, worktree = finished_run
    mark_retiring(root, "lictor/iva")
    _git_forgets(root, worktree)
    git(root, "branch", "-D", "lictor/iva")

    result = _lictor("retire", "iva", "--cwd", str(root))

    assert result.exit_code == 10, result.output
    assert "La rama ya no existe" in result.output
    assert "Lictor no dejó este retiro a medias" not in result.output
    assert worktree.is_dir()


@pytest.mark.mechanism("commands/retire-broken")
def test_a_worktree_deleted_by_hand_leaves_git_nothing_holding_its_branch(
    finished_run: tuple[Path, Path],
) -> None:
    """C5: git kept its entry, and `git branch -d` refused a branch «used by worktree»."""
    root, worktree = finished_run
    git(root, "merge", "-q", "--ff-only", "lictor/iva")
    shutil.rmtree(worktree)

    result = _lictor("retire", "iva", "--delete-branch", "--cwd", str(root))

    assert result.exit_code == 0, result.output
    assert str(worktree) not in git(root, "worktree", "list")
    assert "lictor/iva" not in git(root, "branch", "--list")


@pytest.mark.mechanism("lifecycle/evidence-reaches-checkout", pr=True)
def test_a_run_s_evidence_reaches_the_checkout_when_it_ends(
    finished_run: tuple[Path, Path],
) -> None:
    """S21 (0.25.0): integrating the branch with `--delete-branch` took the worktree and its
    `.lictor/` with it, and `retire` then forgot the run with nothing kept and nothing said."""
    root, worktree = finished_run
    (run,) = read_run_index(root)
    kept = root / ".lictor" / "retired" / f"iva-{run.run_id}"

    assert (kept / "journal.jsonl").is_file()
    assert (kept / "report.md").is_file()
    shutil.rmtree(worktree)
    result = _lictor("retire", "iva", "--cwd", str(root))

    assert result.exit_code == 0, result.output
    assert f"su evidencia está en .lictor/retired/iva-{run.run_id}" in result.output
    assert read_run_index(root) == []


@pytest.mark.mechanism("lifecycle/evidence-reaches-checkout")
def test_retiring_a_run_whose_worktree_and_evidence_are_gone_says_it_was_lost(
    finished_run: tuple[Path, Path],
) -> None:
    root, worktree = finished_run
    shutil.rmtree(root / ".lictor" / "retired")
    shutil.rmtree(worktree)

    result = _lictor("retire", "iva", "--cwd", str(root))

    assert result.exit_code == 0, result.output
    assert "⚠ El worktree de lictor/iva ya no existía" in result.output
    assert "su evidencia se ha perdido" in result.output


@pytest.mark.mechanism("lifecycle/evidence-reaches-checkout")
def test_retire_keeps_what_came_after_the_run_s_last_exit(finished_run: tuple[Path, Path]) -> None:
    """Fable's I2 of the PR: each exit leaves a copy, and `retire` found it there and kept it,
    without what a resume inside the worktree, `register` or `report` wrote after it."""
    root, worktree = finished_run
    (run,) = read_run_index(root)
    later = Path("runs") / str(run.run_id) / "despues.txt"
    write(worktree / ".lictor", str(later), "escrito tras la última salida\n")

    result = _lictor("retire", "iva", "--cwd", str(root))

    assert result.exit_code == 0, result.output
    kept = root / ".lictor" / "retired" / f"iva-{run.run_id}"
    assert (kept / later).is_file()


@pytest.mark.mechanism("lifecycle/evidence-reaches-checkout")
def test_a_run_interrupted_keeps_its_evidence_in_the_checkout(make_project: ProjectFactory) -> None:
    """Fable's I3 of the PR: the copy came only when the run returned, not with Ctrl-C."""
    root = make_project()

    def interrupted(task: object, scenario_id: str, attempt: int) -> None:
        raise KeyboardInterrupt

    outcome = run_from_checkout(root, Agent(impl=interrupted), branch="iva")

    (run,) = read_run_index(root)
    require(outcome.exit_code != 0, f"el run no debía acabar en verde: {outcome}")
    assert (root / ".lictor" / "retired" / f"iva-{run.run_id}" / "journal.jsonl").is_file()
