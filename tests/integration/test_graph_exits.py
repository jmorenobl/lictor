"""Every exit explains itself, in the journal and in `report.md` (M4).

These were whole runs of `test_phase2_diagnostics.py`. The reasons are `run_outcome`'s
(`test_rules.py`) and the terminal's line is `_finished_exit_code`'s (`test_cli_resume.py`); here
the graph, with fakes, wires them: the reason of the run's end reaches `run.finished` and the
report, and what a quarantine keeps of the agent's answer reaches its event. The class keeps its
end-to-end cell in repro (`lifecycle/exits-explain-themselves`): a driver out of attempts ends a
real run with 10 and says why on stderr, in the journal and in `report.md`.
"""

import dataclasses
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from lictor.adapters.agents.fake import FakeExecutor, FakeMode
from lictor.application.ports import SpecSource
from lictor.application.usecases.build_report import BuildReport
from lictor.domain.model import Scenario
from lictor.orchestration.graph import GraphContext
from tests.integration.test_graph import (
    DRIVER_TEST_CODE,
    GOOD_FILES,
    _run_to_the_end,
    _setup_test_environment,
)


def _context(tmp_path: Path, mode: FakeMode, files: dict[str, dict[str, str]]) -> GraphContext:
    context = _setup_test_environment(tmp_path, FakeExecutor(mode=mode, files_to_write=files))
    return dataclasses.replace(context, build_report=BuildReport(context.event_log))


def _events(root: Path, kind: str) -> list[dict[str, Any]]:
    journal = (root / ".lictor" / "journal.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in journal if line]
    return [e["data"] for e in events if e["type"] == f"lictor.{kind}.v1"]


def _report(root: Path) -> str:
    return (root / ".lictor" / "report.md").read_text(encoding="utf-8")


def test_m4_a_quarantine_exit_names_the_scenario(tmp_path: Path) -> None:
    files = {
        "driver": {"tests/acceptance/test_iva.py": DRIVER_TEST_CODE},
        "fail:implement": {"src/iva.py": "# Sin terminar\n"},
    }
    context = _context(tmp_path, "fail", files)

    final = _run_to_the_end(context, "run-cuarentena")

    assert final.get("exit_code") == 30
    [finished] = _events(tmp_path, "run.finished")
    assert finished["exit_code"] == 30
    assert finished["reason"] == final["exit_reason"]
    assert "Escenarios en cuarentena: IVA-001, IVA-002." in finished["reason"]
    assert "IVA-001" in _report(tmp_path)


def test_m4_a_spec_conflict_keeps_the_agents_reason(tmp_path: Path) -> None:
    context = _context(tmp_path, "conflict", {"driver": GOOD_FILES["driver"]})

    final = _run_to_the_end(context, "run-conflicto")

    assert final.get("exit_code") == 11
    [quarantined, *_] = _events(tmp_path, "scenario.quarantined")
    assert "contradictorio" in quarantined["last_error"]
    assert "IVA-001" in _events(tmp_path, "run.finished")[0]["reason"]
    assert "contradictorio" in _report(tmp_path)


class _SealBrokenAfterTheFirst(SpecSource):
    """The seal holds when the red check writes it and breaks at once: a change under the run."""

    def __init__(self, inner: SpecSource) -> None:
        self._inner = inner
        self._checks = 0

    def load(self, features_dir: Path) -> list[Scenario]:
        return self._inner.load(features_dir)

    def verify_seal(self, project_root: Path, driver_paths: Sequence[str]) -> bool:
        self._checks += 1
        return self._checks == 1 and self._inner.verify_seal(project_root, driver_paths)

    def write_seal(
        self, project_root: Path, run_id: str, driver_paths: Sequence[str]
    ) -> dict[str, Any]:
        return self._inner.write_seal(project_root, run_id, driver_paths)

    def scenario_text(self, project_root: Path, scenario: Scenario) -> str:
        return self._inner.scenario_text(project_root, scenario)


def test_m4_a_seal_broken_mid_run_explains_itself(tmp_path: Path) -> None:
    """A change after L0-rutas can't be the agent's, so it stops the run instead of reverting."""
    context = _context(tmp_path, "good", GOOD_FILES)
    context = dataclasses.replace(
        context, spec_source=_SealBrokenAfterTheFirst(context.spec_source)
    )

    final = _run_to_the_end(context, "run-sello")

    assert final.get("exit_code") == 10
    [finished] = _events(tmp_path, "run.finished")
    assert finished["reason"].startswith(
        "La especificación o el driver cambiaron a mitad de ejecución."
    )
    assert finished["reason"] in _report(tmp_path)
