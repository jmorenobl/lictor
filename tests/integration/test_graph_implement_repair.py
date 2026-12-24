"""The implementer's retry repairs its attempt after a gate that ran nothing of it (0.39.0).

Which gates keep the tree, and what the prompt says, is `test_attempt_repair.py`; here the graph,
with fakes and a real git, wires it: what the next copy holds, that the repaired tree passes every
gate, and that a control, the acceptance, the run's state, another scenario or a resume never
bring a tree that isn't to be trusted.
"""

import dataclasses
import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from langgraph.types import Command

from lictor.adapters.agents.fake import FakeExecutor
from lictor.application.ports import CommandOutput
from lictor.application.usecases.build_report import BuildReport
from lictor.application.usecases.implement_scenario import ImplementScenarioResult
from lictor.application.usecases.verify_attempt import VerifyResult
from lictor.domain.driver_repair import GONE, UNCHANGED, HeadReason, RepairBase
from lictor.domain.model import AgentResult, AgentStatus, AgentTask
from lictor.domain.results import FixRecord
from lictor.orchestration.graph import (
    DURABILITY,
    GraphContext,
    GraphState,
    _GraphNodes,
    _lost_base,
    create_graph,
    get_sqlite_saver,
)
from tests.environments import PlainEnvironment
from tests.integration.test_graph import (
    DRIVER_TEST_CODE,
    DynamicTestRunner,
    _run_events,
    _run_to_the_end,
    _setup_test_environment,
)

_OK_1 = "# IVA-001: OK\n"
_OK_2 = "# IVA-002: OK\n"
_SUPPRESSED = "import os  # noqa\n"
_CODE = "src/iva.py"
_HELPER = "src/ayuda.py"  # what only the first attempt writes
Work = Callable[[AgentTask, int], AgentStatus | None]


def _put(task: AgentTask, path: str, text: str) -> None:
    target = task.cwd / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


class _Agent:
    """IVA-001 does what `work` says; what every copy held on arrival, and its prompt, are kept."""

    def __init__(self, work: Work) -> None:
        self.work = work
        self.found: dict[str, list[dict[str, str]]] = {"IVA-001": [], "IVA-002": []}
        self.prompts: list[str] = []

    def __call__(self, task: AgentTask, sid: str | None, calls: int) -> AgentStatus | None:
        if task.role == "driver":
            _put(task, "tests/acceptance/test_iva.py", DRIVER_TEST_CODE)
        if task.role != "implement" or sid is None:
            return None
        src = task.cwd / "src"
        self.found[sid].append({p.name: p.read_text("utf-8") for p in sorted(src.glob("*"))})
        if sid == "IVA-002":
            left = task.cwd / _CODE
            before = left.read_text("utf-8") if left.is_file() else ""
            _put(task, _CODE, before + _OK_2)
            return None
        self.prompts.append(task.prompt)
        return self.work(task, calls)


def _context(tmp_path: Path, agent: _Agent, **changes: Any) -> GraphContext:
    context = _setup_test_environment(tmp_path, FakeExecutor(effect=agent))
    return dataclasses.replace(context, **{"max_attempts": 3, **changes})


def _starts(root: Path, run_id: str, sid: str = "IVA-001") -> list[tuple[int | None, bool]]:
    """What each call of a scenario repaired, and whether its copy came from HEAD."""
    prompts = [
        d
        for d in _run_events(root, run_id, "agent.started")
        if d["role"] == "implement" and sid in d["prompt"]["path"]
    ]
    return [(d["repairs"], d["from"] == "HEAD") for d in prompts]


def _verified(root: Path) -> list[dict[str, Any]]:
    journal = (root / ".lictor" / "journal.jsonl").read_text("utf-8").splitlines()
    events = [json.loads(line) for line in journal]
    return [
        e["data"]
        for e in events
        if e["type"].startswith("lictor.verify.finished") and e.get("scenarioid") == "IVA-001"
    ]


def _whole_then_clean(task: AgentTask, calls: int) -> None:
    """A whole attempt but for a suppression; the next only takes it out."""
    if calls == 1:
        _put(task, _HELPER, "# ayuda\n")
        _put(task, _CODE, _OK_1 + _SUPPRESSED)
    else:
        text = (task.cwd / _CODE).read_text(encoding="utf-8")
        _put(task, _CODE, text.replace(_SUPPRESSED, ""))


def test_an_attempt_with_a_suppression_is_repaired_and_verified_whole(tmp_path: Path) -> None:
    """E1: encina paid 67 and 34 turns again for one comment each."""
    agent = _Agent(_whole_then_clean)
    context = _context(tmp_path, agent)
    context = dataclasses.replace(context, build_report=BuildReport(context.event_log))

    final = _run_to_the_end(context, "run-repair")

    assert final.get("exit_code") == 0, final.get("exit_reason")
    assert agent.found["IVA-001"] == [{}, {"ayuda.py": "# ayuda\n", "iva.py": _OK_1 + _SUPPRESSED}]
    assert _starts(tmp_path, "run-repair") == [(None, True), (1, False)]
    assert "no lo rehagas" in agent.prompts[1]
    rejected, passed = _verified(tmp_path)
    assert (rejected["failed_at"], rejected["controls"]) == ("L0-supresiones", {})
    # The repaired tree skipped nothing: its controls and its acceptance ran, over HEAD's gates.
    assert passed["ok"]
    assert set(passed["controls"]) == {"unit"}
    assert passed["acceptance"] is not None
    green = passed["candidate"]
    assert context.vcs.get_tree(green) == passed["tree"]
    assert context.vcs.read_file(green, _HELPER) == "# ayuda\n"
    assert context.vcs.read_file(green, _CODE) == _OK_1
    subjects = subprocess.run(
        ["git", "log", "--format=%s"], cwd=tmp_path, capture_output=True, text=True, check=True
    ).stdout
    assert "intento anterior" not in subjects, "the loose commit is on no branch"
    # Another scenario never starts from it.
    assert _starts(tmp_path, "run-repair", "IVA-002") == [(None, True)]
    report = (tmp_path / ".lictor" / "report.md").read_text(encoding="utf-8")
    assert "| IVA-001 | 2 | verde; repara el intento 1, rechazado en L0-supresiones |" in report


def test_the_report_tells_what_the_repaired_attempt_decided(tmp_path: Path) -> None:
    """O3 of `LICTOR: DECIDED`: its code went on in the repair, which had nothing to declare."""
    answers = {"IVA-001": 'LICTOR: DECIDED {"decisions": [{"what": "importe vacío, cero"}]}'}

    def work(task: AgentTask, calls: int) -> None:
        answers.clear()  # the fake wrote the first answer already: the repair says nothing
        _whole_then_clean(task, calls)

    context = _setup_test_environment(tmp_path, FakeExecutor(effect=_Agent(work), answers=answers))
    context = dataclasses.replace(
        context, max_attempts=3, build_report=BuildReport(context.event_log)
    )

    final = _run_to_the_end(context, "run-decided")

    assert final.get("exit_code") == 0, final.get("exit_reason")
    assert _starts(tmp_path, "run-decided") == [(None, True), (1, False)]
    calls = _run_events(tmp_path, "run-decided", "agent.finished")
    assert ["decisions" in d for d in calls if d["role"] == "implement"][:2] == [True, False]
    report = (tmp_path / ".lictor" / "report.md").read_text("utf-8")
    assert (
        "  - Declaradas por un intento anterior que este reparó; pueden no seguir en el código:\n"
        "    - importe vacío, cero\n"
    ) in report


def test_a_suppression_the_repair_inherits_and_keeps_is_rejected_again(tmp_path: Path) -> None:
    """The gates read against HEAD, never against the base: what a copy inherits still counts."""

    def work(task: AgentTask, calls: int) -> None:
        if calls == 1:
            _put(task, _CODE, _OK_1 + _SUPPRESSED)
        else:
            _put(task, _HELPER, f"# {calls}\n")

    agent = _Agent(work)

    _run_to_the_end(_context(tmp_path, agent), "run-kept")

    assert [d["failed_at"] for d in _verified(tmp_path)] == ["L0-supresiones"] * 3
    assert _starts(tmp_path, "run-kept") == [(None, True), (1, False), (2, False)]
    # Its quarantine leaves nothing for the next scenario either.
    assert _starts(tmp_path, "run-kept", "IVA-002") == [(None, True)]
    assert agent.found["IVA-002"] == [{}]


def test_a_repair_that_changes_nothing_isnt_handed_over_again(tmp_path: Path) -> None:
    """P1-1: the same tree and the same error would spend every attempt left."""

    def work(task: AgentTask, calls: int) -> None:
        if calls == 1:
            _put(task, _CODE, _OK_1 + _SUPPRESSED)
        if calls == 3:
            _put(task, _CODE, _OK_1)

    agent = _Agent(work)

    final = _run_to_the_end(_context(tmp_path, agent), "run-idle-repair")

    assert final.get("exit_code") == 0, final.get("exit_reason")
    assert _starts(tmp_path, "run-idle-repair") == [(None, True), (1, False), (None, True)]
    assert agent.found["IVA-001"][2] == {}
    assert "porque el intento anterior no cambió nada" in agent.prompts[2]
    assert "L0-supresiones" in agent.prompts[2]


def _breaking(where: str, root: Path) -> Callable[..., CommandOutput]:
    """The runner, whose unit control breaks as `where` says over the first attempt's tree."""
    plain = DynamicTestRunner.run

    def run(self: DynamicTestRunner, cmd: Any, cwd: Path, **kwargs: Any) -> CommandOutput:
        first = (cwd / _HELPER).is_file()
        if first and "unit-runner" in " ".join(map(str, cmd)):
            if where == "unit":
                return CommandOutput(returncode=1, stdout="mal", stderr="", duration_ms=1)
            if where == "L0-estado":
                with (root / ".lictor" / "journal.jsonl").open("a", encoding="utf-8") as log:
                    log.write('{"forjado": true}\n')
        return plain(self, cmd, cwd, **kwargs)

    return run


@pytest.mark.parametrize("where", ["unit", "acceptance", "L0-estado", "L0-entorno"])
def test_an_attempt_that_ran_leaves_nothing_to_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    monkeypatch.setattr(DynamicTestRunner, "run", _breaking(where, tmp_path))
    if where == "L0-entorno":
        problems = iter(["el entorno cambió"])
        monkeypatch.setattr(PlainEnvironment, "ensure", lambda *_: next(problems, None))

    def work(task: AgentTask, calls: int) -> None:
        if calls == 1:
            _put(task, _HELPER, "# ayuda\n")
        _put(task, _CODE, _OK_1 if calls > 1 or where != "acceptance" else "# nada\n")

    agent = _Agent(work)

    final = _run_to_the_end(_context(tmp_path, agent), "run-ran")

    assert final.get("exit_code") == 0, final.get("exit_reason")
    assert _verified(tmp_path)[0]["failed_at"] == where
    assert _starts(tmp_path, "run-ran") == [(None, True), (None, True)]
    assert agent.found["IVA-001"] == [{}, {}]
    assert "Tu copia" not in agent.prompts[1]


def test_a_repair_that_fails_once_it_ran_starts_over(tmp_path: Path) -> None:
    def work(task: AgentTask, calls: int) -> None:
        texts = {1: "# nada\n" + _SUPPRESSED, 2: "# nada\n", 3: _OK_1}
        _put(task, _CODE, texts[calls])

    agent = _Agent(work)

    final = _run_to_the_end(_context(tmp_path, agent), "run-then-head")

    assert final.get("exit_code") == 0, final.get("exit_reason")
    failed = [d["failed_at"] for d in _verified(tmp_path)]
    assert failed == ["L0-supresiones", "acceptance", None]
    assert _starts(tmp_path, "run-then-head") == [(None, True), (1, False), (None, True)]
    assert agent.found["IVA-001"][2] == {}


@pytest.mark.parametrize("pruned", [False, True])
def test_a_run_resumed_before_its_repair_starts_from_the_attempt_if_git_has_it(
    tmp_path: Path, pruned: bool
) -> None:
    """The pause falls between the rejection and the repair; a `gc` meanwhile takes the tree."""

    def work(task: AgentTask, calls: int) -> AgentStatus | None:
        if calls == 2:
            return "rate_limited"
        if calls == 3 and pruned:
            _put(task, _CODE, _OK_1)
            return None
        _whole_then_clean(task, calls)
        return None

    agent = _Agent(work)
    context = _context(tmp_path, agent)
    config: Any = {"configurable": {"thread_id": "run-resumed"}}
    saver = tmp_path / ".lictor" / "c.sqlite"
    create_graph(context, checkpointer=get_sqlite_saver(saver)).invoke(
        {"run_id": "run-resumed", "config_hash": "h", "driver_attempts": 0, "status": {}},
        config=config,
        durability=DURABILITY,
    )
    if pruned:
        # The export's private ref holds the loose commit of the call that was cut.
        for command in (
            ["update-ref", "-d", "refs/worktree/lictor/verified"],
            ["prune", "--expire=now"],
        ):
            subprocess.run(["git", *command], cwd=tmp_path, check=True, capture_output=True)

    resumed = create_graph(context, checkpointer=get_sqlite_saver(saver))
    final = resumed.invoke(Command(resume=True), config=config, durability=DURABILITY)

    assert final.get("exit_code") == 0, final.get("exit_reason")
    last = (None, True) if pruned else (1, False)
    assert _starts(tmp_path, "run-resumed") == [(None, True), (1, False), last]
    finished = [
        d
        for d in _run_events(tmp_path, "run-resumed", "agent.finished")
        if d["role"] == "implement"
    ]
    assert finished[2].get("head_reason") == (GONE if pruned else None)
    if pruned:
        assert agent.found["IVA-001"][2] == {}
        assert "ya no se conserva" in agent.prompts[2]
    else:
        assert agent.found["IVA-001"][2] == agent.found["IVA-001"][1] != {}


def test_a_repair_of_a_cut_attempt_hears_it_after_a_call_that_spent_nothing(
    tmp_path: Path,
) -> None:
    """O2 of the branch's review: the call the usage limit cut hid that the tree is half done,
    and its repair heard «conserva lo demás»."""

    def work(task: AgentTask, calls: int) -> AgentStatus | None:
        if calls == 2:
            return "rate_limited"
        _whole_then_clean(task, calls)
        return "max_turns" if calls == 1 else None

    agent = _Agent(work)
    context = _context(tmp_path, agent)
    config: Any = {"configurable": {"thread_id": "run-cut"}}
    graph = create_graph(context, checkpointer=get_sqlite_saver(tmp_path / ".lictor" / "c.sqlite"))
    graph.invoke(
        {"run_id": "run-cut", "config_hash": "h", "driver_attempts": 0, "status": {}},
        config=config,
        durability=DURABILITY,
    )

    final = graph.invoke(Command(resume=True), config=config, durability=DURABILITY)

    assert final.get("exit_code") == 0, final.get("exit_reason")
    assert _starts(tmp_path, "run-cut") == [(None, True), (1, False), (1, False)]
    for prompt in agent.prompts[1:]:
        assert "termina el escenario y corrige además" in prompt
        assert "Conserva lo demás" not in prompt


def test_gates_that_judged_the_fixed_tree_keep_nothing(tmp_path: Path) -> None:
    """S71: the profile's fix comes after the controls, so the attempt's code ran before L0
    rejected the tree it left, which isn't the one the agent would get."""
    context = _context(tmp_path, _Agent(_whole_then_clean))
    nodes = _GraphNodes(context)
    state: GraphState = {"run_id": "r", "attempt_tree": "t1"}
    fixed = FixRecord(("lint",), ("fix",), "lint", None)
    rejected = VerifyResult(ok=False, failed_at="L0-supresiones")

    head = context.vcs.get_tree("HEAD")
    assert nodes._left_to_repair(state, rejected) == RepairBase(tree="t1", head=head)
    assert nodes._left_to_repair(state, dataclasses.replace(rejected, fixed=fixed)) == RepairBase()


@pytest.mark.parametrize("reason", [GONE, UNCHANGED])
def test_a_call_that_lost_its_base_drops_it_from_the_state(reason: HeadReason) -> None:
    """A call that spends no attempt then repeats from HEAD, not from what git lost."""
    state: GraphState = {"implement_base_tree": "t1", "driver_base_tree": "d1"}
    used = RepairBase(reason=reason)

    assert _lost_base(state, used, "implement") == used.record("implement")
    assert _lost_base(state, RepairBase(tree="t1"), "implement") == {}
    assert _lost_base({}, used, "implement") == {}


def _implement_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, result: ImplementScenarioResult
) -> dict[str, Any]:
    """What `implement` writes in a state that repairs `t1`, after a call that ended so."""
    tmp_path.mkdir(exist_ok=True)
    context = _context(tmp_path, _Agent(_whole_then_clean))
    (tmp_path / ".lictor").mkdir(exist_ok=True)
    monkeypatch.setattr(context.implement_scenario, "execute", lambda _request: result)
    state: GraphState = {
        "run_id": "r",
        "current": "IVA-001",
        "scenarios": [{"id": "IVA-001", "name": "n", "file": "features/iva.feature", "line": 1}],
        "implement_base_tree": "t1",
        "implement_base_discarded": ["uv.lock"],
    }
    return _GraphNodes(context).implement(state)


def test_a_call_rejected_before_any_verification_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tampered or unreadable: whatever it was repairing isn't repaired again."""
    result = ImplementScenarioResult(
        AgentResult(status="ok"),
        "rejected",
        2,
        "sha256:x",
        failed_at="L0-estado",
        error="cambió",
        base=RepairBase(tree="t1"),
    )

    update = _implement_update(tmp_path, monkeypatch, result)

    assert (update["implement_base_tree"], update["implement_base_discarded"]) == (None, [])


def test_a_call_that_spends_no_attempt_keeps_the_base_it_used_and_drops_a_lost_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = ImplementScenarioResult(
        AgentResult(status="error"), "error", 1, "sha256:x", base=RepairBase(tree="t1")
    )
    kept = _implement_update(tmp_path / "kept", monkeypatch, result)
    lost = dataclasses.replace(result, base=RepairBase(reason=GONE))
    dropped = _implement_update(tmp_path / "lost", monkeypatch, lost)

    assert "implement_base_tree" not in kept
    assert (dropped["implement_base_tree"], dropped["implement_head_reason"]) == (None, GONE)
