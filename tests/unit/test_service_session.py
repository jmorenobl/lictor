"""A session takes the steps the domain decides around each command of one clone (0.38.1): it
starts lazily, resets or restarts between commands, stops everything when it closes, retries a
start once with new ports, and tells a command why its service isn't there."""

import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from lictor.adapters.runner.fake import FakeRunner
from lictor.application.service_session import (
    NO_SERVICES,
    READY_POLL_S,
    ServiceSession,
    SessionPlan,
)
from lictor.domain.controls import ACCEPTANCE_ID
from lictor.domain.errors import AbandonedError
from lictor.domain.model import CommandOutput
from lictor.domain.services import Consumer, Service, ServiceDown, ServiceUse
from tests.environments import APP, OutsideApp, PlainEnvironment

API = Service("api", "serve {port.http}", "ready {port.http}", ports=("http",))
API_RESET = Service(
    "api", "serve {port.http}", "ready {port.http}", reset="reset {port.http}", ports=("http",)
)
DB = Service("db", "db", "db-ready", stateless=True)
PLAN = [Consumer("lint"), Consumer("db", ("api",)), Consumer(ACCEPTANCE_ID, ("api",))]


def _env(*services: Service, runner: FakeRunner | None = None) -> PlainEnvironment:
    return PlainEnvironment(runner or FakeRunner(), services=services)


def _run_plan(env: PlainEnvironment, tmp_path: Path, plan: list[Consumer]) -> list[object]:
    told: list[object] = []
    with env.services(tmp_path, plan, tmp_path / "step") as gate:
        for consumer in plan:
            told.append(gate.before(consumer.id))
            told.append(gate.after(consumer.id))
    return told


def test_nothing_starts_for_a_plan_that_needs_nothing(tmp_path: Path) -> None:
    env = _env(API)

    with env.services(tmp_path, [Consumer("lint")], tmp_path) as gate:
        assert gate is NO_SERVICES
        assert gate.before("lint") == {}
        assert gate.after("lint") is None
        assert gate.uses == ()
    assert env.host.calls == []


def test_a_service_starts_for_the_first_command_that_needs_it(tmp_path: Path) -> None:
    env = _env(API)

    with env.services(tmp_path, PLAN, tmp_path / "step") as gate:
        assert gate.before("lint") == {}
        assert env.host.calls == []
        assert gate.before("db") == {"LICTOR_SERVICE_API_PORT_HTTP": "40000"}
        assert env.host.launches[0].start == ("serve", "40000")
        assert env.host.launches[0].log == tmp_path / "step" / "services" / "api-1.log"


def test_without_reset_it_starts_again_for_each_command(tmp_path: Path) -> None:
    env = _env(API)

    told = _run_plan(env, tmp_path, PLAN)

    starts = [call for call in env.host.calls if call[0] != "alive"]
    assert starts == [("start", "api"), ("stop", "api"), ("start", "api"), ("stop", "api")]
    assert told[4] == {"LICTOR_SERVICE_API_PORT_HTTP": "40001"}  # new ports for the new one
    assert env.sessions[0].uses == (ServiceUse("api", starts=2, start_ms=0),)
    assert env.host.running == 0


def test_with_reset_it_starts_once_and_resets_between_commands(tmp_path: Path) -> None:
    runner = FakeRunner()
    env = _env(API_RESET, runner=runner)

    _run_plan(env, tmp_path, PLAN)

    assert [c for c in env.host.calls if c[0] != "alive"] == [("start", "api"), ("stop", "api")]
    assert [call["cmd"] for call in runner.calls] == [
        ["ready", "40000"],
        ["reset", "40000"],
    ]
    (use,) = env.sessions[0].uses
    assert (use.starts, use.resets) == (1, 1)
    assert (tmp_path / "step" / "services" / "api-1.reset-1.log").is_file()
    assert (tmp_path / "step" / "services" / "api-1.ready.log").is_file()


def test_a_reset_that_fails_is_replaced_by_a_stop_and_a_start(tmp_path: Path) -> None:
    runner = FakeRunner()
    runner.set_response("reset", CommandOutput(returncode=1, stdout="", stderr="", duration_ms=0))
    env = _env(API_RESET, runner=runner)

    told = _run_plan(env, tmp_path, PLAN)

    assert told[4] == {"LICTOR_SERVICE_API_PORT_HTTP": "40001"}
    (use,) = env.sessions[0].uses
    assert (use.starts, use.resets, use.reset_failed) == (2, 0, 1)
    assert env.host.running == 0


def test_a_skipped_command_starts_nothing_and_the_last_that_asks_stops_it(tmp_path: Path) -> None:
    env = _env(API_RESET)

    with env.services(tmp_path, PLAN, tmp_path) as gate:
        gate.before(ACCEPTANCE_ID)  # `db` was skipped: it never asked
        gate.after(ACCEPTANCE_ID)
        assert env.host.running == 0
    assert [c for c in env.host.calls if c[0] != "alive"] == [("start", "api"), ("stop", "api")]


def test_closing_stops_what_is_up_even_after_an_exception(tmp_path: Path) -> None:
    env = _env(API_RESET, DB)
    plan = [Consumer("x", ("api", "db")), Consumer(ACCEPTANCE_ID, ("api",))]

    def explode() -> None:
        with env.services(tmp_path, plan, tmp_path) as gate:
            gate.before("x")
            raise RuntimeError("un control explotó")

    with pytest.raises(RuntimeError):
        explode()

    assert env.host.running == 0
    stops = [name for kind, name in env.host.calls if kind == "stop"]
    assert stops == ["db", "api"]  # the last started first


def test_a_stop_that_raises_does_not_keep_the_rest_running(tmp_path: Path) -> None:
    env = _env(API_RESET, DB)
    env.host.failing_stop.add("db")
    plan = [Consumer("x", ("api", "db")), Consumer(ACCEPTANCE_ID, ("api", "db"))]

    with pytest.raises(OSError, match="db"), env.services(tmp_path, plan, tmp_path) as gate:
        gate.before("x")

    assert ("stop", "api") in env.host.calls  # tried after the one that raised


def test_a_start_that_fails_once_is_tried_again_with_new_ports(tmp_path: Path) -> None:
    env = _env(API)
    env.host.refused_first["api"] = 1

    with env.services(tmp_path, PLAN, tmp_path / "step") as gate:
        told = gate.before("db")

    assert told == {"LICTOR_SERVICE_API_PORT_HTTP": "40001"}
    assert [launch.log.name for launch in env.host.launches] == ["api-1.log", "api-2.log"]
    assert env.sessions[0].uses == (ServiceUse("api", starts=1),)


def test_twice_failed_it_is_broken_and_never_tried_again_in_the_session(tmp_path: Path) -> None:
    env = _env(API)
    env.host.refused.add("api")

    told = _run_plan(env, tmp_path, PLAN)

    assert isinstance(told[2], ServiceDown)
    assert told[2].service == "api"
    assert "no arrancó: api: no existe el programa" in told[2].reason
    assert told[4] == told[2]
    assert [c for c in env.host.calls if c[0] == "start"] == [("start", "api")] * 2
    (use,) = env.sessions[0].uses
    assert use.broken == told[2].reason
    assert use.starts == 0


def test_a_ready_that_never_answers_is_not_ready_and_tells_the_end_of_its_log(
    tmp_path: Path,
) -> None:
    runner = FakeRunner(CommandOutput(returncode=1, stdout="", stderr="", duration_ms=0))
    env = _env(runner=runner)
    env.host.log_text["api"] = "\n".join(f"línea {n}" for n in range(60)) + "\n"
    service = Service("api", "serve", "ready", ready_timeout_s=3)
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    session = ServiceSession(
        env,
        SessionPlan([service], [Consumer("x", ("api",))], tmp_path, tmp_path),
        clock=lambda: now[0],
        sleep=sleep,
    )
    told = session.before("x")
    session.close()

    assert isinstance(told, ServiceDown)
    assert told.reason.startswith("El servicio 'api' no estuvo listo en 3 s")
    assert "línea 59" in told.reason
    assert "línea 19\n" not in told.reason  # only its last 40 lines
    assert len(runner.calls) == 12  # every half second, twice
    ready_log = (tmp_path / "services" / "api-2.ready.log").read_text()
    assert "[intentos de ready: 6]" in ready_log


def test_a_start_that_ends_before_ready_fails_at_once(tmp_path: Path) -> None:
    env = _env(API)
    env.host.dies_after["api"] = 0

    with env.services(tmp_path, PLAN, tmp_path) as gate:
        told = gate.before("db")

    assert isinstance(told, ServiceDown)
    assert "start terminó antes de estar listo" in told.reason
    assert env.host.running == 0


def test_a_service_found_dead_after_a_command_is_told_and_started_again(tmp_path: Path) -> None:
    env = _env(API_RESET)
    env.host.dies_first["api"] = 1  # alive for its ready, dead when the command ends

    told = _run_plan(env, tmp_path, PLAN)

    assert isinstance(told[3], ServiceDown)
    assert "murió mientras corría la orden" in told[3].reason
    (use,) = env.sessions[0].uses
    assert (use.died, use.starts) == (1, 2)
    assert env.host.running == 0


def test_forced_stops_are_counted(tmp_path: Path) -> None:
    env = _env(API)
    env.host.forced.add("api")

    _run_plan(env, tmp_path, PLAN)

    (use,) = env.sessions[0].uses
    assert use.forced_stops == 2
    assert use.troubled


def test_stops_that_left_processes_alive_are_counted(tmp_path: Path) -> None:
    env = _env(API)
    env.host.survivors.add("api")

    _run_plan(env, tmp_path, PLAN)

    (use,) = env.sessions[0].uses
    assert (use.survivor_stops, use.forced_stops) == (2, 0)
    assert not use.troubled


def test_what_the_session_puts_over_each_service_reaches_it(tmp_path: Path) -> None:
    env = _env(API)

    with env.services(tmp_path, PLAN, tmp_path, {"TMPDIR": "/t/x"}) as gate:
        gate.before("db")

    assert env.host.launches[0].env == {"TMPDIR": "/t/x", "LICTOR_SERVICE_API_PORT_HTTP": "40000"}


class _TimedRunner(FakeRunner):
    """A runner whose commands take time on the session's clock: `takes[word]` seconds for each
    command whose first word is `word`."""

    def __init__(self, now: list[float], takes: dict[str, float]) -> None:
        super().__init__()
        self.now = now
        self.takes = takes

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: Mapping[str, str] | None = None,
        stdin: str | None = None,
    ) -> CommandOutput:
        self.now[0] += self.takes.get(cmd[0], 0.0)
        return super().run(cmd, cwd, timeout_s, env, stdin)


def _timed_session(
    tmp_path: Path, service: Service, runner: _TimedRunner, now: list[float]
) -> ServiceSession:
    def sleep(seconds: float) -> None:
        now[0] += seconds

    return ServiceSession(
        _env(service, runner=runner),
        SessionPlan([service], PLAN, tmp_path, tmp_path / "step"),
        clock=lambda: now[0],
        sleep=sleep,
    )


def test_a_start_is_measured_from_its_launch_to_its_ready(tmp_path: Path) -> None:
    now = [0.0]
    runner = _TimedRunner(now, {"ready": 0.25})
    failed = CommandOutput(returncode=1, stdout="", stderr="", duration_ms=0)
    runner.queue_response(failed)
    runner.queue_response(failed)
    session = _timed_session(tmp_path, API_RESET, runner, now)

    session.before("db")
    session.close()

    # Three tries of 0.25 s, and the two waits of 0.5 s between them.
    assert session.uses == (ServiceUse("api", starts=1, start_ms=1750),)


def test_a_reset_is_measured_by_what_it_took(tmp_path: Path) -> None:
    now = [0.0]
    runner = _TimedRunner(now, {"reset": 0.75})
    session = _timed_session(tmp_path, API_RESET, runner, now)

    for consumer in PLAN:
        session.before(consumer.id)
        session.after(consumer.id)
    session.close()

    assert session.uses == (ServiceUse("api", starts=1, resets=1, reset_ms=750),)


# 0.38.2: a session whose batch was given up leaves `ready` and `reset` at once, by
# `AbandonedError`, and still stops what it started.


def _abandoned_output() -> CommandOutput:
    return CommandOutput(returncode=-9, stdout="", stderr="", duration_ms=0, abandoned=True)


def test_without_a_cancel_the_commands_of_a_service_get_none(tmp_path: Path) -> None:
    env = _env(API_RESET)

    _run_plan(env, tmp_path, PLAN)

    assert env.cancels
    assert set(env.cancels) == {None}


def test_an_abandoned_ready_leaves_by_abandoned_and_stops_the_service(tmp_path: Path) -> None:
    runner = FakeRunner()
    runner.set_response("ready", _abandoned_output())
    env = _env(API, runner=runner)
    cancel = threading.Event()

    with (
        pytest.raises(AbandonedError),
        env.services(tmp_path, PLAN, tmp_path / "step", cancel=cancel) as gate,
    ):
        gate.before("db")

    assert env.cancels == [cancel]
    assert ("stop", "api") in env.host.calls
    assert env.host.running == 0


def test_an_abandoned_reset_leaves_by_abandoned_and_stops_the_service(tmp_path: Path) -> None:
    runner = FakeRunner()
    runner.set_response("reset", _abandoned_output())
    env = _env(API_RESET, runner=runner)

    with env.services(tmp_path, PLAN, tmp_path / "step", cancel=threading.Event()) as gate:
        gate.before("db")
        gate.after("db")
        with pytest.raises(AbandonedError):
            gate.before(ACCEPTANCE_ID)

    assert env.host.calls[-1] == ("stop", "api")
    assert env.host.running == 0


def test_a_cancel_already_set_stops_after_the_ready_it_cut(tmp_path: Path) -> None:
    cancel = threading.Event()
    cancel.set()
    runner = FakeRunner(CommandOutput(returncode=1, stdout="", stderr="", duration_ms=0))
    env = _env(API, runner=runner)

    with (
        pytest.raises(AbandonedError),
        env.services(tmp_path, PLAN, tmp_path / "step", cancel=cancel) as gate,
    ):
        gate.before("db")

    assert [call["cmd"] for call in runner.calls] == [["ready", "40000"]]
    assert env.host.running == 0


def test_a_cancel_set_while_ready_keeps_failing_ends_the_wait_at_once(tmp_path: Path) -> None:
    """`ready` never passes and the test's clock never moves, so only the cancel can end the
    session: it does, well before a single wait between tries would."""
    cancel = threading.Event()
    runner = FakeRunner(CommandOutput(returncode=1, stdout="", stderr="", duration_ms=0))
    env = _env(API, runner=runner)
    timer = threading.Timer(0.05, cancel.set)
    began = time.monotonic()
    timer.start()

    with (
        pytest.raises(AbandonedError),
        env.services(tmp_path, PLAN, tmp_path / "step", cancel=cancel) as gate,
    ):
        gate.before("db")

    assert time.monotonic() - began < 0.05 + READY_POLL_S
    assert env.host.running == 0


def test_a_ready_that_fails_with_a_cancel_unset_waits_by_the_event(tmp_path: Path) -> None:
    """With a cancel that nobody sets, the pause waits on the event, not the session's sleep:
    the second try of `ready` still comes."""
    cancel = threading.Event()
    runner = FakeRunner()
    runner.queue_response(CommandOutput(returncode=1, stdout="", stderr="", duration_ms=0))
    env = _env(API, runner=runner)

    with env.services(tmp_path, PLAN, tmp_path / "step", cancel=cancel) as gate:
        gate.before("db")

    assert [call["cmd"] for call in runner.calls] == [["ready", "40000"], ["ready", "40000"]]


# --- 0.39.0 (ADR-0031): what Lictor doesn't start is asked before and after, and never touched.

APP_PLAN = [Consumer("unit", ("app",)), Consumer(ACCEPTANCE_ID, ("app",))]


def test_an_external_service_is_asked_before_and_after_each_command_and_never_started(
    tmp_path: Path,
) -> None:
    app = OutsideApp(FakeRunner())
    env = PlainEnvironment(app, services=(APP,))

    told = _run_plan(env, tmp_path, APP_PLAN)

    assert told == [{}, None, {}, None]
    assert app.probes == [True] * 4
    assert env.host.calls == []
    assert env.sessions[0].uses == (ServiceUse("app", probes=4),)
    assert (tmp_path / "step" / "services" / "app.ready.log").is_file()


def test_one_that_never_answered_is_told_as_such_and_starts_nothing(tmp_path: Path) -> None:
    app = OutsideApp(FakeRunner())
    app.up = False
    env = PlainEnvironment(app, services=(API, APP))

    with env.services(tmp_path, [Consumer("int", ("api", "app"))], tmp_path) as gate:
        down = gate.before("int")

    assert isinstance(down, ServiceDown)
    assert (down.service, down.external, down.answered, down.after) == ("app", True, False, False)
    assert "no terminó con 0 en 1 s" in down.reason
    assert "rechazada" in down.reason
    assert env.host.calls == []
    (use,) = env.sessions[0].uses
    assert (use.probes, use.unanswered, use.probe_ms) == (1, 1, 1000)


def test_one_that_goes_silent_says_after_which_command(tmp_path: Path) -> None:
    app = OutsideApp(FakeRunner(), falls=lambda cmd: cmd[0] == "unit")
    env = PlainEnvironment(app, services=(APP,))

    with env.services(tmp_path, APP_PLAN, tmp_path) as gate:
        assert gate.before("unit") == {}
        env.run(["unit"], tmp_path, 1)
        after = gate.after("unit")
        before_next = gate.before(ACCEPTANCE_ID)

    assert isinstance(after, ServiceDown)
    assert (after.answered, after.order, after.after) == (True, "unit", True)
    assert isinstance(before_next, ServiceDown)
    assert (before_next.answered, before_next.order, before_next.after) == (True, "unit", False)


def test_a_silent_external_service_goes_before_one_of_lictors_that_died(tmp_path: Path) -> None:
    app = OutsideApp(FakeRunner(), falls=lambda _cmd: True)
    env = PlainEnvironment(app, services=(API_RESET, APP))
    env.host.dies_first["api"] = 1

    with env.services(tmp_path, [Consumer("int", ("api", "app"))], tmp_path) as gate:
        gate.before("int")
        env.run(["int"], tmp_path, 1)
        down = gate.after("int")

    assert isinstance(down, ServiceDown)
    assert down.service == "app"
    assert env.host.running == 0


def test_an_abandoned_probe_leaves_by_abandoned(tmp_path: Path) -> None:
    app = OutsideApp(FakeRunner())
    env = PlainEnvironment(app, services=(APP,))
    cancel = threading.Event()
    cancel.set()

    with (
        pytest.raises(AbandonedError),
        env.services(tmp_path, APP_PLAN, tmp_path, cancel=cancel) as gate,
    ):
        gate.before("unit")
    assert env.cancels == [cancel]
