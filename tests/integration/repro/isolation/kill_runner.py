"""Run `lictor run` in a process of its own, standing still at one point until it gets killed.

Usage: python kill_runner.py <project> <profiles> <mode> <flags dir> [<point> <marker> [<release>]]

It runs as `lictor run` from the person's checkout: in a worktree of its own, created or found
through the index, with `LICTOR_KILL_BRANCH` as `--branch`. With `LICTOR_KILL_IN_PLACE` set it
runs in `<project>` itself, as inside a linked worktree.

A point is `<node>:antes`, `<node>:durante` or `<node>:despues`, or `red_check:registro`: the
branch has advanced inside the red check and the checkpoint doesn't know it yet. On reaching it
the process creates the marker and sleeps, so the test can send a real SIGKILL at exactly that
moment. With a release file it goes on as soon as that file exists. Without a point it runs to
the end: that is the resume. In the mode `refactor` every green gets a refactor that changes the
code and keeps what it does (ADR-0010). In the mode `conflicto` the driver declares a conflict on
a pending scenario, so the run pauses after the seal (0.32.0); `LICTOR_KILL_CONFLICT` is the
decision it is launched with, as `--conflict` gives it: `dismiss`, or `hold:<ID>,<ID>`. Three
points belong to that mode: `pause:sellado`, the red check's checkpoint written and the pause's
interrupt not reached yet; `pause:decision`, the decision applied and not yet in the checkpoint;
and `pick_next:decidida`, the first step after its checkpoint. In the mode `afirmar` (0.33.0) the
code already meets IVA-001, registered by hand before its specification changed: a fresh driver
seals without it, and the run pauses at its end for a person's assertion; `LICTOR_KILL_ASSERT` is
the assertion it is launched with, as `--assert <ID>` answered «y» at a terminal gives it (`none`
for `--no-assert`).
Its points: `red_check:sin_afirmar`, the seal that left it to assert not yet in the checkpoint;
`assert_scenarios:despues`, the probe at the end done; `pause:afirmacion`, the assertion applied
and its event written, not yet in the checkpoint; `commit_assertions:despues`, the branch
moved to the assertion's commit; and `assert_scenarios:segunda_pasada`, inside the second run of
the blocking controls before IVA-001 is asked about, a person's test waiting for it (ADR-0026):
a command of it has run in its clean clone, which is still there. In the mode `reparar` (0.33.0)
the driver's first attempt adds a suppression, which L0 rejects, and its retry, finding that
attempt in its copy, takes it out: the point `build_driver:reparando` is inside that retry. Its
resume repeats the call from the same attempt; one from HEAD would add the suppression again and
run out of attempts. In the modes `head` and `head_rejected` (0.36.0) HEAD already holds a
driver that names every pending scenario, so the red check judges it with no agent call first
(attempt 0): in `head` it seals, and in `head_rejected` it has no test of IVA-003 and the
mapping rejects it, so the driver's call repairs it. Their points: `red_check:head_durante`, a
command of attempt 0 has run in its clean clone; `red_check:head_sellado`, attempt 0 sealed and
not in the checkpoint; `red_check:head_rejected`, attempt 0 rejected and not in it.
In the mode `consolidate` (0.36.0) each green plants a finding its refactor
leaves, and the consolidation at the end of the run removes them all in one attempt: its points
are `consolidate:*`, `verify_consolidation:*` and `commit_consolidation:*`. In the mode
`run_stage` (0.38.0) the project's `unit` and `coverage` run at the run's end (`"stage": "run"`):
`verify_run` runs them once over the last HEAD, and its points are `verify_run:*`, the
`durante` one with a command of it run in its clean clone.
In the mode `servicio` (0.38.1) the project has an HTTP service `api` that a control and the
acceptance need (`with_service`): the point `verify:servicio` is inside an attempt's
verification, the service just answered its `ready` in the clean clone, and the marker holds its
pid, its group (the guard's), its port and the clone, so the case can check that the SIGKILL to
Lictor leaves none of it.
"""

import json
import os
import sys
import time
from collections.abc import Callable
from functools import partial, wraps
from pathlib import Path
from typing import Any

from lictor import cli
from lictor.adapters.config import loader
from lictor.adapters.spec.gherkin_source import GherkinSource
from lictor.adapters.vcs.git_cli import GitCli
from lictor.application.service_session import RunningService, ServiceSession
from lictor.application.usecases.build_report import BuildReport
from lictor.application.usecases.quarantine import Quarantine
from lictor.application.verification_env import VerificationEnvironment
from lictor.application.waited_run import WaitedRun
from lictor.bootstrap import BootstrapResult, bootstrap_runtime
from lictor.domain.conflict_pause import Decision, split_ids
from lictor.domain.errors import LictorError
from lictor.domain.model import AgentStatus, AgentTask
from lictor.orchestration.graph import _from_head, _GraphNodes
from tests.integration.repro.harness import (
    DRIVER,
    DRIVER_PATH,
    GOOD_BY_SCENARIO,
    MODULE_PATH,
    Agent,
    good_driver,
    good_impl,
    good_refactor,
    planted_impl,
    write,
    write_driver_over_code,
)

NODES = (
    "preflight",
    "load_spec",
    "build_driver",
    "red_check",
    "pick_next",
    "implement",
    "verify",
    "commit",
    "refactor",
    "verify_refactor",
    "commit_refactor",
    "consolidate",
    "verify_consolidation",
    "commit_consolidation",
    "verify_run",
    "quarantine",
    "pause",
    "report",
    "assert_scenarios",
    "commit_assertions",
)
_STALL_S = 600
# What the first attempt of the mode `reparar` leaves, and L0 rejects.
_SUPPRESSED = DRIVER + "import os  # noqa\n"


class _Stall:
    """Stops the process the first time it reaches the point it was given."""

    def __init__(self, point: str | None, marker: Path | None, release: Path | None) -> None:
        self.point = point
        self.marker = marker
        self.release = release
        self.done = False
        self.node = ""
        self.waiting = False
        self.head = False  # the red check running judges HEAD's driver, attempt 0 (0.36.0)

    def enter(self, node: str) -> None:
        self.node = node
        self.at(f"{node}:antes")

    def advanced(self) -> None:
        """The branch moved: inside the red check it registered, elsewhere it committed."""
        if self.node == "red_check":
            self.at("red_check:registro")
        elif self.node in ("commit", "commit_refactor", "commit_consolidation"):
            self.at(f"{self.node}:durante")

    def second_run(self, running: bool) -> None:
        """Inside the second run of the probe at the end (ADR-0026), or out of it."""
        self.waiting = running

    def ran_in_second_run(self) -> None:
        if self.waiting and self.node == "assert_scenarios":
            self.at("assert_scenarios:segunda_pasada")

    def inside_head(self) -> None:
        """A command of attempt 0 ran in its clean clone, which is still there."""
        if self.node == "red_check" and self.head:
            self.at("red_check:head_durante")

    def judged_head(self, sealed: bool) -> None:
        """Attempt 0 is judged, sealed or rejected, and the checkpoint doesn't know."""
        if self.head:
            self.head = False
            self.at("red_check:head_sellado" if sealed else "red_check:head_rejected")

    def service_ready(self, running: RunningService) -> None:
        """A service answered its `ready` inside an attempt's verification (0.38.1): the marker
        tells what the kill has to take, before the process stands still."""
        point = "verify:servicio"
        if self.node != "verify" or self.point != point or self.done or self.marker is None:
            return
        pid = running.handle.pid
        facts = {
            "pid": pid,
            "group": os.getpgid(pid),
            "port": next(iter(running.ports.values())),
            "tree": str(running.tree),
        }
        staging = self.marker.with_name(f"{self.marker.name}.tmp")
        staging.write_text(json.dumps(facts), encoding="utf-8")
        staging.replace(self.marker)
        self.at(point)

    def inside(self, node: str) -> None:
        """Stop at `<node>:durante` only while that node runs: the same call happens elsewhere."""
        if self.node == node:
            self.at(f"{node}:durante")

    def at(self, point: str) -> None:
        if point == self.point and not self.done and self.marker is not None:
            self.done = True
            self.marker.touch()
            deadline = time.monotonic() + _STALL_S
            while time.monotonic() < deadline and not (self.release and self.release.exists()):
                time.sleep(0.05)


def _around(owner: Any, name: str, before: Callable[[], None], after: Callable[[], None]) -> None:
    original = getattr(owner, name)

    @wraps(original)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        before()
        result = original(*args, **kwargs)
        after()
        return result

    setattr(owner, name, wrapper)


def _nothing() -> None:
    """Leave one side of a wrapped call alone."""


def _around_attempt_0(stall: _Stall, name: str = "red_check") -> None:
    """Tell the stall when the red check judges HEAD's driver, and how it ended (0.36.0)."""
    original = getattr(_GraphNodes, name)

    @wraps(original)
    def wrapper(self: _GraphNodes, state: Any) -> Any:
        stall.head = _from_head(state)
        result = original(self, state)
        stall.judged_head(bool((result.get("last_verify") or {}).get("ok")))
        return result

    setattr(_GraphNodes, name, wrapper)


def _around_service_ready(stall: _Stall) -> None:
    """Tell the stall each time a service answers its `ready` (0.38.1)."""
    original = ServiceSession._ready_reached

    @wraps(original)
    def wrapper(self: ServiceSession, running: RunningService) -> None:
        original(self, running)
        stall.service_ready(running)

    name = "_ready_reached"
    setattr(ServiceSession, name, wrapper)


def _install(stall: _Stall) -> None:
    for node in NODES:
        _around(
            _GraphNodes,
            node,
            partial(stall.enter, node),
            partial(stall.at, f"{node}:despues"),
        )
    # Each one is the moment when that node has done something and hasn't recorded it.
    during: tuple[tuple[Any, str, str, bool], ...] = (
        (GitCli, "status", "preflight", False),
        (GherkinSource, "load", "load_spec", False),
        (VerificationEnvironment, "run", "red_check", False),
        (Quarantine, "execute", "quarantine", False),
        (BuildReport, "execute", "report", True),
    )
    for owner, name, node, first in during:
        hit = partial(stall.at, f"{node}:durante")
        _around(owner, name, hit if first else _nothing, _nothing if first else hit)
    _around(cli, "_paused_exit_code", partial(stall.at, "pause:durante"), _nothing)
    # Sealed with the conflict and checkpointed, short of the pause's interrupt (I2 of 0.32.0).
    _around(_GraphNodes, "pause", partial(stall.at, "pause:sellado"), _nothing)
    # The decision is applied and its event written; the checkpoint doesn't have it yet.
    _around(_GraphNodes, "decided", _nothing, partial(stall.at, "pause:decision"))
    # Sealed without a test for a person, the checkpoint doesn't know (0.33.0).
    _around(_GraphNodes, "red_check", _nothing, partial(stall.at, "red_check:sin_afirmar"))
    # The assertion is applied and its event written; the checkpoint doesn't have it yet.
    _around(_GraphNodes, "decided_assertion", _nothing, partial(stall.at, "pause:afirmacion"))
    # Past the decision's checkpoint: the first step it leads to.
    _around(_GraphNodes, "pick_next", partial(stall.at, "pick_next:decidida"), _nothing)
    # The worktree and its branch exist, and nothing of the run has started in it.
    _around(GitCli, "add_worktree", _nothing, partial(stall.at, "worktree:durante"))
    _around(GitCli, "advance_head", _nothing, stall.advanced)
    # A command of the refactor's verification ran in its clean clone, which is still there.
    _around(VerificationEnvironment, "run", _nothing, partial(stall.inside, "verify_refactor"))
    # A command of the consolidation's verification ran in its clean clone (0.36.0).
    _around(VerificationEnvironment, "run", _nothing, partial(stall.inside, "verify_consolidation"))
    # A command of the check at the run's end ran in its clean clone (0.38.0).
    _around(VerificationEnvironment, "run", _nothing, partial(stall.inside, "verify_run"))
    # A command of the second run at the end ran in its clean clone, which is still there.
    _around(WaitedRun, "_pass", partial(stall.second_run, True), partial(stall.second_run, False))
    _around(VerificationEnvironment, "run", _nothing, stall.ran_in_second_run)
    # Attempt 0: a command of it ran in its clean clone, and how it ended (0.36.0).
    _around(VerificationEnvironment, "run", _nothing, stall.inside_head)
    _around_attempt_0(stall)
    _around_service_ready(stall)


def _driver(mode: str, stall: _Stall) -> Callable[[AgentTask, int], None]:
    def driver(task: AgentTask, attempt: int) -> None:
        if mode == "afirmar":
            # The code already meets IVA-001: tests and nothing else.
            write_driver_over_code(task)
        elif mode == "reparar":
            _suppressed_or_repaired(task, stall)
        else:
            good_driver(task, attempt)
        stall.at("build_driver:durante")

    return driver


def _agent(mode: str, flags: Path, stall: _Stall) -> Agent:

    def impl(task: AgentTask, scenario_id: str, attempt: int) -> AgentStatus | None:
        flag = flags / "cuota-gastada"
        if mode == "pausa" and scenario_id == "IVA-002" and not flag.exists():
            flag.touch()
            return "rate_limited"
        if mode in ("refactor", "consolidate"):
            # A finding on each green's lines, or its refactor isn't called (0.31.0).
            planted_impl(task, scenario_id, attempt)
        elif mode != "cuarentena" or scenario_id != "IVA-003":
            good_impl(task, scenario_id, attempt)
        stall.at("implement:durante")
        return None

    def refactor(task: AgentTask, scenario_id: str, attempt: int) -> AgentStatus | None:
        if not scenario_id:
            # The consolidation at the end of the run: every planted finding goes (0.36.0).
            write(task.cwd, MODULE_PATH, GOOD_BY_SCENARIO["IVA-003"])
            stall.at("consolidate:durante")
            return None
        if mode == "refactor":
            good_refactor(task, scenario_id, attempt)
        stall.at("refactor:durante")
        return None

    agent = Agent(driver=_driver(mode, stall), impl=impl, refactor=refactor)
    if mode == "conflicto":
        # The driver declares a conflict on the first scenario its prompt names; the
        # implementers declare nothing.
        agent.executor.default_mode = "conflict_scenario"
        agent.executor.scenario_modes = dict.fromkeys(("IVA-001", "IVA-002", "IVA-003"), "good")
    return agent


def _suppressed_or_repaired(task: AgentTask, stall: _Stall) -> None:
    """The first attempt adds a suppression; a copy that holds it is repaired, nothing else."""
    driver = task.cwd / DRIVER_PATH
    if driver.is_file() and driver.read_text(encoding="utf-8") == _SUPPRESSED:
        driver.write_text(DRIVER, encoding="utf-8")
        stall.at("build_driver:reparando")
        return
    good_driver(task)
    driver.write_text(_SUPPRESSED, encoding="utf-8")


def _decision() -> Decision | None:
    """The decision `LICTOR_KILL_CONFLICT` gives, as `--conflict` would."""
    given = os.environ.get("LICTOR_KILL_CONFLICT", "")
    if given == "dismiss":
        return Decision("dismiss")
    if given.startswith("hold:"):
        return Decision("hold", split_ids([given.removeprefix("hold:")]))
    return None


def _assertion() -> cli._Assertion | None:
    """The assertion `LICTOR_KILL_ASSERT` gives, as `--assert <ID>` or `--no-assert`; the seam
    of the answer says «y», as someone at a terminal would (0.38.1)."""
    given = os.environ.get("LICTOR_KILL_ASSERT", "")
    if not given:
        return None
    vars(cli)["_asked_at_terminal"] = lambda: True
    if given == "none":
        return cli._Assertion(None, no_assert=True)
    return cli._Assertion(split_ids([given]))


def main(args: list[str]) -> int:
    root, profiles, mode, flags = Path(args[0]), Path(args[1]), args[2], Path(args[3])
    point = args[4] if len(args) > 4 else None
    stall = _Stall(
        point,
        Path(args[5]) if len(args) > 5 else None,
        Path(args[6]) if len(args) > 6 else None,
    )
    loader.DEFAULT_PROFILES_DIR = profiles
    agent = _agent(mode, flags, stall)
    _install(stall)

    def bootstrap(project_root: Path, **_kwargs: Any) -> BootstrapResult:
        return bootstrap_runtime(project_root, executor=agent.executor)

    vars(cli)["bootstrap_runtime"] = bootstrap
    try:
        if os.environ.get("LICTOR_KILL_IN_PLACE"):
            return cli._run_here(root, False, answer=cli._Answer(_decision(), _assertion()))
        branch = os.environ.get("LICTOR_KILL_BRANCH") or None
        return cli._execute_run(
            root, force_new=False, branch=branch, decision=_decision(), assertion=_assertion()
        )
    except LictorError as err:
        print(f"Error ({err.exit_code}): {err}", file=sys.stderr)
        return err.exit_code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
