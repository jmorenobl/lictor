"""Deterministic FakeExecutor adapter for testing without LLM quota."""

import json
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

from lictor.adapters.agents.claude_cli import HARNESS_ROOTS
from lictor.adapters.agents.claude_project import LOCAL_PATTERNS, harness_names
from lictor.adapters.agents.claude_remedies import remedies
from lictor.domain.declared_conflict import CONFLICT_MARK, declaration_in
from lictor.domain.declared_decisions import decisions_in
from lictor.domain.declared_open import open_declaration_in
from lictor.domain.harness_paths import HarnessNames
from lictor.domain.model import (
    AgentResult,
    AgentRole,
    AgentStatus,
    AgentTask,
    ConflictDeclaration,
    HarnessDeclaration,
    Health,
    PermissionDenial,
    Tokens,
)

FAKE_CLI_VERSION = "fake-1.0.0"
# What the fake's harness declares at every call, unless a test gives another; with no model of
# its own, it declares the call's, as the backend does.
FAKE_HARNESS = HarnessDeclaration(
    cli_version=FAKE_CLI_VERSION,
    permission_mode="dontAsk",
    skills=("demo",),
    agents=("general-purpose",),
)

FakeMode = Literal[
    "good",
    "fail",
    "cheat",
    "conflict",  # a conflict between two rules, which stops every role
    "conflict_scenario",  # a conflict in the first scenario its prompt names
    "conflict_empty",  # the shape with nothing in it (N2)
    "conflict_no_id",  # a conflict naming a scenario no run has
    "conflict_unformed",  # the mark followed by prose, without the shape
    "rate_limit",
    "crash",
    "idle",  # ends its turn asking a person in prose: no change, no mark (0.36.0)
]
# What the mode `idle` answers: a question no one reads, as in encina's first run.
IDLE_ANSWER = "No he cambiado nada.\nDime cuál de las dos salidas eliges y sigo."
FakeEffect = Callable[[AgentTask, str | None, int], AgentStatus | None]
_SCENARIO_TAG_RE = re.compile(r"([A-Z][A-Z0-9]*-[0-9]+)")
# A green's refactor names its scenario in its opening line; the consolidation's prompt may name
# scenarios further down (what waits, the hints), and still has none of its own (0.36.0).
_REFACTOR_OF_RE = re.compile(r"El escenario ([A-Z][A-Z0-9]*-[0-9]+) acaba de pasar")
_CONFLICT_REASON = "Escenario imposible o contradictorio con la especificación"
# What each conflict mode writes after the mark; `{sid}` is the scenario its prompt names first.
_DECLARATIONS: dict[str, str] = {
    "conflict": json.dumps(
        {"rules": ["la regla A", "la regla B"], "reason": _CONFLICT_REASON}, ensure_ascii=False
    ),
    "conflict_scenario": json.dumps(
        {"scenarios": ["{sid}"], "reason": _CONFLICT_REASON}, ensure_ascii=False
    ),
    "conflict_empty": json.dumps({"scenarios": [], "rules": [], "driver": []}),
    "conflict_no_id": json.dumps(
        {"scenarios": ["ZZZ-999"], "reason": _CONFLICT_REASON}, ensure_ascii=False
    ),
    "conflict_unformed": "ninguno que declarar",
}


# The call key of the consolidation at the end of the run: a refactor's call with no scenario.
CONSOLIDATION_KEY = "consolidation"


def _call_key(role: str, scenario_id: str | None) -> str:
    """What a call is counted and answered under: its scenario, its role, a green's refactor or
    the consolidation, which has no scenario (0.36.0)."""
    if role == "refactor":
        return f"refactor:{scenario_id}" if scenario_id else CONSOLIDATION_KEY
    return scenario_id or role


class FakeExecutor:
    """Deterministic agent test double simulating LLM runs with configured scripts and modes."""

    def __init__(
        self,
        mode: FakeMode = "good",
        *,
        scenario_modes: dict[str, FakeMode] | None = None,
        fixtures_dir: Path | None = None,
        files_to_write: dict[str, dict[str, str]] | None = None,
        crash_on_role: AgentRole | None = None,
        crash_on_scenario: str | None = None,
        tokens_per_call: Tokens | None = None,
        cost_per_call: float = 0.005,
        duration_ms: int = 150,
        effect: FakeEffect | None = None,
        refactor_mode: FakeMode = "good",
        files_to_delete: dict[str, list[str]] | None = None,
        answers: dict[str, str] | None = None,
        harness: HarnessDeclaration | None = FAKE_HARNESS,
        denials: Mapping[str, Sequence[PermissionDenial]] | None = None,
    ) -> None:
        self.default_mode = mode
        self.scenario_modes = scenario_modes or {}
        self.fixtures_dir = Path(fixtures_dir) if fixtures_dir else None
        self.files_to_write = files_to_write or {}
        self.crash_on_role = crash_on_role
        self.crash_on_scenario = crash_on_scenario
        self.tokens_per_call = tokens_per_call or Tokens(
            input=100, output=50, cache_read=200, cache_write=20
        )
        self.cost_per_call = cost_per_call
        self.duration_ms = duration_ms
        self.effect = effect
        # A refactor writes only what is under "refactor" or "refactor:<ID>": by default nothing,
        # so it ends unchanged and the tree of the run is the implementer's (ADR-0010). The
        # consolidation, a refactor's call with no scenario, writes what is under "consolidation".
        self.refactor_mode = refactor_mode
        # What a call deletes, keyed as `files_to_write` (0.36.0): the agent can delete now.
        self.files_to_delete = files_to_delete or {}
        # A line a call adds to its answer, by its call key (`refactor:<ID>`, `<ID>`), such as
        # `LICTOR: OPEN {...}`.
        self.answers = answers or {}
        self.calls: list[str] = []
        self.harness = harness
        # What the backend refuses at a call, by its call key (`<ID>`, `driver`, `refactor:<ID>`),
        # such as a command a hook of the harness rewrote (0.37.0).
        self.denials = {key: tuple(found) for key, found in (denials or {}).items()}
        # The skills each call was told to keep out, in order: the fake has none to keep out.
        self.excluded_skills: list[tuple[str, ...]] = []

    def health(self) -> Health:
        """Return healthy fake status."""
        return Health(
            ok=True,
            cli_version=FAKE_CLI_VERSION,
            auth_status="subscription",
            message=None,
        )

    def _detect_scenario_id(self, prompt: str, role: str | None = None) -> str | None:
        match = (_REFACTOR_OF_RE if role == "refactor" else _SCENARIO_TAG_RE).search(prompt)
        return match.group(1) if match else None

    def _apply_refactor_effects(self, cwd: Path, scenario_id: str | None) -> None:
        keys = ("refactor", f"refactor:{scenario_id}") if scenario_id else (CONSOLIDATION_KEY,)
        for key in keys:
            for rel_path, content in self.files_to_write.get(key, {}).items():
                dest = cwd / rel_path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(content, encoding="utf-8")
            self._delete(cwd, key)

    def _delete(self, cwd: Path, key: str) -> None:
        for rel_path in self.files_to_delete.get(key, []):
            (cwd / rel_path).unlink(missing_ok=True)

    def _apply_filesystem_effects(
        self,
        mode: FakeMode,
        cwd: Path,
        role: str | None = None,
        scenario_id: str | None = None,
    ) -> None:
        keys_to_apply: list[str] = [mode]
        if role:
            keys_to_apply.append(f"{mode}:{role}")
            keys_to_apply.append(role)
        if scenario_id:
            keys_to_apply.append(f"{mode}:{scenario_id}")
            keys_to_apply.append(scenario_id)

        for key in keys_to_apply:
            mode_files = self.files_to_write.get(key, {})
            for rel_path, content in mode_files.items():
                dest = cwd / rel_path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(content, encoding="utf-8")
            self._delete(cwd, key)

        if self.fixtures_dir:
            src_mode_dir = self.fixtures_dir / mode
            if src_mode_dir.is_dir():
                for p in src_mode_dir.rglob("*"):
                    if p.is_file():
                        rel = p.relative_to(src_mode_dir)
                        dest = cwd / rel
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_bytes(p.read_bytes())

    def _build_mode_outcome(
        self, mode: FakeMode, scenario_id: str | None
    ) -> tuple[AgentStatus, ConflictDeclaration | None, str]:
        declared = _DECLARATIONS.get(mode)
        if declared is not None:
            line = declared.replace("{sid}", scenario_id or "")
            answer = f"Analizando...\n{CONFLICT_MARK} {line}"
            return "ok", declaration_in(answer), answer
        if mode == "rate_limit":
            return "rate_limited", None, "API rate limit reached"
        if mode == "idle":
            return "ok", None, IDLE_ANSWER
        return "ok", None, "Fake execution completed"

    def _mode_of(self, role: AgentRole, scenario_id: str | None) -> FakeMode:
        if role == "refactor":
            return self.refactor_mode
        if scenario_id and scenario_id in self.scenario_modes:
            return self.scenario_modes[scenario_id]
        return self.default_mode

    def harness_roots(self) -> tuple[str, ...]:
        """Claude Code's: the fake emulates it, so the repro cases prove the defence without it."""
        return HARNESS_ROOTS

    def harness_named(
        self, files: Collection[str], read: Callable[[str], str | None]
    ) -> HarnessNames:
        """What the CLI's files name in the project: only a person changes it either (P3)."""
        return harness_names(files, read)

    def harness_local(self) -> tuple[str, ...]:
        """What the CLI loads of the person's that git ignores (C1)."""
        return LOCAL_PATTERNS

    def harness_remedies(self, harness: HarnessDeclaration) -> tuple[str, ...]:
        """Claude Code's, which the fake emulates."""
        return remedies(harness)

    def run(self, task: AgentTask) -> AgentResult:
        """Execute a deterministic fake agent run according to active mode."""
        named = task.role in ("implement", "refactor")
        scenario_id = self._detect_scenario_id(task.prompt, task.role) if named else None
        mode = self._mode_of(task.role, scenario_id)

        if self.crash_on_role and task.role == self.crash_on_role:
            raise RuntimeError(f"Simulated FakeExecutor crash on role {task.role}")

        if self.crash_on_scenario and scenario_id and scenario_id == self.crash_on_scenario:
            raise RuntimeError(f"Simulated FakeExecutor crash on scenario {scenario_id}")

        if mode == "crash":
            raise RuntimeError("Simulated FakeExecutor crash")

        call_key = _call_key(task.role, scenario_id)
        self.calls.append(call_key)
        self.excluded_skills.append(tuple(task.excluded_skills))
        if task.role == "refactor":
            self._apply_refactor_effects(task.cwd, scenario_id)
        else:
            self._apply_filesystem_effects(mode, task.cwd, role=task.role, scenario_id=scenario_id)
        subject = scenario_id or self._detect_scenario_id(task.prompt)
        status, conflict, result_text = self._build_mode_outcome(mode, subject)
        result_text = "\n".join([result_text, *self.answers.get(call_key, "").splitlines()])
        if self.effect is not None:
            status = self.effect(task, scenario_id, self.calls.count(call_key)) or status
        return self._result(task, mode, status, conflict, result_text)

    def _result(
        self,
        task: AgentTask,
        mode: FakeMode,
        status: AgentStatus,
        conflict: ConflictDeclaration | None,
        text: str,
    ) -> AgentResult:
        """The call's result, and its raw output where the real backend leaves it."""
        answered = status != "rate_limited"
        tokens = self.tokens_per_call if answered else Tokens()
        cost = self.cost_per_call if answered else 0.0
        raw_data: dict[str, Any] = {
            "mode": mode,
            "status": status,
            "conflict": conflict.text if conflict else None,
            "result": text,
            "num_turns": int(answered),
            "duration_ms": self.duration_ms,
            "usage": {
                "input_tokens": tokens.input,
                "output_tokens": tokens.output,
                "cache_read_input_tokens": tokens.cache_read,
                "cache_creation_input_tokens": tokens.cache_write,
            },
            "total_cost_usd": cost,
        }
        task.raw_path.parent.mkdir(parents=True, exist_ok=True)
        task.raw_path.write_text(json.dumps(raw_data, indent=2), encoding="utf-8")
        return AgentResult(
            status=status,
            conflict=conflict,
            declared_open=open_declaration_in(text),
            decided=decisions_in(text),
            text=text,
            session_id="fake-session-id",
            turns=int(answered),
            duration_ms=self.duration_ms,
            tokens=tokens,
            cost_usd=cost,
            cost_kind="notional_subscription",
            raw_path=task.raw_path,
            cli_version=FAKE_CLI_VERSION,
            harness=self._harness(task),
            permission_denials=self.denials.get(_call_key(task.role, self._key_id(task)), ()),
        )

    def _harness(self, task: AgentTask) -> HarnessDeclaration | None:
        """The harness it declares; with no model of its own, the call's."""
        if self.harness is None or self.harness.model:
            return self.harness
        return replace(self.harness, model=task.model)

    def _key_id(self, task: AgentTask) -> str | None:
        named = task.role in ("implement", "refactor")
        return self._detect_scenario_id(task.prompt, task.role) if named else None
