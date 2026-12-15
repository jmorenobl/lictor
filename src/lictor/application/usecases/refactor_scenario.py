"""RefactorScenario: the agent improves what an implemented scenario left, keeping behaviour.

It runs after each implemented green that has something to ask (ADR-0010, amendment of 0.31.0),
in a fresh copy of HEAD like any attempt: when the measures of the code find nothing on the
green's lines, or nothing measures the code, it makes no call and says why. What it left is
verified by `VerifyAttempt` with the `refactor` role; this use case only makes the call and says
what it left.
"""

import hashlib
import importlib.resources
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from lictor.application.ports import Clock, EventLog, Executor, SpecSource, Vcs
from lictor.application.refactor_scope import baseline_findings, green_scope
from lictor.application.run_files import (
    LictorTools,
    agent_files_dir,
    attempt_prefix,
    lictor_tools_dir,
    save_prompt,
    unused_path,
)
from lictor.application.usecases.agent_events import started_call
from lictor.application.usecases.agent_turn import AgentTurns
from lictor.domain.api import REFACTOR_API
from lictor.domain.complexity import OverLimit, refactor_complexity_text
from lictor.domain.controls import (
    GREEN_COVERAGE,
    AgentFix,
    CommandControl,
    Control,
    agent_command,
    agent_command_lines,
    code_controls,
    refactor_measures,
    refactor_measures_text,
    runnable_command,
)
from lictor.domain.declared_open import OPEN_MARK, judged_open
from lictor.domain.duplication import Duplication, refactor_duplication_text
from lictor.domain.errors import SealTamperedError
from lictor.domain.generated import NO_GENERATED, Generated
from lictor.domain.hints import Guidance, ScopedHint, guidance_placeholders
from lictor.domain.model import (
    AgentResult,
    AgentRole,
    AgentSignal,
    AgentTask,
    Effort,
    Scenario,
)
from lictor.domain.open_findings import OpenFinding
from lictor.domain.prompt_lists import (
    filled,
    forbidden_rule,
    greens_rule,
    guarded_rule,
    suppressions_rule,
)
from lictor.domain.refactor import (
    Measure,
    Outside,
    SkipReason,
    discards_text,
    guards_tests,
    unit_tests_rule,
)
from lictor.domain.refactor_scope import (
    NO_CODE,
    CodePaths,
    RefactorScope,
    outside_counts,
    outside_scope,
    refactor_need,
    scope_findings,
    scope_rule,
    skip_reason,
)
from lictor.domain.removal import remove_text
from lictor.domain.scratch import ScratchArea
from lictor.domain.structure import Structure, refactor_structure_text

ROLE: Final[AgentRole] = "refactor"


@dataclass(frozen=True)
class RefactorScenarioRequest:
    """What the refactor of one scenario needs; paths, hints and controls come from the profile."""

    project_root: Path
    run_id: str
    scenario: Scenario
    attempt_slot: int  # the attempt that turned the scenario green: its evidence goes beside it
    refactor_of: str  # the scenario's green commit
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
    refactor_hints: str
    effort: Effort | None = None  # the role's effort; None: the backend's own
    # What `lictor.json` scopes to some feature files: the scenario's file picks what it hears.
    scoped_hints: Sequence[ScopedHint] = ()
    fixes: Sequence[AgentFix] = ()  # what it runs after its last change, before the checks
    # The tests a person still has to assert: guarded as greens, and told (0.33.0, A1).
    guarded_ids: Sequence[str] = ()
    forbidden_paths: Sequence[str] = ()
    controls: Sequence[Control] = ()
    installed_plugins: Sequence[str] = ()
    agent_failures: int = 0
    prompt_template: str | None = None
    # What the green's verification measured: its complexity and its clones name what the
    # refactor should lower (ADR-0013, ADR-0014), as the guard compares with it.
    baseline: Mapping[str, Measure] = field(default_factory=dict)
    # The profile's files, copied next to the call for an `agent_run` that names them.
    agent_files: Sequence[Path] = ()
    # The directory of that verification: the refactor's coverage measure compares with the
    # green's report there (F71). None leaves it to the counts in the prompt.
    baseline_step: Path | None = None
    conventions: str = ""  # the project's rules of code, from `lictor.json` (F79)
    generated: Generated = NO_GENERATED  # new files only, with their generators (ADR-0024)
    ci_only: str = ""  # the rule on the tests only the CI runs (S58), or nothing
    # The acceptance as the run has it: the journal counts the agent's whole runs of it.
    acceptance_run: str = ""
    acceptance_select: str | None = None  # what narrows it, which no whole run carries
    # Where the code is: the refactor may change only what its scenario changed there (F84).
    code_paths: CodePaths = NO_CODE
    # What its verification has due, which its process gets too: the greens (ADR-0026).
    due: Sequence[str] | None = None

    @property
    def area(self) -> ScratchArea:
        """Where a scratch name is the refactor's to close: what it may write, not generated."""
        return ScratchArea(
            tuple(self.paths_writable),
            tuple(self.paths_protected),
            tuple(self.generated.paths),
            tuple(self.forbidden_paths),
        )

    @property
    def guidance(self) -> Guidance:
        """What the person tells the agent: the project's rules and the hints."""
        return Guidance(self.conventions, self.hints, self.scoped_hints)


@dataclass(frozen=True)
class RefactorScenarioResult:
    """What the call left: its tree, whether it changes anything, and what it means for the run."""

    agent_result: AgentResult
    agent_signal: AgentSignal
    agent_failures: int
    keeps: bool
    tree: str | None = None
    changed: bool = False
    failed_at: str | None = None
    error: str | None = None
    # The reasons it gave on `LICTOR: OPEN`, by the ids it was shown: the person's alone.
    declared: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class RefactorSkipped:
    """A refactor with nothing to ask, never called: why, and what the measures found outside."""

    reason: SkipReason
    outside: Outside


class RefactorScenario:
    """Use case to make the refactor call after a scenario turned green."""

    def __init__(
        self,
        vcs: Vcs,
        executor: Executor,
        spec_source: SpecSource,
        event_log: EventLog,
        clock: Clock,
    ) -> None:
        self.vcs = vcs
        self.executor = executor
        self.spec_source = spec_source
        self.event_log = event_log
        self.clock = clock

    def execute(self, request: RefactorScenarioRequest) -> RefactorScenarioResult | RefactorSkipped:
        """Verify the seal, call the agent in a copy of HEAD and read what it left.

        With nothing to ask there is no call, no prompt and no evidence: only why.
        """
        if not self.spec_source.verify_seal(request.project_root, request.paths_driver):
            raise SealTamperedError(
                "La especificación o el driver cambiaron fuera de Lictor. "
                "Edición manual detectada; ejecución terminada."
            )
        scope = green_scope(
            self.vcs, request.refactor_of, request.baseline, request.code_paths, request.area
        )
        code = code_controls(request.controls)
        reason = skip_reason(refactor_need(scope, request.baseline, code))
        if reason is not None:
            return RefactorSkipped(
                reason, outside_counts(baseline_findings(request.baseline), scope)
            )
        green = _green_reports(request)
        template = (
            request.prompt_template
            if request.prompt_template is not None
            else importlib.resources.files("lictor.prompts")
            .joinpath("refactor.md")
            .read_text(encoding="utf-8")
        )
        prompt_sha = f"sha256:{hashlib.sha256(template.encode('utf-8')).hexdigest()}"
        asked = scope_findings(scope, request.baseline)
        with (
            agent_files_dir(request.project_root, request.agent_files, green) as files_dir,
            lictor_tools_dir(request.project_root) as tools,
        ):
            files = str(files_dir) if files_dir is not None else None
            prompt = self._prompt(request, template, files, scope, tools)

            sid = request.scenario.id.value
            prefix = attempt_prefix(request.project_root, request.run_id, sid, request.attempt_slot)
            prefix.parent.mkdir(parents=True, exist_ok=True)
            raw_path = unused_path(prefix.with_name(f"{prefix.name}-refactor.json"))
            task = AgentTask(
                role=ROLE,
                prompt=prompt,
                prompt_sha=prompt_sha,
                cwd=request.project_root,
                model=request.model,
                effort=request.effort,
                allowed_tools=tools.call_rules(request.allowed_tools, files),
                max_turns=request.max_turns,
                timeout_s=request.timeout_s,
                raw_path=raw_path,
                due=request.due,
            )
            started = started_call(
                request,
                task,
                sid,
                request.attempt_slot,
                save_prompt(raw_path, prompt, request.project_root),
            )
            # A single attempt: the call is always recorded under the green's, whatever it means.
            turn = AgentTurns(
                self.vcs, self.executor, self.event_log, self.clock, request.paths_driver
            ).take(
                task,
                started,
                max_attempts=1,
                agent_failures=request.agent_failures,
                attempt_if_kept=request.attempt_slot,
            )
        outcome = turn.outcome
        rejected = turn.signal == "rejected"
        return RefactorScenarioResult(
            agent_result=outcome.agent_result,
            agent_signal=turn.signal,
            agent_failures=turn.failures,
            keeps=turn.keeps,
            tree=outcome.tree,
            changed=bool(outcome.tree and self.vcs.changes(outcome.tree)),
            failed_at=outcome.failed_at if rejected else None,
            error=outcome.error if rejected else None,
            declared=judged_open(outcome.agent_result.declared_open, [i for i, _ in asked]),
        )

    def _prompt(
        self,
        request: RefactorScenarioRequest,
        template: str,
        files: str | None,
        scope: RefactorScope,
        tools: LictorTools,
    ) -> str:
        measures = _runnable_measures(request, files)
        code = code_controls(request.controls)
        own = [cmd for c in code if (cmd := agent_command(c, files)) is not None]
        parent = self.vcs.parent_of(request.refactor_of)
        changed = self.vcs.changed_paths(parent, request.refactor_of) if parent else []
        replacements = {
            "{repo}": request.project_root.name,
            "{id}": request.scenario.id.value,
            "{gherkin_del_escenario}": self.spec_source.scenario_text(
                request.project_root, request.scenario
            ),
            "{cambiados}": ", ".join(changed) or "nada",
            "{alcance}": scope_rule(scope),
            "{regla_borrar}": remove_text(tools.remove),
            "{refactor_hints}": request.refactor_hints,
            "{writable}": ", ".join(request.paths_writable),
            "{protected}": ", ".join(request.paths_protected),
            "{regla_prohibidas}": forbidden_rule(request.forbidden_paths, "refactor"),
            "{regla_supresiones}": suppressions_rule(request.suppressions, "refactor"),
            "{regla_verdes}": greens_rule(len(request.green_ids), "refactor")
            + guarded_rule(request.guarded_ids),
            **agent_command_lines(
                tools.call_rules(request.allowed_tools, files),
                request.check_commands,
                request.fixes,
                files,
                [*(cmd for _, cmd in measures), *own],
            ),
            "{medidas}": refactor_measures_text(measures, _green_left(request.baseline)),
            "{tests_unitarios}": unit_tests_rule(guards_tests(request.baseline)),
            "{descartes}": discards_text(guards_tests(request.baseline)),
            "{medidas_del_codigo}": _code_text(request, code, files, scope),
            "{abiertos}": open_rule(scope_findings(scope, request.baseline)),
            # The person's texts: `filled` never reads what a replacement brings.
            "{regla_generadas}": request.generated.rule,
            "{regla_solo_ci}": request.ci_only,
            **guidance_placeholders(
                request.guidance,
                (request.scenario.file,),
                "refactor",
            ),
        }
        return filled(template, replacements)


def _code_text(
    request: RefactorScenarioRequest,
    controls: Sequence[CommandControl],
    files: str | None,
    scope: RefactorScope,
) -> str:
    """What the green left of each control that measures the code, and how to measure it.

    One block per control, in the order they were declared: the functions above a complexity
    limit (ADR-0013), the clones (ADR-0014) and the dead modules (0.36.0) on what the scenario
    changed, each with its id; then the files it added with a scratch name, one line counting
    the rest (F84), and the rule of the public API (ADR-0017).
    """
    asked = scope_findings(scope, request.baseline)
    texts = [
        text
        for control in controls
        if (text := _control_text(request, control, files, scope, asked))
    ]
    texts.append(scratch_text(scope.scratch, {f.path: i for i, f in asked if f.control is None}))
    texts.append(outside_scope(baseline_findings(request.baseline), scope))
    # The public API has no findings to name: only what the green already broke (ADR-0017).
    if any(m.breaks is not None for m in request.baseline.values()):
        texts.append(REFACTOR_API)
    return "\n\n".join(text for text in texts if text)


def _control_text(
    request: RefactorScenarioRequest,
    control: CommandControl,
    files: str | None,
    scope: RefactorScope,
    asked: Sequence[tuple[str, OpenFinding]],
) -> str:
    """One control's block, each finding with its id: `scope_findings` lists a control's
    findings in the order its block names them, so the ids go by position, never by key."""
    measure = request.baseline.get(control.id)
    findings = measure.findings if measure else None
    text = _BLOCKS.get(control.report, _complexity_block)
    labels = [i for i, finding in asked if finding.control == control.id]
    return text(findings, scope, agent_command(control, files), labels)


def _complexity_block(
    findings: object, scope: RefactorScope, command: str | None, labels: Sequence[str]
) -> str:
    over = findings if isinstance(findings, OverLimit) else None
    return refactor_complexity_text(over, scope.functions_of(over), command, labels)


def _duplication_block(
    findings: object, scope: RefactorScope, command: str | None, labels: Sequence[str]
) -> str:
    repeated = findings if isinstance(findings, Duplication) else None
    return refactor_duplication_text(repeated, scope.clones_of(repeated), command, labels)


def _structure_block(
    findings: object, scope: RefactorScope, command: str | None, labels: Sequence[str]
) -> str:
    structure = findings if isinstance(findings, Structure) else None
    modules = [m for m in structure.modules if m in scope.modules] if structure else []
    return refactor_structure_text(structure, modules, command, labels)


# The block of each kind of report that measures the code, by `report`; complexity otherwise.
type _Block = Callable[[object, RefactorScope, str | None, Sequence[str]], str]
_BLOCKS: Final[Mapping[str, _Block]] = {
    "duplication": _duplication_block,
    "structure": _structure_block,
}


def scratch_text(scratch: Sequence[str], ids: Mapping[str, str]) -> str:
    """The prompt's block on the files the scenario added with a scratch name (0.36.0)."""
    if not scratch:
        return ""
    lines = [f"- {ids[path]} {path}" if path in ids else f"- {path}" for path in scratch]
    return "\n".join(
        [
            "Ficheros que añadió este escenario con un nombre provisional (tmp, probe, scratch, "
            "debug):",
            *lines,
            "Cámbiales el nombre para que diga lo que contienen: créalos con Write en su sitio "
            "nuevo y borra el viejo. Un fichero de tests se renombra o se integra en otro, nunca "
            "se borra sin más: pasarían menos tests y el refactor se descarta. Si el nombre ya es "
            "el bueno, déjalo y dilo en la línea LICTOR: OPEN.",
        ]
    )


def open_rule(asked: Sequence[tuple[str, OpenFinding]]) -> str:
    """How the refactor says why it left a finding open, when it was asked any (0.36.0).

    The reasons are only told to the person: what stays open is measured, never declared.
    """
    if not asked:
        return ""
    example = asked[0][0]
    return (
        "Lo que se te pide arriba es tu objetivo. Lo que no cierres seguirá abierto y la persona "
        "lo verá; si lo dejas a propósito, di por qué terminando tu respuesta con una línea "
        f'`{OPEN_MARK} {{"{example}": "<motivo en una frase>"}}`, una entrada por id. La línea '
        "no cambia lo que se verifica ni lo que se mide: solo explica a la persona lo que queda."
    )


def _green_left(baseline: Mapping[str, Measure]) -> dict[str, dict[str, int]]:
    """What the green left untested, by control and kind, for the refactor's prompt (F71)."""
    return {
        control_id: {str(kind): count for kind, count in measure.misses}
        for control_id, measure in baseline.items()
        if measure.misses is not None and measure.findings is None
    }


def _green_reports(request: RefactorScenarioRequest) -> list[tuple[Path, str]]:
    """The green's coverage report, for the profile's coverage measure to compare with (F71)."""
    if request.baseline_step is None:
        return []
    return [
        (request.baseline_step / f"control_{control.id}.xml", GREEN_COVERAGE)
        for control in request.controls
        if control.report == "coverage"
    ][:1]


def _runnable_measures(
    request: RefactorScenarioRequest, files: str | None
) -> list[tuple[str, str]]:
    """Each control the refactor can measure, with its command as this call can run it."""
    return [
        (control_id, command)
        for control_id, raw in refactor_measures(request.controls, request.installed_plugins)
        if (command := runnable_command(raw, files)) is not None
    ]
