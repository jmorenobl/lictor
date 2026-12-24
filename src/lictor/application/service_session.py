"""The services of one clone, started when a command needs them and stopped once nothing will
(0.38.1).

A session takes, one command at a time, the steps `domain/services.py` decides: before a command,
`before_actions` (start what is down, reset what another command used); after it,
`after_actions` (stop what restarts per command, and what no later command needs). A command the
plan skipped never asks, so it starts nothing; what is still up when the session closes stops
then, whatever ended it. A session never crosses a node of the graph.

A service that fails to start gets one more try, with new ports: from outside a port taken in
between can't be told from any other failure. A second failure leaves it broken for the session,
and each command that needs it is told why, with the end of its log. A reset that fails is
replaced by a stop and a start: no command sees the state a broken reset left.

A service Lictor doesn't start (0.39.0, ADR-0031) is only asked, by `_Probed`: before each command
that needs it, ahead of any start, and after it.

It takes no snapshot of the run's state: whoever opens the session wraps it in one, `lictor check`
aside (D5 of the review).
"""

import contextlib
import math
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal, Protocol

from lictor.application.ports import ServiceHandle
from lictor.application.run_files import save_output
from lictor.domain.errors import AbandonedError
from lictor.domain.model import CommandOutput
from lictor.domain.services import (
    DOWN,
    Broken,
    Consumer,
    Declared,
    Down,
    ExternalService,
    NotStarted,
    Probe,
    Reset,
    Service,
    ServiceDown,
    ServiceState,
    ServiceUse,
    Start,
    Stop,
    StopReport,
    Up,
    after_actions,
    before_actions,
    external,
    log_tail,
    needed,
    reset_failed,
    service_died,
    service_env,
    service_not_answering,
    service_not_ready,
    service_start_failed,
    start_ended,
    started,
)

ABANDONED_SERVICE = "servicio abandonado: su lote se dejó por un fallo en otra ejecución"
# Each try of `ready` is bounded by this, and by what is left of `ready_timeout_s`.
READY_TRY_S = 10
READY_POLL_S = 0.5


@dataclass
class RunningService:
    """An instance of a service: its ports, its environment, its log, and what it holds."""

    service: Service
    ports: Mapping[str, int]
    handle: ServiceHandle
    env: Mapping[str, str]
    log: Path
    tree: Path  # the clone, where its own commands run
    number: int
    held: contextlib.ExitStack = field(default_factory=contextlib.ExitStack)
    resets: int = 0


class ServiceRunner(Protocol):
    """What a session needs to start, ask and stop instances: the verification environment."""

    def free_ports(self, count: int) -> tuple[int, ...]: ...

    def start_service(
        self,
        service: Service,
        ports: Mapping[str, int],
        tree: Path,
        log: Path,
        extra_env: Mapping[str, str] | None,
    ) -> RunningService | NotStarted: ...

    def service_command(
        self,
        running: RunningService,
        command: str,
        timeout_s: int,
        *,
        cancel: threading.Event | None = None,
    ) -> CommandOutput: ...

    def probe_command(
        self,
        service: ExternalService,
        tree: Path,
        extra_env: Mapping[str, str] | None,
        timeout_s: int,
        *,
        cancel: threading.Event | None = None,
    ) -> CommandOutput: ...

    def service_alive(self, running: RunningService) -> bool: ...

    def stop_service(self, running: RunningService) -> StopReport: ...


class NoServices:
    """The session of a clone no command needs a service in: nothing ever runs (invariant 8)."""

    def before(self, consumer: str) -> Mapping[str, str] | ServiceDown:
        return {}

    def after(self, consumer: str) -> ServiceDown | None:
        return None

    @property
    def uses(self) -> tuple[ServiceUse, ...]:
        return ()


NO_SERVICES = NoServices()


class NoOpener:
    """Opens no service for anybody: for whoever runs commands that can need none."""

    @contextlib.contextmanager
    def services(
        self,
        tree: Path,
        consumers: Sequence[Consumer],
        log_dir: Path,
        extra_env: Mapping[str, str] | None = None,
    ) -> Iterator[NoServices]:
        yield NO_SERVICES


NO_OPENER = NoOpener()


@dataclass
class _Counts:
    """What one service did in this session, counted as it happens."""

    starts: int = 0
    resets: int = 0
    start_ms: int = 0
    reset_ms: int = 0
    died: int = 0
    reset_failed: int = 0
    forced_stops: int = 0
    failed_stops: int = 0
    guard_lost: int = 0
    survivor_stops: int = 0
    broken: str | None = None
    tried: bool = False


@dataclass(frozen=True)
class SessionPlan:
    """What a session is for: the services declared, the commands in their order, the clone,
    where the logs go, and what goes over each service's environment."""

    services: Sequence[Declared]
    consumers: Sequence[Consumer]
    tree: Path
    log_dir: Path
    extra_env: Mapping[str, str] | None = None
    # Set when the batch this session's run is in was given up (0.38.2): `ready` and `reset`
    # stop at once, and the session leaves by `AbandonedError`. `stop` always runs whole.
    cancel: threading.Event | None = None


type Unready = Literal["exited", "timeout"]


@dataclass(frozen=True)
class _Waiting:
    """How a session waits: its clock, and the batch that may give it up meanwhile."""

    clock: Callable[[], float]
    sleep: Callable[[float], None]
    cancel: threading.Event | None

    def until_ready(
        self,
        command: str,
        seconds: int,
        log: Path,
        ask: Callable[[int], CommandOutput],
        alive: Callable[[], bool] = lambda: True,
    ) -> Unready | None:
        """Ask `command` until it ends with 0 within `seconds`: None, "exited" if what it asks
        for ended first, or "timeout". The last try stays in `log`."""
        deadline = self.clock() + seconds
        tries = 0
        last: CommandOutput | None = None
        try:
            while True:
                if not alive():
                    return "exited"
                left = deadline - self.clock()
                if left <= 0:
                    return "timeout"
                tries += 1
                last = self.kept(command, ask(max(1, math.ceil(min(READY_TRY_S, left)))))
                if last.returncode == 0 and not last.timed_out:
                    return None
                self._pause()
        finally:
            if last is not None:
                note = replace(last, stderr=f"{last.stderr}\n[intentos de ready: {tries}]")
                save_output(log, [command], note)

    def kept(self, command: str, output: CommandOutput) -> CommandOutput:
        """What a command of the session said, unless its batch was given up: then nothing is
        read of it."""
        if self.cancel is not None and (output.abandoned or self.cancel.is_set()):
            raise AbandonedError(f"{command}: {ABANDONED_SERVICE}")
        return output

    def _pause(self) -> None:
        """The wait between two tries, cut short when the batch is given up."""
        if self.cancel is None:
            self.sleep(READY_POLL_S)
        elif self.cancel.wait(READY_POLL_S):
            raise AbandonedError(ABANDONED_SERVICE)


@dataclass
class _ProbeCounts:
    """What probing one service gave in this session."""

    probes: int = 0
    probe_ms: int = 0
    unanswered: int = 0


class _Probed:
    """The services of the plan Lictor doesn't start: asked, and never touched (ADR-0031)."""

    def __init__(self, runner: ServiceRunner, plan: SessionPlan, waiting: _Waiting) -> None:
        self.runner = runner
        self.plan = plan
        self.waiting = waiting
        self._services = {service.id: service for service in external(plan.services)}
        self._counts = {name: _ProbeCounts() for name in self._services}
        self._answered: dict[str, str] = {}  # the last command each one answered before

    def before(self, name: str, order: str) -> ServiceDown | None:
        """Ask it before a command: None when it answers."""
        down = self._ask(name)
        if down is None:
            self._answered[name] = order
        return down

    def after(self, name: str) -> ServiceDown | None:
        """Ask it again once the command ended."""
        down = self._ask(name)
        return None if down is None else replace(down, after=True)

    def use(self, name: str) -> ServiceUse | None:
        """What probing it gave, if it was."""
        counts = self._counts.get(name)
        return None if counts is None or not counts.probes else ServiceUse(name, **vars(counts))

    def _ask(self, name: str) -> ServiceDown | None:
        service, counts = self._services[name], self._counts[name]
        log = self.plan.log_dir / "services" / f"{name}.ready.log"
        began = self.waiting.clock()

        def ask(bound: int) -> CommandOutput:
            tree, extra, cancel = self.plan.tree, self.plan.extra_env, self.plan.cancel
            return self.runner.probe_command(service, tree, extra, bound, cancel=cancel)

        unready = self.waiting.until_ready(service.ready, service.ready_timeout_s, log, ask)
        counts.probes += 1
        counts.probe_ms += int((self.waiting.clock() - began) * 1000)
        if unready is None:
            return None
        counts.unanswered += 1
        reason = service_not_answering(name, service.ready_timeout_s, log_tail(_read(log)))
        order = self._answered.get(name)
        return ServiceDown(name, reason, True, answered=order is not None, order=order or "")


class ServiceSession:
    """The services of one clone, for the commands of one plan."""

    def __init__(
        self,
        runner: ServiceRunner,
        plan: SessionPlan,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.runner = runner
        self.declared = tuple(plan.services)
        self.services = started(plan.services)
        self.consumers = tuple(plan.consumers)
        self.tree = plan.tree
        self.log_dir = plan.log_dir
        self.extra_env = plan.extra_env
        self.cancel = plan.cancel
        self.clock = clock
        self._waiting = _Waiting(clock, sleep, plan.cancel)
        self._probed = _Probed(runner, plan, self._waiting)
        self._states: dict[str, ServiceState] = {}
        self._running: dict[str, RunningService] = {}
        self._order: list[str] = []  # the running ones, in the order they started
        self._counts = {service.id: _Counts() for service in self.services}
        self._numbers: dict[str, int] = {}
        self._cursor = 0

    @property
    def uses(self) -> tuple[ServiceUse, ...]:
        """What each service some command asked for did, in the order `services` declares."""
        found = (self._use(service.id) for service in self.declared)
        return tuple(use for use in found if use is not None)

    def _use(self, name: str) -> ServiceUse | None:
        counts = self._counts.get(name)
        if counts is None:
            return self._probed.use(name)
        if not counts.tried:
            return None
        return ServiceUse(name, **{k: v for k, v in vars(counts).items() if k != "tried"})

    def before(self, consumer: str) -> Mapping[str, str] | ServiceDown:
        """Ask what Lictor doesn't start, then start or reset what the command needs: its
        variables, or the first service missing. Nothing starts while one doesn't answer."""
        index = self._find(consumer)
        if index is None:
            return {}
        command = self.consumers[index]
        self._check_alive(command)
        for action in before_actions(command, self._states, self.declared):
            if isinstance(action, Probe):
                silent = self._probed.before(action.service, command.id)
                if silent is not None:
                    return silent
            elif isinstance(action, Start):
                self._start(self._service(action.service))
            elif isinstance(action, Reset):
                self._reset(self._service(action.service))
        return self._variables(command)

    def _variables(self, command: Consumer) -> Mapping[str, str] | ServiceDown:
        env: dict[str, str] = {}
        for service in needed(command, self.services):
            state = self._states.get(service.id, DOWN)
            if isinstance(state, Broken):
                return ServiceDown(service.id, state.reason)
            running = self._running[service.id]
            env.update(service_env(service, running.ports))
        return env

    def after(self, consumer: str) -> ServiceDown | None:
        """The command ended: the first service it needed that died meanwhile, if one did, or
        that Lictor doesn't start and no longer answers, which goes first; then stop what no later
        command needs."""
        index = self._find(consumer)
        if index is None:
            return None
        command = self.consumers[index]
        died = self._check_alive(command)
        for service in needed(command, self.services):
            if isinstance(self._states.get(service.id), Up):
                self._states[service.id] = Up(used=True)
        silent: ServiceDown | None = None
        for action in after_actions(index, self.consumers, self._states, self.declared):
            if isinstance(action, Stop):
                self._stop(action.service)
            else:
                silent = silent or self._probed.after(action.service)
        self._cursor = index + 1
        return silent or died

    def close(self) -> None:
        """Stop everything still up, the last started first; one that fails doesn't keep the
        rest running, and the first failure is raised once all were tried."""
        failure: BaseException | None = None
        for name in reversed(list(self._order)):
            try:
                self._stop(name)
            except BaseException as exc:
                failure = failure or exc
        if failure is not None:
            raise failure

    def _find(self, consumer: str) -> int | None:
        """The command's place in the plan, at the cursor or after it: skipped ones ask nothing."""
        for index in range(self._cursor, len(self.consumers)):
            if self.consumers[index].id == consumer:
                return index
        return None

    def _service(self, name: str) -> Service:
        return next(service for service in self.services if service.id == name)

    def _check_alive(self, command: Consumer) -> ServiceDown | None:
        """Find dead what the command needs: stopped, counted, and down to start again."""
        died: ServiceDown | None = None
        for service in needed(command, self.services):
            running = self._running.get(service.id)
            if running is None or self.runner.service_alive(running):
                continue
            self._counts[service.id].died += 1
            self._stop(service.id)
            died = died or ServiceDown(service.id, service_died(service.id))
        return died

    def _start(self, service: Service) -> None:
        """Start it, once more with new ports if it fails; twice failed, it is broken."""
        counts = self._counts[service.id]
        counts.tried = True
        reason = ""
        for _ in range(2):
            began = self.clock()
            result = self._launch(service)
            if isinstance(result, str):
                reason = result
                continue
            counts.starts += 1
            counts.start_ms += int((self.clock() - began) * 1000)
            self._states[service.id] = Up()
            self._ready_reached(result)
            return
        counts.broken = reason
        self._states[service.id] = Broken(reason)

    def _launch(self, service: Service) -> RunningService | str:
        """One instance, up to its `ready`; or why not, the end of its log included."""
        number = self._numbers.get(service.id, 0) + 1
        self._numbers[service.id] = number
        ports = dict(zip(service.ports, self.runner.free_ports(len(service.ports)), strict=True))
        log = self.log_dir / "services" / f"{service.id}-{number}.log"
        started = self.runner.start_service(service, ports, self.tree, log, self.extra_env)
        if isinstance(started, NotStarted):
            return service_start_failed(service.id, started.reason, "")
        self._running[service.id] = started
        self._order.append(service.id)
        ready = self._wait_ready(started)
        if ready is None:
            return started
        report = self._stop(service.id)
        tail = log_tail(_read(log))
        if ready == "exited":
            return service_start_failed(service.id, start_ended(report.exit_code), tail)
        return service_not_ready(service.id, service.ready_timeout_s, tail)

    def _wait_ready(self, running: RunningService) -> Unready | None:
        """Ask `ready` until it ends with 0 within `ready_timeout_s`: None, "exited" if `start`
        ended first, or "timeout"."""
        service = running.service
        return self._waiting.until_ready(
            service.ready,
            service.ready_timeout_s,
            running.log.with_suffix(".ready.log"),
            lambda bound: self._command(running, service.ready, bound),
            lambda: self.runner.service_alive(running),
        )

    def _ready_reached(self, running: RunningService) -> None:
        """A service just answered its `ready`: where a measure, or a test, can step in."""

    def _reset(self, service: Service) -> None:
        running = self._running[service.id]
        counts = self._counts[service.id]
        reset = service.reset or ""
        running.resets += 1
        began = self.clock()
        output = self._command(running, reset, service.reset_timeout_s)
        log = running.log.with_name(f"{running.log.stem}.reset-{running.resets}.log")
        save_output(log, [reset], output)
        if output.returncode == 0 and not output.timed_out:
            counts.resets += 1
            counts.reset_ms += int((self.clock() - began) * 1000)
            self._states[service.id] = Up()
            return
        counts.reset_failed += 1
        why = "sin tiempo" if output.timed_out else f"código {output.returncode}"
        output_note = reset_failed(service.id, why)
        save_output(log, [reset], replace(output, stderr=f"{output.stderr}\n{output_note}"))
        self._stop(service.id)
        self._start(service)

    def _command(self, running: RunningService, command: str, timeout_s: int) -> CommandOutput:
        """`ready` or `reset`, abandoned with the session's batch: then no state is read of it."""
        if self.cancel is None:
            return self.runner.service_command(running, command, timeout_s)
        output = self.runner.service_command(running, command, timeout_s, cancel=self.cancel)
        return self._waiting.kept(command, output)

    def _stop(self, name: str) -> StopReport:
        """Stop the instance and let go of what it held, however its stop ended."""
        running = self._running.pop(name)
        self._order.remove(name)
        self._states[name] = Down()
        counts = self._counts[name]
        try:
            report = self.runner.stop_service(running)
        finally:
            running.held.close()
        counts.forced_stops += int(report.forced)
        counts.failed_stops += int(report.stop in ("failed", "timeout"))
        counts.guard_lost += int(report.guard_lost)
        counts.survivor_stops += int(report.survivors > 0)
        return report


def _read(log: Path) -> str:
    try:
        return log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
