"""The guard of one service instance: it keeps the service alive and ends it, also if Lictor dies.

Lictor starts it in a session of its own, so the guard leads a process group, G, and writes it one
JSON line on its input without closing it: the service's `start` and `stop`, their directory and
whole environment, the log, and the bounds. The guard starts `start` in G, says `started` (or
`not_started`), and then waits for its input to end: Lictor closes it to stop the instance, and
the kernel closes it when Lictor dies, however it dies. That is the only way to stop it, the same
every time.

The stop: `stop`, if any, bounded; SIGTERM to G and a grace for the leader; what is still alive in
G counted once, bounded, without waiting for it; the log written and `stopped` said; and in a
`finally`, SIGKILL to G, which takes whatever is left of it and the guard itself. Nothing in G
outlives the guard, and the guard never outlives its stop. All along the stop the guard reads the
service's output, so a service that writes much as it ends doesn't block on a full pipe and get
forced; the reading keeps the same bounds.

Whatever the service sends to its group reaches the guard too (`kill 0`, a script's
`trap 'kill 0' EXIT`). The guard survives it with empty handlers, never by ignoring the signal: an
ignored signal stays ignored across `exec`, and the service would be born ignoring SIGTERM.

It imports nothing of Lictor but `capture`, to start fast and depend on no domain.
"""

import contextlib
import json
import os
import select
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import IO, cast

from lictor.adapters.runner.capture import Capture

# Handlers are reset to their default by `exec`; an ignored signal would stay ignored (D1).
SURVIVED = (
    signal.SIGHUP,
    signal.SIGINT,
    signal.SIGQUIT,
    signal.SIGTERM,
    signal.SIGUSR1,
    signal.SIGUSR2,
    signal.SIGALRM,
)
DRAIN_GRACE_S = 1.0
# What counting the group may take, and what the count's own process may to be reaped if killed.
_COUNT_S = 2.0
_REAP_S = 0.5
_POLL_S = 0.05
_CHUNK = 1 << 16
_LINE_MAX = 1 << 20
BAD_ORDER = 2


def _survive(signum: int, frame: FrameType | None) -> None:
    """Nothing: the guard outlives whatever its group is sent, and stops only by its input."""


def _signal_own_group(signum: int) -> None:
    with contextlib.suppress(OSError):
        os.killpg(0, signum)


def _own_group() -> list[tuple[int, str]] | None:
    """Who is alive in the guard's group besides the guard and the `ps` that looks: the pid and
    the program of each; None if it can't be told. Never an exception, and never past its bound.

    The four columns are the same in Linux and in macOS, where the program is a path.
    """
    try:
        ps = subprocess.Popen(
            ["/bin/ps", "-A", "-o", "pid=", "-o", "pgid=", "-o", "stat=", "-o", "comm="],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return None
    try:
        table, _ = ps.communicate(timeout=_COUNT_S)
    except (OSError, subprocess.TimeoutExpired):
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            ps.kill()
            cast(IO[bytes], ps.stdout).close()
            ps.wait(_REAP_S)
        return None
    if ps.returncode != 0:
        return None
    return _members(table.decode("utf-8", "replace"), os.getpgrp(), {os.getpid(), ps.pid})


def _members(table: str, group: int, own: set[int]) -> list[tuple[int, str]] | None:
    """The processes of `group` in what `ps` printed, without `own` nor the zombies, which run
    nothing; None if a line of the group, or whose group it is, can't be read."""
    found: list[tuple[int, str]] = []
    for line in table.split("\n"):
        if not line.strip():
            continue
        try:
            pid, pgid, *rest = line.split(None, 3)
            if int(pgid) != group or int(pid) in own:
                continue
            stat, program = rest
        except ValueError:
            return None
        if not stat.startswith("Z"):
            found.append((int(pid), program.strip()))
    return found


@dataclass(frozen=True)
class Order:
    """What Lictor's line asks for."""

    start: list[str]
    stop: list[str] | None
    cwd: str
    env: dict[str, str]
    log: str
    detached: bool
    stop_timeout_s: float
    grace_s: float

    @staticmethod
    def parse(line: bytes) -> "Order":
        data = json.loads(line.decode("utf-8"))
        if not isinstance(data, dict):
            raise TypeError("la orden no es un objeto")
        start, stop, env = data["start"], data.get("stop"), data["env"]
        if not isinstance(start, list) or not start or not isinstance(env, dict):
            raise TypeError("la orden no dice qué arrancar")
        return Order(
            start=[str(part) for part in start],
            stop=None if stop is None else [str(part) for part in stop],
            cwd=str(data["cwd"]),
            env={str(k): str(v) for k, v in env.items()},
            log=str(data["log"]),
            detached=bool(data.get("detached", False)),
            stop_timeout_s=float(data["stop_timeout_s"]),
            grace_s=float(data["grace_s"]),
        )


def read_line(fd: int = 0) -> bytes | None:
    """The first line on the input, read from its descriptor: None if it ended before one."""
    found = b""
    while b"\n" not in found:
        chunk = os.read(fd, _CHUNK)
        if not chunk:
            return None
        found += chunk
        if len(found) > _LINE_MAX:
            raise ValueError("la orden es demasiado larga")
    return found.split(b"\n", 1)[0]


class Outputs:
    """The outputs the guard holds open, each into its capture, read together.

    Whatever the guard waits for (`stop` to end, the leader to die after SIGTERM, an output to
    close), it reads every output meanwhile: a process that writes more than a pipe holds would
    otherwise block on its write and never get to end. The read is bounded by a deadline, so a
    process that never stops writing is cut there as one that never stops at all.
    """

    def __init__(self) -> None:
        self.captures: dict[int, Capture] = {}

    def add(self, fd: int, capture: Capture) -> None:
        self.captures[fd] = capture

    def closed(self, fd: int) -> bool:
        return fd not in self.captures

    def forget(self, fd: int) -> None:
        self.captures.pop(fd, None)

    def read(self, done: Callable[[], bool], within_s: float) -> None:
        """Read until `done()` or `within_s` is up. Once every output has ended there is nothing
        left to read, and it still waits for `done()` to the same bound."""
        deadline = time.monotonic() + within_s
        while self.captures and not done() and (left := deadline - time.monotonic()) > 0:
            ready, _, _ = select.select(list(self.captures), [], [], min(left, _POLL_S))
            for fd in ready:
                data = os.read(fd, _CHUNK)
                if data:
                    self.captures[fd].add(data)
                else:
                    self.forget(fd)
        if not self.captures:
            # Nothing left to read: what is waited for may still need its time.
            while not done() and time.monotonic() < deadline:
                time.sleep(_POLL_S)


class Guard:
    """One instance: start it, watch it, and stop it when the input ends.

    It reads its input from `input_fd`, tells its events on `output_fd`, signals its group with
    `signal_group` and counts it with `count_group`: the guard's own descriptors and group,
    unless a test says otherwise.
    """

    def __init__(
        self,
        order: Order,
        input_fd: int = 0,
        output_fd: int = 1,
        signal_group: Callable[[int], None] = _signal_own_group,
        count_group: Callable[[], list[tuple[int, str]] | None] = _own_group,
    ) -> None:
        self.order = order
        self.input_fd = input_fd
        self.output_fd = output_fd
        self.signal_group = signal_group
        self.count_group = count_group
        self.capture = Capture()
        self.stop_capture = Capture()
        self.exit_code: int | None = None

    def say(self, event: dict[str, object]) -> None:
        """Tell Lictor one event; a pipe already closed means nobody listens: the work goes on."""
        with contextlib.suppress(OSError):
            os.write(self.output_fd, (json.dumps(event) + "\n").encode("utf-8"))

    def run(self) -> None:
        try:
            proc = subprocess.Popen(
                self.order.start,
                cwd=self.order.cwd,
                env=self.order.env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
        except OSError as exc:
            self.say({"not_started": f"{exc.strerror or exc} (errno {exc.errno})"})
            return
        self.say({"started": proc.pid})
        out = cast(IO[bytes], proc.stdout)
        self._watch(proc, out.fileno())
        self._stop(proc, out.fileno())

    def _watch(self, proc: subprocess.Popen[bytes], out_fd: int) -> None:
        """Keep the service's output until the input ends; say once if `start` ended."""
        watched = [self.input_fd, out_fd]
        while True:
            ready, _, _ = select.select(watched, [], [], _POLL_S)
            for fd in ready:
                data = os.read(fd, _CHUNK)
                if fd == self.input_fd and not data:
                    return
                if fd == out_fd and data:
                    self.capture.add(data)
                elif fd == out_fd:
                    watched.remove(out_fd)
            if self.exit_code is None and proc.poll() is not None:
                self.exit_code = proc.returncode
                self.say({"exited": self.exit_code})

    def _stop(self, proc: subprocess.Popen[bytes], out_fd: int) -> None:
        outputs = Outputs()
        outputs.add(out_fd, self.capture)
        status = self._run_stop(outputs) if self.order.stop is not None else "none"
        leader_alive = proc.poll() is None
        self.signal_group(signal.SIGTERM)
        forced = False
        if leader_alive:
            outputs.read(lambda: proc.poll() is not None, self.order.grace_s)
            forced = proc.poll() is None
        outputs.read(lambda: outputs.closed(out_fd), DRAIN_GRACE_S)
        # A measure, not a verdict: only the leader had a grace, and nobody waits for the rest.
        left = self.count_group()
        self._write_log(left)
        self.say(
            {
                "stopped": {
                    "stop": status,
                    "forced": forced,
                    "exit": self.exit_code,
                    "left": None if left is None else len(left),
                }
            }
        )

    def _run_stop(self, outputs: Outputs) -> str:
        """Run `stop` in the group, bounded, reading the service meanwhile: ok, failed, timeout."""
        try:
            stopper = subprocess.Popen(
                cast(list[str], self.order.stop),
                cwd=self.order.cwd,
                env=self.order.env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
        except OSError as exc:
            self.stop_capture.add(f"No se pudo iniciar stop: {exc}\n".encode())
            return "failed"
        stop_fd = cast(IO[bytes], stopper.stdout).fileno()
        outputs.add(stop_fd, self.stop_capture)
        try:
            outputs.read(lambda: stopper.poll() is not None, self.order.stop_timeout_s)
            if stopper.poll() is None:
                stopper.kill()
                stopper.wait()
                return "timeout"
            outputs.read(lambda: outputs.closed(stop_fd), DRAIN_GRACE_S)
            return "ok" if stopper.returncode == 0 else "failed"
        finally:
            outputs.forget(stop_fd)

    def _write_log(self, left: list[tuple[int, str]] | None) -> None:
        text = self.capture.text()
        if self.order.stop is not None:
            text += "\n--- stop ---\n" + self.stop_capture.text()
        text += _group_note(left)
        with contextlib.suppress(OSError):
            log = Path(self.order.log)
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(text, encoding="utf-8")


def _group_note(left: list[tuple[int, str]] | None) -> str:
    """What the log says of the group at its end: nothing when nobody was left."""
    if left is None:
        return "\n--- grupo ---\nNo se pudo contar el grupo antes de matarlo.\n"
    if not left:
        return ""
    alive = "".join(f"{pid} {program}\n" for pid, program in left)
    return f"\n--- grupo ---\nAl matar el grupo seguían vivos {len(left)} procesos:\n{alive}"


def main() -> int:
    for signum in SURVIVED:
        signal.signal(signum, _survive)
    try:
        line = read_line()
    except (OSError, ValueError):
        return BAD_ORDER
    if line is None:
        return 0  # Lictor died before it asked for anything: nothing was started
    try:
        order = Order.parse(line)
    except (KeyError, TypeError, ValueError):
        return BAD_ORDER
    try:
        Guard(order).run()
    finally:
        # The last act, whatever happened before: G goes, and the guard with it.
        _signal_own_group(signal.SIGKILL)
    return 0  # never reached: SIGKILL to its own group ends the guard


if __name__ == "__main__":
    sys.exit(main())
