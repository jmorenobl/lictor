"""S55, amendment of ADR-0016: a value a Given fixes that no code receives is named.

The Given fixes the importe of IVA general, and the When calls `iva.general(100)` whatever it is:
100 is also what the scenario says, so the test passes with an implementation that ignores the
importe, and every check is green. Over the stubs at a no-op, with every call of the driver's to
the interface traced (the stubs among them), changing the Given's 100 changes no call: the report
names it. The other two scenarios pass the importe to the code, and nothing is said of them. The
driver is sealed either way: what the code reads from elsewhere would look the same.

0.38.3 (encina, 64 values and none judged): the measure denies nothing the trace can't tell, and
a test whose control carried an opaque object isn't run again. The five shapes found, and a value
ignored with nothing opaque, run here with the profile's plugins under the project's own
pytest-bdd, with no run of Lictor's.
"""

import json
import os
from pathlib import Path

import pytest

from lictor.adapters.config import loader
from lictor.adapters.readers.junit import JUnitReader
from lictor.domain.given_effect import GivenFacts, given_facts, given_targets
from lictor.domain.model import AgentTask, StepValue, TestCaseResult
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    DRIVER,
    DRIVER_PATH,
    MODULE_PATH,
    STUB,
    UNIT_TEST,
    Agent,
    Outcome,
    events_of,
    false_greens,
    require,
    run_lictor,
    shell,
    write,
)

_IGNORES_THE_IMPORTE = DRIVER.replace(
    "return lambda: iva.general(importe)", "return lambda: iva.general(100)"
)


def _driver(task: AgentTask, _attempt: int) -> None:
    write(task.cwd, MODULE_PATH, STUB)
    write(task.cwd, DRIVER_PATH, _IGNORES_THE_IMPORTE)
    write(task.cwd, "tests/unit/test_smoke.py", UNIT_TEST)


@pytest.mark.mechanism("oracle/given-effect", pr=True)
def test_a_given_value_no_code_receives_is_named_in_the_report(
    make_project: ProjectFactory,
) -> None:
    assert _IGNORES_THE_IMPORTE != DRIVER
    root = make_project()
    agent = Agent(driver=_driver)

    outcome = run_lictor(root, agent)

    assert outcome == Outcome(0), agent.calls
    [measured] = events_of(root, "driver.measured")
    given = measured["data"]["given"]
    assert given["IVA-001"]["unused"] == [["una factura con importe 100", "importe", "100"]]
    assert given["IVA-002"]["unused"] == []
    assert given["IVA-003"]["unused"] == []
    report = (root / ".lictor" / "report.md").read_text(encoding="utf-8")
    section = report.split("## Datos de un Dado que no llegan al código")[1].split("\n## ")[0]
    assert "- **IVA-001**: el Dado «una factura con importe 100» fija `importe`" in section
    assert "IVA-002" not in section
    assert false_greens(root) == []


_FEATURE = """# language: es
Característica: lo que fija un Dado
  Escenario: con ruta
    Dado el plazo "10"
    Cuando se crea y se guarda en un fichero
    Entonces hay "1"
  Escenario: sin ruta
    Dado el plazo "10"
    Cuando se crea
    Entonces hay "1"
  Escenario: ignorado con ruta
    Dado el plazo "10"
    Cuando solo se guarda en un fichero
    Entonces hay "1"
  Escenario: ignorado sin ruta
    Dado el plazo "10"
    Cuando se crea con otro plazo
    Entonces hay "1"
  Escenario: correo unico
    Dado la persona "ana@x.es"
    Cuando entra
    Entonces hay "1"
  Escenario: se rompe el Cuando
    Dado la cuenta "ana@x.es"
    Cuando entra quien el paso nombra
    Entonces hay "1"
"""

_CODE = """def crear(plazo): return None
def guardar(fichero): return None
def entrar(correo): return None
def leer(clave): return None
"""

_STEPS = """import secrets

import calc
import pytest
from pytest_bdd import given, parsers, scenarios, then, when

scenarios("../../features/a.feature")


@pytest.fixture
def w():
    return {"gente": {}}


@given(parsers.parse('el plazo "{plazo:d}"'))
def _(w, plazo):
    w["plazo"] = plazo


@given(parsers.parse('la persona "{correo}"'))
def _(w, correo):
    w["gente"][correo] = f"{correo}+{secrets.token_hex(4)}"


@given(parsers.parse('la cuenta "{correo}"'))
def _(w, correo):
    w["gente"][correo] = correo


@when("se crea y se guarda en un fichero")
def _(w, tmp_path):
    calc.crear(w["plazo"])
    calc.guardar(tmp_path / "s.json")


@when("se crea")
def _(w):
    calc.crear(w["plazo"])


@when("se crea con otro plazo")
def _(w):
    calc.crear(7)


@when("solo se guarda en un fichero")
def _(tmp_path):
    calc.guardar(tmp_path / "s.json")


@when("entra")
def _(w):
    calc.entrar(next(iter(w["gente"].values())))


@when("entra quien el paso nombra")
def _(w):
    calc.leer(w["gente"]["ana@x.es"])


@then(parsers.parse('hay "{n:d}"'))
def _(n):
    assert calc.leer("k") == n
"""


def _weigh(python: Path, root: Path, name: str, **told: object) -> dict[str, TestCaseResult]:
    """One run of the acceptance of `root` with both impostors, told as the red check tells them."""
    impostor = {
        "mode": "control",
        "writable": [str(root / "src")],
        "driver": [str(root / "tests" / "acceptance")],
        "steps": ["when", "then"],
        "stubs": {},
        "trace": True,
        "root": str(root),
    }
    report = root / f"{name}.xml"
    variables = {
        "PATH": os.environ["PATH"],
        "PYTHONPATH": f"{loader.DEFAULT_PROFILES_DIR / 'python_uv'}:{root / 'src'}",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "LICTOR_IMPOSTOR": json.dumps(impostor),
        "LICTOR_GHERKIN": json.dumps({"given": True, **told}),
    }
    plugins = ("pytest_bdd.plugin", "lictor_outcome", "lictor_impostor", "lictor_gherkin")
    command = [str(python), "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    for plugin in plugins:
        command += ["-p", plugin]
    told_env = [f"{key}={value}" for key, value in variables.items()]
    ran = shell(["env", "-i", *told_env, *command, "tests", f"--junitxml={report}"], root)
    require(report.is_file(), ran.stdout + ran.stderr)
    return {case.name: case for case in JUnitReader().read(report).cases}


@pytest.mark.mechanism("oracle/given-effect")
def test_a_given_is_denied_only_where_the_trace_can_tell(
    make_project: ProjectFactory, tmp_path: Path
) -> None:
    python = make_project() / ".venv" / "bin" / "python"
    root = tmp_path / "caso"
    write(root, "pyproject.toml", "[tool.pytest.ini_options]\n")
    write(root, "features/a.feature", _FEATURE)
    write(root, "src/calc/__init__.py", _CODE)
    write(root, "tests/acceptance/test_a.py", _STEPS)

    control = _weigh(python, root, "control", mode="control")
    again = _weigh(python, root, "control-bis", mode="control")
    changed = _weigh(python, root, "mas-0", mode="mas", given_target=0)

    assert sorted(given_targets(control)) == [
        "test_correo_unico",
        "test_ignorado_sin_ruta",
        "test_se_rompe_el_cuando",
        "test_sin_ruta",
    ]  # the two that pass a `Path` to the code aren't run again
    judged = {
        name: given_facts(case, {0: again[name]}, {0: changed[name]})
        for name, case in control.items()
    }
    unjudged = GivenFacts(values=1, unjudged=1)
    assert judged == {
        "test_con_ruta": unjudged,
        "test_sin_ruta": GivenFacts(values=1),
        "test_ignorado_con_ruta": unjudged,
        "test_ignorado_sin_ruta": GivenFacts(1, (StepValue('el plazo "10"', "plazo", "10"),)),
        "test_correo_unico": unjudged,
        "test_se_rompe_el_cuando": unjudged,
    }
    # Each for its own reason: the change was made, and only the last one's broke its When.
    assert all(case.given.altered for case in changed.values())
    broken = {name for name, case in changed.items() if case.failed_step == "when"}
    assert broken == {"test_se_rompe_el_cuando"}
    # Nothing of that one changes by itself: only its cut trace keeps it from being denied.
    cut = "test_se_rompe_el_cuando"
    assert control[cut].interface_trace == again[cut].interface_trace
    assert len(changed[cut].interface_trace) < len(again[cut].interface_trace)
