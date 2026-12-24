"""Unit tests for CommandRunner implementations: SubprocessRunner and FakeRunner."""

import errno
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from lictor.adapters.runner import subprocess_runner
from lictor.adapters.runner.capture import HEAD_BYTES, TAIL_BYTES
from lictor.adapters.runner.fake import FakeRunner
from lictor.adapters.runner.subprocess_runner import ABANDONED, LEFT_OPEN, SubprocessRunner
from lictor.domain.model import CommandOutput
from tests.conftest import DETACHED_LIFE_S, Detached


def test_subprocess_runner_success(tmp_path: Path) -> None:
    runner = SubprocessRunner()
    cmd = [sys.executable, "-c", "import sys; sys.stdout.write('hello'); sys.stderr.write('world')"]
    out = runner.run(cmd, cwd=tmp_path)

    assert out.returncode == 0
    assert out.stdout == "hello"
    assert out.stderr == "world"
    assert out.duration_ms >= 0


def test_subprocess_runner_env_is_the_whole_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HEREDADA", "x")
    show = "import os; print(os.environ.get('NUEVA'), os.environ.get('HEREDADA'))"

    out = SubprocessRunner().run(
        [sys.executable, "-B", "-c", show], cwd=tmp_path, env={"NUEVA": "z"}
    )

    assert out.stdout.split() == ["z", "None"]


def test_subprocess_runner_without_env_inherits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HEREDADA", "x")
    show = "import os; print(os.environ['HEREDADA'])"

    out = SubprocessRunner().run([sys.executable, "-c", show], cwd=tmp_path)

    assert out.stdout.strip() == "x"


def test_subprocess_runner_reports_a_command_the_exact_env_cannot_find(tmp_path: Path) -> None:
    out = SubprocessRunner().run(["uv-no-existe"], cwd=tmp_path, env={"PATH": str(tmp_path)})

    assert out.returncode != 0
    assert "uv-no-existe" in out.stderr
    assert out.started is False


def test_subprocess_runner_nonzero_exit(tmp_path: Path) -> None:
    runner = SubprocessRunner()
    cmd = [sys.executable, "-c", "import sys; sys.stderr.write('failed'); sys.exit(42)"]
    out = runner.run(cmd, cwd=tmp_path)

    assert out.returncode == 42
    assert out.stderr == "failed"


def _sleeps_then_marks(marker: Path) -> str:
    """A command that, unless it is killed, outlives any wait under test and leaves `marker`."""
    return f"import time; time.sleep({DETACHED_LIFE_S}); open({str(marker)!r}, 'w')"


def test_subprocess_runner_timeout(tmp_path: Path) -> None:
    marker = tmp_path / "terminó"
    cmd = [sys.executable, "-c", _sleeps_then_marks(marker)]
    out = SubprocessRunner().run(cmd, cwd=tmp_path, timeout_s=1)

    assert not marker.exists(), "debía matarla al vencer el plazo, no esperar a que acabe"
    assert out.returncode != 0
    assert out.timed_out is True
    assert "Sin tiempo tras 1 s" in out.stderr


def test_fake_runner_default_and_custom_response(tmp_path: Path) -> None:
    runner = FakeRunner()
    out_default = runner.run(["echo", "1"], cwd=tmp_path)
    assert out_default.returncode == 0
    assert out_default.stdout == ""

    runner.set_response(
        "pytest",
        CommandOutput(returncode=1, stdout="1 failed", stderr="error", duration_ms=120),
    )
    out_pytest = runner.run(["uv", "run", "pytest"], cwd=tmp_path)
    assert out_pytest.returncode == 1
    assert out_pytest.stdout == "1 failed"
    assert len(runner.calls) == 2


def test_fake_runner_queue(tmp_path: Path) -> None:
    runner = FakeRunner()
    resp1 = CommandOutput(returncode=0, stdout="first", stderr="")
    resp2 = CommandOutput(returncode=0, stdout="second", stderr="")
    runner.queue_response(resp1)
    runner.queue_response(resp2)

    assert runner.run(["cmd1"], cwd=tmp_path).stdout == "first"
    assert runner.run(["cmd2"], cwd=tmp_path).stdout == "second"


def test_subprocess_runner_replaces_bytes_that_are_not_utf8(tmp_path: Path) -> None:
    code = "import os; os.write(1, b'a\\xffb'); os.write(2, b'c\\xfe')"
    out = SubprocessRunner().run([sys.executable, "-c", code], cwd=tmp_path)

    assert (out.returncode, out.stdout, out.stderr) == (0, "a\ufffdb", "c\ufffd")
    assert out.timed_out is False


def test_subprocess_runner_returns_when_the_command_ends_despite_an_orphan(
    tmp_path: Path, detached: Detached
) -> None:
    orphan = detached.code("huérfano") + "print('hecho', flush=True)\nsys.exit(3)\n"
    out = SubprocessRunner().run([sys.executable, "-c", orphan], cwd=tmp_path, timeout_s=600)

    assert detached.alive("huérfano"), "esperó al huérfano que sujetaba las tuberías"
    assert (out.returncode, out.stdout.strip(), out.timed_out) == (3, "hecho", False)
    assert LEFT_OPEN in out.stderr


def test_subprocess_runner_kills_the_group_when_the_command_ends(tmp_path: Path) -> None:
    out = SubprocessRunner().run(
        ["/bin/sh", "-c", "(sleep 1; touch marca) >/dev/null 2>&1 &"], cwd=tmp_path, timeout_s=10
    )
    time.sleep(2)

    assert out.returncode == 0
    assert not (tmp_path / "marca").exists()


def test_subprocess_runner_gives_the_command_no_input(tmp_path: Path) -> None:
    code = "import sys; print(repr(sys.stdin.read()))"
    out = SubprocessRunner().run([sys.executable, "-c", code], cwd=tmp_path, timeout_s=60)

    assert out.timed_out is False, "con una entrada heredada, read() se queda esperando"
    assert (out.returncode, out.stdout.strip()) == (0, "''")


def test_subprocess_runner_passes_an_input_bigger_than_any_argument(tmp_path: Path) -> None:
    """Linux refuses an argument over 128 KiB with E2BIG: a prompt that grows goes by stdin."""
    text = "ñ" * (300 << 10)
    code = (
        "import sys; data = sys.stdin.buffer.read(); "
        "print(len(data), data == ('ñ' * 307200).encode())"
    )

    out = SubprocessRunner().run(
        [sys.executable, "-c", code], cwd=tmp_path, timeout_s=60, stdin=text
    )

    assert (out.returncode, out.stdout.split()) == (0, [str(len(text.encode())), "True"])


def test_subprocess_runner_input_never_blocks_a_command_that_doesnt_read_it(
    tmp_path: Path,
) -> None:
    code = "print('x' * (1 << 20))"

    out = SubprocessRunner().run(
        [sys.executable, "-c", code], cwd=tmp_path, timeout_s=30, stdin="y" * (4 << 20)
    )

    assert out.timed_out is False
    assert out.returncode == 0
    assert len(out.stdout.strip()) == 1 << 20


def test_subprocess_runner_says_the_errno_of_a_command_that_couldnt_start(tmp_path: Path) -> None:
    out = SubprocessRunner().run(["/no/existe/lictor-x"], cwd=tmp_path, timeout_s=5)

    assert out.started is False
    assert out.errno == errno.ENOENT


def test_subprocess_runner_honours_the_timeout_after_the_pipes_close(tmp_path: Path) -> None:
    marker = tmp_path / "terminó"
    code = f"import os; os.close(1); os.close(2); {_sleeps_then_marks(marker)}"
    out = SubprocessRunner().run([sys.executable, "-c", code], cwd=tmp_path, timeout_s=1)

    assert not marker.exists(), "con las tuberías cerradas, el plazo debía seguir valiendo"
    assert out.timed_out is True


def test_subprocess_runner_keeps_the_head_and_the_tail_on_whole_lines(tmp_path: Path) -> None:
    code = (
        "import json, sys\n"
        "line = 'x' * 1000\n"
        "for i in range(20 * 1024):\n"
        "    sys.stdout.write(json.dumps({'i': i, 'p': line}) + '\\n')\n"
    )
    out = SubprocessRunner().run([sys.executable, "-c", code], cwd=tmp_path, timeout_s=60)

    lines = out.stdout.splitlines()
    markers = [n for n, line in enumerate(lines) if line.startswith("[… ")]
    assert len(markers) == 1
    marker = lines[markers[0]]
    assert re.fullmatch(r"\[… \d+ bytes omitidos …\]", marker)
    records = [json.loads(line) for line in lines if not line.startswith("[… ")]
    assert records[0]["i"] == 0
    assert records[-1]["i"] == 20 * 1024 - 1
    assert len(out.stdout.encode()) <= HEAD_BYTES + TAIL_BYTES + len(marker.encode()) + 1
    omitted = int(marker.split()[1])
    kept = len(out.stdout.encode()) - len(marker.encode()) - 1
    assert kept + omitted == sum(
        len(json.dumps({"i": i, "p": "x" * 1000})) + 1 for i in range(20 * 1024)
    )


def test_subprocess_runner_keeps_a_tail_with_no_line_break(tmp_path: Path) -> None:
    code = (
        "import sys\n"
        "sys.stdout.write('inicio\\n')\n"
        "for i in range(17 * 1024):\n"
        "    sys.stdout.write('\\r' + 'p' * 1023)\n"
        "sys.stdout.write('fin')\n"
    )
    out = SubprocessRunner().run([sys.executable, "-c", code], cwd=tmp_path, timeout_s=60)

    lines = out.stdout.split("\n")
    assert lines[0] == "inicio"
    assert re.fullmatch(r"\[… \d+ bytes omitidos …\]", lines[1])
    assert lines[2].endswith("\r" + "p" * 1023 + "fin")
    assert len(lines) == 3


def test_subprocess_runner_keeps_a_head_with_no_line_break(tmp_path: Path) -> None:
    code = "import sys\nsys.stdout.write('ab' * (9 << 20) + '\\nfin\\n')\n"
    out = SubprocessRunner().run([sys.executable, "-c", code], cwd=tmp_path, timeout_s=60)

    lines = out.stdout.split("\n")
    assert lines[0] == "ab" * (HEAD_BYTES // 2)
    assert re.fullmatch(r"\[… \d+ bytes omitidos …\]", lines[1])
    assert lines[2:] == ["fin", ""]


def test_subprocess_runner_keeps_short_output_whole(tmp_path: Path) -> None:
    out = SubprocessRunner().run([sys.executable, "-c", "print('a\\nb')"], cwd=tmp_path)

    assert out.stdout == "a\nb\n"


class _Waits:
    """Every wait of the runner: those for the process, and the fixed sleeps."""

    def __init__(self) -> None:
        self.timed: list[float] = []
        self.sleeps: list[float] = []


def _count_waits(monkeypatch: pytest.MonkeyPatch) -> _Waits:
    waits = _Waits()
    wait, sleep = subprocess.Popen.wait, time.sleep

    def spy_wait(proc: subprocess.Popen[bytes], timeout: float | None = None) -> int:
        if timeout is not None:
            waits.timed.append(timeout)
        return wait(proc, timeout)

    def spy_sleep(seconds: float) -> None:
        waits.sleeps.append(seconds)
        sleep(seconds)

    monkeypatch.setattr(subprocess.Popen, "wait", spy_wait)
    monkeypatch.setattr(subprocess_runner.time, "sleep", spy_sleep)
    return waits


def test_subprocess_runner_returns_from_a_finished_command_without_a_poll_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    waits = _count_waits(monkeypatch)
    code = "import sys; print('salida'); print('error', file=sys.stderr)"
    out = SubprocessRunner().run([sys.executable, "-c", code], cwd=tmp_path, timeout_s=30)

    assert out.stdout == "salida\n"
    assert out.stderr == "error\n"
    assert out.returncode == 0
    # The kernel closes the child's pipes before the child can be reaped, so after both EOFs the
    # runner may still find it running and wait for it: that wait polls for a millisecond or so.
    # What must not happen is a fixed interval after the command ended.
    assert sum(waits.sleeps) < subprocess_runner._POLL_S, "una orden acabada no espera un intervalo"


def test_subprocess_runner_waits_for_a_command_that_closed_its_pipes_without_spinning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    waits = _count_waits(monkeypatch)
    marker = tmp_path / "terminó"
    code = (
        "import os, sys, time\n"
        "sys.stdout.write('antes'); sys.stdout.flush()\n"
        "os.close(1); os.close(2)\n"
        "time.sleep(0.3)\n"
        f"open({str(marker)!r}, 'w')\n"
    )
    out = SubprocessRunner().run([sys.executable, "-c", code], cwd=tmp_path, timeout_s=30)

    assert marker.exists(), "el runner debía esperar a que la orden acabase"
    assert out.stdout == "antes"
    assert out.returncode == 0
    assert waits.timed, "con las tuberías cerradas, el runner espera al proceso"
    # Each wait lasts its whole timeout unless the command ends: no more of them than fit in its
    # duration, plus the last one.
    most = out.duration_ms / 1000 / subprocess_runner._POLL_S + 2
    assert len(waits.timed) <= most, "sin bucle activo"


# --- an order abandoned with its batch (0.38.2, D7) ----------------------------------------------


def _group_alive(pid_file: Path) -> bool:
    """Whether the process whose pid the command wrote is still alive."""
    pid = int(pid_file.read_text(encoding="utf-8"))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_a_set_cancel_kills_the_command_and_its_group_and_says_so(tmp_path: Path) -> None:
    marker = tmp_path / "terminó"
    child = tmp_path / "hijo.pid"
    code = (
        "import subprocess, sys, time\n"
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(child)!r}, 'w').write(str(p.pid))\n"
        "time.sleep(60)\n"
        f"open({str(marker)!r}, 'w').write('x')\n"
    )
    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()

    out = SubprocessRunner().run(
        [sys.executable, "-c", code], cwd=tmp_path, timeout_s=600, cancel=cancel
    )

    assert out.abandoned is True
    assert out.timed_out is False
    assert out.returncode != 0
    assert ABANDONED in out.stderr
    assert not marker.exists()
    deadline = time.monotonic() + 10
    while _group_alive(child) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _group_alive(child), "el grupo de la orden abandonada sigue vivo"


def test_an_unset_cancel_changes_nothing(tmp_path: Path) -> None:
    out = SubprocessRunner().run(
        [sys.executable, "-c", "print('hecho')"],
        cwd=tmp_path,
        timeout_s=60,
        cancel=threading.Event(),
    )

    assert (out.returncode, out.stdout.strip(), out.abandoned) == (0, "hecho", False)


def test_an_exception_while_waiting_kills_the_commands_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Ctrl-C used to leave the command orphaned in its session, with nobody to bound it."""
    child = tmp_path / "hijo.pid"
    code = f"import os, time\nopen({str(child)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)\n"
    real = subprocess_runner._read_ready

    def interrupted(*args: Any) -> None:
        if child.exists() and child.read_text(encoding="utf-8"):
            raise KeyboardInterrupt
        real(*args)

    monkeypatch.setattr(subprocess_runner, "_read_ready", interrupted)

    with pytest.raises(KeyboardInterrupt):
        SubprocessRunner().run([sys.executable, "-c", code], cwd=tmp_path, timeout_s=600)

    deadline = time.monotonic() + 10
    while _group_alive(child) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _group_alive(child)


def test_the_fake_runner_takes_cancel_and_ignores_it(tmp_path: Path) -> None:
    out = FakeRunner().run(["x"], cwd=tmp_path, cancel=threading.Event())

    assert out.abandoned is False
