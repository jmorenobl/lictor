"""The task of one call to the agent, built the same way by every role that makes one."""

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from lictor.application.skill import LICTOR_SKILLS
from lictor.domain.model import AgentRole, AgentTask, Effort


class TaskRequest(Protocol):
    """What a request to call the agent says of the call's limits, for every role."""

    @property
    def project_root(self) -> Path: ...
    @property
    def model(self) -> str: ...
    @property
    def effort(self) -> Effort | None: ...
    @property
    def max_turns(self) -> int: ...
    @property
    def timeout_s(self) -> int: ...
    @property
    def due(self) -> Sequence[str] | None: ...


def agent_task(
    request: TaskRequest,
    role: AgentRole,
    prompt: tuple[str, str],
    allowed_tools: Sequence[str],
    raw_path: Path,
) -> AgentTask:
    """The call's task: its prompt and its sha, its rules and its evidence, the request's limits,
    and Lictor's own skills kept out of it (0.37.0)."""
    text, sha = prompt
    return AgentTask(
        role=role,
        prompt=text,
        prompt_sha=sha,
        cwd=request.project_root,
        model=request.model,
        effort=request.effort,
        allowed_tools=allowed_tools,
        max_turns=request.max_turns,
        timeout_s=request.timeout_s,
        raw_path=raw_path,
        due=request.due,
        excluded_skills=LICTOR_SKILLS,
    )
