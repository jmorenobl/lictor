"""0.39.0 (ADR-0031): a test that reaches the product only through a service goes to a person.

The code already meets the three scenarios, and their tests call none of it from their steps: they
ask an HTTP server of the clone that Lictor starts. IVA-001 compares its total; IVA-002 compares
nothing, and IVA-003 says what the total isn't. Lictor can't tell these two apart, and only a
terminal asserts either. The three name the entry point that service carries, which runs outside.
"""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from lictor import cli
from lictor.cli import app
from lictor.domain.model import AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    DRIVER_PATH,
    GOOD_1,
    MODULE_PATH,
    SERVICE_PYTHON,
    Agent,
    Outcome,
    events_of,
    git,
    green_ids,
    run_lictor,
    write,
)

FEATURE = """# language: es
Característica: IVA por HTTP

  @IVA-001
  Escenario: el total
    Cuando pido el IVA de 100
    Entonces el total es "121"

  @IVA-002
  Escenario: un test vacío
    Cuando pido el IVA de 100
    Entonces hay un total de "121"

  @IVA-003
  Escenario: una negación
    Cuando pido el IVA de 100
    Entonces el total no es "999"
"""
DRIVER = '''"""Los escenarios del IVA, por el servicio."""

import os
import urllib.request

from pytest_bdd import parsers, scenarios, then, when

scenarios("../../features/iva.feature")


@when(parsers.parse("pido el IVA de {importe:d}"), target_fixture="total")
def pido(importe):
    puerto = os.environ["LICTOR_SERVICE_API_PORT_HTTP"]
    with urllib.request.urlopen(f"http://127.0.0.1:{puerto}/{importe}", timeout=10) as dado:
        return dado.read().decode()


@then(parsers.parse('el total es "{esperado}"'))
def es(total, esperado):
    assert total == esperado


@then(parsers.parse('hay un total de "{esperado}"'))
def hay(total, esperado):
    assert total and esperado


@then(parsers.parse('el total no es "{ajeno}"'))
def no_es(total, ajeno):
    assert total != ajeno
'''
SERVER = '''"""El IVA por HTTP, con el código del clon."""

import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, "src")
import iva


class Pide(BaseHTTPRequestHandler):
    def do_GET(self):
        importe = self.path.strip("/")
        self.send_response(200)
        self.end_headers()
        self.wfile.write(str(round(iva.general(int(importe)))).encode() if importe else b"ok")

    def log_message(self, *args):
        pass


HTTPServer(("127.0.0.1", int(sys.argv[1])), Pide).serve_forever()
'''
READY = """import sys
import urllib.request

urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/", timeout=2).close()
"""
OUTSIDE = "interface_final:fuera_del_proceso"
OTHER_VALUE = "interface_final:pasa_con_otro_valor"


def _by_http(make_project: ProjectFactory) -> Path:
    """demo-iva whose code already meets its scenarios, served over HTTP, with `lictor.json`
    allowing an assertion without a terminal."""
    root = make_project()
    write(root, "features/iva.feature", FEATURE)
    write(root, MODULE_PATH, GOOD_1)
    write(root, "scripts/api.py", SERVER)
    write(root, "scripts/lista.py", READY)
    path = root / "lictor.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["services"] = [
        {
            "id": "api",
            "start": f"{SERVICE_PYTHON} scripts/api.py {{port.http}}",
            "ready": f"{SERVICE_PYTHON} scripts/lista.py {{port.http}}",
            "ports": ["http"],
            "stateless": True,
        }
    ]
    config["acceptance"] = {**config.get("acceptance", {}), "needs": ["api"]}
    config["entry_points"] = [
        {"id": "servida", "form": "http", "needs": ["api"], "named_by": ["pido el IVA"]}
    ]
    config["assertion"] = {"unattended": True}
    path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "feat: el IVA por HTTP")
    return root


def _write_driver(task: AgentTask, _attempt: int = 1) -> None:
    write(task.cwd, DRIVER_PATH, DRIVER)


@pytest.mark.mechanism("oracle/out-of-process", pr=True)
def test_a_run_seals_and_a_person_decides_what_its_tests_do_out_of_the_steps(
    make_project: ProjectFactory,
) -> None:
    """One driver, no retry: the run pauses with 11. The option asserts the test that compares
    and leaves the other two, though the commit allows it."""
    root = _by_http(make_project)
    agent = Agent(driver=_write_driver)

    assert run_lictor(root, agent) == Outcome(11)

    assert agent.calls == ["driver"]
    [stopped] = [e["data"] for e in events_of(root, "run.stopped")]
    assert stopped["waiting"] == ["IVA-001", "IVA-002", "IVA-003"]
    [told] = (root / ".lictor" / "runs").rglob("to_assert.txt")
    notes = told.read_text(encoding="utf-8")
    assert "y con otro valor en lugar de «121» falla por una aserción de su Entonces" in notes
    assert "Con otro valor en lugar de «999» sigue pasando" in notes
    assert notes.count("Su escenario nombra `servida`, que corre fuera del proceso.") == 3
    assert notes.count("(el servicio `api`)") == 3
    assert green_ids(root) == []

    everything = cli._Assertion(("IVA-001", "IVA-002", "IVA-003"), no_assert=False, yes=True)
    assert run_lictor(root, agent, assertion=everything) == Outcome(10)

    assert green_ids(root) == ["IVA-001"]
    [asserted] = [e["data"] for e in events_of(root, "scenario.asserted")]
    assert (asserted["kind"], asserted["via"]) == (OUTSIDE, "unattended")
    assert asserted["entry_point"] == ["servida"]
    [decided] = [e["data"] for e in events_of(root, "assertion.decided")]
    assert decided["declined"] == ["IVA-002", "IVA-003"]
    report = (root / ".lictor" / "report.md").read_text(encoding="utf-8")
    assert "llame al código desde sus pasos**: 1 (IVA-001); de ellos" in report
    unproved = report.split("## Verdes que no prueban la interfaz que nombran")[1].split("\n## ")[0]
    assert "IVA-" not in unproved, "an asserted green is only told as asserted"


@pytest.mark.mechanism("oracle/out-of-process")
def test_register_asks_with_what_it_saw_and_records_an_assertion(
    make_project: ProjectFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _by_http(make_project)
    write(root, DRIVER_PATH, DRIVER)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "test: aceptación escrita a mano")
    head = git(root, "rev-parse", "HEAD")
    command = ["register", "--cwd", str(root)]

    refused = CliRunner().invoke(app, [*command, "IVA-002,IVA-003", "--yes"])

    assert refused.exit_code == 10, refused.output
    assert "IVA-002 no se afirma sin terminal" in refused.stderr
    assert "IVA-003 no se afirma sin terminal" in refused.stderr
    assert git(root, "rev-parse", "HEAD") == head

    monkeypatch.setattr(cli, "_asked_at_terminal", lambda: True)
    done = CliRunner().invoke(app, [*command, "IVA-001,IVA-002"])

    assert done.exit_code == 0, done.output
    assert "su test abre conexiones o lanza procesos (se conectó a 127.0.0.1:" in done.stdout
    assert "cumple IVA-001 por `servida` y su test" in done.stdout
    assert "- Con otro valor en lugar de alguno de los de su escenario" in done.stdout
    message = git(root, "log", "-1", "--format=%B")
    assert "Lictor-Asserted-Via: terminal" in message
    assert "Lictor-Proof" not in message
    assert message.count("; afirmado por `servida`; ") == 2
    kinds = {e["scenarioid"]: e["data"]["kind"] for e in events_of(root, "scenario.asserted")}
    assert kinds == {"IVA-001": OUTSIDE, "IVA-002": OTHER_VALUE}
