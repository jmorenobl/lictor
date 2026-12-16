"""Subprocess implementation of the CommandRunner port."""

import contextlib
import os
import selectors
import signal
import subprocess
import tempfile
import time
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import IO, cast

from lictor.adapters.runner.capture import Capture
from lictor.application.ports import InputCommandRunner
from lictor.domain.model import CommandOutput

# How long the pipes may stay open once the command is gone: whatever still holds them escaped its
# process group, and nothing outside a sandbox can reach it.
DRAIN_GRACE_S = 1.0
_CHUNK = 1 << 16
_POLL_S = 0.05
LEFT_OPEN = "La salida quedó abierta por un proceso que sobrevivió al comando; se dejó de leer."


def _kill_group(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)


def _kill_if_expired(proc: subprocess.Popen[bytes], deadline: float | None, now: float) -> bool:
    """Kill the group of a command whose time is up, and say whether that happened."""
    if deadline is None or now < deadline or proc.poll() is not None:
        return False
    _kill_group(proc.pid)
    proc.wait()
    return True


def _ended_at(proc: subprocess.Popen[bytes], now: float) -> float | None:
    """Say when the command ended, killing what is left of its group."""
    if proc.poll() is None:
        return None
    _kill_group(proc.pid)
    return now


def _read_ready(selector: selectors.BaseSelector, captures: dict[int, Capture]) -> None:
    for key, _ in selector.select(_POLL_S):
        data = os.read(key.fd, _CHUNK)
        if data:
            captures[key.fd].add(data)
        else:
            selector.unregister(key.fd)


class SubprocessRunner(InputCommandRunner):
    """Synchronous command runner executing processes directly without shell.

    Every wait is bounded: the command by its timeout, and its output by a short grace once the
    command has ended. Its whole process group is killed when it ends, however it ends.
    """

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: Mapping[str, str] | None = None,
        stdin: str | None = None,
    ) -> CommandOutput:
        """Execute a command list synchronously with process group timeout management."""
        with self._input(stdin) as source:
            return self._run(cmd, cwd, timeout_s, env, source)

    @staticmethod
    @contextlib.contextmanager
    def _input(stdin: str | None) -> Iterator[int | IO[bytes]]:
        """What the command reads: nothing, or the text from an unnamed file of its own.

        A file, not a pipe: a pipe would have to be written while both outputs are read, and a
        command that never reads its input would block the writer. Unnamed, nothing else in the
        machine can open it, and it goes when it is closed.
        """
        if stdin is None:
            yield subprocess.DEVNULL
            return
        with tempfile.TemporaryFile() as source:
            source.write(stdin.encode("utf-8"))
            source.seek(0)
            yield source

    def _run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None,
        env: Mapping[str, str] | None,
        source: int | IO[bytes],
    ) -> CommandOutput:
        start_time = time.monotonic()
        try:
            proc = subprocess.Popen(
                list(cmd),
                cwd=str(cwd),
                stdin=source,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=None if env is None else dict(env),
                start_new_session=True,
            )
        except OSError as exc:
            return CommandOutput(
                returncode=1,
                stdout="",
                stderr=f"No se pudo iniciar el proceso: {exc}",
                duration_ms=int((time.monotonic() - start_time) * 1000),
                started=False,
                errno=exc.errno,
            )

        stdout, stderr, timed_out, left_open = self._collect(proc, start_time, timeout_s)
        notes = [stderr] if stderr else []
        if timed_out:
            notes.append(f"Sin tiempo tras {timeout_s} s")
        if left_open:
            notes.append(LEFT_OPEN)
        return CommandOutput(
            returncode=-signal.SIGKILL if timed_out else proc.returncode,
            stdout=stdout,
            stderr="\n".join(notes),
            duration_ms=int((time.monotonic() - start_time) * 1000),
            timed_out=timed_out,
        )

    @staticmethod
    def _collect(
        proc: subprocess.Popen[bytes], start_time: float, timeout_s: int | None
    ) -> tuple[str, str, bool, bool]:
        out, err = cast(IO[bytes], proc.stdout), cast(IO[bytes], proc.stderr)
        out_fd, err_fd = out.fileno(), err.fileno()
        captures = {out_fd: Capture(), err_fd: Capture()}
        deadline = None if timeout_s is None else start_time + timeout_s
        ended_at: float | None = None
        timed_out = False
        with selectors.DefaultSelector() as selector:
            for fd in captures:
                selector.register(fd, selectors.EVENT_READ)
            # The command may close both pipes and go on running: the loop waits for both.
            while selector.get_map() or ended_at is None:
                now = time.monotonic()
                if ended_at is None:
                    timed_out = _kill_if_expired(proc, deadline, now)
                    ended_at = _ended_at(proc, now)
                if ended_at is not None and now - ended_at >= DRAIN_GRACE_S:
                    break
                if selector.get_map():
                    _read_ready(selector, captures)
                else:
                    # Both pipes are closed: wait for the command, not for a fixed interval. The
                    # wait returns at once if the command was reaped, and otherwise polls with a
                    # delay that grows from 0.5 ms, so it ends a millisecond or so after it.
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        proc.wait(timeout=_POLL_S)
            left_open = bool(selector.get_map())
        out.close()
        err.close()
        proc.wait()
        return captures[out_fd].text(), captures[err_fd].text(), timed_out, left_open
