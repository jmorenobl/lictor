"""The entry points example does what its README says, in a whole run (0.39.0, C7, ADR-0029).

`examples/puntos-de-entrada/` runs as a person would run it: its own `lictor.json`, the profile's
real environment and plugins, and a scripted agent. Its first driver calls the function under the
command instead of the command, as a real one did. What each part of the mechanism decides has its
unit tests; here they are seen together, and the report says them all:

- the driver beneath its point is rejected as `entry_point`, and its repair enters and is sealed;
- a Then that reads what the command printed entered before, in its When;
- the step the red doesn't reach, `GET /lista`, is observed at the run's end.
"""

import json
import shutil
from pathlib import Path

import pytest

from lictor.adapters.config import loader
from lictor.domain.model import AgentTask
from tests.integration.repro.harness import (
    Agent,
    Outcome,
    case_profiles,
    events_of,
    git,
    green_ids,
    isolated_env,
    run_lictor,
    write,
)

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "puntos-de-entrada"
DRIVER_PATH = "tests/acceptance/test_lista.py"
LISTA_PATH = "src/compra/lista.py"

DRIVER = '''"""Los escenarios de la lista de la compra."""

import pytest
from miniweb import Cliente, Respuesta
from pytest_bdd import given, parsers, scenario, then, when

from compra.cli import main
from compra.web import crear_app

FEATURE = "../../features/lista.feature"


@scenario(FEATURE, "Anotar un producto")
def test_com_001() -> None:
    """COM-001."""


@scenario(FEATURE, "Consultar lo anotado")
def test_com_002() -> None:
    """COM-002."""


@given("que la lista está vacía")
def lista_vacia(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)


@when(
    parsers.re(r'ejecuto la orden compra "anotar (?P<producto>\\w+) (?P<cantidad>\\d+)"'),
    target_fixture="impreso",
)
def ejecuto(producto: str, cantidad: str, capsys: pytest.CaptureFixture[str]) -> str:
    main(["anotar", producto, cantidad])
    return capsys.readouterr().out


@then(parsers.re(r'la orden compra responde "(?P<texto>[^"]+)"'))
def responde(impreso: str, texto: str) -> None:
    assert impreso.strip() == texto


@when("pido GET /lista", target_fixture="respuesta")
def pido() -> Respuesta:
    return Cliente(crear_app()).get("/lista")


@then(parsers.re(r'GET /lista responde "(?P<texto>[^"]+)"'))
def contesta(respuesta: Respuesta, texto: str) -> None:
    assert (respuesta.estado, respuesta.cuerpo) == (200, texto)
'''
# The same driver with the command left out: it calls the function that the command will call.
BENEATH = (
    DRIVER.replace("from compra.cli import main\n", "from compra.lista import anotar\n")
    .replace(
        '    main(["anotar", producto, cantidad])\n    return capsys.readouterr().out\n',
        "    return anotar(producto, int(cantidad))\n",
    )
    .replace(", capsys: pytest.CaptureFixture[str]) -> str", ") -> str")
    .replace("import pytest\n", "")
)
STUB = '''"""La lista de la compra."""


def anotar(producto: str, cantidad: int) -> str:
    """Anota un producto."""
    raise NotImplementedError
'''
LISTA = '''"""La lista de la compra, guardada en un fichero de la carpeta en la que se trabaja."""

from pathlib import Path

FICHERO = Path("compra.txt")


def anotar(producto: str, cantidad: int) -> str:
    """Anota un producto y dice lo que anotó."""
    with FICHERO.open("a", encoding="utf-8") as fichero:
        fichero.write(f"{producto}: {cantidad}\\n")
    return f"Anotado: {producto} ({cantidad})"
'''
LEER = '''

def leer() -> str:
    """Devuelve lo anotado, un producto por línea."""
    return FICHERO.read_text(encoding="utf-8").strip()
'''
CLI_WITH_ANOTAR = (
    (
        "from compra import VERSION\n",
        "from compra import VERSION\nfrom compra.lista import anotar\n",
    ),
    (
        '    print("Orden desconocida',
        '    if len(args) == 3 and args[0] == "anotar":\n'
        "        print(anotar(args[1], int(args[2])))\n"
        "        return 0\n"
        '    print("Orden desconocida',
    ),
)
WEB_WITH_LISTA = (
    ("from miniweb import App\n", "from miniweb import App\n\nfrom compra.lista import leer\n"),
    ('"ok")\n', '"ok")\n    app.get("/lista", leer)\n'),
)


def _driver(task: AgentTask, attempt: int) -> None:
    if attempt == 1:
        write(task.cwd, LISTA_PATH, STUB)
        write(task.cwd, DRIVER_PATH, BENEATH)
        return
    (task.cwd / LISTA_PATH).unlink()
    write(task.cwd, DRIVER_PATH, DRIVER)


def _changed(root: Path, path: str, changes: tuple[tuple[str, str], ...]) -> None:
    text = (root / path).read_text(encoding="utf-8")
    for old, new in changes:
        assert text.count(old) == 1, f"{path} ya no tiene: {old}"
        text = text.replace(old, new)
    write(root, path, text)


def _impl(task: AgentTask, scenario_id: str, _attempt: int) -> None:
    if scenario_id == "COM-001":
        write(task.cwd, LISTA_PATH, LISTA)
        _changed(task.cwd, "src/compra/cli.py", CLI_WITH_ANOTAR)
        return
    write(task.cwd, LISTA_PATH, LISTA + LEER)
    _changed(task.cwd, "src/compra/web.py", WEB_WITH_LISTA)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The example in a repository of its own, with the fake backend and the shared cache."""
    for name, value in isolated_env().items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    profiles = case_profiles((), tmp_path / "perfiles", downloads=False)
    monkeypatch.setattr(loader, "DEFAULT_PROFILES_DIR", profiles)
    root = tmp_path / "compra"
    skipped = shutil.ignore_patterns("__pycache__", ".*_cache", ".venv", ".lictor")
    shutil.copytree(EXAMPLE, root, ignore=skipped)
    config = json.loads((root / "lictor.json").read_text(encoding="utf-8"))
    write(root, "lictor.json", json.dumps(config | {"backend": {"kind": "fake"}}, indent=2))
    git(root, "init", "-q", "-b", "master")
    git(root, "config", "user.name", "Test User")
    git(root, "config", "user.email", "test@example.com")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "chore: proyecto inicial")
    return root


def _findings(root: Path, attempt: int) -> dict[str, list[str]]:
    """What the red saw of each step of each scenario, in one attempt of the driver."""
    entry = events_of(root, "driver.measured")[attempt - 1]["data"]["entry"]
    return {sid: [step["finding"] for step in told["steps"]] for sid, told in entry.items()}


def _section(root: Path, title: str) -> str:
    report = (root / ".lictor" / "report.md").read_text(encoding="utf-8")
    return report.split(f"## {title}\n", 1)[1].split("\n## ", 1)[0]


def test_a_run_of_the_example(project: Path) -> None:
    agent = Agent(driver=_driver, impl=_impl)

    outcome = run_lictor(project, agent)

    assert outcome == Outcome(0), agent.calls
    assert agent.calls == ["driver", "driver", "COM-001", "COM-002"]
    # The base goes through both points on HEAD, the library's too, before any call.
    [started] = events_of(project, "run.started")
    assert started["data"]["entry_points"]["seen"] == {"cli": "base", "web": "base"}

    # The first driver calls the function beneath the command: rejected, and told which call.
    [rejected] = events_of(project, "driver.rejected")
    assert {sid: s["kind"] for sid, s in rejected["data"]["scenarios"].items()} == {
        "COM-001": "entry_point",
        "COM-002": "entry_point",
    }
    assert _findings(project, 1) == {
        "COM-001": ["por_debajo", "por_debajo"],
        "COM-002": ["por_debajo", "por_debajo", "sin_observar", "sin_observar"],
    }
    repair = agent.prompts["driver"][1]
    assert (
        'el paso «Cuando ejecuto la orden compra "anotar pan 2"» (línea 10) nombra el punto de '
        "entrada `cli` y no entra por él" in repair
    )
    assert "es a `compra.cli:main`. Llámalo desde ese paso." in repair

    # Its repair enters, and a Then that reads what was printed entered before.
    assert _findings(project, 2) == {
        "COM-001": ["entra", "entra_antes"],
        "COM-002": ["entra", "entra_antes", "sin_observar", "sin_observar"],
    }
    assert len(events_of(project, "driver.sealed")) == 1
    assert green_ids(project) == ["COM-001", "COM-002"]

    # What the red didn't reach is observed once, over the finished code.
    [entries] = events_of(project, "run.entries")
    seen = entries["data"]
    assert seen["awaited"] == {"COM-002": [3, 4]}
    assert [step["finding"] for step in seen["scenarios"]["COM-002"]["steps"]] == [
        "entra",
        "entra_antes",
        "entra",
        "entra_antes",
    ]
    assert (seen["still_unobserved"], seen["below"], seen["problem"]) == ([], [], None)

    # The report says it all, with the very rows the README shows.
    told = _section(project, "Por dónde entra cada escenario")
    assert "2 escenarios nombran un punto de entrada: 2 entran por él." in told
    rows = [line for line in told.splitlines() if line.startswith("| COM-")]
    assert [row.split(" | ")[3] for row in rows[:2]] == ["entra", "entró antes, en la línea 10"]
    readme = (EXAMPLE / "README.md").read_text(encoding="utf-8")
    assert [line for line in readme.splitlines() if line.startswith("| COM-")] == rows[2:]
    assert [row.split(" | ")[-1] for row in rows] == ["en el rojo |"] * 4 + ["al final |"] * 2
    assert "- La base entra por `cli` y `web`." in _section(project, "Base de pruebas")
    assert "Ninguno" in _section(project, "Verdes que no prueban la interfaz que nombran")
