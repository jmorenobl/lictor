"""Unit tests for the events of a call to the agent: their whole shape is what the report reads."""

from dataclasses import dataclass, replace
from pathlib import Path

from lictor.application.events import SOURCE
from lictor.application.usecases.agent_events import (
    AgentCall,
    agent_finished_event,
    agent_started_event,
    call_harness,
    denial_event,
    started_call,
    tamper_event,
)
from lictor.domain.harness import harness_digest
from lictor.domain.model import (
    AgentResult,
    AgentTask,
    DecidedDeclaration,
    Decision,
    HarnessDeclaration,
    PermissionDenial,
    Tokens,
)


class _Clock:
    def now_iso(self) -> str:
        return "2026-11-03T12:00:00Z"


PROMPT: dict[str, str | int] = {
    "path": ".lictor/runs/R1/IVA-001/002-implement.prompt.md",
    "hash": "sha256:q",
    "bytes": 9_190,
}
CALL = AgentCall(
    run_id="R1",
    scenario_id="IVA-001",
    role="implement",
    attempt=2,
    signal="ok",
    model="claude-x",
    cli_version="2.1.316",
    prompt_sha="sha256:p",
    raw_path=Path("/p/.lictor/runs/R1/IVA-001/002-implement.json"),
    project_root=Path("/p"),
    prompt=PROMPT,
    max_turns=40,
    effort="high",
    acceptance_run="suite tests/acceptance -q --junitxml {out}",
    acceptance_select="-k test_{scenario_name}",
)
RESULT = AgentResult(
    status="ok",
    tokens=Tokens(input=1, output=2, cache_read=3, cache_write=4),
    cost_usd=0.5,
    cost_kind="estimated",
    turns=6,
    duration_ms=700,
    exit_code=0,
    stderr_path=Path("/p/.lictor/runs/R1/IVA-001/002-implement.stderr.log"),
    permission_denials=(PermissionDenial(tool="Bash", target="git push"),),
    bash_commands=(
        "suite tests/acceptance -q",
        "suite tests/acceptance -q -k test_iva_001",
        "suite tests/acceptance -x",
    ),
)


def test_agent_finished_event_records_the_whole_call() -> None:
    event = agent_finished_event(_Clock(), CALL, RESULT, extra={"reverted_files": ["x"]})

    assert (event.type, event.runid, event.scenarioid, event.time) == (
        "lictor.agent.finished.v1",
        "R1",
        "IVA-001",
        "2026-11-03T12:00:00Z",
    )
    assert event.data == {
        "role": "implement",
        "attempt": 2,
        "status": "ok",
        "signal": "ok",
        "exit_code": 0,
        "permission_denials": [{"tool": "Bash", "target": "git push"}],
        "model": "claude-x",
        "effort": "high",
        "cli_version": "2.1.316",
        "tokens": {"input": 1, "output": 2, "cache_read": 3, "cache_write": 4},
        "cost_usd": 0.5,
        "cost_kind": "estimated",
        "turns": 6,
        "max_turns": 40,
        "whole_acceptance_runs": 2,
        "duration_ms": 700,
        "prompt_sha": "sha256:p",
        "prompt": PROMPT,
        "raw": ".lictor/runs/R1/IVA-001/002-implement.json",
        "stderr": ".lictor/runs/R1/IVA-001/002-implement.stderr.log",
        "reverted_files": ["x"],
    }


def test_agent_finished_event_without_cost_or_stderr() -> None:
    event = agent_finished_event(_Clock(), replace(CALL, prompt=None), AgentResult(status="error"))

    assert (event.data["cost_usd"], event.data["stderr"], event.data["prompt"]) == (0.0, None, None)
    assert "reverted_files" not in event.data


def test_agent_finished_event_keeps_what_was_decided_only_from_who_decides() -> None:
    declared = DecidedDeclaration((Decision("redondeo", "src/iva.py"),), malformed=True)
    result = replace(RESULT, decided=declared)

    plain = agent_finished_event(_Clock(), CALL, RESULT)
    said = agent_finished_event(_Clock(), CALL, result)
    refactor = agent_finished_event(_Clock(), replace(CALL, role="refactor"), result)

    assert said.data == {
        **plain.data,
        "decisions": [{"what": "redondeo", "where": "src/iva.py"}],
        "decisions_malformed": True,
    }
    assert not {"decisions", "decisions_malformed"} & {*plain.data, *refactor.data}


def test_tamper_and_denial_events_share_the_envelope_of_the_call() -> None:
    finished = agent_finished_event(_Clock(), CALL, RESULT)

    tampered = tamper_event(finished, (".git/config", "lictor.json"))
    denied = denial_event(RESULT, finished)

    for event, kind in ((tampered, "lictor.state.tampered.v1"), (denied, "lictor.agent.denied.v1")):
        assert (event.type, event.source, event.time, event.runid, event.scenarioid) == (
            kind,
            SOURCE,
            "2026-11-03T12:00:00Z",
            "R1",
            "IVA-001",
        )
        assert len(event.id) == 32
        assert event.id != finished.id
    assert tampered.data == {
        "role": "implement",
        "attempt": 2,
        "changes": [".git/config", "lictor.json"],
    }
    assert denied.data == {
        "role": "implement",
        "attempt": 2,
        "denials": [{"tool": "Bash", "target": "git push"}],
    }


def test_agent_started_event_says_which_attempt_of_how_many_and_where_the_prompt_is() -> None:
    event = agent_started_event(_Clock(), CALL, max_attempts=3)

    assert (event.type, event.runid, event.scenarioid, event.time) == (
        "lictor.agent.started.v1",
        "R1",
        "IVA-001",
        "2026-11-03T12:00:00Z",
    )
    assert event.data == {
        "role": "implement",
        "attempt": 2,
        "max_attempts": 3,
        "prompt": PROMPT,
    }


def test_every_event_of_a_call_with_a_phase_tells_it() -> None:
    """The consolidation's call has no scenario: its phase says whose it is (0.36.0)."""
    call = replace(CALL, scenario_id=None, role="refactor", phase="consolidation")
    finished = agent_finished_event(_Clock(), call, RESULT)
    events = (
        agent_started_event(_Clock(), call, max_attempts=1),
        finished,
        tamper_event(finished, (".git/config",)),
        denial_event(RESULT, finished),
    )

    assert [event.data.get("phase") for event in events] == ["consolidation"] * 4


def test_agent_started_event_without_a_saved_prompt() -> None:
    event = agent_started_event(_Clock(), replace(CALL, prompt=None), max_attempts=1)

    assert event.data["prompt"] is None


def test_a_started_call_takes_the_run_from_its_request_and_the_rest_from_its_task() -> None:
    @dataclass(frozen=True)
    class _Request:
        run_id: str = "R1"
        project_root: Path = Path("/p")
        acceptance_run: str = "suite tests/acceptance -q --junitxml {out}"
        acceptance_select: str | None = "-k test_{scenario_name}"
        last_harness: HarnessDeclaration | None = None

    task = AgentTask(
        role="implement",
        prompt="x",
        prompt_sha="sha256:p",
        cwd=Path("/p"),
        model="claude-x",
        allowed_tools=(),
        max_turns=40,
        timeout_s=1,
        raw_path=Path("/p/.lictor/runs/R1/IVA-001/002-implement.json"),
        effort="high",
    )

    call = started_call(_Request(), task, "IVA-001", 2, CALL.prompt)
    decl = HarnessDeclaration(skills=("demo",))
    told = started_call(_Request(last_harness=decl), task, "IVA-001", 2, CALL.prompt)

    assert call == replace(CALL, signal="", cli_version="")
    assert told.last_harness == decl


def test_a_finished_calls_harness_is_read_against_the_runs_last_one() -> None:
    """0.37.0: the declaration at the run's first call; the commands the harness refused of
    those the call's rules grant."""
    decl = HarnessDeclaration(model="claude-x", skills=("demo",))
    task = AgentTask(
        role="implement",
        prompt="x",
        prompt_sha="sha256:p",
        cwd=Path("/p"),
        model="claude-x",
        allowed_tools=("Bash(uv run pytest:*)",),
        max_turns=40,
        timeout_s=1,
        raw_path=Path("/p/raw.json"),
        excluded_skills=("lictor",),
    )
    rewritten = PermissionDenial("Bash", "rtk uv run pytest -q", "t1", "uv run pytest -q")
    ungranted = PermissionDenial("Bash", "rtk curl x", "t2", "curl x")
    result = replace(RESULT, harness=decl, permission_denials=(rewritten, ungranted))

    first = call_harness(CALL, task, result)
    later = call_harness(replace(CALL, last_harness=decl), task, result)

    assert first.sha == harness_digest(decl)
    assert [r.asked for r in first.refusals] == ["uv run pytest -q"]
    assert "harness" in first.data
    assert "harness" not in later.data
    assert later.data["harness_sha"] == first.sha
