"""The service guard in the test's own process, with its descriptors and its group replaced, and
what keeps its pipe from leaking to any other process of Lictor (0.38.1, D1).

The guard's process model is the contract's (`tests/integration/test_service_host.py`); here, what
it reads, says and writes.
"""

import ast
import json
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from lictor.adapters.runner import service_guard, service_host
from lictor.adapters.runner.capture import Capture
from lictor.adapters.runner.service_guard import (
    DRAIN_GRACE_S,
    Guard,
    Order,
    Outputs,
    read_line,
)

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


type _Members = list[tuple[int, str]] | None


def _run(
    order: Order, count: Callable[[], _Members] = list
) -> tuple[list[dict[str, object]], list[int]]:
    """Run the guard with its input already ended: it starts, and stops at once. Its group is
    what `count` says, nobody unless a test says otherwise."""
    input_r, input_w = os.pipe()
    output_r, output_w = os.pipe()
    os.close(input_w)
    signals: list[int] = []
    try:
        Guard(order, input_r, output_w, signals.append, count).run()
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


def test_the_outputs_are_read_together_until_what_is_waited_for(tmp_path: Path) -> None:
    """Two writers, one of them waited for: what both wrote while waiting is kept (0.38.2)."""
    first, second = Capture(), Capture()
    writers = [
        subprocess.Popen(
            [sys.executable, "-c", f"import sys; sys.stdout.write('{name}' * 200000)"],
            stdout=subprocess.PIPE,
        )
        for name in ("a", "b")
    ]
    outputs = Outputs()
    for writer, capture in zip(writers, (first, second), strict=True):
        assert writer.stdout is not None
        outputs.add(writer.stdout.fileno(), capture)

    outputs.read(lambda: all(writer.poll() is not None for writer in writers), 30)
    # Both ended: neither blocked on a full pipe, so both were read while waiting.
    assert all(writer.poll() is not None for writer in writers)
    # What they wrote last is still in the pipes: the guard drains after each wait.
    outputs.read(lambda: not outputs.captures, DRAIN_GRACE_S)

    assert (first.total, second.total) == (200000, 200000)
    for writer in writers:
        assert writer.stdout is not None
        writer.stdout.close()


def test_reading_an_output_that_never_ends_stops_at_its_bound() -> None:
    writer = subprocess.Popen(
        [sys.executable, "-c", "import sys\nwhile True: sys.stdout.write('y' * 65536)"],
        stdout=subprocess.PIPE,
    )
    assert writer.stdout is not None
    outputs = Outputs()
    capture = Capture()
    outputs.add(writer.stdout.fileno(), capture)
    try:
        began = time.monotonic()
        outputs.read(lambda: False, 0.3)
        assert time.monotonic() - began < 2
        assert capture.total > 0
        assert not outputs.closed(writer.stdout.fileno())
    finally:
        writer.kill()
        writer.wait()
        writer.stdout.close()


def test_with_nothing_left_to_read_it_still_waits_for_what_it_waits_for() -> None:
    read, write = os.pipe()
    os.close(write)
    outputs = Outputs()
    outputs.add(read, Capture())
    began = time.monotonic()

    outputs.read(lambda: time.monotonic() - began > 0.2, 5)

    assert outputs.closed(read)
    assert 0.2 < time.monotonic() - began < 2
    os.close(read)
    began = time.monotonic()
    outputs.read(lambda: False, 0.2)
    assert time.monotonic() - began >= 0.2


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


# F2 (0.38.3): what the last SIGKILL finds alive, counted once before `stopped` is said.


@pytest.mark.parametrize(
    ("members", "left", "note"),
    [
        (
            [(7, "sh"), (9, "/usr/bin/my server")],
            2,
            "\n--- grupo ---\nAl matar el grupo seguían vivos 2 procesos:\n"
            "7 sh\n9 /usr/bin/my server\n",
        ),
        ([], 0, ""),
        (None, None, "\n--- grupo ---\nNo se pudo contar el grupo antes de matarlo.\n"),
    ],
    ids=["dos", "nadie", "no-se-sabe"],
)
def test_the_stop_says_and_logs_who_was_left_in_the_group(
    tmp_path: Path, members: _Members, left: int | None, note: str
) -> None:
    order = _order(tmp_path, "pass", stop="print('adiós')")

    events, _ = _run(order, lambda: members)

    stopped = events[-1]["stopped"]
    assert isinstance(stopped, dict)
    assert stopped["left"] == left
    assert Path(order.log).read_text() == f"\n--- stop ---\nadiós\n{note}"


def test_the_group_is_counted_after_the_drain_and_before_the_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A child that ends within the drain isn't left; and the log is written with the count."""
    monkeypatch.setattr(service_guard, "DRAIN_GRACE_S", 30.0)  # a slow machine isn't judged
    done = tmp_path / "done"
    child = f"import pathlib, time; time.sleep(0.4); pathlib.Path({str(done)!r}).write_text('1')"
    order = _order(
        tmp_path, f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {child!r}])"
    )
    seen: list[tuple[bool, bool]] = []

    def count() -> _Members:
        seen.append((done.exists(), Path(order.log).exists()))
        return []

    _run(order, count)

    assert seen == [(True, False)]


_TABLE = """\
    1     1 Ss   systemd
   50    50 Ss   python3
   51    50 S    node
   52    50 R    ps
   53    50 Z    sh
   54    50 S+   /Applications/My App/server
   60    60 S    otro
"""


def test_the_members_are_the_groups_without_the_guard_its_ps_nor_the_zombies() -> None:
    assert service_guard._members(_TABLE, 50, {50, 52}) == [
        (51, "node"),
        (54, "/Applications/My App/server"),
    ]


@pytest.mark.parametrize("line", ["51 50 S\n", "x 50 S node\n", "51 y S node\n"])
def test_a_line_that_cant_be_read_tells_nothing_of_the_group(line: str) -> None:
    assert service_guard._members(_TABLE + line, 50, {50, 52}) is None


def test_a_short_line_of_another_group_doesnt_spoil_the_count() -> None:
    assert service_guard._members(_TABLE + "61 60 S\n62 60\n", 50, {50, 52}) == [
        (51, "node"),
        (54, "/Applications/My App/server"),
    ]


def _fake_ps(monkeypatch: pytest.MonkeyPatch, code: str) -> list[subprocess.Popen[bytes]]:
    """Run `code` where the guard runs `ps`; it gives the processes started."""
    started: list[subprocess.Popen[bytes]] = []
    popen = subprocess.Popen

    def start(cmd: list[str], **kwargs: Any) -> subprocess.Popen[bytes]:
        assert cmd[0] == "/bin/ps"
        started.append(popen([sys.executable, "-c", code], **kwargs))
        return started[-1]

    monkeypatch.setattr(service_guard.subprocess, "Popen", start)
    return started


def test_a_ps_that_fails_tells_nothing_of_the_group(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_ps(monkeypatch, "print('1 1 S x'); raise SystemExit(1)")

    assert service_guard._own_group() is None


def test_a_ps_that_never_ends_is_killed_at_its_bound(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service_guard, "_COUNT_S", 0.2)
    started = _fake_ps(monkeypatch, "import time; time.sleep(60)")
    began = time.monotonic()

    assert service_guard._own_group() is None

    assert time.monotonic() - began < 5
    [ps] = started
    assert ps.returncode == -signal.SIGKILL
    assert ps.stdout is not None
    assert ps.stdout.closed


def test_without_a_ps_the_group_isnt_known(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(*_: object, **__: object) -> None:
        raise FileNotFoundError("/bin/ps")

    monkeypatch.setattr(service_guard.subprocess, "Popen", missing)

    assert service_guard._own_group() is None


def test_what_counting_may_take_fits_in_what_the_host_waits_for() -> None:
    """The host kills the group past `stop`, the grace, the drain and its slack: the drain of
    `stop` and the count go in the slack."""
    counting = service_guard._COUNT_S + service_guard._REAP_S
    assert counting + service_guard.DRAIN_GRACE_S < service_host._SLACK_S
