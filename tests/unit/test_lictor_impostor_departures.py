"""What the impostor hears a test's steps open or launch (ADR-0031), in real pytest processes.

Each test of the driver leaves in one way, against a server of the standard library the module
starts from a thread; `LEFT` says what the control must report of it, by step.
"""

import json
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from lictor.adapters.config.profiles.python_uv import lictor_impostor
from lictor.adapters.config.profiles.python_uv.lictor_impostor import CONTROL, MORE, _Impostor
from lictor.adapters.readers.junit import JUnitReader
from lictor.domain.departures import Departure, parse_departures
from lictor.domain.model import TestCaseResult
from lictor.domain.reports import JUnitReport
from tests.unit.test_lictor_impostor import _pytest, _told

DRIVER = """
import asyncio
import http.server
import os
import platform
import socket
import subprocess
import sys
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import lictor_impostor as plugin

SERVIDOR = http.server.ThreadingHTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
SERVIDOR.RequestHandlerClass.log_message = lambda *args: None
threading.Thread(target=SERVIDOR.serve_forever, daemon=True).start()
PUERTO = SERVIDOR.server_address[1]


@contextmanager
def paso(kind):
    plugin.pytest_bdd_before_step(SimpleNamespace(type=kind))
    yield
    plugin.pytest_bdd_after_step()


@pytest.fixture
def conectado():
    socket.create_connection(("127.0.0.1", PUERTO)).close()


def test_urllib():
    with paso("when"):
        urllib.request.urlopen(f"http://127.0.0.1:{PUERTO}/").read()


def test_conexion_en_el_entonces():
    with paso("then"):
        socket.create_connection(("127.0.0.1", PUERTO)).close()


def test_asyncio():
    async def abre():
        _, escribe = await asyncio.open_connection("127.0.0.1", PUERTO)
        escribe.close()

    with paso("when"):
        asyncio.run(abre())


def test_subproceso():
    with paso("when"):
        subprocess.run([sys.executable, "-c", "pass", "--clave=secreta"], check=True)


def test_shell():
    with paso("when"):
        os.system("true --clave=secreta")
        subprocess.run("true --clave=secreta", shell=True, check=True)


def test_uname():
    plataforma = platform.uname()
    with paso("when"):
        subprocess.run(["uname", "-p"], check=True)


def test_socket_local(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    escucha = socket.socket(socket.AF_UNIX)
    escucha.bind("x.sock")
    escucha.listen()
    with paso("when"):
        socket.socket(socket.AF_UNIX).connect("x.sock")


def test_repetida_y_de_mas():
    with paso("then"):
        for _ in range(3):
            socket.create_connection(("127.0.0.1", PUERTO)).close()
        for puerto in range(1, 9):
            socket.socket().connect_ex(("127.0.0.1", puerto))


def test_fuera_de_un_paso():
    socket.create_connection(("127.0.0.1", PUERTO)).close()
    with paso("when"):
        pass
    socket.create_connection(("127.0.0.1", PUERTO)).close()


def test_fixture(request):
    with paso("when"):
        request.getfixturevalue("conectado")


def test_en_un_dado():
    with paso("given"):
        socket.create_connection(("127.0.0.1", PUERTO)).close()
    with paso("when"):
        pass


def test_otro_hilo():
    # Each step waits for its own: with the server's queue full a connection takes a second, and
    # a thread left to beat could spend a whole step on the one it opened before it.
    def abre():
        socket.create_connection(("127.0.0.1", PUERTO)).close()

    with ThreadPoolExecutor(1) as hilo:
        hilo.submit(abre).result()
        with paso("given"):
            hilo.submit(abre).result()
        with paso("when"):
            hilo.submit(abre).result()
        hilo.submit(abre).result()


def test_nada():
    with paso("when"):
        open(__file__).close()
"""

SERVER = "127.0.0.1:PUERTO"
LEFT: dict[str, list[tuple[str, str, str]]] = {
    "test_urllib": [("when", "connect", SERVER)],
    "test_conexion_en_el_entonces": [("then", "connect", SERVER)],
    "test_asyncio": [("when", "connect", SERVER)],
    "test_subproceso": [("when", "launch", Path(sys.executable).name)],
    "test_shell": [("when", "launch", "sh")],
    "test_uname": [("when", "launch", "uname")],
    "test_socket_local": [("when", "connect", "x.sock")],
    "test_repetida_y_de_mas": [
        ("then", "connect", SERVER),
        *(("then", "connect", f"127.0.0.1:{port}") for port in range(1, 5)),
    ],
    "test_fuera_de_un_paso": [],
    "test_fixture": [],
    "test_en_un_dado": [("given", "connect", SERVER)],
    "test_otro_hilo": [],
    "test_nada": [],
}


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[str, TestCaseResult]]:
    project = tmp_path_factory.mktemp("salidas")
    (project / "src").mkdir()
    (project / "tests" / "acceptance").mkdir(parents=True)
    (project / "tests" / "acceptance" / "test_salidas.py").write_text(DRIVER, encoding="utf-8")
    (project / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    found = {}
    for mode in (CONTROL, MORE):
        report = project / f"{mode}.xml"
        done = _pytest(project, _told(project, mode), report)
        read = JUnitReader().read(report)
        assert isinstance(read, JUnitReport), done.stdout
        found[mode] = {case.name: case for case in read.cases}
    return found


def _places(found: tuple[Departure, ...]) -> list[tuple[str, str, str]]:
    """Each one, with the port of the module's server, which changes, said by its name."""
    known = [f"127.0.0.1:{port}" for port in range(1, 9)]
    return [
        (d.step, d.how, SERVER if d.to.startswith("127.") and d.to not in known else d.to)
        for d in found
    ]


@pytest.mark.parametrize("name", LEFT)
def test_the_control_tells_where_each_step_went_from_its_own_thread(
    runs: dict[str, dict[str, TestCaseResult]], name: str
) -> None:
    case = runs[CONTROL][name]

    assert case.status == "passed", case.details
    assert _places(case.interface_left) == LEFT[name]
    assert "secreta" not in json.dumps(dict(case.properties)), "an argument may be a secret"


def test_another_thread_is_told_apart_and_only_while_a_step_runs(
    runs: dict[str, dict[str, TestCaseResult]],
) -> None:
    told = {name: _places(case.interface_left_other) for name, case in runs[CONTROL].items()}

    other = told.pop("test_otro_hilo")
    assert other == [("given", "connect", SERVER), ("when", "connect", SERVER)]
    assert all(found == [] for found in told.values()), told


def test_a_run_that_alters_hears_nothing(runs: dict[str, dict[str, TestCaseResult]]) -> None:
    for case in runs[MORE].values():
        assert "lictor.interface.left" not in case.properties
        assert "lictor.interface.left_other" not in case.properties


# The hook itself, without a process: what an event of each shape says.


def _hearing(monkeypatch: pytest.MonkeyPatch, step: str | None = "when") -> _Impostor:
    impostor = _Impostor(CONTROL, [], [], [], {})
    impostor.step, impostor.step_thread = step, threading.get_ident()
    monkeypatch.setattr(lictor_impostor, "IMPOSTOR", impostor)
    return impostor


@pytest.mark.parametrize(
    ("event", "args", "place"),
    [
        ("socket.connect", (None, ("localhost", 80)), ("connect", "localhost:80")),
        ("socket.connect", (None, ("::1", 80, 0, 0)), ("connect", "[::1]:80")),
        ("socket.connect", (None, "/run/x.sock"), ("connect", "/run/x.sock")),
        ("socket.connect", (None, b"\0oculto"), ("connect", "@oculto")),
        ("subprocess.Popen", ("/usr/bin/git", ["git", "push"], None, None), ("launch", "git")),
        ("subprocess.Popen", (Path("/usr/bin/git"), [], None, None), ("launch", "git")),
        ("subprocess.Popen", (None, "git push", None, None), ("launch", "?")),
        ("os.system", ("CLAVE=1 git push",), ("launch", "sh")),
        ("os.exec", (b"/bin/ls", [b"ls"], None), ("launch", "ls")),
        ("os.posix_spawn", ("/bin/ls", ["ls"], None), ("launch", "ls")),
    ],
)
def test_each_event_says_where_to_and_never_an_argument(
    monkeypatch: pytest.MonkeyPatch, event: str, args: tuple[Any, ...], place: tuple[str, str]
) -> None:
    impostor = _hearing(monkeypatch)

    impostor.heard(event, args)

    assert parse_departures(dict(impostor.left())["lictor.interface.left"]) == (
        Departure("when", *place),  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(
    ("event", "args"),
    [
        ("socket.connect", (None, 7)),
        ("socket.connect", ()),
        ("socket.bind", (None, ("localhost", 80))),
        ("open", ("/etc/hosts", "r", 0)),
    ],
)
def test_what_it_cant_read_or_doesnt_open_anything_is_never_an_error(
    monkeypatch: pytest.MonkeyPatch, event: str, args: tuple[Any, ...]
) -> None:
    impostor = _hearing(monkeypatch)

    impostor.heard(event, args)

    assert [json.loads(found) for _, found in impostor.left()] == [[], []]


def test_each_test_starts_from_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    impostor = _hearing(monkeypatch)
    impostor.heard("os.system", ("ls",))

    impostor.reset()

    assert [json.loads(found) for _, found in impostor.left()] == [[], []]
