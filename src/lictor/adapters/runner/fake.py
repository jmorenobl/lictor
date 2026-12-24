"""In-memory fake implementation of CommandRunner for unit and integration testing."""

import threading
from collections.abc import Mapping, Sequence
from pathlib import Path

from lictor.application.ports import InputCommandRunner, ServiceHandle, ServiceLaunch
from lictor.domain.model import CommandOutput
from lictor.domain.services import NotStarted, StopReport


class FakeRunner(InputCommandRunner):
    """Configurable fake command runner."""

    def __init__(
        self,
        default_response: CommandOutput | None = None,
    ) -> None:
        self.default_response = default_response or CommandOutput(
            returncode=0,
            stdout="",
            stderr="",
            duration_ms=0,
        )
        self.calls: list[dict[str, object]] = []
        self._pattern_responses: dict[str, CommandOutput] = {}
        self._queue: list[CommandOutput] = []

    def set_response(self, substring: str, output: CommandOutput) -> None:
        """Register a canned response when any command argument contains `substring`."""
        self._pattern_responses[substring] = output

    def queue_response(self, output: CommandOutput) -> None:
        """Enqueue a response to be popped on consecutive calls."""
        self._queue.append(output)

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: Mapping[str, str] | None = None,
        stdin: str | None = None,
        *,
        cancel: threading.Event | None = None,
    ) -> CommandOutput:
        """Record the call and return a canned or queued response: with no process to kill, it
        ignores `cancel`."""
        self.calls.append(
            {
                "cmd": list(cmd),
                "cwd": cwd,
                "timeout_s": timeout_s,
                "env": env,
                "stdin": stdin,
            }
        )

        if self._queue:
            return self._queue.pop(0)

        cmd_str = " ".join(cmd)
        for pattern, response in self._pattern_responses.items():
            if pattern in cmd_str:
                return response

        return self.default_response


class FakeServiceHost:
    """A `ServiceHost` with a script per service, told apart by its log's name (`<id>-<n>.log`).

    `refused` never start, and `refused_first[id]` not the first that many times. `dies_after[id]`
    answers `alive` that many times before an instance is dead, and `dies_first[id]` only for its
    first instance. `forced` stop by force, `survivors` leave one process alive for the last
    SIGKILL, and `failing_stop` raise. `log_text[id]` is what the stop leaves in the log. `calls`
    keeps `("start", id)`, `("stop", id)` and `("alive", id)` in order.
    """

    def __init__(self) -> None:
        self.refused: set[str] = set()
        self.refused_first: dict[str, int] = {}
        self.failing_stop: set[str] = set()
        self.dies_after: dict[str, int] = {}
        self.dies_first: dict[str, int] = {}
        self.forced: set[str] = set()
        self.survivors: set[str] = set()
        self.log_text: dict[str, str] = {}
        self.calls: list[tuple[str, str]] = []
        self.launches: list[ServiceLaunch] = []
        self._next_port = 40000
        self._running: dict[int, ServiceLaunch] = {}
        self._alive_left: dict[int, int] = {}

    @staticmethod
    def service_of(launch: ServiceLaunch) -> str:
        return launch.log.stem.rsplit("-", 1)[0]

    def free_ports(self, count: int) -> tuple[int, ...]:
        ports = tuple(range(self._next_port, self._next_port + count))
        self._next_port += count
        return ports

    def start(self, launch: ServiceLaunch) -> ServiceHandle | NotStarted:
        name = self.service_of(launch)
        self.calls.append(("start", name))
        self.launches.append(launch)
        left = self.refused_first.get(name, 0)
        if left:
            self.refused_first[name] = left - 1
        if name in self.refused or left:
            return NotStarted(f"{name}: no existe el programa")
        key = len(self.launches)
        self._running[key] = launch
        if name in self.dies_after:
            self._alive_left[key] = self.dies_after[name]
        elif name in self.dies_first:
            self._alive_left[key] = self.dies_first.pop(name)
        return ServiceHandle(key, 1000 + key)

    def alive(self, handle: ServiceHandle) -> bool:
        launch = self._running.get(handle.key)
        if launch is None:
            return False
        self.calls.append(("alive", self.service_of(launch)))
        left = self._alive_left.get(handle.key)
        if left is None:
            return True
        self._alive_left[handle.key] = left - 1
        return left > 0

    def stop(self, handle: ServiceHandle) -> StopReport:
        launch = self._running.pop(handle.key, None)
        if launch is None:
            return StopReport()
        name = self.service_of(launch)
        self.calls.append(("stop", name))
        if name in self.failing_stop:
            raise OSError(f"la parada de {name} falló")
        launch.log.parent.mkdir(parents=True, exist_ok=True)
        launch.log.write_text(self.log_text.get(name, f"log de {name}\n"), encoding="utf-8")
        return StopReport(
            stop="none" if launch.stop is None else "ok",
            forced=name in self.forced,
            survivors=int(name in self.survivors),
        )

    @property
    def running(self) -> int:
        """How many instances are running: none once every session closed."""
        return len(self._running)
