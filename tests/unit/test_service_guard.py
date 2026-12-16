"""The service guard in the test's own process, with its descriptors and its group replaced, and
what keeps its pipe from leaking to any other process of Lictor (0.38.1, D1).

The guard's process model is the contract's (`tests/integration/test_service_host.py`); here, what
it reads, says and writes.
"""

import ast
import json
import os
import re
import sys
from pathlib import Path

import pytest

from lictor.adapters.runner import service_guard
from lictor.adapters.runner.service_guard import Guard, Order, read_line

SRC = Path(service_guard.__file__).resolve().parents[2]


def _order(tmp_path: Path, start: str, stop: str | None = None) -> Order:
    return Order(
        start=[sys.executable, "-c", start],
        stop=None if stop is None else [sys.executable, "-c", stop],
        cwd=str(tmp_path),
        env={},
        log=str(tmp_path / "logs" / "api-1.log"),
        detached=False,
        stop_timeout_s=5,
        grace_s=1,
    )


def _events(fd: int) -> list[dict[str, object]]:
    text = os.read(fd, 1 << 16).decode()
    return [json.loads(line) for line in text.splitlines()]


def _run(order: Order) -> tuple[list[dict[str, object]], list[int]]:
    """Run the guard with its input already ended: it starts, and stops at once."""
    input_r, input_w = os.pipe()
    output_r, output_w = os.pipe()
    os.close(input_w)
    signals: list[int] = []
    try:
        Guard(order, input_r, output_w, signals.append).run()
        return _events(output_r), signals
    finally:
        for fd in (input_r, output_r, output_w):
            os.close(fd)


def test_the_guard_starts_says_so_and_stops_when_its_input_ends(tmp_path: Path) -> None:
    order = _order(
        tmp_path,
        "print('arrancado')",
        stop="import pathlib; pathlib.Path('parado').write_text('1'); print('adiós')",
    )

    events, signals = _run(order)

    assert "started" in events[0]
    stopped = events[-1]["stopped"]
    assert isinstance(stopped, dict)
    assert (stopped["stop"], stopped["forced"]) == ("ok", False)
    assert stopped["exit"] in (None, 0)  # whether it saw `start` end before its input did
    assert signals == [15]
    assert (tmp_path / "parado").read_text() == "1"
    log = Path(order.log).read_text()
    assert "arrancado" in log
    assert "--- stop ---\nadiós" in log


@pytest.mark.parametrize(
    ("stop", "status"),
    [
        pytest.param("import sys; sys.exit(4)", "failed", id="falla"),
        pytest.param(None, "none", id="sin stop"),
    ],
)
def test_the_stop_says_how_it_ended(tmp_path: Path, stop: str | None, status: str) -> None:
    events, _ = _run(_order(tmp_path, "pass", stop))

    stopped = events[-1]["stopped"]
    assert isinstance(stopped, dict)
    assert stopped["stop"] == status


def test_a_stop_that_cannot_start_fails(tmp_path: Path) -> None:
    order = Order(**{**_order(tmp_path, "pass").__dict__, "stop": ["no-such-stop-lictor"]})

    events, _ = _run(order)

    stopped = events[-1]["stopped"]
    assert isinstance(stopped, dict)
    assert stopped["stop"] == "failed"
    assert "No se pudo iniciar stop" in Path(order.log).read_text()


def test_a_start_that_cannot_run_is_not_started(tmp_path: Path) -> None:
    order = Order(**{**_order(tmp_path, "pass").__dict__, "start": ["no-such-start-lictor"]})

    events, signals = _run(order)

    (event,) = events
    assert "not_started" in event
    assert signals == []


def test_an_order_is_one_line_of_json_with_what_to_start() -> None:
    line = json.dumps(
        {
            "start": ["serve", 1],
            "stop": None,
            "cwd": "/x",
            "env": {"A": 1},
            "log": "/l",
            "stop_timeout_s": 3,
            "grace_s": 5,
        }
    ).encode()

    order = Order.parse(line)

    assert order.start == ["serve", "1"]
    assert order.env == {"A": "1"}
    assert order.stop is None
    assert not order.detached
    for bad in (b"[]", b'{"start": [], "env": {}}', b'{"start": ["x"], "env": []}'):
        with pytest.raises((TypeError, KeyError)):
            Order.parse(bad)


def test_the_first_line_is_read_from_the_descriptor() -> None:
    read, write = os.pipe()
    os.write(write, b'{"a": 1}\nrest')
    os.close(write)
    assert read_line(read) == b'{"a": 1}'
    os.close(read)
    read, write = os.pipe()
    os.close(write)
    assert read_line(read) is None
    os.close(read)


def test_the_guard_survives_its_group_with_handlers_never_by_ignoring() -> None:
    source = Path(service_guard.__file__).read_text(encoding="utf-8")
    assert "SIG_IGN" not in source
    assert {s.name for s in service_guard.SURVIVED} >= {"SIGTERM", "SIGINT", "SIGHUP"}


def test_the_guard_imports_nothing_of_lictor_but_capture() -> None:
    tree = ast.parse(Path(service_guard.__file__).read_text(encoding="utf-8"))
    imported = {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module is not None
    } | {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert {name for name in imported if name.startswith("lictor")} == {
        "lictor.adapters.runner.capture"
    }


# Whatever inherits the write end of a guard's input keeps the guard from seeing Lictor die.
_LEAKS = re.compile(r"close_fds\s*=\s*False|pass_fds|os\.fork\b|\bmultiprocessing\b")


def test_no_process_of_lictor_inherits_a_guards_pipe() -> None:
    found = [
        f"{path.relative_to(SRC)}:{number}"
        for path in SRC.rglob("*.py")
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if _LEAKS.search(line)
    ]
    assert found == []
