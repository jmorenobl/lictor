"""Keeps services alive between verification commands through a guard each (`service_guard`).

Only who has a group's id reserved sends it a signal: a live member, or the parent of its leader
before reaping it (D1 of the review of 0.38.1). The guard leads its instance's group, and Lictor is
the guard's parent: while Lictor hasn't reaped the guard, the group's id can't be anybody else's.
So every stop here ends the same way, `killpg(guard, SIGKILL)` and only then `wait()`; nothing
reads `poll()` before, and the service's own pid is never signalled.

A normal stop closes the guard's input: the same path the kernel takes when Lictor dies, so the
stop that runs in every verification is the one a SIGKILL relies on. If the guard is gone without
saying `stopped`, Lictor runs `stop` itself, bounded, before killing the group (D2).

It is safe across threads: the ports handed and each instance's events are under locks (D10).
"""

import contextlib
import json
import os
import selectors
import signal
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, cast

from lictor.adapters.runner import service_guard
from lictor.adapters.runner.service_guard import DRAIN_GRACE_S
from lictor.adapters.runner.subprocess_runner import SubprocessRunner
from lictor.application.ports import ServiceHandle, ServiceLaunch
from lictor.domain.errors import EnvironmentUnavailableError
from lictor.domain.services import NotStarted, StopReport, StopStatus

GUARD_MODULE = "lictor.adapters.runner.service_guard"
# Where this process imports Lictor from: its site-packages once installed, or a source tree's
# `src`, which an isolated interpreter wouldn't find by itself (`-I` ignores `PYTHONPATH`).
_LICTOR_ROOT = Path(service_guard.__file__).resolve().parents[3]


def guard_command() -> list[str]:
    """The guard's command: this interpreter, isolated and without bytecode, importing Lictor
    from where this process does. Installed, that directory is already on the path, which stays
    as it is; a source tree's goes last: nothing ever goes before the standard library."""
    root = str(_LICTOR_ROOT)
    code = (
        f"import sys; {root!r} in sys.path or sys.path.append({root!r}); "
        f"from {GUARD_MODULE} import main; sys.exit(main())"
    )
    return [sys.executable, "-I", "-B", "-c", code]


# How long the guard may take to say it started the service: an interpreter and one import.
GUARD_HELLO_S = 10.0
# How long the group has between SIGTERM and SIGKILL.
KILL_GRACE_S = 5.0
_SLACK_S = 5.0
_PORT_TRIES = 20
_CHUNK = 1 << 16


@dataclass
class _Instance:
    """A guard Lictor started and hasn't reaped: what it said so far."""

    proc: subprocess.Popen[bytes]
    launch: ServiceLaunch
    events: list[dict[str, object]] = field(default_factory=list)
    pending: bytes = b""
    ended: bool = False  # its output ended: the guard is gone
    lock: threading.Lock = field(default_factory=threading.Lock)

    def said(self, name: str) -> object | None:
        return next((event[name] for event in self.events if name in event), None)

    def has(self, name: str) -> bool:
        return any(name in event for event in self.events)

    def pump(self, timeout_s: float) -> None:
        """Read what the guard said within `timeout_s`, without blocking past it."""
        with self.lock:
            if self.ended:
                return
            out = cast(IO[bytes], self.proc.stdout)
            with selectors.DefaultSelector() as selector:
                selector.register(out.fileno(), selectors.EVENT_READ)
                deadline = time.monotonic() + timeout_s
                while True:
                    left = max(0.0, deadline - time.monotonic())
                    if not selector.select(left):
                        return
                    data = os.read(out.fileno(), _CHUNK)
                    if not data:
                        self.ended = True
                        return
                    self._parse(data)
                    if left == 0:
                        return

    def _parse(self, data: bytes) -> None:
        self.pending += data
        *lines, self.pending = self.pending.split(b"\n")
        for line in lines:
            with contextlib.suppress(ValueError):
                event = json.loads(line)
                if isinstance(event, dict):
                    self.events.append(event)

    def wait_for(self, names: tuple[str, ...], timeout_s: float) -> None:
        """Read until the guard says one of `names`, its output ends, or the time is up."""
        deadline = time.monotonic() + timeout_s
        while not any(self.has(name) for name in names) and not self.ended:
            left = deadline - time.monotonic()
            if left <= 0:
                return
            self.pump(min(left, 0.1))


class SubprocessServiceHost:
    """The `ServiceHost` of real processes, one guard per instance."""

    def __init__(self, hello_s: float = GUARD_HELLO_S, grace_s: float = KILL_GRACE_S) -> None:
        self.hello_s = hello_s
        self.grace_s = grace_s
        self._lock = threading.Lock()
        self._handed: set[int] = set()
        self._instances: dict[int, _Instance] = {}
        self._next = 1

    def free_ports(self, count: int) -> tuple[int, ...]:
        """Ports bound together on 127.0.0.1 and let go, none handed to a running instance."""
        with self._lock:
            for _ in range(_PORT_TRIES):
                ports = _bound_ports(count)
                if len(set(ports)) == count and not self._handed & set(ports):
                    self._handed.update(ports)
                    return ports
        raise EnvironmentUnavailableError(f"No se encontraron {count} puertos libres")

    def start(self, launch: ServiceLaunch) -> ServiceHandle | NotStarted:
        launch.log.parent.mkdir(parents=True, exist_ok=True)
        err_path = _guard_err(launch)
        try:
            with err_path.open("wb") as err:
                proc = subprocess.Popen(
                    guard_command(),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=err,
                    cwd=launch.workdir,
                    env={},
                    start_new_session=True,
                )
        except OSError as exc:
            self._release(launch)
            raise EnvironmentUnavailableError(f"No se pudo lanzar el guardián: {exc}") from exc
        instance = _Instance(proc, launch)
        self._order(instance)
        instance.wait_for(("started", "not_started"), self.hello_s)
        pid = instance.said("started")
        if isinstance(pid, int):
            with self._lock:
                key = self._next
                self._next += 1
                self._instances[key] = instance
            return ServiceHandle(key, pid)
        self._reap(instance)
        reason = instance.said("not_started")
        if isinstance(reason, str):
            return NotStarted(reason)
        told = ""
        with contextlib.suppress(OSError):  # an empty one went with its guard
            told = err_path.read_text(encoding="utf-8", errors="replace").strip()
        raise EnvironmentUnavailableError(
            f"El guardián del servicio no dijo que arrancara en {self.hello_s:.0f} s: {told}"
        )

    def _order(self, instance: _Instance) -> None:
        launch = instance.launch
        order = {
            "start": list(launch.start),
            "stop": None if launch.stop is None else list(launch.stop),
            "cwd": str(launch.cwd),
            "env": dict(launch.env),
            "log": str(launch.log),
            "detached": launch.detached,
            "stop_timeout_s": launch.stop_timeout_s,
            "grace_s": self.grace_s,
        }
        stdin = cast(IO[bytes], instance.proc.stdin)
        with contextlib.suppress(OSError):
            # The input stays open: closing it is how the instance is stopped.
            stdin.write((json.dumps(order) + "\n").encode("utf-8"))
            stdin.flush()

    def alive(self, handle: ServiceHandle) -> bool:
        """Read only what the guard said: lost, or `start` ended (with ≠ 0 if detached)."""
        with self._lock:
            instance = self._instances.get(handle.key)
        if instance is None:
            return False
        instance.pump(0)
        if instance.ended and not instance.has("stopped"):
            return False
        code = instance.said("exited")
        if code is None:
            return True
        return instance.launch.detached and code == 0

    def stop(self, handle: ServiceHandle) -> StopReport:
        with self._lock:
            instance = self._instances.pop(handle.key, None)
        if instance is None:
            return StopReport()
        return self._end(instance)

    def _end(self, instance: _Instance) -> StopReport:
        """Close the guard's input, wait for its `stopped`, then kill its group and reap it.

        An interrupt while the guard stops (a second Ctrl-C, during the close) doesn't cut the
        stop half way: killing the group then would leave what a `detached` start left running,
        whose only end is its `stop`. The wait goes on to the same bound, and the interrupt is
        raised once the group is gone; one more interrupt does kill it at once (D11).
        """
        launch = instance.launch
        interrupt: KeyboardInterrupt | None = None
        try:
            with contextlib.suppress(OSError):
                cast(IO[bytes], instance.proc.stdin).close()
            bound = launch.stop_timeout_s + self.grace_s + DRAIN_GRACE_S + _SLACK_S
            deadline = time.monotonic() + bound
            try:
                instance.wait_for(("stopped",), bound)
            except KeyboardInterrupt as exc:
                interrupt = exc
                instance.wait_for(("stopped",), max(0.0, deadline - time.monotonic()))
            report = self._report(instance)
        finally:
            self._reap(instance)
        if interrupt is not None:
            raise interrupt
        return report

    def _reap(self, instance: _Instance) -> None:
        """The group's id is reserved until the guard is reaped: kill first, then reap."""
        with contextlib.suppress(OSError):
            os.killpg(instance.proc.pid, signal.SIGKILL)
        instance.proc.wait()
        for pipe in (instance.proc.stdin, instance.proc.stdout):
            with contextlib.suppress(OSError):
                if pipe is not None:
                    pipe.close()
        # What the guard wrote on its error output stays next to the log; nothing, nothing stays.
        err_path = _guard_err(instance.launch)
        with contextlib.suppress(OSError):
            if err_path.stat().st_size == 0:
                err_path.unlink()
        self._release(instance.launch)

    def _report(self, instance: _Instance) -> StopReport:
        stopped = instance.said("stopped")
        exited = instance.said("exited")
        exit_code = exited if isinstance(exited, int) else None
        if isinstance(stopped, dict):
            status, left = stopped.get("stop"), stopped.get("left")
            return StopReport(
                stop=status if status in ("ok", "failed", "timeout") else "none",
                forced=bool(stopped.get("forced")),
                exit_code=exit_code,
                # None when the guard couldn't count its group: nothing known, nothing told.
                survivors=left if isinstance(left, int) and not isinstance(left, bool) else 0,
            )
        if not instance.ended:
            # The guard didn't stop within its bound: the group dies by SIGKILL.
            return StopReport(stop="timeout", forced=True, exit_code=exit_code)
        # The guard is gone and Lictor isn't: Lictor runs `stop` itself (D2).
        return StopReport(
            stop=self._stop_alone(instance.launch),
            forced=True,
            exit_code=exit_code,
            guard_lost=True,
        )

    @staticmethod
    def _stop_alone(launch: ServiceLaunch) -> StopStatus:
        if launch.stop is None:
            return "none"
        output = SubprocessRunner().run(
            launch.stop, cwd=launch.cwd, timeout_s=launch.stop_timeout_s, env=launch.env
        )
        if output.timed_out:
            return "timeout"
        return "ok" if output.returncode == 0 else "failed"

    def _release(self, launch: ServiceLaunch) -> None:
        with self._lock:
            self._handed.difference_update(launch.ports)


def _guard_err(launch: ServiceLaunch) -> Path:
    """Where the guard's error output goes: next to the instance's log."""
    return launch.log.with_name(f"{launch.log.stem}.guard.err")


def _bound_ports(count: int) -> tuple[int, ...]:
    """Bind `count` sockets at once, so they are distinct, read their ports and let them go."""
    sockets: list[socket.socket] = []
    try:
        for _ in range(count):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sockets.append(sock)
            sock.bind(("127.0.0.1", 0))
        return tuple(int(sock.getsockname()[1]) for sock in sockets)
    finally:
        for sock in sockets:
            sock.close()
