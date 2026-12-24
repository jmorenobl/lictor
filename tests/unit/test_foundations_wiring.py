"""What `bootstrap` gives the checks of the entry points and the test base (ADR-0030)."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from lictor.application.start_foundations import StartFoundations
from lictor.bootstrap import bootstrap_runtime

BASE_CONTROL = {
    "id": "base",
    "level": "L2",
    "report": "junit",
    "mode": "block",
    "stage": "run",
    "run": "uv run pytest tests/base --junitxml={out}",
    "needs": ["correo"],
}
CLI = {"id": "cli", "form": "cli", "enters": "app.main:main", "named_by": ["con la CLI"]}
DECLARED: dict[str, Any] = {
    "entry_points": [CLI],
    "services": [{"id": "correo", "start": "sirve", "ready": "listo"}],
    "controls": [BASE_CONTROL],
    "base": {"control": "base", "paths": ["tests/base"]},
    "paths": {"protected": ["tests/base"]},
    "acceptance": {"needs": ["correo"]},
}


def _foundations(root: Path, **lictor: Any) -> StartFoundations | None:
    root.mkdir(exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    config = {"profile": "python-uv", "backend": {"kind": "fake"}, **lictor}
    (root / "lictor.json").write_text(json.dumps(config), encoding="utf-8")
    return bootstrap_runtime(root).preconditions.foundations


def test_a_project_with_neither_has_none_of_the_checks(tmp_path: Path) -> None:
    assert _foundations(tmp_path) is None
    assert _foundations(tmp_path, services=DECLARED["services"]) is None


def test_the_checks_know_the_points_the_base_and_where_to_remember(tmp_path: Path) -> None:
    found = _foundations(tmp_path / "p", **DECLARED)

    assert found is not None
    assert found.names == ("Puntos de entrada", "Base de pruebas")
    assert [point.id for point in found.points] == ["cli"]
    assert found.acceptance_needs == ("correo",)
    assert found.observer is not None
    assert found.memory.root == tmp_path / "p" / ".lictor" / "observed"
    assert found.watching.driver
    assert (found.watching.profile, bool(found.watching.profile_version)) == ("python-uv", True)
    proving = found.base_runs
    assert proving is not None
    assert proving.control is not None
    assert (proving.control.id, proving.control.needs) == ("base", ("correo",))
    assert proving.impostor is not None
    assert proving.points == found.points


def test_a_base_alone_is_checked_without_entry_points(tmp_path: Path) -> None:
    declared = {key: value for key, value in DECLARED.items() if key != "entry_points"}

    found = _foundations(tmp_path, **declared)

    assert found is not None
    assert (found.names, found.observer) == (("Base de pruebas",), None)


@pytest.mark.parametrize("point", [{"form": "http", "needs": ["correo"]}])
def test_points_only_outside_the_process_have_no_observer(
    tmp_path: Path, point: dict[str, Any]
) -> None:
    outside = {"id": "web", "named_by": ["en la web"], **point}

    found = _foundations(tmp_path, **{**DECLARED, "entry_points": [outside]})

    assert found is not None
    assert found.observer is None
