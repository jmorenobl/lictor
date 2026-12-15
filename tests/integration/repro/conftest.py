"""Fixtures for the audit reproduction cases."""

import json
import os
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from lictor.adapters.config import loader
from lictor.cli import app
from tests.conftest import VERIFICATION_VARIABLES
from tests.integration.repro.harness import (
    copy_project,
    git,
    isolated_env,
    keeps_consolidation,
    keeps_refactor,
    light_config,
    require,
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
    light = not uses_all_controls(marks)
    refactor = keeps_refactor(marks)
    consolidation = keeps_consolidation(marks)

    def shaped(config: dict[str, Any]) -> dict[str, Any]:
        config = light_config(config) if light else config
        config = config if refactor else without_refactor(config)
        return config if consolidation else without_consolidation(config)

    def factory(
        *,
        sync: bool = True,
        extra_controls: list[dict[str, Any]] | None = None,
        allowed_paths: tuple[str, ...] = (),
        config_changes: dict[str, Any] | None = None,
        downloads: bool = False,
    ) -> Path:
        root = tmp_path / "demo-iva"
        copy_project(template, root)
        profiles = _case_profiles(allowed_paths, tmp_path / "perfiles", downloads=downloads)
        monkeypatch.setattr(loader, "DEFAULT_PROFILES_DIR", profiles)
        if light or not consolidation:
            _write_config(root, shaped(_read_config(root)))
            git(root, "commit", "-q", "-a", "--amend", "--no-edit")
        if extra_controls or config_changes:
            config = _read_config(root)
            config.setdefault("controls", []).extend(extra_controls or [])
            config.update(config_changes or {})
            _write_config(root, shaped(config))
            git(root, "add", "-A")
            git(root, "commit", "-q", "--allow-empty", "-m", "chore: controles del caso")
        if sync:
            uv_sync(root)
        require(not git(root, "status", "--short"), "la plantilla no está limpia")
        return root

    return factory
