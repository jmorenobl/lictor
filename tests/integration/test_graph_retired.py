"""A green taken out of `features/` is retired by the next run, and a retired one that comes back
is new (S23, Fable's I1 and I5 of the PR of 0.25.0).

These were two end-to-end runs of `test_v0_25_0_retired.py`. What git says is `SpecHistory`'s
(`test_spec_history.py`) and the driver commit's trailer `CheckRed._create_candidate`'s
(`test_check_red.py`); here the graph, with fakes and a real git, runs one run after another, as
`run --new` does. The class keeps its end-to-end cell in repro (`oracle/retired-scenarios`): a
green taken out is retired by a real run, which `doctor`, the driver's prompt and the report tell.
The driver's order is held here too: nothing else below the end-to-end cell read it.
"""

import subprocess
from pathlib import Path

from lictor.adapters.agents.fake import FakeExecutor
from lictor.adapters.spec.gherkin_source import GherkinSource
from lictor.application.spec_history import SpecHistory
from lictor.domain.model import AgentTask
from lictor.domain.rules import retired_rule
from lictor.orchestration.graph import GraphContext, create_graph
from tests.integration.test_graph import (
    DRIVER_TEST_CODE,
    _all_green_once,
    _commit_all,
    _fresh_state,
)

FEATURE = Path("features") / "iva.feature"
ONLY_THE_FIRST = "def test_iva_001(): pass\n"


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)
    return done.stdout


def _retire_iva_002_with_its_test(root: Path) -> str:
    """The person takes IVA-002, its test and its code out in one commit, which keeps the CI
    green; without its code, the red of IVA-002 coming back is valid."""
    text = (root / FEATURE).read_text(encoding="utf-8")
    (root / FEATURE).write_text(text[: text.index("  @IVA-002")].rstrip() + "\n", "utf-8")
    (root / "tests" / "acceptance" / "test_iva.py").write_text(ONLY_THE_FIRST, "utf-8")
    (root / "src" / "iva.py").write_text("# IVA-001: OK\n", "utf-8")
    _commit_all(root, "feat: se retira IVA-002 con su test")
    (root / ".lictor" / "seal.json").unlink()
    return text


def _run(context: GraphContext, run_id: str) -> None:
    final = create_graph(context).invoke(_fresh_state(run_id))
    assert final.get("exit_code") == 0, final.get("exit_reason")


def _retired(context: GraphContext, current: set[str]) -> tuple[str, ...]:
    return SpecHistory(context.vcs, GherkinSource()).retired(current)


def _hear_the_driver(executor: FakeExecutor) -> list[str]:
    """The orders the driver gets from here on, call by call."""
    heard: list[str] = []

    def record(task: AgentTask, _scenario_id: str | None, _count: int) -> None:
        if task.role == "driver":
            heard.append(task.prompt)

    executor.effect = record
    return heard


def _retire(tmp_path: Path) -> tuple[GraphContext, FakeExecutor, str, list[str]]:
    context, executor = _all_green_once(tmp_path)
    heard = _hear_the_driver(executor)
    original = _retire_iva_002_with_its_test(tmp_path)
    assert _retired(context, {"IVA-001"}) == ("IVA-002",), "IVA-002 debía quedar por retirar"
    # The driver changes nothing: the person already took the test out.
    executor.files_to_write["driver"] = {"tests/acceptance/test_iva.py": ONLY_THE_FIRST}
    _run(context, "20261216-100000-0001")
    return context, executor, original, heard


def test_a_scenario_retired_with_its_test_by_hand_is_recorded_by_the_next_run(
    tmp_path: Path,
) -> None:
    """Fable's I5: the driver changes nothing, and `doctor` kept saying it was pending. The driver
    is told to take the retired one's tests out, and no other."""
    context, _, _, heard = _retire(tmp_path)

    assert [retired_rule(["IVA-002"]) in order for order in heard] == [True]
    assert "Lictor-Retired: IVA-002" in _git(tmp_path, "log", "-3", "--format=%(trailers)")
    assert _retired(context, {"IVA-001"}) == ()


def test_a_retired_scenario_that_comes_back_is_new_and_goes_green_again(tmp_path: Path) -> None:
    """Fable's I1: it came back as green from before its retirement, the driver heard it worked
    already, and the run ended in 10 with its test missing."""
    context, executor, original, heard = _retire(tmp_path)
    (tmp_path / FEATURE).write_text(original, encoding="utf-8")
    _commit_all(tmp_path, "feat: vuelve IVA-002")
    (tmp_path / ".lictor" / "seal.json").unlink()
    executor.files_to_write["driver"] = {"tests/acceptance/test_iva.py": DRIVER_TEST_CODE}
    calls = len(executor.calls)

    _run(context, "20261216-100000-0002")

    assert executor.calls[calls:] == ["driver", "IVA-002"]
    # Once recorded, the retirement is told no more: the driver of the comeback hears none.
    assert ["se retiraron" in order for order in heard] == [True, False]
    # Its first green and a new one: the one from before the retirement no longer counted.
    greens = _git(tmp_path, "log", "--format=%(trailers:key=Scenario,valueonly)").split()
    assert greens.count("IVA-002") == 2
