"""ADR-0015: before a run, `doctor` sees what is missing and what the controls don't see.

With the real profile and `uv`. F66: a project without `pytest-bdd` stops in `doctor` and before
the driver, with exit 10 and what to add. F67 and F70: a `conftest.py` that imports the code and
that the agent can't change, tests no control runs and code no control reads are told by `doctor`
and when a run starts, without stopping anything; what the person accepts is only counted.

Lowered: F67 and F70 are what the profile's survey sees in a real tree (`test_lictor_survey.py`)
and the start contract's judgment (`test_blind_spots.py`); what a run keeps of them when it starts
is `tests/integration/test_graph_unexecuted.py`.
"""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from lictor.cli import app
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import Agent, events_of, git, require, run_lictor, shell


def _doctor(root: Path) -> tuple[int, str]:
    result = CliRunner().invoke(app, ["doctor", "--cwd", str(root)])
    return result.exit_code, result.output


def _commit(root: Path, message: str) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)


@pytest.mark.mechanism("start/prerequisites")
def test_f66_a_project_without_the_acceptances_plugin_stops_before_the_driver(
    make_project: ProjectFactory,
) -> None:
    root = make_project()
    removed = shell(["uv", "remove", "-q", "--dev", "--offline", "--no-sync", "pytest-bdd"], root)
    if removed.returncode != 0:  # a pruned cache, as the CI's, lacks the metadata to re-resolve
        removed = shell(["uv", "remove", "-q", "--dev", "--no-sync", "pytest-bdd"], root)
    require(removed.returncode == 0, f"uv remove pytest-bdd falló: {removed.stderr}")
    require("pytest-bdd" not in (root / "pyproject.toml").read_text(), "pytest-bdd sigue ahí")
    _commit(root, "chore: sin pytest-bdd")

    code, output = _doctor(root)

    assert code == 10
    assert "✗ Dependencias de la verificación" in output
    assert "pytest_bdd.plugin" in output
    assert "uv add --dev pytest-bdd" in output

    agent = Agent()
    outcome = run_lictor(root, agent)

    assert outcome.exit_code == 10
    assert agent.calls == []
    assert events_of(root, "agent.started") == []
    (finished,) = events_of(root, "run.finished")
    assert "pytest_bdd.plugin" in finished["data"]["reason"]
