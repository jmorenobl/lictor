"""A uv workspace with two members runs to green with the whole configuration (ADR-0027).

The template's project becomes the shape of Encina: a virtual root and two members, each with its
code in `src/`. `iva` is the one the scenarios are about; `informe` uses nothing of it and the run
never touches it, so every control that names the roots has two to read.
"""

import json
import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from lictor.adapters.config.loader import load_config, resolve_defences
from lictor.adapters.config.models import CommandControlConfig
from lictor.cli import app
from lictor.domain.model import AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    DRIVER,
    DRIVER_PATH,
    GOOD_BY_SCENARIO,
    STUB,
    UNIT_TEST,
    Agent,
    Outcome,
    events_of,
    false_greens,
    git,
    green_ids,
    require,
    run_lictor,
    shell,
    smoke,
    uv_sync,
    write,
)

MODULE = "iva/src/iva/__init__.py"
INFORME = (
    '"""Informe."""\n\n\n'
    "def titulo(nombre: str) -> str:\n"
    '    """Título."""\n'
    '    return f"Informe de {nombre}"\n'
)
INFORME_TEST = (
    "from informe import titulo\n\n\n"
    'def test_titulo():\n    assert titulo("IVA") == "Informe de IVA"\n'
)
WORKSPACE = '[tool.uv.workspace]\nmembers = ["iva", "informe"]\n'
MEMBER = (
    '[project]\nname = "{name}"\nversion = "0.1.0"\nrequires-python = ">=3.12"\n'
    "dependencies = []\n\n"
    '[build-system]\nrequires = ["uv_build>=0.12.18,<0.13.0"]\nbuild-backend = "uv_build"\n'
)


def _as_workspace(root: Path) -> None:
    """The template's project as a virtual root with two members, committed and synced."""
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    dev = ", ".join(f'"{d}"' for d in pyproject["dependency-groups"]["dev"])
    (root / "iva").mkdir()
    git(root, "mv", "src", "iva/src")
    write(root, "iva/pyproject.toml", MEMBER.format(name="iva"))
    write(root, "informe/pyproject.toml", MEMBER.format(name="informe"))
    write(root, "informe/src/informe/__init__.py", INFORME)
    write(root, "tests/unit/test_informe.py", INFORME_TEST)
    write(
        root,
        "pyproject.toml",
        f"[dependency-groups]\ndev = [{dev}]\n\n{WORKSPACE}",
    )
    # pytest-cov, for `coverage` to read the run of `unit` over both roots (ADR-0008).
    added = shell(["uv", "add", "-q", "--dev", "--offline", "pytest-cov"], root)
    if added.returncode != 0:
        added = shell(["uv", "add", "-q", "--dev", "pytest-cov"], root)
    require(added.returncode == 0, f"uv add pytest-cov falló: {added.stderr}")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "chore: workspace de dos miembros")
    uv_sync(root)


def _driver(task: AgentTask, _attempt: int = 1) -> None:
    write(task.cwd, MODULE, STUB)
    write(task.cwd, DRIVER_PATH, DRIVER)
    write(task.cwd, "tests/unit/test_iva_interfaz.py", UNIT_TEST)


def _impl(task: AgentTask, scenario_id: str, _attempt: int = 1) -> None:
    write(task.cwd, MODULE, GOOD_BY_SCENARIO[scenario_id])


@smoke
@pytest.mark.mechanism("verification-env/uv-workspace", pr=True)
def test_a_workspace_runs_to_green_with_every_root_in_every_control(
    make_project: ProjectFactory,
) -> None:
    root = make_project(sync=False)
    _as_workspace(root)
    config = load_config(root)
    defences = resolve_defences(config)
    runs = {c.id: c.run for c in config.controls if isinstance(c, CommandControlConfig)}
    require(runs["types"] == "uv run mypy informe/src iva/src", f"órdenes: {runs}")
    require(
        defences.verification.env["LICTOR_SOURCES"] == "informe/src:iva/src",
        f"entorno: {defences.verification.env}",
    )
    doctor = CliRunner().invoke(app, ["doctor", "--cwd", str(root)])
    assert doctor.exit_code == 0, doctor.output
    assert "✓ Raíces del código: informe/src, iva/src (del workspace de pyproject.toml)" in (
        doctor.output
    )
    # One distribution per member, each read where its pyproject is (ADR-0027, point 9).
    assert "informe: metadata del proyecto informe 0.1.0" in doctor.output
    assert "iva: metadata del proyecto iva 0.1.0" in doctor.output
    agent = Agent(driver=_driver, impl=_impl)

    assert run_lictor(root, agent) == Outcome(0)

    assert agent.calls == ["driver", "IVA-001", "IVA-002", "IVA-003"]
    assert green_ids(root) == ["IVA-001", "IVA-002", "IVA-003"]
    assert false_greens(root, code="iva/src") == []
    verified = events_of(root, "verify.finished")
    assert [event["data"]["ok"] for event in verified] == [True] * 3
    # `coverage` read the run of `unit`, which measured both roots: `informe` too, which only
    # its own unit test reaches.
    reads = [event["data"]["controls"]["coverage"] for event in verified]
    assert {read["outcome"] for read in reads} == {"read"}
    for step in sorted((root / ".lictor" / "runs").glob("*/*/*-verify*")):
        (unit_log,) = [log for log in step.rglob("control_unit.log")]
        command = unit_log.read_text(encoding="utf-8").splitlines()[0]
        assert "--cov=informe/src --cov=iva/src" in command, command
    # A run of its own over HEAD gives the same score, and its files are both members'.
    again = root.parent / "again.json"
    alone = shell(
        [
            "uv",
            "run",
            "pytest",
            "tests/unit",
            "-q",
            "--cov=informe/src",
            "--cov=iva/src",
            "--cov-branch",
            f"--cov-report=json:{again}",
        ],
        root,
    )
    require(alone.returncode == 0, f"la cobertura aparte falló: {alone.stdout}{alone.stderr}")
    measured = json.loads(again.read_text(encoding="utf-8"))
    assert sorted(measured["files"]) == [
        "informe/src/informe/__init__.py",
        "iva/src/iva/__init__.py",
    ]
    keys = ("covered_lines", "num_statements", "covered_branches", "num_branches")
    last = reads[-1]["score"]
    assert {key: last[key] for key in keys} == {key: measured["totals"][key] for key in keys}
