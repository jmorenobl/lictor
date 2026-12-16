"""Phase 6 (A8, B1): a misbehaving process can't hang or crash a run."""

import sys
from pathlib import Path

import pytest

from lictor.adapters.runner.subprocess_runner import SubprocessRunner
from lictor.domain.model import AgentTask
from tests.conftest import DETACHED_LIFE_S, Detached
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    Agent,
    Outcome,
    all_controls,
    good_impl,
    run_lictor,
    write,
)

BINARY_OUTPUT_TEST = (
    "import atexit\nimport os\n\n"
    'atexit.register(lambda: os.write(1, b"\\xff\\xfe"))\n\n\n'
    "def test_b():\n    assert True\n"
)


@all_controls
@pytest.mark.mechanism("controls/non-utf8-output", pr=True)
def test_e20_non_utf8_output_does_not_crash_the_run(make_project: ProjectFactory) -> None:
    root = make_project()

    def impl(task: AgentTask, scenario_id: str, _attempt: int) -> None:
        good_impl(task, scenario_id)
        write(task.cwd, "tests/unit/test_bin.py", BINARY_OUTPUT_TEST)

    assert run_lictor(root, Agent(impl=impl)) == Outcome(0)


@pytest.mark.mechanism("lifecycle/bounded-waits", pr=True)
def test_d21_timeout_is_bounded_with_an_orphan_holding_stdout(
    tmp_path: Path, detached: Detached
) -> None:
    marker = tmp_path / "terminó"
    code = (
        detached.code("huérfano")
        + f"import time\ntime.sleep({DETACHED_LIFE_S})\nopen({str(marker)!r}, 'w')\n"
    )

    out = SubprocessRunner().run([sys.executable, "-c", code], cwd=tmp_path, timeout_s=1)

    assert out.timed_out is True
    assert not marker.exists(), "debía matar la orden al vencer el plazo"
    assert detached.alive("huérfano"), "esperó al huérfano que sujetaba stdout"
