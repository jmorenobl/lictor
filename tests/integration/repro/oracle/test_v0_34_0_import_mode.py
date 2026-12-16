"""0.34.0 (F11 of the design's review): the python-uv oracle with `--import-mode=importlib`.

`doctor` recommends that mode when two folders of tests would give one module name, so it has to
hold under it: the red check reads each test's outcome (`lictor_outcome`), the stubs' impostors
and the interface's alter the code from the scenario's steps, and `lictor_module_names` stays
silent, with a unit test called like the driver's file. Then `doctor` reads the mode from the
root's configuration: silent with `importlib`, and with the default mode it names both folders
in a warning that doesn't change its exit code.
"""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from lictor.cli import app
from lictor.domain.model import AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    DRIVER,
    DRIVER_PATH,
    GOOD_2,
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
    write,
)

PYTEST_SECTION = "[tool.pytest.ini_options]\n"
IMPORTLIB = 'addopts = "--import-mode=importlib"\n'
# The unit test is called as the driver's file: with pytest's default mode both are `test_iva`.
UNIT_PATH = "tests/unit/test_iva.py"
MODULE_NAMES = "⚠ Nombres de módulo de los tests:"


def _driver_and_a_unit_test_of_one_name(task: AgentTask, _attempt: int) -> None:
    write(task.cwd, DRIVER_PATH, DRIVER)
    write(task.cwd, UNIT_PATH, UNIT_TEST)


def _set_import_mode(root: Path, options: str) -> None:
    pyproject = root / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    require(PYTEST_SECTION in text, "pyproject.toml debía tener [tool.pytest.ini_options]")
    head, _, rest = text.partition(PYTEST_SECTION)
    kept = "".join(line for line in rest.splitlines(keepends=True) if "addopts" not in line)
    pyproject.write_text(f"{head}{PYTEST_SECTION}{options}{kept}", encoding="utf-8")
    git(root, "commit", "-q", "-am", "chore: modo de importación de pytest")


def _doctor(root: Path) -> str:
    result = CliRunner().invoke(app, ["doctor", "--cwd", str(root)])
    require(result.exit_code == 0, f"doctor debía pasar:\n{result.output}")
    return result.output


@pytest.mark.mechanism("oracle/import-mode", pr=True)
def test_the_oracle_holds_with_importlib_and_doctor_reads_the_mode(
    make_project: ProjectFactory,
) -> None:
    root = make_project(config_changes={"controls": [{"id": "unit", "mode": "block"}]})
    write(
        root,
        "src/iva/__init__.py",
        GOOD_2.replace("return importe < 0", "raise NotImplementedError"),
    )
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "feat: IVA general y reducido, antes de Lictor")
    _set_import_mode(root, IMPORTLIB)
    agent = Agent(driver=_driver_and_a_unit_test_of_one_name)

    outcome = run_lictor(root, agent)

    assert outcome == Outcome(0), agent.calls
    assert agent.calls == ["driver", "IVA-003"]
    assert events_of(root, "driver.rejected") == []
    [measured] = events_of(root, "driver.measured")
    data = measured["data"]
    assert data["red"]["IVA-003"]["caught"] == "sin_implementar"
    assert data["stubs"]["IVA-003"]["verdict"] == "aceptado"
    assert {sid: data["interface"][sid]["outcome"] for sid in ("IVA-001", "IVA-002")} == {
        "IVA-001": "probado",
        "IVA-002": "probado",
    }
    assert set(green_ids(root)) == {"IVA-001", "IVA-002", "IVA-003"}
    assert false_greens(root) == []
    # The project's own `pytest` collects both files of one name; the default mode stops at them.
    assert shell(["uv", "run", "pytest", "-q", "-p", "no:cacheprovider"], root).returncode == 0
    default = shell(
        ["uv", "run", "pytest", "-q", "-p", "no:cacheprovider", "--import-mode=prepend"], root
    )
    assert "import file mismatch" in default.stdout

    assert MODULE_NAMES not in _doctor(root)
    # No two files of one name are left, so only the warning tells: it doesn't stop `doctor`.
    git(root, "mv", UNIT_PATH, "tests/unit/test_iva_unitario.py")
    _set_import_mode(root, "")
    warned = [line for line in _doctor(root).splitlines() if line.startswith(MODULE_NAMES)]
    assert len(warned) == 1
    assert "`tests/acceptance` y `tests/unit`" in warned[0]
    assert "--import-mode=importlib" in warned[0]
