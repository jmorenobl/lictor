"""ConsolidateRun: the refactor's agent closes what the work left open, at the end of the run.

When nothing is left to implement, the run asks for what the measures found on the lines the work
wrote since its base, in the files that hold it (0.36.0, ADR-0010, point 3). It is one agent call
in a fresh copy of HEAD, through `AgentTurns` and with the refactor's role, model and turns; what
it left is verified by `VerifyAttempt` as a refactor, with the run's target. The prompt shares the
refactor's blocks; no reason a refactor declared reaches it.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from lictor.application.run_files import (
    LictorTools,
    agent_files_dir,
    attempt_prefix,
    lictor_tools_dir,
    unused_path,
)
from lictor.application.usecases.refactor_scenario import (
    RefactorCall,
    RefactorCaller,
    RefactorScenarioResult,
    code_text,
    green_reports,
    open_rule,
    refactor_replacements,
    refactor_turn,
)
from lictor.domain.code_measures import WORK_SUBJECT
from lictor.domain.consolidation import (
    CONSOLIDATION,
    consolidation_rule,
    previous_failure_text,
    work_since,
)
from lictor.domain.controls import AgentFix, Control, code_controls
from lictor.domain.generated import NO_GENERATED, Generated
from lictor.domain.hints import Guidance, ScopedHint, guidance_placeholders
from lictor.domain.model import Effort, HarnessDeclaration
from lictor.domain.prompt_lists import AcceptanceCost, filled
from lictor.domain.refactor import Measure, discards_text, guards_tests
from lictor.domain.refactor_scope import RefactorScope, scope_findings


@dataclass(frozen=True)
class ConsolidateRunRequest:
    """What an attempt of the consolidation needs; paths, hints and controls come from the
    profile, and `scope` from the work's lines and HEAD's measures."""

    project_root: Path
    run_id: str
    attempt: int  # its number, from 1: its evidence is `runs/<run>/consolidation/NNN*`
    attempts: int  # how many it may make
    base: str  # the run's base: the work is what came after it
    scope: RefactorScope
    model: str
    allowed_tools: Sequence[str]
    max_turns: int
    timeout_s: int
    paths_writable: Sequence[str]
    paths_protected: Sequence[str]
    paths_driver: Sequence[str]
    suppressions: Sequence[str]
    green_ids: Sequence[str]
    check_commands: Sequence[str]
    hints: str
    refactor_hints: str
    effort: Effort | None = None  # the refactor role's effort; None: the backend's own
    base_ref: str | None = None  # `api.base`, which names the work in the prompt
    scoped_hints: Sequence[ScopedHint] = ()
    feature_files: Sequence[str] = ()  # every scenario's: the scoped hints it hears
    fixes: Sequence[AgentFix] = ()
    guarded_ids: Sequence[str] = ()
    forbidden_paths: Sequence[str] = ()
    controls: Sequence[Control] = ()
    installed_plugins: Sequence[str] = ()
    agent_failures: int = 0
    prompt_template: str | None = None
    baseline: Mapping[str, Measure] = field(default_factory=dict)  # what HEAD measured
    agent_files: Sequence[Path] = ()
    baseline_step: Path | None = None
    generated: Generated = NO_GENERATED
    ci_only: str = ""
    acceptance_run: str = ""
    acceptance_select: str | None = None
    due: Sequence[str] | None = None
    # Where the previous attempt's verification failed, and what it said (`failed_at`, `error`).
    previous_failure: Mapping[str, object] | None = None
    acceptance_ms: AcceptanceCost = None  # the last whole acceptance of the run (0.38.0)
    # The run's last declaration of the harness, which the call's is compared with (0.37.0).
    last_harness: HarnessDeclaration | None = None

    @property
    def guidance(self) -> Guidance:
        """What the person tells the agent through Lictor: the hints, common and scoped."""
        return Guidance(self.hints, self.scoped_hints)


class ConsolidateRun(RefactorCaller):
    """Use case to make one call of the consolidation."""

    def execute(self, request: ConsolidateRunRequest) -> RefactorScenarioResult:
        """Verify the seal, call the agent in a copy of HEAD and read what it left."""
        self._check_seal(request)
        template, prompt_sha = self._template(request.prompt_template, "consolidate.md")
        asked = scope_findings(request.scope, request.baseline)
        green = green_reports(request.baseline_step, request.controls)
        with (
            agent_files_dir(request.project_root, request.agent_files, green) as files_dir,
            lictor_tools_dir(request.project_root) as tools,
        ):
            files = str(files_dir) if files_dir is not None else None
            prompt = self.prompt(request, template, files, tools)
            prefix = attempt_prefix(
                request.project_root, request.run_id, CONSOLIDATION, request.attempt
            )
            prefix.parent.mkdir(parents=True, exist_ok=True)
            call = RefactorCall(
                prompt,
                prompt_sha,
                unused_path(prefix.with_name(f"{prefix.name}.json")),
                files,
                tools,
                None,
                request.attempt,
                max_attempts=request.attempts,
                asked=[i for i, _ in asked],
                phase=CONSOLIDATION,
            )
            return refactor_turn(self._turns(request), request, call)

    def prompt(
        self, request: ConsolidateRunRequest, template: str, files: str | None, tools: LictorTools
    ) -> str:
        """The consolidation's prompt: the refactor's blocks over the work's scope."""
        scope, baseline = request.scope, request.baseline
        replacements = {
            "{repo}": request.project_root.name,
            "{trabajo}": work_since(request.base_ref, request.base),
            "{intento}": str(request.attempt),
            "{intentos}": str(request.attempts),
            "{fallo_anterior}": previous_failure_text(request.previous_failure),
            "{alcance}": consolidation_rule(scope),
            **refactor_replacements(request, files, tools),
            "{descartes}": discards_text(guards_tests(baseline), "los ficheros que puedes tocar"),
            "{medidas_del_codigo}": code_text(
                baseline, code_controls(request.controls), files, scope, WORK_SUBJECT
            ),
            "{abiertos}": open_rule(scope_findings(scope, baseline)),
            "{regla_generadas}": request.generated.rule,
            "{regla_solo_ci}": request.ci_only,
            **guidance_placeholders(request.guidance, request.feature_files, "refactor"),
        }
        return filled(template, replacements)
