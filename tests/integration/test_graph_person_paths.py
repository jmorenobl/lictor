"""A scenario that only a person can fulfil stops the run with 10; it isn't a quarantine (0.2.0).

These were five end-to-end runs of `test_v0_2_0_person_paths.py`. The decision is
`paths_only_a_person_can_change` (`test_rules.py`); here the graph, with fakes, wires it: what
`L0-rutas` discarded attempt by attempt, the stop with its reason in the journal and in
`report.md`, the prompts, and the oracle that never counts. The class keeps its end-to-end cell
in repro (`lifecycle/person-paths`): the same forbidden path twice stops a real run with 10.
"""

import dataclasses
import json
import subprocess
from pathlib import Path
from typing import Any

from lictor.adapters.agents.fake import FakeExecutor
from lictor.adapters.vcs.git_cli import GitCli
from lictor.application.usecases.build_report import BuildReport
from lictor.bootstrap import unattended_reader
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


CONFIG = '{"profile": "generic@0.2"}\n'
UNATTENDED = '{"profile": "generic@0.2", "assertion": {"unattended": true}}\n'


class _GrantsItself(_Agent):
    """Rewrites `lictor.json` whole, allowing an assertion without a terminal, in the attempts
    `extra` names."""

    def __call__(self, task: AgentTask, scenario_id: str | None, calls: int) -> AgentStatus | None:
        if scenario_id == "IVA-001" and calls in self.extra:
            (task.cwd / "lictor.json").unlink()
        return super().__call__(task, scenario_id, calls)


def _open_context(tmp_path: Path, attempts: tuple[int, ...]) -> tuple[GraphContext, _Agent]:
    """A graph with the root open to the agent and nothing protected, past what the loader admits:
    what stops the change is the engine's rule, not the configuration."""
    agent = _GrantsItself({n: ("lictor.json", UNATTENDED) for n in attempts})
    context, _ = _context(tmp_path, agent)
    (tmp_path / "lictor.json").write_text(CONFIG, encoding="utf-8")
    _commit_all(tmp_path, "chore: lictor.json")
    return dataclasses.replace(context, paths_writable=[""], paths_protected=[]), agent


def test_insisting_on_the_configuration_stops_the_run_and_asks_nobody_to_change_it(
    tmp_path: Path,
) -> None:
    """0.39.0: with the root writable, an attempt can't grant the next run what a person decides."""
    context, agent = _open_context(tmp_path, (1, 2, 3))

    final = _run_to_the_end(context, "run-config")

    assert final.get("exit_code") == 10
    first, retry = agent.prompts["IVA-001"]
    assert "Tampoco `lictor.json`" in first
    assert "`lictor.json` dice qué verifica Lictor y solo lo cambia una persona" in retry
    assert "repite exactamente el mismo cambio" not in retry
    reason = _finished(tmp_path)["reason"]
    tree = final["attempt_tree"]
    assert f"`git diff HEAD {tree} -- lictor.json`" in reason
    assert "IVA-001 insistió en cambiar `lictor.json`" in reason
    assert "Haz tú el cambio" not in reason
    # The command it gives shows what the attempt changed.
    shown = subprocess.run(
        ["git", "diff", "HEAD", tree, "--", "lictor.json"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "+" + UNATTENDED in shown.stdout


def test_a_run_started_from_the_runs_head_doesnt_get_what_an_attempt_granted(
    tmp_path: Path,
) -> None:
    """C5 of P7-B: the next run in the run's worktree starts from its HEAD, which never holds it."""
    context, agent = _open_context(tmp_path, (1,))

    final = _run_to_the_end(context, "run-slip")

    assert final.get("status") == {"IVA-001": "green", "IVA-002": "green"}
    assert len(agent.prompts["IVA-001"]) == 2, "el primer intento se rechaza"
    vcs = GitCli(tmp_path)
    # What the retry repaired never held the change either, only the attempt's other work.
    journal = (tmp_path / ".lictor" / "journal.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line)["data"] for line in journal]
    [base] = [data["from"] for data in events if data.get("repairs") == 1]
    assert vcs.read_file(base, "lictor.json") == CONFIG
    assert "IVA-001: OK" in vcs.read_file(base, "src/iva.py")
    assert vcs.read_file("HEAD", "lictor.json") == CONFIG
    assert not unattended_reader(vcs)("HEAD")


def test_what_l0_discarded_really_leaves_the_copy_of_the_repair(tmp_path: Path) -> None:
    """0.39.0: the retry repairs its attempt, but a path only a person may change isn't in its
    copy, so finding it again is the agent insisting and never what it inherited."""
    seen: list[tuple[str, bool, bool]] = []

    class Repairing(_Agent):
        def __call__(
            self, task: AgentTask, scenario_id: str | None, calls: int
        ) -> AgentStatus | None:
            if scenario_id == "IVA-001" and task.role == "implement":
                if calls == 1:
                    (task.cwd / "src" / "ayuda.py").write_text("# ayuda\n", encoding="utf-8")
                seen.append(
                    (
                        (task.cwd / "pyproject.toml").read_text(encoding="utf-8"),
                        (task.cwd / "uv.lock").exists(),
                        (task.cwd / "src" / "ayuda.py").exists(),
                    )
                )
                if calls == 1:
                    (task.cwd / "uv.lock").write_text("nuevo", encoding="utf-8")
            return super().__call__(task, scenario_id, calls)

    agent = Repairing({1: ("pyproject.toml", DEPENDENCY)})
    context, executor = _context(tmp_path, agent)
    head = (tmp_path / "pyproject.toml").read_text(encoding="utf-8")

    final = _run_to_the_end(context, "run-discarded")

    assert final.get("exit_code") == 0, final.get("exit_reason")
    assert executor.calls.count("IVA-001") == 2
    assert seen == [(head, False, True), (head, False, True)]
    retry = agent.prompts["IVA-001"][1]
    assert "sin lo que Lictor descartó porque no puedes escribirlo (pyproject.toml, uv.lock)" in (
        retry
    )
    assert "Lo que queda puede depender de lo descartado" in retry
    assert (tmp_path / "src" / "ayuda.py").is_file(), "the green is the repaired tree"
    assert (tmp_path / "pyproject.toml").read_text(encoding="utf-8") == head


def test_an_attempt_that_only_wrote_what_it_may_not_leaves_nothing_to_repair(
    tmp_path: Path,
) -> None:
    agent = _Agent({1: ("README.md", "x\n")})
    files = {**GOOD_FILES, "IVA-001": {}}
    context, _ = _context(tmp_path, agent, files)

    _run_to_the_end(context, "run-only-forbidden")

    retry = agent.prompts["IVA-001"][1]
    assert "porque todo lo que cambió eran rutas que no puedes escribir" in retry
    assert "no cambió nada" not in retry
