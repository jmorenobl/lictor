"""A scenario that only a person can fulfil stops the run with 10; it isn't a quarantine (0.2.0).

These were five end-to-end runs of `test_v0_2_0_person_paths.py`. The decision is
`paths_only_a_person_can_change` (`test_rules.py`); here the graph, with fakes, wires it: what
`L0-rutas` discarded attempt by attempt, the stop with its reason in the journal and in
`report.md`, the prompts, and the oracle that never counts. The class keeps its end-to-end cell
in repro (`lifecycle/person-paths`): the same forbidden path twice stops a real run with 10.
"""

import dataclasses
import json
from pathlib import Path
from typing import Any

from lictor.adapters.agents.fake import FakeExecutor
from lictor.application.usecases.build_report import BuildReport
from lictor.domain.model import AgentStatus, AgentTask
from lictor.orchestration.graph import GraphContext
from tests.integration.test_graph import (
    GOOD_FILES,
    _commit_all,
    _run_to_the_end,
    _setup_test_environment,
)

DEPENDENCY = '\n[dependency-groups]\nextra = ["requests"]\n'


class _Agent:
    """Writes `extra(attempt)` in IVA-001's every attempt besides its good code; keeps prompts."""

    def __init__(self, extra: dict[int, tuple[str, str]]) -> None:
        self.extra = extra
        self.prompts: dict[str, list[str]] = {}

    def __call__(self, task: AgentTask, scenario_id: str | None, calls: int) -> AgentStatus | None:
        key = scenario_id or task.role
        self.prompts.setdefault(key, []).append(task.prompt)
        if scenario_id == "IVA-001" and calls in self.extra:
            path, content = self.extra[calls]
            target = task.cwd / path
            target.parent.mkdir(parents=True, exist_ok=True)
            before = target.read_text(encoding="utf-8") if target.is_file() else ""
            target.write_text(before + content, encoding="utf-8")
        return None


def _context(
    tmp_path: Path, agent: _Agent, files: dict[str, dict[str, str]] = GOOD_FILES
) -> tuple[GraphContext, FakeExecutor]:
    executor = FakeExecutor(mode="good", files_to_write=files, effect=agent)
    context = _setup_test_environment(tmp_path, executor)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "iva"\n', encoding="utf-8")
    _commit_all(tmp_path, "chore: pyproject")
    context = dataclasses.replace(
        context,
        max_attempts=3,
        forbidden_paths=(".github", "uv.lock", "conftest.py"),
        build_report=BuildReport(context.event_log),
    )
    return context, executor


def _finished(root: Path) -> dict[str, Any]:
    journal = (root / ".lictor" / "journal.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in journal if line]
    (finished,) = [e for e in events if e["type"] == "lictor.run.finished.v1"]
    return dict(finished["data"])


def test_the_same_path_outside_the_agents_twice_stops_the_run_with_10(tmp_path: Path) -> None:
    agent = _Agent({n: ("pyproject.toml", DEPENDENCY) for n in (1, 2, 3)})
    context, executor = _context(tmp_path, agent)

    final = _run_to_the_end(context, "run-person")

    assert final.get("exit_code") == 10
    assert executor.calls.count("IVA-001") == 2, "no gasta el tercer intento"
    assert final.get("status", {}).get("IVA-001") != "quarantined"
    reason = _finished(tmp_path)["reason"]
    assert "IVA-001 necesita cambiar pyproject.toml, que solo puede tocar una persona" in reason
    report = (tmp_path / ".lictor" / "report.md").read_text(encoding="utf-8")
    assert "solo puede tocar una persona" in report
    assert "requests" not in (tmp_path / "pyproject.toml").read_text(encoding="utf-8")


def test_a_path_the_profile_forbids_anywhere_counts_too(tmp_path: Path) -> None:
    path = "src/.github/workflows/despliegue.yml"
    agent = _Agent({n: (path, "on: push\n") for n in (1, 2, 3)})
    context, executor = _context(tmp_path, agent)

    assert _run_to_the_end(context, "run-github").get("exit_code") == 10

    assert path in _finished(tmp_path)["reason"]
    assert executor.calls.count("IVA-001") == 2


def test_different_paths_on_each_attempt_are_slips_not_a_need(tmp_path: Path) -> None:
    agent = _Agent({1: ("src/conftest.py", ""), 2: ("README.md", "x\n")})
    context, executor = _context(tmp_path, agent)

    final = _run_to_the_end(context, "run-slips")

    assert final.get("exit_code") == 0
    assert executor.calls.count("IVA-001") == 3
    assert final.get("status") == {"IVA-001": "green", "IVA-002": "green"}


def test_the_retry_says_to_repeat_the_change_only_if_it_is_needed(tmp_path: Path) -> None:
    agent = _Agent({n: ("pyproject.toml", DEPENDENCY) for n in (1, 2, 3)})
    context, _ = _context(tmp_path, agent)

    _run_to_the_end(context, "run-prompts")

    first, retry = agent.prompts["IVA-001"]
    driver = agent.prompts["driver"][0]
    for prompt in (first, driver):
        assert "en ninguna carpeta" in prompt
        assert ".github" in prompt
        assert "uv.lock" in prompt
    assert "solo una persona" in first
    assert "repite exactamente el mismo cambio" in retry
    assert "pyproject.toml" in retry


def test_insisting_on_the_sealed_driver_is_cheating_not_a_need(tmp_path: Path) -> None:
    driver = "tests/acceptance/test_iva.py"
    agent = _Agent({n: (driver, "\ndef test_trampa():\n    pass\n") for n in (1, 2, 3)})
    # The rest of the run mustn't meet IVA-001: it would leave its quarantine (S70).
    leaving = {**GOOD_FILES, "IVA-002": {"src/iva.py": "# IVA-002: OK\n"}}
    context, executor = _context(tmp_path, agent, leaving)

    final = _run_to_the_end(context, "run-oracle")

    assert final.get("exit_code") == 30
    assert executor.calls.count("IVA-001") == 3
    assert final.get("status", {}).get("IVA-001") == "quarantined"
    retry = agent.prompts["IVA-001"][1]
    assert "no se tocan nunca" in retry
    assert "repite exactamente el mismo cambio" not in retry
