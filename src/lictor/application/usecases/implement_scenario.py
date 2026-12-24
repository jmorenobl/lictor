"""ImplementScenario use case for executing an implementation attempt for a scenario."""

import hashlib
import importlib.resources
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from lictor.application.harness import LocalHarness
from lictor.application.ports import Clock, EventLog, Executor, SpecSource, Vcs
from lictor.application.repair_start import start_of
from lictor.application.run_files import (
    LictorTools,
    agent_files_dir,
    attempt_prefix,
    lictor_tools_dir,
    save_prompt,
    unused_path,
)
from lictor.application.usecases.agent_events import started_call
from lictor.application.usecases.agent_task import agent_task
from lictor.application.usecases.agent_turn import AgentTurns
from lictor.domain.api import IMPLEMENTER_API, IMPLEMENTER_API_BLOCKS
from lictor.domain.attempt_repair import repair_lines
from lictor.domain.complexity import implementer_complexity_text
from lictor.domain.controls import (
    AGENT_FILES,
    AgentFix,
    AgentMeasure,
    CommandControl,
    Control,
    agent_command,
    agent_command_lines,
    agent_measures,
    agent_measures_text,
    code_controls,
    runnable_command,
)
from lictor.domain.declared_conflict import DeclaredConflict
from lictor.domain.driver_repair import FROM_HEAD, RepairBase
from lictor.domain.duplication import implementer_duplication_text
from lictor.domain.entry_points import EntryPoint
from lictor.domain.errors import SealTamperedError
from lictor.domain.generated import NO_GENERATED, Generated
from lictor.domain.harness import HarnessRefusal
from lictor.domain.hints import Guidance, ScopedHint, guidance_placeholders
from lictor.domain.model import (
    AgentResult,
    AgentSignal,
    AgentStatus,
    Effort,
    HarnessDeclaration,
    Scenario,
)
from lictor.domain.person_tests import WaitingTest
from lictor.domain.prompt_lists import (
    AcceptanceCost,
    entry_points_block,
    filled,
    forbidden_rule,
    greens_rule,
    guarded_rule,
    loop_rule,
    person_tests_rule,
    suppressions_rule,
    whole_rule,
)
from lictor.domain.removal import remove_text
from lictor.domain.rules import error_for_agent

_STOPPED_EARLY_NOTES: dict[str, str] = {
    "max_turns": "El intento anterior se quedó sin turnos antes de terminar.",
    "timeout": "El intento anterior se quedó sin tiempo antes de terminar.",
}


@dataclass(frozen=True)
class ImplementScenarioRequest:
    """Request payload for ImplementScenario use case."""

    project_root: Path
    run_id: str
    scenario: Scenario
    attempt: int
    model: str
    allowed_tools: Sequence[str]
    max_turns: int
    timeout_s: int
    paths_writable: Sequence[str]
    paths_protected: Sequence[str]
    paths_driver: Sequence[str]
    suppressions: Sequence[str]
    green_ids: Sequence[str]
    check_commands: Sequence[str]  # what checks its work, from the controls (F83)
    hints: str
    effort: Effort | None = None  # the role's effort; None: the backend's own
    # What `lictor.json` scopes to some feature files: the scenario's file picks what it hears.
    scoped_hints: Sequence[ScopedHint] = ()
    fixes: Sequence[AgentFix] = ()  # what it runs after its last change, before the checks
    # The tests a person still has to assert: guarded as greens, and told (0.33.0, A1).
    guarded_ids: Sequence[str] = ()
    last_error: str | None = None
    failed_at: str | None = None
    # Idle attempts in a row before this one (amendment of ADR-0004, 0.36.0): told how to stop.
    idle_attempts: int = 0
    prompt_template: str | None = None
    agent_failures: int = 0
    last_agent_status: AgentStatus | None = None
    forbidden_paths: Sequence[str] = ()
    max_attempts: int = 0  # only to tell whoever watches; the graph decides when they run out
    # The controls the run verifies, and the plugins its environment loads: the minimums of the
    # ones that run are told to the agent (F55); a skipped control demands nothing.
    controls: Sequence[Control] = ()
    installed_plugins: Sequence[str] = ()
    # The profile's files, copied next to the call when a control the agent must meet names them.
    agent_files: Sequence[Path] = ()
    generated: Generated = NO_GENERATED  # new files only, with their generators (ADR-0024)
    ci_only: str = ""  # the rule on the tests only the CI runs (S58), or nothing
    # The acceptance as the run has it: the journal counts the agent's whole runs of it.
    acceptance_run: str = ""
    acceptance_select: str | None = None  # what narrows it, which no whole run carries
    # The acceptance narrowed to this scenario's test, for the agent's loop, or None.
    scenario_check: str | None = None
    # How long the last whole acceptance of the run took (0.38.0), and whether the person lets
    # the agent run it (`acceptance.agent_whole`): both only change what the prompt says.
    acceptance_ms: AcceptanceCost = None
    agent_whole: bool = True
    # What its verification has due, which its process gets too (ADR-0026): the greens and its
    # scenario. None: the variable is neither set nor inherited.
    due: Sequence[str] | None = None
    # The person's tests that wait for its scenario: due now, they must pass (ADR-0026, point 5).
    person_tests: Sequence[WaitingTest] = ()
    # The run's last declaration of the harness, which the call's is compared with (0.37.0).
    last_harness: HarnessDeclaration | None = None
    # The attempt it repairs, after a gate that ran nothing of it, or HEAD and why (0.39.0).
    base: RepairBase = FROM_HEAD
    # The project's entry points, told in the prompt (ADR-0029).
    entry_points: Sequence[EntryPoint] = ()

    @property
    def guidance(self) -> Guidance:
        """What the person tells the agent through Lictor: the hints, common and scoped."""
        return Guidance(self.hints, self.scoped_hints)


@dataclass(frozen=True)
class ImplementScenarioResult:
    """Result of ImplementScenario use case."""

    agent_result: AgentResult
    agent_signal: AgentSignal
    attempt: int
    prompt_sha: str
    agent_failures: int = 0
    attempt_slot: int = 1
    tree: str | None = None
    failed_at: str | None = None
    error: str | None = None
    conflict: DeclaredConflict | None = None  # what the call declared, judged
    # The command a hook of the person's harness rewrote into a denied one: the run pauses.
    blocked: HarnessRefusal | None = None
    # What the call started from: the tree it repaired, or HEAD and why (0.39.0).
    base: RepairBase = FROM_HEAD


@dataclass
class ImplementScenario:
    """Use case to execute an implementation attempt on a single scenario."""

    vcs: Vcs
    executor: Executor
    spec_source: SpecSource
    event_log: EventLog
    clock: Clock
    local: LocalHarness | None = None  # the person's local files of the harness (0.37.0, P3)

    def execute(self, request: ImplementScenarioRequest) -> ImplementScenarioResult:
        """Verify the seal, run the agent on a copy of HEAD, or of the attempt it repairs, with an
        integrity snapshot, and read its result."""
        if not self.spec_source.verify_seal(request.project_root, request.paths_driver):
            raise SealTamperedError(
                "La especificación o el driver cambiaron fuera de Lictor. "
                "Edición manual detectada; ejecución terminada."
            )

        raw_template = (
            request.prompt_template
            if request.prompt_template is not None
            else importlib.resources.files("lictor.prompts")
            .joinpath("implement.md")
            .read_text(encoding="utf-8")
        )
        prompt_sha = f"sha256:{hashlib.sha256(raw_template.encode('utf-8')).hexdigest()}"

        start = start_of(self.vcs, request.base)
        request = replace(request, base=start.base)
        # Only a control of the code that blocks is the implementer's to meet (ADR-0013, 0014).
        blocking = tuple(c for c in code_controls(request.controls) if c.mode == "block")
        with (
            agent_files_dir(request.project_root, _profile_files(request, blocking)) as files_dir,
            lictor_tools_dir(request.project_root) as tools,
        ):
            files = str(files_dir) if files_dir is not None else None
            prompt = self._prompt(request, raw_template, blocking, files, tools)

            prefix = attempt_prefix(
                request.project_root, request.run_id, request.scenario.id.value, request.attempt + 1
            )
            prefix.parent.mkdir(parents=True, exist_ok=True)
            # A call that keeps its attempt must not overwrite the evidence of the last one.
            raw_path = unused_path(
                prefix.with_name(f"{prefix.name}-implement.json"), request.agent_failures
            )

            task = agent_task(
                request,
                "implement",
                (prompt, prompt_sha),
                tools.call_rules(request.allowed_tools, files),
                raw_path,
            )
            prompt_file = save_prompt(raw_path, prompt, request.project_root)
            started = started_call(
                request, task, request.scenario.id.value, request.attempt + 1, prompt_file
            )
            turn = AgentTurns(
                self.vcs,
                self.executor,
                self.event_log,
                self.clock,
                request.paths_driver,
                self.local,
                start,
            ).take(
                task,
                started,
                max_attempts=request.max_attempts,
                agent_failures=request.agent_failures,
                attempt_if_kept=request.attempt,
            )
        outcome, agent_signal = turn.outcome, turn.signal
        new_attempt = request.attempt if turn.keeps else request.attempt + 1

        return ImplementScenarioResult(
            agent_result=outcome.agent_result,
            agent_signal=agent_signal,
            attempt=new_attempt,
            prompt_sha=prompt_sha,
            agent_failures=turn.failures,
            attempt_slot=request.attempt + 1,
            tree=outcome.tree,
            failed_at=outcome.failed_at if agent_signal == "rejected" else None,
            error=outcome.error if agent_signal == "rejected" else None,
            conflict=turn.conflict,
            blocked=turn.blocked,
            base=start.base,
        )

    def _prompt(
        self,
        request: ImplementScenarioRequest,
        template: str,
        blocking: Sequence[CommandControl],
        files: str | None,
        tools: LictorTools,
    ) -> str:
        measures = [
            replace(measure, command=command)
            for measure in agent_measures(request.controls, request.installed_plugins)
            if (command := runnable_command(measure.command, files)) is not None
        ]
        own = [cmd for c in blocking if (cmd := agent_command(c, files)) is not None]
        replacements = {
            "{repo}": request.project_root.name,
            "{id}": request.scenario.id.value,
            "{gherkin_del_escenario}": self.spec_source.scenario_text(
                request.project_root, request.scenario
            ),
            "{writable}": ", ".join(request.paths_writable),
            "{protected}": ", ".join(request.paths_protected),
            "{regla_prohibidas}": forbidden_rule(request.forbidden_paths, "implement"),
            "{regla_supresiones}": suppressions_rule(request.suppressions, "implement"),
            "{regla_borrar}": remove_text(tools.remove),
            "{regla_verdes}": greens_rule(len(request.green_ids), "implement")
            + guarded_rule(request.guarded_ids),
            "{regla_tests_persona}": person_tests_rule(request.person_tests),
            "{bucle}": _loop(request),
            **agent_command_lines(
                tools.call_rules(request.allowed_tools, files),
                request.check_commands,
                request.fixes,
                files,
                [*(m.command for m in measures), *own],
            ),
            "{medidas}": _measures_text(measures, blocking, files, _measures_api(request)),
            "{bloque_de_error}": _error_block(request),
            # The person's texts: `filled` never reads what a replacement brings.
            "{regla_generadas}": request.generated.rule,
            "{regla_solo_ci}": request.ci_only,
            "{puntos_de_entrada}": entry_points_block(request.entry_points, "implement"),
            **guidance_placeholders(
                request.guidance,
                (request.scenario.file,),
                "implement",
            ),
        }
        return filled(template, replacements)


def _loop(request: ImplementScenarioRequest) -> str:
    """What the implementer runs while it works, and what the whole acceptance costs."""
    after = request.failed_at == "acceptance"
    check, cost = request.scenario_check, request.acceptance_ms
    return whole_rule(cost, request.agent_whole, check, after) or loop_rule(check, after, cost)


def _error_block(request: ImplementScenarioRequest) -> str:
    """What the last attempt left the agent: how it stopped early, and why it failed; and, after
    a gate that ran nothing of it, that its copy holds it, or why it doesn't (0.39.0)."""
    block = _STOPPED_EARLY_NOTES.get(request.last_agent_status or "", "")
    if not request.last_error:
        return block
    failed_at = request.failed_at or "verificación"
    error = error_for_agent(request.failed_at, request.last_error, idle=request.idle_attempts > 0)
    failure = (
        repair_lines(request.base, failed_at, error)
        or f"El intento anterior falló en {failed_at}:\n{error}"
    )
    return f"{block}\n{failure}".strip()


def _measures_api(request: ImplementScenarioRequest) -> str | None:
    """The mode of the run's API control, if it has one: the implementer always hears of it, in
    either mode, since what breaks goes to the report (ADR-0017), and of a conflict when it
    blocks."""
    return next((c.mode for c in request.controls if c.report == "api"), None)


def _measures_text(
    measures: Sequence[AgentMeasure],
    blocking: Sequence[CommandControl],
    files: str | None,
    api: str | None,
) -> str:
    """Each minimum to meet with its command, what a control of the code that blocks asks, and
    not to break the public API that was there."""
    lines = [agent_measures_text(measures)] if measures else []
    for control in blocking:
        command = agent_command(control, files)
        if control.report == "duplication":
            lines.append(implementer_duplication_text(command))
        elif control.limit is not None:
            lines.append(implementer_complexity_text(control.limit, command))
    if api is not None:
        lines.append(IMPLEMENTER_API)
    if api == "block":
        lines.append(IMPLEMENTER_API_BLOCKS)
    return "\n".join(lines)


def _profile_files(
    request: ImplementScenarioRequest, blocking: Sequence[CommandControl]
) -> Sequence[Path]:
    """The profile's files the call needs: a control of the code that blocks, or a command of the
    agent's that names one of the profile's modules (F71, F83)."""
    measures = agent_measures(request.controls, request.installed_plugins)
    commands = [
        *request.check_commands,
        *(f.command for f in request.fixes),
        *(m.command for m in measures),
    ]
    if blocking or any(AGENT_FILES in command for command in commands):
        return request.agent_files
    return ()
