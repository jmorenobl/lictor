"""A verification environment for tests that verify without building one."""

import contextlib
import shlex
import threading
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

from lictor.adapters.runner.fake import FakeServiceHost
from lictor.application.ports import CommandRunner, ServiceGate, ServiceLaunch
from lictor.application.service_session import (
    NO_SERVICES,
    RunningService,
    ServiceSession,
    SessionPlan,
)
from lictor.domain.model import CommandOutput
from lictor.domain.services import (
    Consumer,
    NotStarted,
    Service,
    StopReport,
    fill_ports,
    service_env,
)


class PlainEnvironment:
    """Runs each command with the runner as it is: nothing to build, and nothing ever changes.

    `installed_plugins` is what the commands would load; none unless a test says otherwise.
    `services` are the services declared, kept alive by `host` (a `FakeServiceHost` unless a test
    gives another); `sessions` keeps every session that started something.
    """

    def __init__(
        self,
        runner: CommandRunner,
        installed_plugins: Sequence[str] = (),
        services: Sequence[Service] = (),
        host: FakeServiceHost | None = None,
    ) -> None:
        self.runner = runner
        self._installed_plugins = tuple(installed_plugins)
        self.declared = tuple(services)
        self.host = host or FakeServiceHost()
        self.sessions: list[ServiceSession] = []
        self.opened: list[tuple[Path, tuple[Consumer, ...], Mapping[str, str] | None]] = []
        self.cancels: list[threading.Event | None] = []

    @property
    def installed_plugins(self) -> tuple[str, ...]:
        return self._installed_plugins

    def ensure(self, run_id: str) -> str | None:
        return None

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None,
        extra_env: Mapping[str, str] | None = None,
        *,
        cancel: threading.Event | None = None,
    ) -> CommandOutput:
        # What only Lictor sets, as the variable of what is due, reaches the command (ADR-0026).
        self.cancels.append(cancel)
        if extra_env:
            return self.runner.run(cmd, cwd=cwd, timeout_s=timeout_s, env=dict(extra_env))
        return self.runner.run(cmd, cwd=cwd, timeout_s=timeout_s)

    @contextlib.contextmanager
    def services(
        self,
        tree: Path,
        consumers: Sequence[Consumer],
        log_dir: Path,
        extra_env: Mapping[str, str] | None = None,
        *,
        cancel: threading.Event | None = None,
    ) -> Iterator[ServiceGate]:
        self.opened.append((tree, tuple(consumers), extra_env))
        if not any(consumer.needs for consumer in consumers):
            yield NO_SERVICES
            return
        clock = _Clock()
        session = ServiceSession(
            self,
            SessionPlan(self.declared, consumers, tree, log_dir, extra_env, cancel),
            sleep=clock.sleep,
            clock=clock.now,
        )
        self.sessions.append(session)
        try:
            yield session
        finally:
            session.close()

    def free_ports(self, count: int) -> tuple[int, ...]:
        return self.host.free_ports(count)

    def start_service(
        self,
        service: Service,
        ports: Mapping[str, int],
        tree: Path,
        log: Path,
        extra_env: Mapping[str, str] | None,
    ) -> RunningService | NotStarted:
        env = {**(extra_env or {}), **service_env(service, ports)}
        stop = None if service.stop is None else tuple(shlex.split(service.stop))
        launch = ServiceLaunch(
            start=tuple(shlex.split(fill_ports(service.start, ports))),
            stop=stop,
            cwd=tree,
            env=env,
            log=log,
            workdir=tree,
            ports=tuple(ports.values()),
        )
        started = self.host.start(launch)
        if isinstance(started, NotStarted):
            return started
        return RunningService(service, dict(ports), started, env, log, tree, 1)

    def service_command(
        self,
        running: RunningService,
        command: str,
        timeout_s: int,
        *,
        cancel: threading.Event | None = None,
    ) -> CommandOutput:
        self.cancels.append(cancel)
        tokens = shlex.split(fill_ports(command, running.ports))
        return self.runner.run(tokens, cwd=running.tree, timeout_s=timeout_s, env=running.env)

    def service_alive(self, running: RunningService) -> bool:
        return self.host.alive(running.handle)

    def stop_service(self, running: RunningService) -> StopReport:
        return self.host.stop(running.handle)


class _Clock:
    """A test's time: it moves only when the session waits between two tries of `ready`, so
    nothing a session measures depends on how fast the machine runs the test."""

    def __init__(self) -> None:
        self._now = 0.0

    def now(self) -> float:
        return self._now

    def sleep(self, seconds: float) -> None:
        self._now += seconds
