"""PrepareDriver use case for writing and updating acceptance test drivers."""

import hashlib
import importlib.resources
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from lictor.application.ports import Clock, EventLog, Executor, Vcs
from lictor.application.run_files import (
    DRIVER_OWNER,
    agent_workspace,
    attempt_prefix,
    save_prompt,
    unused_path,
)
from lictor.application.usecases.agent_events import (
    agent_finished_event,
    agent_started_event,
    denial_event,
    started_call,
    tamper_event,
)
from lictor.application.usecases.verify_attempt import AgentCopyOutcome, IntegritySnapshot
from lictor.domain.controls import AgentFix, agent_command_lines, agent_tools_with_files
from lictor.domain.conventions import conventions_block
from lictor.domain.declared_conflict import DeclaredConflict, conflict_data, judged_answer
from lictor.domain.declared_stubs import declared_stubs_rule
from lictor.domain.errors import CandidateError
from lictor.domain.generated import NO_GENERATED, Generated, changed_generated
from lictor.domain.model import AgentResult, AgentSignal, AgentTask, TreeChange
from lictor.domain.prompt_lists import (
    driver_greens_rule,
    filled,
    forbidden_rule,
    protected_rule,
    suppressions_rule,
)
from lictor.domain.rules import (
    agent_may_write,
    classify_agent,
    count_agent_failures,
    error_for_agent,
    forbidden_paths,
    keeps_attempt,
    path_within,
    retired_rule,
)


@dataclass(frozen=True)
class PrepareDriverRequest:
    """Request payload for PrepareDriver use case."""

    project_root: Path
    run_id: str
    model: str
    allowed_tools: Sequence[str]
    max_turns: int
    timeout_s: int
    paths_writable: Sequence[str]
    paths_driver: Sequence[str]
    paths_protected: Sequence[str]
    driver_hints: str
    hints: str
    green_ids: Sequence[str]
    driver_attempts: int
    reopened_ids: Sequence[str] = ()
    # The scenarios not green, new and reopened: the IDs a conflict it declares may name (N1).
    pending_ids: Sequence[str] = ()
    # Green in git and no longer in the specification: their tests go (S23).
    retired_ids: Sequence[str] = ()
    last_error: str | None = None
    failed_at: str | None = None
    prompt_template: str | None = None
    agent_failures: int = 0
    forbidden_paths: Sequence[str] = ()
    driver_exempt_paths: Sequence[str] = ()
    max_driver_attempts: int = 0  # only to tell whoever watches; the graph decides
    suppressions: Sequence[str] = ()
    # The regexes `L0-supresiones` also judges a fresh driver by: with them alone it still rejects.
    banned_patterns: Sequence[str] = ()
    check_commands: Sequence[str] = ()  # the only commands Bash admits
    # What leaves done what a control checks: the driver's commit passes them before the seal (G3).
    fixes: Sequence[AgentFix] = ()
    conventions: str = ""  # the project's rules of code, from `lictor.json` (F79)
    generated: Generated = NO_GENERATED  # new files only, with their generators (ADR-0024)
    # Whether the profile proves an already met scenario by altering the interface (ADR-0011).
    interface_impostor: bool = False
    # Whether each stub carries its constants, for a profile without a plugin (ADR-0021).
    declared_impostors: bool = False

    # The feature files whose every scenario is green and none reopened: named, not whole (S65).
    integrated_files: Sequence[str] = ()
    # The greens of those files: counted in the prompt, never named, as their files are a line.
    integrated_green_ids: Sequence[str] = ()
    # The acceptance as the run has it: the journal counts the agent's whole runs of it.
    acceptance_run: str = ""
    acceptance_select: str | None = None  # what narrows it, which no whole run carries


@dataclass(frozen=True)
class PrepareDriverResult:
    """Result of PrepareDriver use case."""

    agent_result: AgentResult
    driver_attempts: int
    prompt_sha: str
    reverted_files: tuple[str, ...] = ()
    agent_signal: AgentSignal = "ok"
    agent_failures: int = 0
    tree: str | None = None
    error: str | None = None
    failed_at: str | None = None
    conflict: DeclaredConflict | None = None  # what the call declared, judged


def already_met_line(interface_impostor: bool) -> str:
    """What the driver hears of a scenario the code already meets: how Lictor will judge it.

    Only a profile with the impostor of the interface proves it by altering what the code returns
    (ADR-0011); without one the driver is sealed without it, and a person asserts it at the end
    of the run (ADR-0020, amendment of ADR-0011 for 0.33.0).
    """
    if interface_impostor:
        return (
            "Si el código ya la cumple, el test pasa,\ny Lictor comprueba que mire el resultado "
            "alterando lo que devuelve la interfaz: no lo cambies\npara que falle."
        )
    return (
        "Si el código ya la cumple, el test pasa,\ny Lictor no puede probar que mire el "
        "resultado: sella el driver sin él y, al final del run,\nuna persona lo afirma. "
        "No lo cambies para que falle."
    )


def _command_lines(request: PrepareDriverRequest) -> dict[str, str]:
    """The driver's commands: its checks, and the fixes to run before them on a line of its own."""
    lines = agent_command_lines(request.allowed_tools, request.check_commands, request.fixes, None)
    fixes = lines["{arreglos}"]
    return {**lines, "{arreglos}": f"{fixes}\n" if fixes else ""}


def _greens(request: PrepareDriverRequest) -> str:
    """The greens of the files the driver reads whole, named; those of the integrated, counted."""
    integrated = set(request.integrated_green_ids)
    listed = [sid for sid in request.green_ids if sid not in integrated]
    return driver_greens_rule(listed, len(request.green_ids) - len(listed))


def _changed_lines(request: PrepareDriverRequest) -> str:
    """The reopened and the retired, each on its line; nothing without either (S23)."""
    lines = (_reopened_line(request.reopened_ids), retired_rule(request.retired_ids))
    return "\n".join(line for line in lines if line)


def _reopened_line(reopened_ids: Sequence[str]) -> str:
    if not reopened_ids:
        return ""
    return (
        f"- Los escenarios {', '.join(reopened_ids)} cambiaron desde que se implementaron: "
        "actualiza sus tests para que comprueben lo que piden ahora."
    )


def _collect_features_text(request: PrepareDriverRequest) -> str:
    """Every feature file in order: whole, or one line for each integrated one (S65)."""
    features_dir = request.project_root / "features"
    if not features_dir.is_dir():
        return ""
    integrated = set(request.integrated_files)
    feature_texts: list[str] = []
    for feat_file in sorted(features_dir.rglob("*.feature")):
        relative = feat_file.relative_to(request.project_root).as_posix()
        if relative in integrated:
            feature_texts.append(_integrated_line(relative, request.paths_driver))
        else:
            feature_texts.append(feat_file.read_text(encoding="utf-8").strip())
    return "\n\n".join(feature_texts)


def _integrated_line(file: str, driver: Sequence[str]) -> str:
    """What the driver reads of a feature it writes nothing for: where it is, and its steps."""
    return (
        f"# {file}: integrado, con todos sus escenarios en verde y su driver sellado; no escribas "
        f"nada para él. Sus pasos ya existen en {', '.join(driver)}: léelo si vas a reutilizar "
        "el texto de alguno."
    )


def _discarded_paths(changes: Sequence[TreeChange], request: PrepareDriverRequest) -> list[str]:
    """Return what the driver may not write: L0-rutas, allowing paths.driver and paths.writable.

    In its own paths the driver may keep what the profile exempts, as the test configuration it
    needs (`driver_exempt_paths`); nothing else that `forbidden_paths` names, since it is sealed
    and committed with the rest: instructions or settings for the next tool that opens the project
    would be as much a plant there as anywhere. Nor a generated file HEAD had (ADR-0024).
    """
    changed = [change.path for change in changes]
    forbidden = set(forbidden_paths(changed, request.forbidden_paths))
    forbidden.update(changed_generated(changes, request.generated.paths))
    exempt = set(request.driver_exempt_paths)
    not_exempt = set(
        forbidden_paths(changed, [p for p in request.forbidden_paths if p not in exempt])
    )
    discarded: list[str] = []
    for change in changes:
        in_driver = path_within(change.path, request.paths_driver)
        rejected = change.path in not_exempt or (change.path in forbidden and not in_driver)
        if change.is_link or rejected or not _drivers(change.path, request):
            discarded.append(change.path)
    return discarded


def _drivers(path: str, request: PrepareDriverRequest) -> bool:
    """Whether the driver may write `path`: its own paths, or the agent's but for the person's
    files among them (S59)."""
    return path_within(path, request.paths_driver) or agent_may_write(
        path, request.paths_writable, request.paths_protected
    )


def _template(request: PrepareDriverRequest) -> str:
    if request.prompt_template is not None:
        return request.prompt_template
    return importlib.resources.files("lictor.prompts").joinpath("driver.md").read_text("utf-8")


class PrepareDriver:
    """Use case to call agent for building or extending acceptance driver."""

    def __init__(
        self,
        vcs: Vcs,
        executor: Executor,
        event_log: EventLog,
        clock: Clock,
    ) -> None:
        self.vcs = vcs
        self.executor = executor
        self.event_log = event_log
        self.clock = clock

    def execute(self, request: PrepareDriverRequest) -> PrepareDriverResult:
        """Run the agent on a copy of HEAD with integrity snapshot and keep what L0 allows."""
        raw_template = _template(request)
        prompt_sha = f"sha256:{hashlib.sha256(raw_template.encode('utf-8')).hexdigest()}"
        prompt = self.prompt(request)

        prefix = attempt_prefix(
            request.project_root, request.run_id, DRIVER_OWNER, request.driver_attempts + 1
        )
        prefix.parent.mkdir(parents=True, exist_ok=True)
        raw_path = unused_path(
            prefix.with_name(f"{prefix.name}-driver.json"), request.agent_failures
        )

        task = AgentTask(
            role="driver",
            prompt=prompt,
            prompt_sha=prompt_sha,
            cwd=request.project_root,
            model=request.model,
            # The driver measures nothing: a rule for the profile's files would allow nothing.
            allowed_tools=agent_tools_with_files(request.allowed_tools, None),
            max_turns=request.max_turns,
            timeout_s=request.timeout_s,
            raw_path=raw_path,
        )
        prompt_file = save_prompt(raw_path, prompt, request.project_root)
        started = started_call(request, task, None, request.driver_attempts + 1, prompt_file)
        self.event_log.append(agent_started_event(self.clock, started, request.max_driver_attempts))
        outcome = self._run_in_copy(task, request)
        agent_result = outcome.agent_result
        reverted = list(outcome.reverted)

        agent_failures = count_agent_failures(agent_result.status, request.agent_failures)

        conflict = judged_answer(
            agent_result.conflict,
            role="driver",
            pending=set(request.pending_ids),
            driver_roots=request.paths_driver,
        )
        agent_signal = classify_agent(
            agent_result.status,
            agent_failures,
            spec_conflict=conflict is not None and conflict.stops,
            tampered=bool(outcome.tampered),
            unreadable=outcome.unreadable is not None,
        )
        keeps = keeps_attempt(agent_signal, agent_failures)
        new_attempts = request.driver_attempts if keeps else request.driver_attempts + 1

        call = replace(
            started,
            attempt=new_attempts,
            signal=agent_signal,
            cli_version=agent_result.cli_version,
        )
        event = agent_finished_event(
            self.clock,
            call,
            agent_result,
            extra={"reverted_files": reverted, **conflict_data(conflict)},
        )
        self.event_log.append(event)
        if agent_result.permission_denials:
            self.event_log.append(denial_event(agent_result, event))
        if outcome.tampered:
            self.event_log.append(tamper_event(event, outcome.tampered))

        return PrepareDriverResult(
            agent_result=agent_result,
            driver_attempts=new_attempts,
            prompt_sha=prompt_sha,
            reverted_files=tuple(reverted),
            agent_signal=agent_signal,
            agent_failures=agent_failures,
            tree=outcome.tree,
            error=outcome.error if agent_signal == "rejected" else None,
            failed_at=outcome.failed_at if agent_signal == "rejected" else None,
            conflict=conflict,
        )

    @staticmethod
    def prompt(request: PrepareDriverRequest) -> str:
        """The prompt the call gets, which `doctor` also measures at its worst.

        It holds every feature file of `features/` but the integrated ones, which it names in a
        line each (S65), the rules, the hints, the greens and, after a rejection, the error.
        """
        raw_template = _template(request)
        all_features = _collect_features_text(request)

        # protected without driver paths
        driver_set = set(request.paths_driver)
        protected_without_driver = [p for p in request.paths_protected if p not in driver_set]

        # error block if attempt > 0 and last_error exists
        if request.driver_attempts > 0 and request.last_error:
            error = error_for_agent(request.failed_at, request.last_error)
            error_block = f"El intento anterior falló:\n{error}"
        else:
            error_block = ""

        replacements = {
            "{repo}": request.project_root.name,
            "{ya_cumplido}": already_met_line(request.interface_impostor),
            "{features}": all_features,
            "{driver_paths}": ", ".join(request.paths_driver),
            "{writable}": ", ".join(request.paths_writable),
            "{regla_protegidas}": protected_rule(protected_without_driver),
            "{regla_prohibidas}": forbidden_rule(
                request.forbidden_paths,
                "driver",
                request.driver_exempt_paths,
                request.paths_driver,
            ),
            "{regla_supresiones}": suppressions_rule(
                request.suppressions,
                "driver",
                gated=bool(request.suppressions or request.banned_patterns),
            ),
            "{regla_stubs}": declared_stubs_rule(request.declared_impostors),
            # The driver's call has no copy of the profile's files: what names them can't run.
            **_command_lines(request),
            "{regla_verdes}": _greens(request),
            # The reopened and the retired, each on its line; nothing without either (S23).
            "{reabiertos}": _changed_lines(request),
            "{driver_hints}": request.driver_hints,
            "{hints}": request.hints,
            "{bloque_de_error}": error_block,
            # Last: the person's texts mustn't be read as placeholders.
            "{regla_generadas}": request.generated.rule,
            "{conventions}": conventions_block(request.conventions, "driver"),
        }
        return filled(raw_template, replacements)

    def _run_in_copy(self, task: AgentTask, request: PrepareDriverRequest) -> AgentCopyOutcome:
        lictor_dir = request.project_root / ".lictor"
        snapshot = IntegritySnapshot(lictor_dir, request.project_root, self.vcs)
        with agent_workspace(self.vcs, request.project_root) as workspace:
            agent_result = self.executor.run(replace(task, cwd=workspace))
            snapshot.verify_and_restore()
            if snapshot.changes:
                return AgentCopyOutcome(agent_result, tampered=tuple(snapshot.changes))
            if agent_result.status == "rate_limited":
                return AgentCopyOutcome(agent_result)
            try:
                tree = self.vcs.capture(workspace)
                reverted = _discarded_paths(self.vcs.changes(tree), request)
                if reverted:
                    tree = self.vcs.capture(workspace, skip=reverted)
            except CandidateError as exc:
                return AgentCopyOutcome(agent_result, unreadable=str(exc))
        return AgentCopyOutcome(agent_result, tree=tree, reverted=tuple(reverted))
