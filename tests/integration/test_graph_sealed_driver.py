"""A sealed driver that maps a scenario to several cases stops the run with 10 (G1 of 0.23.2).

The streak is the run's, not the scenario's: a declared conflict goes to quarantine at once, and
`max_attempts: 1` gives one attempt, so a streak per scenario never came (V1). These were two
end-to-end runs of `test_v0_23_2_sealed_driver.py`; the decision is `sealed_driver_cases`,
`with_mapping` and `person_stop_reason` (`test_rules.py`), and here the graph, with fakes, carries
the streak from one scenario to the next. The class keeps its end-to-end cell in repro
(`oracle/sealed-driver-streak`): two verifications of one scenario stop a real run.
"""

import dataclasses
import json
from pathlib import Path
from typing import Any

from lictor.adapters.agents.fake import FakeExecutor
from lictor.application.usecases.verify_attempt import VerifyAttempt
from lictor.domain.model import CommandOutput
from lictor.orchestration.graph import GraphContext
from tests.environments import PlainEnvironment
from tests.integration.test_graph import (
    GOOD_FILES,
    DynamicTestRunner,
    _run_to_the_end,
    _setup_test_environment,
)
from tests.readers import all_readers

_BIS = '<testcase name="test_iva_001_bis" classname="test_iva" />'


class _SecondCaseRunner(DynamicTestRunner):
    """Adds a second case of IVA-001 once the code computes it: what a Go `t.Run` past the stub's
    call does, a case the red never saw."""

    def run(
        self,
        cmd: Any,
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        output = super().run(cmd, cwd, timeout_s, env)
        out = next((Path(arg) for arg in cmd if str(arg).endswith(".xml")), None)
        code = cwd / "src" / "iva.py"
        computes = code.is_file() and "IVA-001: OK" in code.read_text(encoding="utf-8")
        if out is not None and "acceptance-runner" in " ".join(cmd) and computes:
            report = out.read_text(encoding="utf-8")
            out.write_text(report.replace("</testsuite>", f"{_BIS}</testsuite>"), "utf-8")
        return output


def _context(tmp_path: Path, executor: FakeExecutor, max_attempts: int) -> GraphContext:
    context = _setup_test_environment(tmp_path, executor)
    verify = VerifyAttempt(
        vcs=context.vcs,
        environment=PlainEnvironment(_SecondCaseRunner(tmp_path)),
        readers=all_readers(),
        project_root=tmp_path,
    )
    return dataclasses.replace(context, verify_attempt=verify, max_attempts=max_attempts)


def _finished(root: Path) -> dict[str, Any]:
    journal = (root / ".lictor" / "journal.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in journal if line]
    (finished,) = [e for e in events if e["type"] == "lictor.run.finished.v1"]
    return dict(finished["data"])


def test_a_declared_conflict_doesnt_hide_the_streak(tmp_path: Path) -> None:
    """V1 of 0.23.2: the conflict goes to quarantine at once, and the next scenario's mapping is
    the same."""
    executor = FakeExecutor(
        mode="good", scenario_modes={"IVA-001": "conflict"}, files_to_write=GOOD_FILES
    )
    context = _context(tmp_path, executor, max_attempts=3)

    final = _run_to_the_end(context, "run-conflict")

    assert final.get("exit_code") == 10
    assert executor.calls == ["driver", "IVA-001", "IVA-002"]
    assert final.get("reasons", {}).get("IVA-001") == "spec_conflict"
    reason = _finished(tmp_path)["reason"]
    assert reason.startswith("El driver sellado da 2 casos para el escenario IVA-001")
    assert "test_iva_001_bis" in reason


def test_one_attempt_per_scenario_doesnt_hide_the_streak(tmp_path: Path) -> None:
    """V1 of 0.23.2: with `max_attempts: 1` a streak per scenario never came."""
    executor = FakeExecutor(mode="good", files_to_write=GOOD_FILES)
    context = _context(tmp_path, executor, max_attempts=1)

    final = _run_to_the_end(context, "run-one-attempt")

    assert final.get("exit_code") == 10
    assert executor.calls == ["driver", "IVA-001", "IVA-002"]
    assert final.get("status", {}).get("IVA-001") == "quarantined"
    assert _finished(tmp_path)["reason"].startswith(
        "El driver sellado da 2 casos para el escenario IVA-001"
    )
