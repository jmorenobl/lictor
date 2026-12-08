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
the assertion it is launched with, as `--assert <ID> --yes` gives it (`none` for `--no-assert`).
Its points: `red_check:sin_afirmar`, the seal that left it to assert not yet in the checkpoint;
`assert_scenarios:despues`, the probe at the end done; `pause:afirmacion`, the assertion applied
and its event written, not yet in the checkpoint; and `commit_assertions:despues`, the branch
moved to the assertion's commit.
"""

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
from lictor.application.usecases.build_report import BuildReport
from lictor.application.usecases.quarantine import Quarantine
from lictor.application.verification_env import VerificationEnvironment
from lictor.bootstrap import BootstrapResult, bootstrap_runtime
from lictor.domain.conflict_pause import Decision, split_ids
from lictor.domain.errors import LictorError
from lictor.domain.model import AgentStatus, AgentTask
from lictor.orchestration.graph import _GraphNodes
from tests.integration.repro.harness import (
    Agent,
    good_driver,
    good_impl,
    good_refactor,
    planted_impl,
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
    "quarantine",
    "pause",
    "report",
    "assert_scenarios",
    "commit_assertions",
)
_STALL_S = 600


class _Stall:
    """Stops the process the first time it reaches the point it was given."""

    def __init__(self, point: str | None, marker: Path | None, release: Path | None) -> None:
        self.point = point
        self.marker = marker
        self.release = release
        self.done = False
        self.node = ""

    def enter(self, node: str) -> None:
        self.node = node
        self.at(f"{node}:antes")

    def advanced(self) -> None:
        """The branch moved: inside the red check it registered, elsewhere it committed."""
        if self.node == "red_check":
            self.at("red_check:registro")
        elif self.node in ("commit", "commit_refactor"):
            self.at(f"{self.node}:durante")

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


def _agent(mode: str, flags: Path, stall: _Stall) -> Agent:
    def driver(task: AgentTask, attempt: int) -> None:
        if mode == "afirmar":
            # The code already meets IVA-001: tests and nothing else.
            write_driver_over_code(task)
        else:
            good_driver(task, attempt)
        stall.at("build_driver:durante")

    def impl(task: AgentTask, scenario_id: str, attempt: int) -> AgentStatus | None:
        flag = flags / "cuota-gastada"
        if mode == "pausa" and scenario_id == "IVA-002" and not flag.exists():
            flag.touch()
            return "rate_limited"
        if mode == "refactor":
            # A finding on each green's lines, or its refactor isn't called (0.31.0).
            planted_impl(task, scenario_id, attempt)
        elif mode != "cuarentena" or scenario_id != "IVA-003":
            good_impl(task, scenario_id, attempt)
        stall.at("implement:durante")
        return None

    def refactor(task: AgentTask, scenario_id: str, attempt: int) -> AgentStatus | None:
        if mode == "refactor":
            good_refactor(task, scenario_id, attempt)
        stall.at("refactor:durante")
        return None

    agent = Agent(driver=driver, impl=impl, refactor=refactor)
    if mode == "conflicto":
        # The driver declares a conflict on the first scenario its prompt names; the
        # implementers declare nothing.
        agent.executor.default_mode = "conflict_scenario"
        agent.executor.scenario_modes = dict.fromkeys(("IVA-001", "IVA-002", "IVA-003"), "good")
    return agent


def _decision() -> Decision | None:
    """The decision `LICTOR_KILL_CONFLICT` gives, as `--conflict` would."""
    given = os.environ.get("LICTOR_KILL_CONFLICT", "")
    if given == "dismiss":
        return Decision("dismiss")
    if given.startswith("hold:"):
        return Decision("hold", split_ids([given.removeprefix("hold:")]))
    return None


def _assertion() -> cli._Assertion | None:
    """The assertion `LICTOR_KILL_ASSERT` gives, as `--assert <ID> --yes` or `--no-assert`."""
    given = os.environ.get("LICTOR_KILL_ASSERT", "")
    if not given:
        return None
    if given == "none":
        return cli._Assertion(None, no_assert=True, yes=True)
    return cli._Assertion(split_ids([given]), yes=True)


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
