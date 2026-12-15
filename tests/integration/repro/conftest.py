"""Fixtures for the audit reproduction cases."""

import json
import os
import shutil
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from lictor.adapters.config import loader
from lictor.application.run_index import add_to_run_index, read_run_index
from lictor.application.run_index import run_worktree as new_worktree_path
from lictor.cli import app
from tests.conftest import VERIFICATION_VARIABLES
from tests.integration.repro.harness import (
    Agent,
    Outcome,
    copy_project,
    git,
    isolated_env,
    keeps_consolidation,
    keeps_refactor,
    light_config,
    require,
    run_from_checkout,
    shell,
    uses_all_controls,
    uv_sync,
    without_consolidation,
    without_refactor,
)

HERE = Path(__file__).parent
DEMO_IVA_DIR = HERE.resolve().parents[2] / "examples" / "demo-iva"
DEMO_IVA_FILES = (".python-version", "README.md", "pyproject.toml", "uv.lock")

ProjectFactory = Callable[..., Path]

# The file where `pytest_collection_finish` writes each case's classes (test_repro_layers.py).
CLASSES_REPORT = "LICTOR_REPRO_CLASSES"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Every case here is `repro`; every one that isn't its class's PR cell is `exhaustive`."""
    for item in items:
        if item.path.is_relative_to(HERE):
            item.add_marker(pytest.mark.repro)
            mechanism = item.get_closest_marker("mechanism")
            if mechanism is not None and not mechanism.kwargs.get("pr", False):
                item.add_marker(pytest.mark.exhaustive)


def pytest_collection_finish(session: pytest.Session) -> None:
    """With `CLASSES_REPORT` set, write each case's classes and marks there, for the gate."""
    report = os.environ.get(CLASSES_REPORT)
    if not report:
        return
    cases = [
        {
            "id": item.nodeid,
            "mechanisms": [
                [mark.args[0] if mark.args else None, bool(mark.kwargs.get("pr", False))]
                for mark in item.iter_markers("mechanism")
            ],
            "marks": sorted({mark.name for mark in item.iter_markers()}),
        }
        for item in session.items
        if item.path.is_relative_to(HERE)
    ]
    Path(report).write_text(json.dumps(cases), encoding="utf-8")


@pytest.fixture(autouse=True)
def _host_independent_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in isolated_env().items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)


@pytest.fixture(scope="session")
def template(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Build a demo-iva repo configured by the real `lictor init`, on the fake backend."""
    root = tmp_path_factory.mktemp("repro-template") / "demo-iva"
    root.mkdir()
    shutil.copytree(DEMO_IVA_DIR / "features", root / "features")
    shutil.copytree(DEMO_IVA_DIR / "src", root / "src")
    for name in DEMO_IVA_FILES:
        shutil.copy(DEMO_IVA_DIR / name, root / name)

    with pytest.MonkeyPatch.context() as patch:
        for name, value in isolated_env().items():
            patch.setenv(name, value)
        for name in VERIFICATION_VARIABLES:
            patch.delenv(name, raising=False)
        git(root, "init", "-q", "-b", "master")
        git(root, "config", "user.name", "Test User")
        git(root, "config", "user.email", "test@example.com")
        result = CliRunner().invoke(app, ["init", "--cwd", str(root)])
        require(result.exit_code == 0, f"lictor init falló: {result.output}")

        # The fake kind makes it impossible for a harness bug to reach the real backend.
        config_path = root / "lictor.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["backend"]["kind"] = "fake"
        config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "chore: initial commit")

        uv_sync(root)
        shell(["uv", "run", "mypy", "src"], root)  # warms the cache each copy inherits
        _warm_verification_cache(root, tmp_path_factory.mktemp("verify-env"))
        yield root


def _warm_verification_cache(root: Path, env: Path) -> None:
    """Fill the cache for the interpreter `.python-version` names, the one `prepare` gets from its
    empty environment, not the host's `UV_PYTHON`: else a case that cuts the network off passes
    only when an earlier case on its worker downloaded the same wheels."""
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("UV_PYTHON", raising=False)
        patch.setenv("UV_PROJECT_ENVIRONMENT", str(env))
        uv_sync(root)


def _case_profiles(forbidden: tuple[str, ...], dest: Path, *, downloads: bool) -> Path:
    """Copy the profiles, dropping heuristics a case must prove it doesn't depend on.

    Without `downloads`, `prepare` uses the shared cache: downloading a whole environment per case
    would take the network and many gigabytes, and only a case about the cache needs it.
    """
    shutil.copytree(loader.DEFAULT_PROFILES_DIR, dest, ignore=shutil.ignore_patterns("__pycache__"))
    path = dest / "python-uv.json"
    profile = json.loads(path.read_text(encoding="utf-8"))
    profile["forbidden_paths"] = [p for p in profile["forbidden_paths"] if p not in forbidden]
    if not downloads:
        verification = profile["verification"]
        verification["prepare"] = verification["prepare"].replace(" --no-cache", "")
        verification["prepare_ask"]["UV_CACHE_DIR"] = "uv cache dir"
    path.write_text(json.dumps(profile), encoding="utf-8")
    return dest


def _read_config(root: Path) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((root / "lictor.json").read_text(encoding="utf-8"))
    return loaded


def _write_config(root: Path, config: dict[str, Any]) -> None:
    (root / "lictor.json").write_text(json.dumps(config, indent=2), encoding="utf-8")


@pytest.fixture
def make_project(
    tmp_path: Path,
    template: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> ProjectFactory:
    """Return a factory of per-case projects, with optional `lictor.json` overrides.

    The project is light (`light_config`) unless the case is marked `smoke` or `all_controls`,
    and has no refactor (ADR-0010) unless it is marked `smoke`, `with_refactor` or
    `with_consolidation`, nor a consolidation at the end (0.36.0) unless it is marked `smoke` or
    `with_consolidation`. Either rewrites the template's only commit, so the history has the same
    shape either way.
    """
    marks = {mark.name for mark in request.node.iter_markers()}

    def factory(
        *,
        sync: bool = True,
        extra_controls: list[dict[str, Any]] | None = None,
        allowed_paths: tuple[str, ...] = (),
        config_changes: dict[str, Any] | None = None,
        downloads: bool = False,
    ) -> Path:
        root = tmp_path / "demo-iva"
        profiles = _case_profiles(allowed_paths, tmp_path / "perfiles", downloads=downloads)
        monkeypatch.setattr(loader, "DEFAULT_PROFILES_DIR", profiles)
        _shaped_copy(template, root, marks)
        if extra_controls or config_changes:
            config = _read_config(root)
            config.setdefault("controls", []).extend(extra_controls or [])
            config.update(config_changes or {})
            _write_config(root, _shaped(config, marks))
            git(root, "add", "-A")
            git(root, "commit", "-q", "--allow-empty", "-m", "chore: controles del caso")
        if sync:
            uv_sync(root)
        require(not git(root, "status", "--short"), "la plantilla no está limpia")
        return root

    return factory


def _shaped(config: dict[str, Any], marks: set[str]) -> dict[str, Any]:
    """`config` as `make_project` gives it to a case with these marks."""
    config = config if uses_all_controls(marks) else light_config(config)
    config = config if keeps_refactor(marks) else without_refactor(config)
    return config if keeps_consolidation(marks) else without_consolidation(config)


def _shaped_copy(template: Path, root: Path, marks: set[str]) -> None:
    """Copy the template to `root`, rewriting its only commit with `lictor.json` shaped."""
    copy_project(template, root)
    if not uses_all_controls(marks) or not keeps_consolidation(marks):
        _write_config(root, _shaped(_read_config(root), marks))
        git(root, "commit", "-q", "-a", "--amend", "--no-edit")


@dataclass(frozen=True)
class FinishedRun:
    """A checkout whose run `lictor/iva` ended in green, its worktree and the profiles it used."""

    root: Path
    worktree: Path
    profiles: Path


@pytest.fixture(scope="session")
def finished_template(tmp_path_factory: pytest.TempPathFactory, template: Path) -> FinishedRun:
    """Run `lictor/iva` to green once per worker, in a project shaped as an unmarked case's.

    Many cases (`retire`, `status`) need a finished run only as their starting point: each gets a
    copy (`finished_run`) instead of paying the whole run again. The run has a home and a
    temporary directory of its own, as `_lictor_home_outside_the_users` gives every case.
    """
    base = tmp_path_factory.mktemp("repro-finished")
    root = base / "demo-iva"
    with pytest.MonkeyPatch.context() as patch:
        for name, value in isolated_env().items():
            patch.setenv(name, value)
        for name in (*VERIFICATION_VARIABLES, "VIRTUAL_ENV"):
            patch.delenv(name, raising=False)
        (base / "tmp").mkdir()
        patch.setenv("TMPDIR", str(base / "tmp"))
        patch.setattr(tempfile, "tempdir", None)
        patch.setenv("LICTOR_HOME", str(base / "home"))
        profiles = _case_profiles((), base / "perfiles", downloads=False)
        patch.setattr(loader, "DEFAULT_PROFILES_DIR", profiles)
        _shaped_copy(template, root, set())
        uv_sync(root)
        outcome = run_from_checkout(root, Agent(), branch="iva")
        require(outcome == Outcome(0), f"el run de la plantilla debía acabar: {outcome}")
    (run,) = read_run_index(root)
    worktree = Path(run.worktree)
    # `finished_run` links each copy by writing these two files: the real run's must have the
    # same form, or a copy would be linked as git never links one.
    admin = Path((worktree / ".git").read_text(encoding="utf-8").removeprefix("gitdir: ").strip())
    require(admin == root / ".git" / "worktrees" / admin.name, f"gitdir inesperado: {admin}")
    require(
        (worktree / ".git").read_text(encoding="utf-8") == f"gitdir: {admin}\n",
        "el .git del worktree no tiene la forma que escribe la copia",
    )
    require(
        (admin / "gitdir").read_text(encoding="utf-8") == f"{worktree / '.git'}\n",
        "la entrada gitdir de git no tiene la forma que escribe la copia",
    )
    return FinishedRun(root, worktree, profiles)


@pytest.fixture
def finished_run(
    finished_template: FinishedRun, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    """A copy of `finished_template` for this case: (checkout, worktree).

    The worktree goes where a run from this checkout would have created it, under this case's
    home, and the copy is linked as `git worktree add` links it: the worktree's `.git` file, git's
    entry for it and the run index name each other's new place, and the evidence names it too.
    Only the checkpoint keeps the template's paths, in state no command reads them from (what is
    read of it is whether `exit_code` is set). The verification environment is hard-linked: a
    case may add to it or remove it, never rewrite its files.
    """
    monkeypatch.setattr(loader, "DEFAULT_PROFILES_DIR", finished_template.profiles)
    root = tmp_path / "demo-iva"
    copy_project(finished_template.root, root)
    (run,) = read_run_index(root)
    worktree = new_worktree_path(root, run.branch)
    source = finished_template.worktree
    shutil.copytree(source, worktree, symlinks=True, ignore=shutil.ignore_patterns("verify-env"))
    environment = Path(".lictor") / "verify-env"
    # Hard links, but a symlink stays one: the interpreter it names may belong to another user, and
    # Linux refuses a hard link to it (`fs.protected_hardlinks`), as on the CI's runner.
    shutil.copytree(
        source / environment, worktree / environment, symlinks=True, copy_function=os.link
    )
    entry = Path((source / ".git").read_text(encoding="utf-8").removeprefix("gitdir:").strip())
    admin = root / ".git" / "worktrees" / entry.name
    (worktree / ".git").write_text(f"gitdir: {admin}\n", encoding="utf-8")
    (admin / "gitdir").write_text(f"{worktree / '.git'}\n", encoding="utf-8")
    add_to_run_index(root, replace(run, worktree=str(worktree)))
    moves = {str(source): str(worktree), str(finished_template.root): str(root)}
    rewritten = [
        path
        for tree in (worktree / ".lictor", root / ".lictor" / "retired")
        for path in _repoint_evidence(tree, moves)
    ]
    # A path the evidence spells otherwise (`/private/var` for `/var` on macOS) would leave it
    # naming the template, silently: the journal names the worktree, so it must have moved.
    journal = worktree / ".lictor" / "journal.jsonl"
    require(journal in rewritten, f"el diario de la copia sigue nombrando la plantilla: {moves}")
    listed = git(root, "worktree", "list", "--porcelain")
    require(f"worktree {worktree}\n" in listed and "prunable" not in listed, listed)
    require(not git(worktree, "status", "--short"), "la copia del worktree no está limpia")
    return root, worktree


def _repoint_evidence(tree: Path, moves: dict[str, str]) -> list[Path]:
    """Rewrite the paths the template's evidence names, but the checkpoint's and the env's, and
    return the files rewritten."""
    rewritten = []
    for path in tree.rglob("*"):
        if not path.is_file() or path.is_symlink() or "verify-env" in path.parts:
            continue
        if path.name.startswith("checkpoints.sqlite"):
            continue
        content = path.read_bytes()
        changed = content
        for old, new in moves.items():
            changed = changed.replace(old.encode(), new.encode())
        if changed != content:
            path.write_bytes(changed)
            rewritten.append(path)
    return rewritten
