"""`python-uv`'s `suite` (0.36.0): it runs only in `lictor check`, and a run judges as before.

`suite` names every test and loads every helper, so whatever asks «which control runs this?»
must ask only of the controls that ran: in a run, never of a `check` control. These cases run
with the whole configuration of `lictor init`, where `suite` is on.
"""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from lictor.application.ports import AgentTask
from lictor.cli import app
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    DRIVER,
    DRIVER_PATH,
    GOOD_3,
    MODULE_PATH,
    Agent,
    Outcome,
    all_controls,
    events_of,
    git,
    good_impl,
    run_lictor,
    write,
)

CI = (
    "name: ci\non: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n"
    "      - run: uv run pytest tests/integration\n"
)
INTEGRATION = "import iva\n\n\ndef test_integra() -> None:\n    assert iva is not None\n"
SLOW_TEST = "import pytest\n\n\n@pytest.mark.lento\ndef test_lento() -> None:\n    assert True\n"
# A sealed driver that uses what the next pytest removes: the acceptance tolerates it.
WARNING_DRIVER = DRIVER.replace(
    "def total_es(calculo, esperado):\n",
    "def total_es(calculo, esperado):\n"
    "    import warnings\n    import pytest\n"
    "    major = int(pytest.__version__.split('.')[0])\n"
    "    warnings.warn(getattr(pytest, f'PytestRemovedIn{major + 1}Warning')('obsoleto'))\n",
)


def _cli(root: Path, *args: str) -> tuple[int, str]:
    result = CliRunner().invoke(app, [args[0], "--cwd", str(root), *args[1:]])
    return result.exit_code, result.output


def _commit(root: Path, message: str) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)


@all_controls
@pytest.mark.mechanism("doctor/checks")
def test_doctor_tells_the_tests_only_the_ci_and_check_run_and_warns_of_nothing_new(
    make_project: ProjectFactory,
) -> None:
    """S58: the tests the CI runs and a run doesn't stay the CI's line, never a blind spot."""
    root = make_project()
    write(root, "tests/integration/test_integra.py", INTEGRATION)
    write(root, ".github/workflows/ci.yml", CI)
    _commit(root, "test: integracion y ci")

    code, output = _cli(root, "doctor")

    assert code == 0, output
    assert (
        "✓ Tests de la CI: Tests que solo ejecutan la CI y `lictor check`: "
        "tests/integration/test_integra.py, 1 tests, con `uv run pytest tests/integration`"
    ) in output
    assert "solo ejecuta `lictor check`" not in output
    assert "✓ Lo que los controles no ven" in output
    assert "✓ Momento de los controles: suite solo corre en `lictor check`" in output


def _deselected_by_a_mark(task: AgentTask, scenario_id: str, _attempt: int = 1) -> None:
    good_impl(task, scenario_id)
    write(task.cwd, "tests/unit/test_lento.py", SLOW_TEST)


@all_controls
@pytest.mark.mechanism("controls/unexecuted")
def test_a_run_tells_a_test_its_controls_named_and_never_ran(make_project: ProjectFactory) -> None:
    """H2: `unit` deselects it by a mark; `suite` would run it, but not in a run."""
    root = make_project()
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    write(root, "pyproject.toml", pyproject + 'addopts = "-m \'not lento\'"\nmarkers = ["lento"]\n')
    _commit(root, "chore: deselecciona lento")

    outcome = run_lictor(root, Agent(impl=_deselected_by_a_mark))

    assert outcome == Outcome(0)
    (found,) = [event["data"] for event in events_of(root, "run.unexecuted")]
    assert {"path": "tests/unit/test_lento.py", "kind": "sin_ejecutar"} in found["files"]


@all_controls
@pytest.mark.mechanism("check/suite", pr=True)
def test_suite_runs_the_drivers_tests_with_the_projects_filters_as_the_acceptance(
    make_project: ProjectFactory,
) -> None:
    """What the run accepted, `check` doesn't fail: the driver's tests are told by path."""
    root = make_project()
    write(root, MODULE_PATH, GOOD_3)
    write(root, DRIVER_PATH, WARNING_DRIVER)
    _commit(root, "feat: hecho a mano")

    acceptance = _cli(root, "check", "--control", "acceptance")
    suite = _cli(root, "check", "--control", "suite")

    assert acceptance[0] == 0, acceptance[1]
    assert suite[0] == 0, suite[1]
    assert "✓ suite (solo en check)" in suite[1]


@all_controls
@pytest.mark.mechanism("check/suite")
def test_check_base_tells_what_it_ran_and_names_what_it_didnt(make_project: ProjectFactory) -> None:
    """A whole `check --base` ran `suite`: what a run leaves to `check` isn't a blind spot of
    `check`; narrowed to `lint`, it says which test commands it left out."""
    root = make_project()
    write(root, MODULE_PATH, GOOD_3)
    write(root, DRIVER_PATH, DRIVER)
    _commit(root, "feat: hecho a mano")
    base = git(root, "rev-parse", "HEAD").strip()
    write(root, "tests/integration/test_integra.py", INTEGRATION)
    write(root, "tests/unit/test_ok2.py", "def test_ok2() -> None:\n    assert True\n")
    _commit(root, "test: integracion")

    whole = _cli(root, "check", "--base", base)
    narrowed = _cli(root, "check", "--base", base, "--control", "lint")

    assert whole[0] == 0, whole[1]
    assert "✓ suite (solo en check)" in whole[1]
    assert "test_integra.py" not in whole[1]
    assert "test_ok2.py" not in whole[1]
    assert narrowed[0] == 0, narrowed[1]
    assert "Esta verificación no ejecutó unit y suite" in narrowed[1]
