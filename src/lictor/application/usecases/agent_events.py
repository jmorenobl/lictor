"""Events shared by the use cases that run the agent."""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from lictor.application.events import new_event
from lictor.application.ports import Clock
from lictor.application.run_files import relative_to_project
from lictor.domain.controls import whole_acceptance_runs
from lictor.domain.declared_decisions import decisions_data
from lictor.domain.harness import harness_refusals
from lictor.domain.harness_record import HarnessCall, harness_call
from lictor.domain.model import (
    AgentResult,
    AgentRole,
    AgentTask,
    Effort,
    Event,
    HarnessDeclaration,
)


def tokens_data(result: AgentResult) -> dict[str, int]:
    """A call's tokens as the journal and the run's totals keep them."""
    return {
        "input": result.tokens.input,
        "output": result.tokens.output,
        "cache_read": result.tokens.cache_read,
        "cache_write": result.tokens.cache_write,
    }


def denial_targets(result: AgentResult) -> list[dict[str, str]]:
    """Serialize the tool calls the backend refused."""
    return [{"tool": d.tool, "target": d.target} for d in result.permission_denials]


def tamper_event(finished: Event, changes: Sequence[str]) -> Event:
    """Record what the agent's call changed outside its copy, which has just been restored."""
    return _after_call(finished, "lictor.state.tampered.v1", {"changes": list(changes)})


def denial_event(result: AgentResult, finished: Event) -> Event:
    """Record that the agent was refused something, even if the call itself succeeded."""
    return _after_call(finished, "lictor.agent.denied.v1", {"denials": denial_targets(result)})


def _after_call(finished: Event, event_type: str, data: Mapping[str, object]) -> Event:
    """An event about a finished call: its role, its attempt and its phase, if it has one."""
    phase = {"phase": finished.data["phase"]} if "phase" in finished.data else {}
    return Event(
        id=uuid.uuid4().hex,
        type=event_type,
        source=finished.source,
        time=finished.time,
        runid=finished.runid,
        scenarioid=finished.scenarioid,
        data={
            "role": finished.data["role"],
            "attempt": finished.data["attempt"],
            **data,
            **phase,
        },
    )


@dataclass(frozen=True)
class AgentCall:
    """One call to the agent, as the journal tells it."""

    run_id: str
    scenario_id: str | None
    role: AgentRole
    attempt: int
    signal: str
    model: str
    cli_version: str
    prompt_sha: str
    raw_path: Path
    project_root: Path
    # The file the prompt was saved to, with its hash and its size in bytes.
    prompt: Mapping[str, str | int] | None = None
    max_turns: int = 0  # the call's limit, which the report sets its turns against
    effort: Effort | None = None  # what the call asked of its model; None: the backend's own
    # The acceptance as the run has it: what the agent's whole runs of it are counted against.
    acceptance_run: str = ""
    acceptance_select: str | None = None  # what narrows it: a run with it isn't a whole one
    # What the call is part of when it belongs to no scenario nor the driver: `consolidation`.
    phase: str | None = None
    # The run's last declaration of the harness, which this call's is compared with (0.37.0).
    last_harness: HarnessDeclaration | None = None

    def phase_data(self) -> dict[str, str]:
        """What its events add to tell its phase: nothing for a scenario's or the driver's."""
        return {"phase": self.phase} if self.phase else {}


class CallRequest(Protocol):
    """What a request to call the agent says of the run, shared by the driver, the implementer
    and the refactor."""

    @property
    def run_id(self) -> str: ...
    @property
    def project_root(self) -> Path: ...
    @property
    def acceptance_run(self) -> str: ...
    @property
    def acceptance_select(self) -> str | None: ...
    @property
    def last_harness(self) -> HarnessDeclaration | None: ...


def started_call(
    request: CallRequest,
    task: AgentTask,
    scenario_id: str | None,
    attempt: int,
    prompt: Mapping[str, str | int] | None,
) -> AgentCall:
    """The call about to start, from its request and its task, as the journal will tell it."""
    return AgentCall(
        run_id=request.run_id,
        scenario_id=scenario_id,
        role=task.role,
        attempt=attempt,
        signal="",
        model=task.model,
        cli_version="",
        prompt_sha=task.prompt_sha,
        raw_path=task.raw_path,
        project_root=request.project_root,
        prompt=prompt,
        max_turns=task.max_turns,
        effort=task.effort,
        acceptance_run=request.acceptance_run,
        acceptance_select=request.acceptance_select,
        last_harness=request.last_harness,
    )


def call_harness(call: AgentCall, task: AgentTask, result: AgentResult) -> HarnessCall:
    """What a finished call says of the person's harness: against the run's last declaration,
    with the commands it refused of those the call's rules grant (0.37.0)."""
    return harness_call(
        call.last_harness,
        result,
        model=task.model,
        excluded=task.excluded_skills,
        refusals=harness_refusals(result.permission_denials, task.allowed_tools),
    )


def agent_started_event(
    clock: Clock, call: AgentCall, max_attempts: int, extra: Mapping[str, object] | None = None
) -> Event:
    """Record that a call is about to start, so that whoever watches knows what it waits for.

    It is written before the integrity snapshot is taken, so it is part of what the call must leave
    as it was. `extra` is what a role adds: the driver's retry, what it repairs (0.33.0).
    """
    return new_event(
        clock,
        "lictor.agent.started.v1",
        call.run_id,
        scenario_id=call.scenario_id,
        data={
            "role": call.role,
            "attempt": call.attempt,
            "max_attempts": max_attempts,
            "prompt": dict(call.prompt) if call.prompt else None,
            **call.phase_data(),
            **(extra or {}),
        },
    )


def agent_finished_event(
    clock: Clock,
    call: AgentCall,
    result: AgentResult,
    extra: Mapping[str, object] | None = None,
) -> Event:
    """Record how a call to the agent ended and where its raw output lies."""
    stderr_path = result.stderr_path
    return new_event(
        clock,
        "lictor.agent.finished.v1",
        call.run_id,
        scenario_id=call.scenario_id,
        data={
            "role": call.role,
            "attempt": call.attempt,
            "status": result.status,
            "signal": call.signal,
            "exit_code": result.exit_code,
            "permission_denials": denial_targets(result),
            "model": call.model,
            "effort": call.effort,
            "cli_version": call.cli_version,
            "tokens": tokens_data(result),
            "cost_usd": result.cost_usd or 0.0,
            "cost_kind": result.cost_kind,
            "turns": result.turns,
            "max_turns": call.max_turns,
            "whole_acceptance_runs": whole_acceptance_runs(
                result.bash_commands, call.acceptance_run, call.acceptance_select
            ),
            "duration_ms": result.duration_ms,
            "prompt_sha": call.prompt_sha,
            "prompt": dict(call.prompt) if call.prompt else None,
            "raw": relative_to_project(call.raw_path, call.project_root),
            "stderr": (
                relative_to_project(stderr_path, call.project_root) if stderr_path else None
            ),
            **decisions_data(call.role, result.decided),
            **call.phase_data(),
            **(extra or {}),
        },
    )
