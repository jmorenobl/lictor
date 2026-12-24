"""0.39.0 (ADR-0031): a service the person brings up, which Lictor only asks whether it answers.

The test starts an HTTP server outside Lictor, as a person would. The project declares it
`external`, and a service of Lictor's that calls it as it starts; a control and the acceptance need
both.
"""

import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from typer.testing import CliRunner

from lictor.cli import app
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    SERVICE_PYTHON,
    SERVICE_SCRIPT,
    Agent,
    Outcome,
    events_of,
    false_greens,
    git,
    green_ids,
    port_answers,
    require,
    run_lictor,
    service_instances,
    with_service,
    write,
)

PORT = "FUERA_PUERTO"
# Lictor's own service can't start without the one from outside: the order is seen in its log.
CHAINED = f'''"""Pregunta al servicio de fuera y, si contesta, arranca el propio."""

import os
import runpy
import urllib.request

urllib.request.urlopen(f"http://127.0.0.1:{{os.environ['{PORT}']}}/", timeout=2).close()
runpy.run_path("scripts/servicio.py", run_name="__main__")
'''
READY = f'''"""Sale con 0 si el servicio de fuera contesta."""

import os
import urllib.request

urllib.request.urlopen(f"http://127.0.0.1:{{os.environ['{PORT}']}}/", timeout=2).close()
'''


def _with_outside(root: Path, stopped: Path) -> None:
    """`with_service`'s project, whose service calls one from outside that Lictor only asks."""
    with_service(root, stopped)
    write(root, "scripts/encadenado.py", CHAINED)
    write(root, "scripts/fuera_lista.py", READY)
    path = root / "lictor.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["services"][0]["start"] = f"{SERVICE_PYTHON} scripts/encadenado.py {{port.http}}"
    config["services"].append(
        {
            "id": "fuera",
            "external": True,
            "ready": f"{SERVICE_PYTHON} scripts/fuera_lista.py",
            "env": [PORT],
            "ready_timeout_s": 3,
        }
    )
    config.setdefault("verification", {}).setdefault("inherit", []).append(PORT)
    config["acceptance"]["needs"] = ["api", "fuera"]
    config["controls"][-1]["needs"] = ["api", "fuera"]
    path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "chore: un servicio de fuera")


@contextmanager
def _outside(script: Path, port: int) -> Iterator[subprocess.Popen[bytes]]:
    """The person's server, up while the block lasts."""
    server = subprocess.Popen(
        [sys.executable, "-I", "-B", str(script), str(port)], stdout=subprocess.DEVNULL
    )
    try:
        for _ in range(100):
            if port_answers(port):
                break
            time.sleep(0.1)
        require(port_answers(port), "el servidor de fuera no arrancó")
        yield server
    finally:
        server.kill()
        server.wait()


@pytest.mark.mechanism("verification-env/external-service", pr=True)
def test_a_service_from_outside_is_asked_and_never_started(
    make_project: ProjectFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_project()
    stopped = tmp_path / "parados"
    _with_outside(root, stopped)
    script = tmp_path / "fuera.py"
    script.write_text(SERVICE_SCRIPT, encoding="utf-8")
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    monkeypatch.setitem(os.environ, PORT, str(port))
    agent = Agent()

    # Down: the machine's, before any call, and Lictor's own service doesn't start either.
    assert run_lictor(root, agent) == Outcome(40)
    assert agent.calls == []
    assert service_instances(root) == []
    checked = CliRunner().invoke(app, ["check", "--cwd", str(root), "--control", "servicio"])
    assert checked.exit_code == 40, checked.output
    assert "No se pudo juzgar servicio: el servicio de fuera 'fuera' no responde" in checked.stderr

    with _outside(script, port) as server:
        assert run_lictor(root, agent) == Outcome(0)
        assert server.poll() is None, "Lictor never stops what it didn't start"

    assert green_ids(root) == ["IVA-001", "IVA-002", "IVA-003"]
    assert service_instances(root), "its own did start, once the other answered"
    finished = [e["data"] for e in events_of(root, "verify.finished")]
    assert finished
    for data in finished:
        assert data["external"] == ["fuera"]
        used = data["services"]["fuera"]
        assert used["probes"] == 4, "before and after each of the two commands"
        assert "starts" not in used
    greens = [e["data"] for e in events_of(root, "scenario.green")]
    assert [green["external"] for green in greens] == [["fuera"]] * len(greens)
    assert false_greens(root) == []
