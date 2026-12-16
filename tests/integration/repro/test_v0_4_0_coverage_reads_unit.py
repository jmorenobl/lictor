"""ADR-0008 (F46): `coverage` scores the run of `unit`, which runs the unit tests once.

With the real `python-uv` profile, `uv` and `pytest-cov`: `unit` gets the arguments of
`coverage` when its plugin is there, `coverage` runs nothing, and its score is the one a run of
its own would give. Every case needs the controls the light project drops: without them `unit`
and `coverage` wouldn't run, and an absence would hold because nothing ran.

Lowered: the variants of the PR cell are the domain's and the profile's. The command `unit` runs
with or without its reader, by stage and by plugin, is `effective_command`, `lent_by_check` and
`verification_steps` (`test_controls.py`), and the controls a run verifies with are the
`attempt` ones (`test_bootstrap.py`); `check` reads that run (`test_check_project.py`) and says
it (`test_cli_check_output.py`); the profile passes `--cov-fail-under=0` (`test_config.py`). That
the environment finds a plugin or not stays end to end, here and in F66 (`start/prerequisites`).
"""

import json
import shlex
from pathlib import Path

import pytest

from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    Agent,
    Outcome,
    events_of,
    git,
    require,
    run_lictor,
    shell,
    smoke,
)


def _add_pytest_cov(root: Path) -> None:
    added = shell(["uv", "add", "-q", "--dev", "--offline", "pytest-cov"], root)
    if added.returncode != 0:
        added = shell(["uv", "add", "-q", "--dev", "pytest-cov"], root)
    require(added.returncode == 0, f"uv add pytest-cov falló: {added.stderr}")


def _commit(root: Path, message: str) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)


def _command(log: Path) -> list[str]:
    """The command a log says ran: every log starts with it (ADR-0009)."""
    first = log.read_text(encoding="utf-8").splitlines()[0]
    require(first.startswith("Comando: "), f"{log} no empieza por su comando")
    return shlex.split(first.removeprefix("Comando: "))


def _runs_of_the_unit_tests(evidence: Path) -> list[Path]:
    return [log for log in sorted(evidence.rglob("*.log")) if "tests/unit" in _command(log)]


@smoke
@pytest.mark.mechanism("controls/coverage-reads-unit", pr=True)
def test_each_verification_of_a_run_runs_the_unit_tests_once(make_project: ProjectFactory) -> None:
    """The whole cycle: unit runs with coverage's arguments, and coverage reads that run."""
    root = make_project(sync=False)
    _add_pytest_cov(root)
    _commit(root, "chore: pytest-cov")

    assert run_lictor(root, Agent()) == Outcome(0)

    verifications = sorted((root / ".lictor" / "runs").glob("*/*/*-verify*"))
    require(verifications, "el run no verificó nada")
    for step in verifications:
        (unit_log,) = _runs_of_the_unit_tests(step)
        assert unit_log.name == "control_unit.log"
        assert "--cov=src" in _command(unit_log)
        assert not (step / "control_coverage.log").exists()
    finished = events_of(root, "verify.finished")
    reads = [event["data"]["controls"]["coverage"] for event in finished]
    assert {read["outcome"] for read in reads} == {"read"}
    assert {read["reads"] for read in reads} == {"unit"}

    # The last verification is HEAD: a run of its own gives the same score.
    last = reads[-1]["score"]
    again = root.parent / "again.json"
    report = f"--cov-report=json:{again}"
    alone = shell(
        ["uv", "run", "pytest", "tests/unit", "-q", "--cov=src", "--cov-branch", report], root
    )
    require(alone.returncode == 0, f"la cobertura aparte falló: {alone.stdout}{alone.stderr}")
    totals = json.loads(again.read_text(encoding="utf-8"))["totals"]
    keys = ("covered_lines", "num_statements", "covered_branches", "num_branches")
    assert {key: last[key] for key in keys} == {key: totals[key] for key in keys}
    assert "lee unit, correcto" in (root / ".lictor" / "report.md").read_text(encoding="utf-8")
