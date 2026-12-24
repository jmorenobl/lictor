"""Command Line Interface for Lictor."""

import dataclasses
import json
import shutil
import sys
from collections.abc import Callable, Collection, Iterable, Sequence
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal, NamedTuple, assert_never
from urllib.parse import unquote, urlparse

import typer
from langchain_core.runnables import RunnableConfig
from langgraph.types import Command

from lictor import __version__, resumption
from lictor.application.events import new_event
from lictor.application.ports import Clock, Worktrees
from lictor.application.run_files import (
    DOCTOR_DIR,
    DOCTOR_ENV_DIR,
    RETIRED_DIR,
    VERIFY_ENV_DIR,
    archive_run_evidence,
    aside_dir,
    exclusive_run,
    holding_project,
    lock_held,
    prune_runs,
    recover_aside,
    relative_to_project,
    remove_tree,
    sweep_scratch,
    tree_entries_on_disk,
)
from lictor.application.run_index import (
    RunEntry,
    add_to_run_index,
    mark_retiring,
    read_run_index,
    remove_from_run_index,
    run_worktree,
)
from lictor.application.skill import install_skill_stubs
from lictor.application.spec_history import REGISTER_RUN_PREFIX
from lictor.application.usecases.build_report import BuildReportRequest
from lictor.application.usecases.check_project import (
    CheckAcceptanceSpec,
    CheckProjectResult,
    ControlFailure,
)
from lictor.application.usecases.check_working_tree import (
    CheckWorkingTreeRequest,
    CheckWorkingTreeResult,
)
from lictor.application.usecases.init_project import InitProjectRequest, InitProjectResult
from lictor.application.usecases.preconditions import (
    CheckPreconditions,
    PreconditionCheck,
    PreconditionsReport,
    PreconditionsRequest,
)
from lictor.application.usecases.register_scenarios import RegisterScenarios, RegistrationPlan
from lictor.bootstrap import (
    BootstrapResult,
    bootstrap_init,
    bootstrap_runtime,
    checkout_repository,
    new_run_id,
    observed_journal,
    retired_runs_kept,
    run_facts,
    skill_content,
    unconfigured_preconditions,
)
from lictor.domain.api import API_ACCEPT_HINT, describe_api
from lictor.domain.assertion import (
    ASSERTION_DECIDED,
    AWAITING_ASSERTION,
    NO_RUN_TO_ASSERT,
    AssertionDecision,
    Delegation,
    ProbedTest,
    Via,
    assertion_verdict,
    awaited,
    awaiting_assertion,
    claim_text,
    confirmation,
    confirmation_refusal,
    delegation,
    given_decision,
    last_asserted,
    terminal_only,
    terminal_only_text,
    unasked_note,
    unfinished_scenarios,
    waiting_tests,
    why_text,
)
from lictor.domain.assertion import options_problem as assertion_options_problem
from lictor.domain.assertion import pause_text as assertion_pause_text
from lictor.domain.assertion import refusal_text as assertion_refusal_text
from lictor.domain.budget import Budget, budget_pause_text
from lictor.domain.complexity import describe_over, over_limit
from lictor.domain.conflict_pause import (
    CONFLICT_DECIDED,
    NO_RUN_TO_DECIDE,
    SEALED_CONFLICT,
    Decision,
    Verdict,
    awaiting_decision,
    decision_of,
    decision_verdict,
    hold_problem,
    last_decided,
    options_problem,
    pause_text,
    pausing_ids,
    problem_text,
    with_decided_conflict,
)
from lictor.domain.controls import ACCEPTANCE_ID, CommandControl, ReaderControl
from lictor.domain.duplication import describe_duplication
from lictor.domain.errors import (
    CandidateError,
    CleanupError,
    ConfigError,
    ExitCode,
    LictorError,
    RunInProgressError,
)
from lictor.domain.excluded import to_assert_left
from lictor.domain.external_service import EXTERNAL_SERVICE
from lictor.domain.harness import HarnessRefusal
from lictor.domain.harness_record import harness_blocked_reason, refusal_from_record
from lictor.domain.model import Event
from lictor.domain.person_tests import waiting_lines
from lictor.domain.progress import RunProgress, StatusView, describe_status, person_tests_of
from lictor.domain.proof_level import proof_record
from lictor.domain.reports import (
    ApiComparison,
    ApiReport,
    ComplexityReport,
    DuplicationReport,
    StructureReport,
)
from lictor.domain.results import (
    ControlEntry,
    Executed,
    Judged,
    NotExecuted,
    Ran,
    Read,
    Skipped,
    Unjudged,
    failed_run_mark,
    from_failed_run,
    restored_warning,
)
from lictor.domain.rules import (
    describe_score,
    precondition_exit_code,
    retired_name,
    standing_reasons,
)
from lictor.domain.run_branches import (
    RUN_BRANCH_PREFIX,
    branch_name_problem,
    resume_choice,
    run_branch,
    uncommitted_left_out,
    unseen_commits_note,
)
from lictor.domain.run_stage import run_stage_failed_ids
from lictor.domain.run_standing import (
    Awaiting,
    LeftoversKnown,
    Resumption,
    WorktreeFacts,
    counts_for_resume,
    decision_commands,
    foreign_leftovers,
    foreign_target,
    leftovers_problem,
    nothing_to_resume,
    refusal_text,
    replace_refusal,
    replaced_line,
    retire_refusal,
    run_standing,
    standing_note,
    unlinked_note,
)
from lictor.domain.services import check_unanswered, stop_forced
from lictor.domain.stages import run_stage_failed, with_sentence
from lictor.domain.structure import describe_structure
from lictor.domain.unexecuted import UNEXECUTED_TITLE, UnexecutedChanges, unexecuted_lines
from lictor.domain.verdicts import Passed
from lictor.orchestration.graph import (
    DURABILITY,
    create_graph,
    writing_checkpoints,
)
from lictor.resumption import current_run_id, resume_refusal

app = typer.Typer(
    name="lictor",
    help="Implementa escenarios Gherkin con un agente y los verifica de forma determinista.",
    no_args_is_help=True,
)

DEFAULT_CWD = Path(".")
# The option is still recognised, so an agent with an older skill hears why, not «no such option».
_YES_HELP = "Ya no afirma: una afirmación se responde en un terminal"


def version_line(installed: str, direct_url: str | None) -> str:
    """Say the version, and whether it runs from a source tree: both say the same number (F01).

    `direct_url` is the installation's `direct_url.json` (PEP 610), absent from an index.
    """
    line = f"lictor {installed}"
    try:
        data = json.loads(direct_url) if direct_url else None
    except json.JSONDecodeError:
        return line
    if not isinstance(data, dict):
        return line
    info = data.get("dir_info")
    if not isinstance(info, dict) or info.get("editable") is not True:
        return line
    url = data.get("url")
    if isinstance(url, str) and url.startswith("file://"):
        return f"{line} (editable, desde {unquote(urlparse(url).path)})"
    return f"{line} (editable)"


def _direct_url() -> str | None:
    try:
        return distribution("lictor").read_text("direct_url.json")
    except PackageNotFoundError:
        return None


def _print_version(value: bool) -> None:
    if value:
        typer.echo(version_line(__version__, _direct_url()))
        raise typer.Exit()


@app.callback()
def _main(
    _version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_print_version,
            is_eager=True,
            help="Muestra la versión de Lictor y sale.",
        ),
    ] = False,
) -> None:
    """Implementa escenarios Gherkin con un agente y los verifica de forma determinista."""


def _gitignore_line(res: InitProjectResult) -> str:
    """What `init` did to the project's `.gitignore`: only what the profile's tools leave (G6)."""
    if res.gitignore_added:
        return f"  .gitignore: añadidas {', '.join(res.gitignore_added)}"
    if res.gitignore_checked:
        return "  .gitignore: ya tenía todo"
    return "  .gitignore: sin tocar (.lictor/ se ignora con su propio .gitignore)"


def _skill_lines(stubs: Sequence[Path], root: Path) -> list[str]:
    """Where the project keeps the stub of each of Lictor's skills."""
    return [
        f"Skill de Lictor para Claude Code: {stub.relative_to(root).as_posix()}" for stub in stubs
    ]


def describe_init(res: InitProjectResult) -> str:
    """Say what `init` decided for the person, what to review, and what comes next (F08)."""
    status = f" ({res.status}: puede cambiar sin aviso)" if res.status != "stable" else ""
    lines = [
        f"Configuración inicializada en '{res.config_path.name}':",
        f"  Perfil: {res.profile_name}{status}",
        f"  Modelo: {res.model} en cada papel (backend.model.<papel>; otro con --model)",
        f"  hints: «{res.hints}»",
        "    Lo lee el agente en cada llamada: ajústalo a tu proyecto.",
        _gitignore_line(res),
    ]
    helper = ""
    if res.skill_paths:
        lines.extend(f"  {line}" for line in _skill_lines(res.skill_paths, res.config_path.parent))
        helper = " (en Claude Code, la skill de Lictor te ayuda a redactarlos)"
    if res.to_write:
        fields = " y ".join(", ".join(f"`{name}`" for name in res.to_write).rsplit(", ", 1))
        lines.append(
            f"Este perfil no sabe cómo es tu proyecto: escribe en lictor.json {fields}, y en "
            "`agent_tools` lo que el agente puede ejecutar (la aceptación y cada control). La "
            "skill de Lictor lo hace contigo: /lictor en Claude Code."
        )
    lines.append(
        f"Siguiente paso: escribe los escenarios en features/ si aún no están{helper}, "
        "haz commit y ejecuta `lictor doctor`."
    )
    return "\n".join(lines)


def _safe_run(cmd_func: Callable[[], int | None]) -> None:
    try:
        code = cmd_func()
        raise typer.Exit(code if code is not None else 0)
    except typer.Exit:
        raise
    except LictorError as err:
        typer.echo(f"Error ({err.exit_code}): {err}", err=True)
        raise typer.Exit(err.exit_code) from err
    except Exception as exc:
        typer.echo(f"Error interno: {exc}", err=True)
        raise typer.Exit(1) from exc


@app.command()
def init(
    profile: Annotated[
        str | None,
        typer.Option(
            "--profile",
            "-p",
            help="Nombre del perfil a utilizar",
        ),
    ] = None,
    model: Annotated[
        str | None,
        typer.Option(
            "--model",
            "-m",
            help="Identificador del modelo de cada papel (driver, implement, refactor)",
        ),
    ] = None,
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            "-f",
            help="Sobrescribir archivo de configuración existente",
        ),
    ] = False,
    skill: Annotated[
        bool,
        typer.Option(
            "--skill/--no-skill",
            help="Instalar el esbozo de la skill de Lictor para Claude Code",
        ),
    ] = True,
    cwd: Annotated[
        Path,
        typer.Option(
            "--cwd",
            help="Directorio de trabajo del proyecto",
            hidden=True,
        ),
    ] = DEFAULT_CWD,
) -> None:
    """Inicializa la configuración de Lictor en el repositorio."""

    def _execute() -> int:
        # It rewrites `lictor.json`, which a run in progress guards as its own state.
        with exclusive_run(cwd, "lictor init"):
            init_uc = bootstrap_init(cwd)
            res = init_uc.execute(
                InitProjectRequest(
                    project_root=cwd,
                    profile_name=profile,
                    model=model,
                    force=force,
                    skill=skill,
                )
            )
        typer.echo(describe_init(res))
        return 0

    _safe_run(_execute)


@app.command("skill")
def skill_command(
    show: Annotated[
        bool,
        typer.Option(
            "--show",
            help="Imprimir la skill completa de la versión instalada, sin escribir nada",
        ),
    ] = False,
    name: Annotated[
        str | None,
        typer.Option(
            "--name",
            help="Con --show, la skill que imprimir, con o sin el prefijo «lictor-» "
            "(por omisión, lictor)",
        ),
    ] = None,
    part: Annotated[
        str | None,
        typer.Option(
            "--part",
            help="Con --show, imprimir solo esa parte de la skill",
        ),
    ] = None,
    profile: Annotated[
        str | None,
        typer.Option(
            "--profile",
            help="Con --show, el perfil del que hablar en vez del del proyecto",
        ),
    ] = None,
    cwd: Annotated[
        Path,
        typer.Option(
            "--cwd",
            help="Directorio de trabajo del proyecto",
            hidden=True,
        ),
    ] = DEFAULT_CWD,
) -> None:
    """Instala o restaura el esbozo de la skill de Lictor para Claude Code, sin tocar lictor.json.

    El esbozo carga la skill de la versión instalada, así que al actualizar Lictor no hay que
    volver a instalarla.
    """

    def _execute() -> int:
        if show:
            typer.echo(skill_content(cwd, name, part, profile), nl=False)
            return 0
        for option, value in (("--name", name), ("--part", part), ("--profile", profile)):
            if value is not None:
                raise ConfigError(f"{option} solo vale con --show")
        typer.echo("\n".join(_skill_lines(install_skill_stubs(cwd), cwd)))
        return 0

    _safe_run(_execute)


def _doctor_checks(
    root: Path, *, quiet: bool = False
) -> tuple[CheckPreconditions, Clock, str | None, str]:
    """The checks `doctor` makes, why the configuration didn't load, if it didn't, and the key
    its kept environment is rebuilt for: the configuration's hash (G5)."""
    try:
        runtime = bootstrap_runtime(root)
    except ConfigError as err:
        # Everything that doesn't need the configuration is still worth telling (F30).
        checks, clock = unconfigured_preconditions(root)
        return checks, clock, str(err), ""
    status = "" if runtime.profile_status == "stable" else f" ({runtime.profile_status})"
    if not quiet:
        typer.echo(f"✓ Configuración válida: perfil '{runtime.config.profile}'{status}")
    return runtime.preconditions, runtime.clock, None, runtime.config_hash


def _doctor_env_key(root: Path, config_hash: str) -> str:
    """What `doctor`'s kept environment is built for: the configuration and HEAD's tree (G5).

    `prepare` runs on a clean clone of HEAD, so either changing rebuilds it; without a commit
    there is nothing to build from, and the run's id stands for the key.
    """
    repository = checkout_repository(root)
    if not repository.has_commits():
        return ""
    return f"doctor-{config_hash}-{repository.get_tree('HEAD')}"


def _echo_check(check: PreconditionCheck) -> None:
    """One check: skipped, its problems, or a pass with what it has to tell; then its warnings."""
    if check.skipped:
        typer.echo(f"- {check.name}: {check.skipped}")
    elif check.problems:
        for problem in check.problems:
            typer.echo(f"✗ {check.name}: {problem.message}", err=True)
    elif check.detail:
        typer.echo(f"✓ {check.name}: {check.detail}")
    elif not check.warnings:
        typer.echo(f"✓ {check.name}")
    for warning in check.warnings:
        typer.echo(f"⚠ {check.name}: {warning}")


def _echo_checks(report: PreconditionsReport) -> int:
    """Print every check, and return the exit code the domain gives what they found."""
    for check in report.checks:
        _echo_check(check)

    code = precondition_exit_code(report.problems)
    if code:
        typer.echo("Doctor: hay que resolver lo marcado con ✗.", err=True)
    else:
        warned = any(check.warnings for check in report.checks)
        suffix = ", con avisos (⚠) que no impiden ejecutar" if warned else ""
        typer.echo(f"Doctor: todas las comprobaciones pasaron{suffix}.")
    return code


def _checks_json(report: PreconditionsReport) -> int:
    """Print the same checks as one JSON document, with the start context as data (0.39.0); null
    is «sin medir»."""
    code = precondition_exit_code(report.problems)
    found = report.start_context
    payload = {
        "exit_code": int(code),
        "checks": [
            {
                "name": check.name,
                "problems": [{"kind": p.kind, "message": p.message} for p in check.problems],
                "warnings": list(check.warnings),
                "skipped": check.skipped,
                "detail": check.detail,
            }
            for check in report.checks
        ],
        "start_context": found.record() if found is not None else None,
    }
    typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))
    return code


@app.command()
def doctor(
    cwd: Annotated[
        Path,
        typer.Option(
            "--cwd",
            help="Directorio de trabajo del proyecto",
            hidden=True,
        ),
    ] = DEFAULT_CWD,
    fresh: Annotated[
        bool,
        typer.Option(
            "--fresh",
            help="Rehace el entorno de verificación de doctor y vuelve a observar los puntos de "
            "entrada, en vez de reutilizar lo anterior",
        ),
    ] = False,
    as_json: Annotated[
        bool, typer.Option("--json", help="Mostrar las comprobaciones en formato JSON")
    ] = False,
) -> None:
    """Comprueba las precondiciones de `lictor run` sin llamar al agente."""

    def _execute() -> int:
        resolved_cwd = cwd.resolve()
        preconditions, clock, config_problem, config_hash = _doctor_checks(
            resolved_cwd, quiet=as_json
        )

        # Building takes the temporary directory, which a run starting now would sweep.
        with holding_project(resolved_cwd) as held:
            log_dir = aside_dir(resolved_cwd, DOCTOR_DIR)
            kept_dir = aside_dir(resolved_cwd, DOCTOR_ENV_DIR)
            if held:
                shutil.rmtree(log_dir, ignore_errors=True)
                if fresh:
                    remove_tree(kept_dir)
            request = PreconditionsRequest(
                run_id=f"doctor-{clock.generate_run_id()}",
                environment="kept" if held else "none",
                kept_dir=kept_dir,
                env_key=_doctor_env_key(resolved_cwd, config_hash),
                log_dir=log_dir,
                skip_reason="no comprobado: hay una ejecución en curso",
                features=True,
                skill=True,
                uncommitted_warns=not checkout_repository(resolved_cwd).is_linked_worktree(),
                config_problem=config_problem,
                check_stage=True,
                survey_dir=log_dir / "survey",
                config_advice=True,
                fresh=fresh,
            )
            report = preconditions.execute(request)
        return _checks_json(report) if as_json else _echo_checks(report)

    _safe_run(_execute)


@app.command()
def check(
    level: Annotated[
        str | None,
        typer.Option(
            "--level",
            "-l",
            help="Niveles de control a ejecutar separados por coma (p. ej. L1,L2)",
        ),
    ] = None,
    control: Annotated[
        list[str] | None,
        typer.Option(
            "--control",
            "-c",
            help="Ejecutar solo este control (repetible); la aceptación es 'acceptance'",
        ),
    ] = None,
    keep_going: Annotated[
        bool,
        typer.Option(
            "--keep-going",
            help="Seguir tras el primer fallo y mostrar el resultado de todos los controles",
        ),
    ] = False,
    base: Annotated[
        str | None,
        typer.Option(
            "--base",
            help="Comparar la API pública con la de este commit (p. ej. main); sin él, solo "
            "cuenta sus nombres",
        ),
    ] = None,
    cwd: Annotated[
        Path,
        typer.Option(
            "--cwd",
            help="Directorio de trabajo del proyecto",
            hidden=True,
        ),
    ] = DEFAULT_CWD,
) -> None:
    """Verifica el proyecto como `lictor run`: en un clon limpio y en el entorno de verificación.

    Ejecuta también los controles con `"stage": "check"`, que un run deja para aquí. Lo que está
    sin confirmar se verifica como el commit que resultaría de confirmarlo.
    """

    def _execute() -> int:
        resolved_cwd = cwd.resolve()
        # It builds in the temporary directory, which a run starting now would sweep.
        with exclusive_run(resolved_cwd, "lictor check"):
            runtime = bootstrap_runtime(resolved_cwd)
            config = runtime.config
            res = runtime.check_working_tree.execute(
                CheckWorkingTreeRequest(
                    run_id=f"check-{runtime.clock.generate_run_id()}",
                    controls=runtime.controls,
                    acceptance=CheckAcceptanceSpec(
                        run=config.acceptance.run,
                        timeout_s=config.acceptance.timeout_s,
                        failure_exit_codes=tuple(config.acceptance.failure_exit_codes),
                        needs=tuple(config.acceptance.needs),
                        budget_s=config.acceptance.budget_s,
                    ),
                    levels=[lvl.strip() for lvl in level.split(",")] if level else None,
                    control_ids=control or None,
                    keep_going=keep_going,
                    error_max_chars=config.limits.error_max_chars,
                    api_base=base,
                    driver_paths=config.paths.driver,
                    driver_exempt_paths=runtime.graph_context.driver_exempt_paths,
                )
            )

        typer.echo(f"Verificado: {res.subject}")
        only_here = {c.id for c in runtime.graph_context.check_controls}
        told = (
            *_check_output(res.check, only_here),
            *_acceptance_notes(res),
            *_unexecuted_output(res.unexecuted),
            *_service_notes(res),
        )
        for line in told:
            typer.echo(line)
        if res.api_uncompared:
            typer.echo(f"\n{API_UNCOMPARED}")

        if res.tampered:
            typer.echo(f"\nL0-entorno: {res.tampered}", err=True)
            return int(ExitCode.ENVIRONMENT_UNAVAILABLE)
        if res.check.unanswered:
            typer.echo(f"\n{check_unanswered(res.check.external)}", err=True)
            return int(ExitCode.ENVIRONMENT_UNAVAILABLE)
        return 0 if res.check.ok else int(ExitCode.PRECONDITION)

    _safe_run(_execute)


def _service_notes(res: CheckWorkingTreeResult) -> list[str]:
    """A stop that had to kill its service's group (0.38.1): nothing else of services."""
    return [f"⚠ {stop_forced(use.id)}" for use in res.check.services if use.forced_stops]


def _acceptance_notes(res: CheckWorkingTreeResult) -> list[str]:
    """Why the acceptance didn't run before the first run, or why that can't be told (S20)."""
    notes = [f"- acceptance: {res.acceptance_pending}"] if res.acceptance_pending else []
    notes = [*notes, f"  {res.acceptance_note}"] if res.acceptance_note else notes
    return [*notes, f"\n{res.due_note}"] if res.due_note else notes


# `--base` without an API control: the rest compares with it, the API doesn't (M4 of 0.20.0).
API_UNCOMPARED = (
    "La API pública no se compara con la base: no hay ningún control activo con report «api»."
)


def _unexecuted_output(found: UnexecutedChanges | str | None) -> list[str]:
    """What changed from the base that no control executed (H2 of 0.20.0), after the controls."""
    if found is None:
        return []
    title = f"\n{UNEXECUTED_TITLE} desde la base:"
    if isinstance(found, str):
        return [title, f"- No se puede saber: {found}"]
    return [title, *unexecuted_lines(found)]


def _check_output(check: CheckProjectResult, only_here: Collection[str]) -> list[str]:
    """What `lictor check` prints of what it verified, after naming what it verified.

    A failure after a run reads as what it is: something the run left for later (ADR-0007), or a
    read control that ran with the arguments of a reader the run never runs (ADR-0008).
    """
    lines = [f"{added.sentence}." for added in check.added]
    failures = {failure.id: failure for failure in check.failures}
    budgets = _budget_output(check)
    for entry in check.controls:
        name = entry.control.id
        stage = " (solo en check)" if name in only_here else ""
        stage += check.lent.get(name, "")
        shown = _check_lines(name, stage, entry, check.controls)
        if isinstance(entry.outcome, Executed) and name in failures:
            shown = _with_failure(shown, failures[name], entry.outcome.ran, entry.outcome)
        ran = entry.outcome.ran if isinstance(entry.outcome, Executed) else None
        lines += [*shown, *budgets.get(name, []), *_waiting_output(entry), *_restored(name, ran)]
    if check.acceptance is not None:
        shown = _acceptance_lines(check)
        if ACCEPTANCE_ID in failures:
            shown = _with_failure(shown, failures[ACCEPTANCE_ID], check.acceptance.ran, None)
        lines += [*shown, *budgets.get(ACCEPTANCE_ID, [])]
        lines += _restored(ACCEPTANCE_ID, check.acceptance.ran)
    return lines


def _restored(owner: str, ran: Ran | None) -> list[str]:
    """The ⚠ of a command that changed versioned files the next one didn't see (0.38.2)."""
    if ran is None or not ran.left.restored:
        return []
    return [f"  ⚠ {restored_warning(owner, ran.left.restored)}."]


def _budget_output(check: CheckProjectResult) -> dict[str, list[str]]:
    """What went above its budget, under its control's line (0.38.0); one that failed by it
    already says both runs in its failure."""
    return {
        over.control_id: [f"  ⚠ {line}"]
        for over in check.over_budget
        if (line := over.line()) is not None
    }


def _waiting_output(entry: ControlEntry) -> list[str]:
    """The cases of a control that wait for a scenario not yet green: told, never a failure."""
    outcome = entry.outcome
    if not isinstance(outcome, Executed) or not isinstance(outcome.judgement, Judged):
        return []
    people = outcome.judgement.people
    return [f"  {line}" for line in waiting_lines(people)] if people is not None else []


def _with_failure(
    lines: list[str], failure: ControlFailure, ran: Ran, outcome: Executed | None
) -> list[str]:
    """A failed control's line, why it failed, indented, and where all of it is (H1 of 0.20.0).

    The whole failure is beside the control's log, as `<id>.error.txt`.
    """
    why = [f"  {line}" if line else "" for line in failure.condensed().splitlines()]
    judgement = outcome.judgement if outcome is not None else None
    if isinstance(judgement, Judged) and isinstance(judgement.report, ApiComparison):
        why.append(f"  {API_ACCEPT_HINT}")
    whole = PurePosixPath(ran.log).with_name(f"{failure.id}.error.txt")
    return [lines[0], *why, *lines[1:], f"  completo: {whole}"]


def _check_lines(
    name: str, stage: str, entry: ControlEntry, entries: Sequence[ControlEntry]
) -> list[str]:
    """How `lictor check` shows a control: by what happened to it, not by a flag.

    A reader ran nothing: its log is its read control's.
    """
    match entry.outcome:
        case Skipped(reason=reason):
            return [f"- {name}{stage} omitido: {reason}"]
        case NotExecuted(reason=reason):
            return [f"✗ {name}{stage}: {reason}"]
        case Executed() as executed:
            return _executed_lines(name, stage, executed, entry.control)
        case Read() as read:
            return _read_lines(name, stage, read, entries)
        case _:
            assert_never(entry.outcome)


def _executed_lines(
    name: str, stage: str, executed: Executed, control: CommandControl | ReaderControl
) -> list[str]:
    ran, judgement = executed.ran, executed.judgement
    took = f"({ran.execution.duration_ms}ms)"
    if isinstance(judgement, Unjudged):
        verdict_line = f"✗ {name}{stage} {took}: manipuló el estado; sin veredicto"
        return [verdict_line, f"  salida: {ran.log}"]
    score = f": {describe_score(judgement.score)}" if judgement.score else ""
    limit = control.limit if isinstance(control, CommandControl) else None
    if isinstance(judgement.report, ComplexityReport) and limit is not None:
        over = over_limit(judgement.report, limit)
        score = f": {describe_over(len(over.functions), limit, over.peak)}"
    if isinstance(judgement.report, DuplicationReport):
        report = judgement.report
        score = (
            f": {describe_duplication(len(report.clones), report.in_clones, report.code_tokens)}"
        )
    if isinstance(judgement.report, StructureReport):
        score = f": {describe_structure(len(judgement.report.modules))}"
    score = _api_phrase(judgement.report) or score
    if isinstance(judgement.verdict, Passed):
        return [f"✓ {name}{stage} {took}{score}"]
    return [f"✗ {name}{stage} {took}{score}", f"  salida: {ran.log}"]


def _api_phrase(report: object) -> str | None:
    """What an API control found, as facts: how many names, and against `--base` what broke."""
    if isinstance(report, ApiReport):
        return f": {describe_api(len(report.symbols), None, 0, 0)}"
    if isinstance(report, ApiComparison):
        symbols = len(report.report.symbols)
        broken, accepted = len(report.broken), len(report.accepted)
        return f": {describe_api(symbols, report.base, broken, accepted, report.problem)}"
    return None


def _read_lines(name: str, stage: str, read: Read, entries: Sequence[ControlEntry]) -> list[str]:
    """A reader reads the run of another control: its score, and that control's log."""
    score = f": {describe_score(read.score)}" if read.score else ""
    if score and from_failed_run(read, entries):
        score += failed_run_mark(read.reads)
    if isinstance(read.verdict, Passed):
        return [f"✓ {name}{stage} lee {read.reads}{score}"]
    lines = [f"✗ {name}{stage} lee {read.reads}{score}: {read.verdict.reason}"]
    source = next((e.outcome for e in entries if e.control.id == read.reads), None)
    return [*lines, f"  salida: {source.ran.log}"] if isinstance(source, Executed) else lines


def _acceptance_lines(check: CheckProjectResult) -> list[str]:
    acceptance = check.acceptance
    if acceptance is None:
        return []
    took = f"({acceptance.ran.execution.duration_ms}ms)"
    if isinstance(check.acceptance_verdict, Passed):
        return [f"✓ acceptance {took}"]
    return [f"✗ acceptance {took}", f"  salida: {acceptance.ran.log}"]


@app.command()
def run(
    new: Annotated[
        bool,
        typer.Option(
            "--new",
            help="Forzar una ejecución nueva descartando la anterior",
        ),
    ] = False,
    quiet: Annotated[
        bool,
        typer.Option(
            "--quiet",
            "-q",
            help="No mostrar el progreso en stderr; solo el resultado final",
        ),
    ] = False,
    branch: Annotated[
        str | None,
        typer.Option(
            "--branch",
            help="Nombre de la ejecución: trabaja en la rama lictor/<nombre>, o la reanuda",
        ),
    ] = None,
    max_cost: Annotated[
        float | None,
        typer.Option(
            "--max-cost",
            min=0.01,
            help=(
                "Dólares que puede gastar esta invocación: al pasarlos termina el escenario en "
                "curso y se pausa (salida 60), o se pausa antes de llamar al driver. Manda sobre "
                "limits.budget de lictor.json"
            ),
        ),
    ] = None,
    max_minutes: Annotated[
        int | None,
        typer.Option(
            "--max-minutes",
            min=1,
            help="Minutos que puede durar esta invocación, igual que --max-cost",
        ),
    ] = None,
    replace: Annotated[
        bool,
        typer.Option(
            "--replace",
            help=(
                "Con --new y --branch: reemplazar la ejecución de esa rama aunque tenga commits "
                "que ninguna otra rama tiene, que se descartan"
            ),
        ),
    ] = False,
    conflict: Annotated[
        str | None,
        typer.Option(
            "--conflict",
            help=(
                "Decisión de una persona sobre el conflicto con el que se selló el driver, al "
                "reanudar la ejecución que pausó por él (salida 11): dismiss (seguir así) o "
                "hold (retener los escenarios de --hold)"
            ),
        ),
    ] = None,
    hold: Annotated[
        list[str] | None,
        typer.Option(
            "--hold",
            help=(
                "Con --conflict hold: un escenario pendiente que no se implementa en esta "
                "ejecución; repetible o con comas"
            ),
        ),
    ] = None,
    asserted: Annotated[
        list[str] | None,
        typer.Option(
            "--assert",
            help=(
                "Afirmación de una persona al reanudar la ejecución que pausó para ello (salida "
                "11): el escenario cuyo test pasa y Lictor no pudo probar; repetible o con comas"
            ),
        ),
    ] = None,
    no_assert: Annotated[
        bool,
        typer.Option(
            "--no-assert",
            help="Al reanudar esa pausa: no afirmar ninguno; quedan pendientes (salida 10)",
        ),
    ] = False,
    yes: Annotated[
        bool,
        typer.Option("--yes", help=_YES_HELP, hidden=True),
    ] = False,
    cwd: Annotated[
        Path,
        typer.Option(
            "--cwd",
            help="Directorio de trabajo del proyecto",
            hidden=True,
        ),
    ] = DEFAULT_CWD,
) -> None:
    """Implementa y verifica los escenarios de forma determinista.

    Trabaja en un worktree y una rama propios (lictor/<nombre>), creados desde el último commit;
    tu checkout no se toca. Cuenta en stderr cada paso según ocurre (con --quiet, no); stdout
    queda para el resultado.
    """

    def _execute() -> int:
        if replace and not (new and branch):
            typer.echo(
                "Error: `--replace` reemplaza la ejecución de una rama por una nueva: va con "
                "`--new` y `--branch <nombre>`.",
                err=True,
            )
            return int(ExitCode.PRECONDITION)
        problem = options_problem(conflict, hold or [], new=new) or assertion_options_problem(
            asserted, no_assert, conflict=conflict is not None, new=new
        )
        if problem is not None:
            typer.echo(f"Error: {problem}", err=True)
            return int(ExitCode.PRECONDITION)
        return _execute_run(
            cwd,
            force_new=new,
            progress=None if quiet else _progress_printer(),
            branch=branch,
            replace=replace,
            budget=_RunBudget(max_cost, max_minutes),
            decision=decision_of(conflict, hold or []),
            assertion=_Assertion.of(asserted, no_assert=no_assert, yes=yes),
        )

    _safe_run(_execute)


class _ProgressPrinter:
    """Tell each step of the run on stderr, as the journal records it (F10)."""

    def __init__(self) -> None:
        self.progress = RunProgress()

    def __call__(self, event: Event) -> None:
        for line in self.progress.observe(event):
            try:
                typer.echo(line, err=True)
            except OSError:
                return  # nobody is reading stderr any more: the run goes on without telling

    def catch_up(self, events: Iterable[Event]) -> None:
        """Fold, without telling, what a resumed run had already done: what the API had broken,
        and the calls and costs its totals add up (M1 of 0.20.0). A collateral still held at the
        end of the journal was never told (any other event tells it first): the resume does."""
        for event in events:
            self.progress.observe(event)


def _progress_printer() -> Callable[[Event], None]:
    return _ProgressPrinter()


def _record_stop(
    runtime: BootstrapResult,
    run_id: str,
    code: int,
    reason: str,
    extra: dict[str, Any] | None = None,
) -> None:
    """Leave in the journal why a run that can still be resumed stopped."""
    event = new_event(
        runtime.clock,
        "lictor.run.stopped.v1",
        run_id,
        data={"exit_code": code, "reason": reason, **(extra or {})},
    )
    runtime.event_log.append(event)


def _refuse_resume(runtime: BootstrapResult, run_id: str, code: int, reason: str) -> int:
    typer.echo(f"Error: {reason}", err=True)
    _record_stop(runtime, run_id, code, reason)
    return code


def _check_resume_guard(
    runtime: BootstrapResult,
    resolved_cwd: Path,
    run_id: str,
    state_snapshot: Any,
) -> int | None:
    pending_node = state_snapshot.next[0] if state_snapshot.next else None
    refusal = resume_refusal(runtime, resolved_cwd, state_snapshot.values, pending_node)
    if refusal is not None:
        reason = refusal_text(refusal, _run_name(resolved_cwd))
        return _refuse_resume(runtime, run_id, int(ExitCode.PRECONDITION), reason)

    # The tree was checked above, with what a crash may leave; the environment is the run's own.
    report = runtime.preconditions.execute(
        PreconditionsRequest(run_id=run_id, clean_tree=False, environment="none")
    )
    if report.problems:
        reason = "no se puede reanudar: " + " ".join(p.message for p in report.problems)
        return _refuse_resume(runtime, run_id, precondition_exit_code(report.problems), reason)

    return None


def _paused_exit_code(runtime: BootstrapResult, run_id: str, state_snapshot: Any) -> int | None:
    interrupts = [i for task in state_snapshot.tasks for i in task.interrupts]
    if not interrupts:
        return None
    values = state_snapshot.values
    pause_reason = interrupts[0].value.get("reason")
    if pause_reason == SEALED_CONFLICT:
        return _conflict_paused(runtime, run_id, values)
    if pause_reason == AWAITING_ASSERTION:
        return _assertion_paused(runtime, run_id, values)
    detail = str(interrupts[0].value.get("detail", ""))
    resume_to = interrupts[0].value.get("resume_to")
    refusal = refusal_from_record(interrupts[0].value.get("refusal"))
    code, reason, detail = _pause_explained(pause_reason, detail, resume_to, refusal)
    # What is left to assert, never asked: the run asks at its end (M10).
    left = (
        []
        if values.get("assertion_decision")
        else to_assert_left(values.get("excluded", {}), values.get("status", {}))
    )
    reason = f"{reason} {unasked_note(left, ending=False)}" if left else reason
    silent = interrupts[0].value.get("service") if pause_reason == EXTERNAL_SERVICE else None
    extra = {"pause": EXTERNAL_SERVICE, "service": silent} if silent else None
    return _paused_stop(runtime, run_id, code, reason, detail, values, extra)


def _assertion_paused(runtime: BootstrapResult, run_id: str, values: Any) -> int:
    """Tests pass that Lictor couldn't prove: a person asserts them, never the agent (0.33.0)."""
    waiting = [test.sid for test in waiting_tests(values.get("assertion_probe"))]
    extra = {"pause": AWAITING_ASSERTION, "waiting": waiting}
    code = int(ExitCode.SPEC_CONFLICT)
    return _paused_stop(
        runtime, run_id, code, _assertion_pause_text(runtime, values), "", values, extra
    )


def _assertion_pause_text(runtime: BootstrapResult, values: Any) -> str:
    """What the assertion's pause says, naming the run and where its report is."""
    root = runtime.graph_context.project_root
    waiting = waiting_tests(values.get("assertion_probe"))
    report = str(root / ".lictor" / "report.md")
    unfinished = unfinished_scenarios(values.get("status", {}), values.get("excluded", {}))
    return assertion_pause_text(
        waiting,
        name=_run_name(root),
        report=report,
        unfinished=unfinished,
        delegation=_run_delegation(runtime, values),
    )


def _run_delegation(runtime: BootstrapResult, values: Any) -> Delegation:
    """Whether the commit the run started from allows an assertion without a terminal (0.38.2).

    Only that commit decides. The run's tree, and a commit the checkout's HEAD holds that the
    run didn't start from, are only named when they say so: neither counts here."""
    start = str(values.get("started_at") or "")
    allows = runtime.unattended_at
    later = _checkout_head(runtime.graph_context.project_root)
    return delegation(
        start,
        at_start=bool(start) and allows(start),
        in_tree=runtime.config.assertion.unattended,
        later=later if later not in ("", start) and allows(later) else "",
    )


def _checkout_head(project_root: Path) -> str:
    """The HEAD of the checkout a linked worktree shares its repository with; "" otherwise, or
    in one without commits."""
    repository = checkout_repository(project_root)
    if not repository.is_linked_worktree():
        return ""
    checkout = checkout_repository(repository.main_checkout())
    return checkout.get_head_sha() if checkout.has_commits() else ""


def _conflict_paused(runtime: BootstrapResult, run_id: str, values: Any) -> int:
    """The driver was sealed with a conflict on pending scenarios: a person decides (0.32.0)."""
    sealed = values.get("sealed_conflict")
    pending = pausing_ids(sealed, values.get("status", {}))
    reason = _conflict_pause_text(runtime, values)
    extra = {"pause": SEALED_CONFLICT, "conflict": sealed, "pending": list(pending)}
    code = int(ExitCode.SPEC_CONFLICT)
    return _paused_stop(runtime, run_id, code, reason, "", {}, extra)


def _conflict_pause_text(runtime: BootstrapResult, values: Any) -> str:
    """What the conflict's pause says, naming the run and where its report is (M11)."""
    root = runtime.graph_context.project_root
    sealed = values.get("sealed_conflict")
    pending = pausing_ids(sealed, values.get("status", {}))
    report = str(root / ".lictor" / "report.md")
    return pause_text(sealed, pending, name=_run_name(root), report=report)


def _pause_explained(
    pause_reason: object,
    detail: str,
    resume_to: object = None,
    refusal: HarnessRefusal | None = None,
) -> tuple[int, str, str]:
    """The exit code of a pause, what it says, and the detail that follows it.

    A pause of the person's harness names the command a hook rewrote, and its remedies (0.37.0);
    the agent's answer adds nothing to it.
    """
    if pause_reason == "harness_blocked":
        return int(ExitCode.ENVIRONMENT_UNAVAILABLE), harness_blocked_reason(refusal), ""
    if pause_reason == EXTERNAL_SERVICE:
        return int(ExitCode.ENVIRONMENT_UNAVAILABLE), detail, ""
    if pause_reason == "branch_blocked":
        code = int(ExitCode.PRECONDITION)
        reason = (
            "Ejecución detenida antes de avanzar la rama, sin perder nada: "
            f"{detail} "
            "Resuélvelo y vuelve a lanzar `lictor run`; lo verificado se conserva."
        )
        return code, reason, ""
    if pause_reason == "budget":
        return int(ExitCode.BUDGET), budget_pause_text(detail, resume_to == "build_driver"), ""
    if pause_reason == "agent_not_started":
        code = int(ExitCode.ENVIRONMENT_UNAVAILABLE)
        reason = (
            "Ejecución detenida: no se pudo lanzar el proceso del agente, así que no se llamó a "
            "ningún modelo ni se penalizó ningún escenario. Relanzar repetirá el fallo hasta que "
            "se corrija su causa, que el sistema dio así:"
        )
    elif pause_reason == "agent_unavailable":
        code = int(ExitCode.ENVIRONMENT_UNAVAILABLE)
        reason = (
            "Ejecución detenida: el agente no está disponible, sin penalizar ningún escenario. "
            "Corrige el problema y vuelve a lanzar `lictor run`."
        )
    else:
        code = int(ExitCode.RATE_LIMITED)
        reason = (
            "Ejecución pausada por límite de cuota, sin penalizar ningún escenario. "
            "Vuelve a lanzar `lictor run` cuando se renueve."
        )
    return code, reason, detail


def _paused_stop(
    runtime: BootstrapResult,
    run_id: str,
    code: int,
    reason: str,
    detail: str,
    values: Any,
    extra: dict[str, Any] | None = None,
) -> int:
    """Tell and record why a run paused, with the conflict its driver was sealed with (N1) and
    what the person decided on it, and rebuild `report.md`, which the reason points to (P5).

    A pause after the check at the run's end tells its failure (0.38.0): a pause is no exit, and
    names no control left unchecked, but what failed over HEAD's tree is already known.
    """
    reason = _with_run_stage_failure(runtime, reason, values)
    sealed, decision = values.get("sealed_conflict"), values.get("conflict_decision")
    # Recorded first: the terminal's line of the pause (`⏸`) heads what it says (M7).
    _record_stop(runtime, run_id, code, with_decided_conflict(reason, sealed, decision), extra)
    typer.echo(with_decided_conflict(f"{reason}\n{detail}".strip(), sealed, decision), err=True)
    runtime.build_report.execute(
        BuildReportRequest(project_root=runtime.graph_context.project_root, run_id=run_id)
    )
    return code


def _with_run_stage_failure(runtime: BootstrapResult, reason: str, values: Any) -> str:
    """The reason with the failure of the run's end over HEAD's tree, if any: one rule,
    `run_stage_failed_ids`. Without that check in the state, no question to git."""
    record = values.get("run_stage") if values else None
    if not record:
        return reason
    vcs = runtime.graph_context.vcs
    failed = run_stage_failed_ids(record, vcs.get_tree(vcs.get_head_sha()))
    return with_sentence(reason, run_stage_failed(failed)) if failed else reason


def _finished_exit_code(values: Any) -> int:
    """Return the exit code of a finished run after explaining it."""
    code = int(values.get("exit_code", 0) or 0)
    reason = values.get("exit_reason", "")
    if reason:
        typer.echo(reason if code == 0 else f"Error: {reason}", err=code != 0)
    return code


class _Assertion(NamedTuple):
    """What `--assert` and `--no-assert` give a resume (0.33.0), and whether the option that no
    longer asserts came with them (0.38.1)."""

    asserted: tuple[str, ...] | None = None
    no_assert: bool = False
    yes: bool = False

    @staticmethod
    def of(asserted: Sequence[str] | None, *, no_assert: bool, yes: bool) -> "_Assertion | None":
        if asserted is None and not no_assert:
            return None
        return _Assertion(tuple(asserted) if asserted is not None else None, no_assert, yes)


class _Answer(NamedTuple):
    """What a person answers a paused run with: a decision on a conflict, or an assertion."""

    decision: Decision | None = None
    assertion: _Assertion | None = None

    def refusal(self) -> str | None:
        """Why an answer refuses to start a run: there is none paused for it."""
        if self.decision is not None:
            return NO_RUN_TO_DECIDE
        return NO_RUN_TO_ASSERT if self.assertion is not None else None


def _resume_run(
    runtime: BootstrapResult,
    graph: Any,
    existing_run_id: str,
    resolved_cwd: Path,
    state_snapshot: Any,
    answer: _Answer | None = None,
) -> int:
    """Resume a run: the guard first (10), then the decision a sealed conflict waits for, or the
    assertion the end of the run waits for (11).

    The decision recorded is read from the checkpoint (N3), or from the journal when a kill lost
    its checkpoint (M2): the same one again changes nothing, wherever the run stands, and another
    one is refused with 10 leaving everything as it was. The assertion goes the same way (0.33.0).
    """
    guard_code = _check_resume_guard(runtime, resolved_cwd, existing_run_id, state_snapshot)
    if guard_code is not None:
        return guard_code
    values = state_snapshot.values
    answered = _answered(runtime, existing_run_id, state_snapshot, answer or _Answer())
    if isinstance(answered, int):
        return answered
    decided, resumed_with = answered

    next_node = (
        state_snapshot.next[0] if state_snapshot.next else str(values.get("resume_to", "implement"))
    )
    resumed_event = new_event(
        runtime.clock,
        "lictor.run.resumed.v1",
        existing_run_id,
        data={"resume_node": next_node, **decided},
    )
    runtime.event_log.append(resumed_event)

    chk_config: RunnableConfig = {"configurable": {"thread_id": existing_run_id}}
    spent = float(values.get("totals", {}).get("cost_usd", 0.0))
    runtime.graph_context.invocation.begin(spent, runtime.clock.now())
    _invoke_resumed(graph, chk_config, state_snapshot, resumed_with)

    updated_state = graph.get_state(config=chk_config)
    paused_code = _paused_exit_code(runtime, existing_run_id, updated_state)
    if paused_code is not None:
        return paused_code

    return _finished_exit_code(updated_state.values)


def _answered(
    runtime: BootstrapResult, run_id: str, state_snapshot: Any, answer: _Answer
) -> tuple[dict[str, Any], dict[str, Any] | None] | int:
    """What `run.resumed` records of the answer, and what answers the pause; or the exit of a
    resume that can't go on with it.

    An assertion is judged first when one is given (a conflict's pause refuses it with 10), and
    after the conflict's decision otherwise: the same decision again at the assertion's pause
    changes nothing, and the pause asks again (M7).
    """
    asserting: AssertionDecision | None = None
    if answer.assertion is not None:
        given = _asserting(runtime, run_id, state_snapshot, answer.assertion)
        if isinstance(given, int):
            return given
        asserting = given
    values = state_snapshot.values
    awaiting = awaiting_decision(state_snapshot.next, values)
    recorded = _recorded_decision(runtime, run_id, values, awaiting=awaiting)
    verdict = decision_verdict(awaiting, recorded, answer.decision)
    refused = _decision_refused(runtime, state_snapshot, verdict, answer.decision, recorded)
    if refused is not None:
        return refused
    if answer.assertion is None:
        recorded_assertion = _asserting(runtime, run_id, state_snapshot, None)
        if isinstance(recorded_assertion, int):
            return recorded_assertion
        asserting = recorded_assertion
    applied = (answer.decision or recorded) if verdict == "apply" else None
    if asserting is not None:
        return {"assertion": asserting.record()}, asserting.record()
    if applied is not None:
        return {"decision": applied.record()}, applied.record()
    return {}, None


def _asserting(
    runtime: BootstrapResult, run_id: str, state_snapshot: Any, given: _Assertion | None
) -> AssertionDecision | int | None:
    """The assertion a resume answers the pause with, None to go on without one, or the exit of
    a resume that can't go on with the one it got (the table of idempotence, 0.33.0)."""
    values = state_snapshot.values
    pause = awaited(state_snapshot.next, values)
    waiting = waiting_tests(values.get("assertion_probe")) if pause == "assertion" else []
    ids = [test.sid for test in waiting]
    delegated = _run_delegation(runtime, values)
    recorded = _recorded_assertion(runtime, run_id, values, pause, waiting, delegated.vias())
    decision = _given_assertion(runtime, given)
    verdict = assertion_verdict(pause, ids, recorded, decision)
    if verdict in ("conflict_pause", "not_waiting", "not_yet", "differs"):
        text = assertion_refusal_text(verdict, waiting=ids, given=decision, recorded=recorded)
        return _decision_error(text)
    if verdict == "ask":
        return _assertion_paused_again(runtime, state_snapshot)
    if verdict != "apply":
        return None
    if recorded is not None:
        return recorded
    return _applied_assertion(decision, waiting, given, delegated)


def _given_assertion(
    runtime: BootstrapResult, given: _Assertion | None
) -> AssertionDecision | None:
    """What the options give, by whoever commits here when they assert something."""
    if given is None:
        return None
    by = runtime.vcs.committer_identity() if given.asserted else ""
    return given_decision(given.asserted, given.no_assert, by)


def _assertion_paused_again(runtime: BootstrapResult, state_snapshot: Any) -> int | None:
    """A run waiting at its pause repeats it, writing nothing: 11. One a kill left short of its
    interrupt goes on up to it (None)."""
    if not any(task.interrupts for task in state_snapshot.tasks):
        return None
    values = state_snapshot.values
    text = _assertion_pause_text(runtime, values)
    sealed, decision = values.get("sealed_conflict"), values.get("conflict_decision")
    typer.echo(with_decided_conflict(text, sealed, decision), err=True)
    return int(ExitCode.SPEC_CONFLICT)


def _applied_assertion(
    decision: AssertionDecision | None,
    waiting: Sequence[ProbedTest],
    given: _Assertion | None,
    delegated: Delegation,
) -> AssertionDecision | int | None:
    """The new assertion, answered at a terminal, or without one where the run's commit allows
    it; none given is none to apply."""
    if decision is None or given is None:
        return decision
    return _confirmed_assertion(decision, waiting, yes=given.yes, delegated=delegated)


def _confirmed_assertion(
    decision: AssertionDecision,
    waiting: Sequence[ProbedTest],
    *,
    yes: bool,
    delegated: Delegation,
) -> AssertionDecision | int:
    """Show what is asserted, each test with its why, and ask at a terminal; without one, or
    with the option that no longer asserts, 10 and nothing written (0.38.1). Where the run's
    commit allows it, the option asserts without asking (0.38.2), but what only a terminal
    asserts (0.39.0): that stays unasserted, and with nothing else to assert the pause goes on."""
    left = _left_to_assert(decision, waiting, yes=yes, delegated=delegated)
    if left is None:
        return int(ExitCode.PRECONDITION)
    _tell_asserted(left, waiting)
    if not left.asserted:
        return left
    via = _answer(yes=yes, delegated=delegated)
    if via is not None:
        return left.answered(via)
    typer.echo("No se ha afirmado nada: la pausa sigue.", err=True)
    return int(ExitCode.PRECONDITION)


def _left_to_assert(
    decision: AssertionDecision,
    waiting: Sequence[ProbedTest],
    *,
    yes: bool,
    delegated: Delegation,
) -> AssertionDecision | None:
    """The decision without what the option can't assert, each said; None when nothing else was
    to be asserted, and the pause goes on: an empty decision is one nobody gave."""
    named = [test for test in waiting if test.sid in decision.asserted]
    left, held = _without_terminal_only(decision, named, yes=yes, delegated=delegated)
    then: Literal["closed", "paused"] = "closed" if left.asserted else "paused"
    for sid in held:
        typer.echo(terminal_only_text(sid, then), err=True)
    return None if held and not left.asserted else left


def _tell_asserted(decision: AssertionDecision, waiting: Sequence[ProbedTest]) -> None:
    """What the decision asserts of each test, with its why, and which it leaves."""
    for test in waiting:
        if test.sid in decision.asserted:
            typer.echo(f"- {claim_text('Afirmas', test)}.")
    declined = [test.sid for test in waiting if test.sid not in decision.asserted]
    if declined:
        typer.echo(f"Quedan sin afirmar: {', '.join(declined)}.")


def _without_terminal_only[T: (AssertionDecision, RegistrationPlan)](
    asserting: T, waiting: Sequence[ProbedTest], *, yes: bool, delegated: Delegation
) -> tuple[T, tuple[str, ...]]:
    """What the option asserts without a terminal, and what it leaves out because only a terminal
    asserts it (0.39.0): nothing where it is going to ask, or to refuse everything."""
    if confirmation(terminal=False, yes=yes, unattended=delegated.allowed) != "unattended":
        return asserting, ()
    held = terminal_only(waiting)
    return asserting.leaving(held), held


def _answer(*, yes: bool, delegated: Delegation) -> Via | None:
    """How an assertion was answered: yes at a terminal (0.38.1, ADR-0025), or with the option
    where the commit allows an assertion without one (0.38.2); None for no assertion.

    The option is refused before asking where the commit doesn't allow it; so is an input that
    isn't a terminal, where there is no one to ask. Each refusal says why on stderr. With the
    option where it is allowed, nobody is asked: the record says so."""
    answer = None if yes else _asked_at_terminal()
    kind = confirmation(terminal=answer is not None, yes=yes, unattended=delegated.allowed)
    if kind == "unattended":
        return "unattended"
    if kind != "ask":
        typer.echo(f"Error: {confirmation_refusal(kind, delegated)}", err=True)
        return None
    return "terminal" if answer else None


def _asked_at_terminal() -> bool | None:
    """The answer to «¿Lo afirmas?» at a terminal; None without one in the input.

    The question goes to stderr, so a redirected stdout doesn't hide it."""
    if not sys.stdin.isatty():
        return None
    return typer.confirm("¿Lo afirmas?", default=False, err=True)


def _recorded_assertion(
    runtime: BootstrapResult,
    run_id: str,
    values: Any,
    pause: Awaiting | None,
    waiting: Sequence[ProbedTest],
    vias: Sequence[Via],
) -> AssertionDecision | None:
    """What the person asserted: the checkpoint's, or, on a run still at the pause, the
    journal's, which a kill before the checkpoint leaves there alone, if it was answered in a
    way that counts on this run (`vias`, 0.38.2)."""
    if pause != "assertion":
        return AssertionDecision.of(values.get("assertion_decision"))
    head = str((values.get("assertion_probe") or {}).get("head", ""))
    decided = (
        e.data for e in runtime.event_log.events(run_id=run_id) if e.type == ASSERTION_DECIDED
    )
    return last_asserted(decided, head, waiting, vias)


def _recorded_decision(
    runtime: BootstrapResult, run_id: str, values: Any, *, awaiting: bool
) -> Decision | None:
    """The decision taken on the sealed conflict: the checkpoint's, or, on a run still at the
    pause, the journal's, which a kill before the checkpoint leaves there alone (M2)."""
    if not awaiting:
        return Decision.of(values.get("conflict_decision"))
    decided = (
        e.data for e in runtime.event_log.events(run_id=run_id) if e.type == CONFLICT_DECIDED
    )
    return last_decided(decided, values.get("sealed_conflict"))


def _decision_refused(
    runtime: BootstrapResult,
    state_snapshot: Any,
    verdict: Verdict,
    decision: Decision | None,
    recorded: Decision | None,
) -> int | None:
    """The exit of a resume that can't go on with the decision it got, if it can't.

    Without one, a run waiting at its pause repeats it and writes nothing (M9): 11, nothing
    spent. One a kill left short of its interrupt goes on up to it, and records the pause and
    rebuilds `report.md` as the first launch would have (I2). A decision where there is none to
    take, or one other than the one taken, is 10, and writes nothing either: the run still waits
    with 11 (M8).
    """
    values = state_snapshot.values
    if verdict == "ask":
        if not any(task.interrupts for task in state_snapshot.tasks):
            return None
        typer.echo(_conflict_pause_text(runtime, values), err=True)
        return int(ExitCode.SPEC_CONFLICT)
    if verdict in ("nothing_to_decide", "differs"):
        return _decision_error(problem_text(verdict, recorded))
    if verdict == "apply" and decision is not None and decision.kind == "hold":
        scenario_ids = [s["id"] for s in values.get("scenarios", [])]
        problem = hold_problem(decision.held, values.get("status", {}), scenario_ids)
        if problem is not None:
            return _decision_error(
                f"no se puede retener: {problem} No se ha tocado nada: la pausa sigue."
            )
    return None


def _decision_error(reason: str) -> int:
    """Refuse a `--conflict` that decides nothing here, leaving the run as it was."""
    typer.echo(f"Error: {reason}", err=True)
    return int(ExitCode.PRECONDITION)


def _invoke_resumed(
    graph: Any, config: RunnableConfig, state_snapshot: Any, answer: dict[str, Any] | None
) -> None:
    """Go on from the checkpoint, with the person's answer to the pause when one is applied: a
    decision on the conflict, or an assertion.

    A kill between a node's checkpoint and the interrupt leaves `pause` next with no interrupt:
    it runs up to it first, and the answer answers it then.
    """
    has_interrupts = any(task.interrupts for task in state_snapshot.tasks)
    if answer is not None:
        if not has_interrupts:
            graph.invoke(None, config=config, durability=DURABILITY)
        graph.invoke(Command(resume=answer), config=config, durability=DURABILITY)
    elif has_interrupts:
        graph.invoke(Command(resume=True), config=config, durability=DURABILITY)
    else:
        graph.invoke(None, config=config, durability=DURABILITY)


def _retire_old_runs(
    runtime: BootstrapResult, resolved_cwd: Path, run_id: str, current_run_file: Path
) -> None:
    """Keep the most recent runs' evidence, the new one counting, and never the last run's."""
    keep = runtime.config.retention.keep_runs
    previous = (
        current_run_file.read_text(encoding="utf-8").strip() if current_run_file.is_file() else ""
    )

    def record(pruned: list[str]) -> None:
        runtime.event_log.append(
            new_event(
                runtime.clock,
                "lictor.runs.pruned.v1",
                run_id,
                data={"pruned": pruned, "keep_runs": keep},
            )
        )

    prune_runs(resolved_cwd, keep - 1, {previous}, record)


def _start_new_run(
    runtime: BootstrapResult,
    graph: Any,
    current_run_file: Path,
    resolved_cwd: Path,
    run_id: str | None = None,
) -> int:
    run_id = run_id or runtime.clock.generate_run_id()
    _retire_old_runs(runtime, resolved_cwd, run_id, current_run_file)
    current_run_file.write_text(run_id, encoding="utf-8")
    init_state = {
        "run_id": run_id,
        "config_hash": runtime.config_hash,
        "driver_fresh": False,
        "driver_attempts": 0,
        "attempt": 0,
        "status": {},
        "reasons": {},
        "totals": {},
    }
    chk_config: RunnableConfig = {"configurable": {"thread_id": run_id}}
    runtime.graph_context.invocation.begin(0.0, runtime.clock.now())
    graph.invoke(init_state, config=chk_config, durability=DURABILITY)

    final_state = graph.get_state(config=chk_config)
    paused_code = _paused_exit_code(runtime, run_id, final_state)
    if paused_code is not None:
        return paused_code

    return _finished_exit_code(final_state.values)


class _RunBudget(NamedTuple):
    """What `--max-cost` and `--max-minutes` give this invocation, over `limits.budget` (S61)."""

    cost_usd: float | None = None
    minutes: int | None = None

    def over(self, written: Budget) -> Budget:
        return Budget(
            self.cost_usd if self.cost_usd is not None else written.cost_usd,
            self.minutes if self.minutes is not None else written.minutes,
        )


def _execute_run(
    cwd: Path,
    force_new: bool,
    progress: Callable[[Event], None] | None = None,
    branch: str | None = None,
    replace: bool = False,
    budget: _RunBudget | None = None,
    decision: Decision | None = None,
    assertion: _Assertion | None = None,
) -> int:
    """Run or resume in a worktree of its own, never in the person's checkout (ADR-0005).

    From a normal checkout Lictor creates the worktree, or finds the run to resume in the index;
    inside a linked worktree, made by hand or by another tool, it works right there.
    """
    resolved_cwd = cwd.resolve()
    answer = _Answer(decision, assertion)
    repository = checkout_repository(resolved_cwd)
    if repository.is_linked_worktree():
        if branch is not None:
            typer.echo(
                "Error: ya estás en un worktree enlazado, en la rama "
                f"{repository.current_branch() or '(HEAD separado)'}, y la ejecución trabaja en "
                "él. `--branch` es para lanzarla desde el checkout principal.",
                err=True,
            )
            return int(ExitCode.PRECONDITION)
        main_root = repository.main_checkout()
        return _run_keeping(
            _indexed(main_root, resolved_cwd),
            main_root,
            lambda: _run_here(resolved_cwd, force_new, progress, budget=budget, answer=answer),
        )

    target = _run_target(
        resolved_cwd,
        force_new=force_new,
        branch=branch,
        replace=replace,
        deciding=answer.refusal(),
    )
    if isinstance(target, int):
        return target
    typer.echo(f"Ejecución en la rama {target.branch}, en {target.worktree}", err=True)
    try:
        return _run_keeping(
            target,
            resolved_cwd,
            lambda: _run_here(
                Path(target.worktree),
                False,
                progress,
                run_id=target.run_id,
                budget=budget,
                answer=answer,
            ),
        )
    except RunInProgressError as err:
        raise RunInProgressError(
            f"{err} Para lanzar otra en paralelo, dale un nombre: `lictor run --branch <nombre>`."
        ) from err


def _run_name(worktree: Path) -> str | None:
    """The name `--branch` gives the run of this worktree, when the checkout's index has it."""
    repository = checkout_repository(worktree)
    if not repository.is_linked_worktree():
        return None
    found = _indexed(repository.main_checkout(), worktree)
    return None if found is None else found.branch.removeprefix(RUN_BRANCH_PREFIX)


def _indexed(main_root: Path, worktree: Path) -> RunEntry | None:
    """The run of the checkout's index that works in this worktree, if one does."""
    return next(
        (run for run in read_run_index(main_root) if Path(run.worktree).resolve() == worktree),
        None,
    )


def _run_keeping(target: RunEntry | None, main_root: Path, run: Callable[[], int]) -> int:
    """Run, and copy the evidence at every exit: a return, an error, an interrupt (S21).

    Not when another process holds the run: nothing of this one started (Fable's I3 of the PR).
    """
    try:
        code = run()
    except RunInProgressError:
        raise
    except BaseException:
        if target is not None:
            _keep_evidence(target, main_root)
        raise
    if target is not None:
        _keep_evidence(target, main_root)
    return code


def _keep_evidence(target: RunEntry, main_root: Path) -> None:
    """Copy the run's evidence to the checkout at every exit, pause included (S21 of 0.25.0).

    Integrating the branch with a tool that deletes it can take the worktree and its `.lictor/`
    with it: what is in the checkout stays. A copy that fails is told, never the end of the run.
    """
    worktree = Path(target.worktree)
    run_id = current_run_id(worktree) or target.run_id
    if run_id is None:
        return
    name = target.branch.removeprefix(RUN_BRANCH_PREFIX)
    try:
        archive_run_evidence(
            worktree,
            main_root,
            retired_name(name, run_id),
            retired_runs_kept(main_root),
            replace=True,
        )
    except OSError as exc:
        typer.echo(
            f"⚠ No se ha podido copiar la evidencia del run a .lictor/{RETIRED_DIR}/ ({exc}): "
            "sigue en su worktree, y `lictor retire` la copiará.",
            err=True,
        )


def _run_target(
    main_root: Path,
    *,
    force_new: bool,
    branch: str | None,
    replace: bool = False,
    deciding: str | None = None,
) -> RunEntry | int:
    """Pick the run to resume, or create the worktree of a new one, holding the main checkout.

    `--new` with the name of a run of the index replaces it (0.26.0): that is how a run that
    can't go on is started over. The lock is held only for this: the run itself holds its
    worktree's own. An answer to a pause (`deciding`, why there is no run for it) never starts a
    new run.
    """
    wanted = None
    if branch is not None:
        problem = branch_name_problem(branch)
        if problem is not None:
            typer.echo(f"Error: {problem}", err=True)
            return int(ExitCode.PRECONDITION)
        wanted = run_branch(branch, "")
    with exclusive_run(main_root, "lictor run"):
        runs = read_run_index(main_root)
        facts = {run.branch: run_facts(main_root, run, probe_lock=True) for run in runs}
        refused = _unusable_runs(main_root, runs, facts, wanted)
        if refused is not None:
            return refused
        if not force_new and (resumed := _resumed_run(main_root, runs, facts, wanted)):
            return resumed
        if deciding is not None:
            typer.echo(f"Error: {deciding}", err=True)
            return int(ExitCode.PRECONDITION)
        indexed = next(((run, facts[run.branch]) for run in runs if run.branch == wanted), None)
        return _new_or_replacing(main_root, indexed, wanted, force_new=force_new, replace=replace)


def _new_or_replacing(
    main_root: Path,
    indexed: tuple[RunEntry, WorktreeFacts] | None,
    wanted: str | None,
    *,
    force_new: bool,
    replace: bool,
) -> RunEntry | int:
    """Create the worktree of a new run, first replacing the run of the index with its name."""
    if indexed is not None:
        refused = _take_name(main_root, *indexed, force_new, replace)
        if refused is not None:
            return refused
    return _new_run_target(main_root, wanted)


def _take_name(
    main_root: Path, run: RunEntry, facts: WorktreeFacts, force_new: bool, replace: bool
) -> int | None:
    """A run of the index has the name a new one wants: only `--new` replaces it."""
    if force_new:
        return _replace_run(main_root, run, facts, replace=replace)
    name = run.branch.removeprefix(RUN_BRANCH_PREFIX)
    verdict = resumption.resumption(run, facts)
    typer.echo(f"Error: {nothing_to_resume(verdict, name=name)}", err=True)
    return int(ExitCode.PRECONDITION)


def _resumed_run(
    main_root: Path, runs: Sequence[RunEntry], facts: dict[str, WorktreeFacts], wanted: str | None
) -> RunEntry | int | None:
    """The run of the index to resume, an exit code if none may be chosen, or None for a new one.

    An unlinked one counts so that choosing it refuses: it must not start another run beside it.
    """
    pending = {run.branch: run for run in runs if counts_for_resume(facts[run.branch])}
    chosen, problem = resume_choice(list(pending), wanted)
    if problem is not None:
        typer.echo(f"Error: {problem}", err=True)
        return int(ExitCode.PRECONDITION)
    if chosen is None:
        return None
    note = _standing_note(main_root, pending[chosen], facts[chosen])
    if note is not None:
        typer.echo(f"Error: {note}", err=True)
        return int(ExitCode.PRECONDITION)
    verdict = resumption.resumption(pending[chosen], facts[chosen])
    if verdict.refusal is not None:
        name = chosen.removeprefix(RUN_BRANCH_PREFIX)
        typer.echo(
            f"Error: la ejecución de la rama {chosen} no se puede reanudar: "
            f"{refusal_text(verdict.refusal, name)}",
            err=True,
        )
        return int(ExitCode.PRECONDITION)
    _warn_unseen_commits(main_root, chosen)
    return pending[chosen]


def _warn_unseen_commits(main_root: Path, branch: str) -> None:
    """Say what the person committed after the run started, which its resume won't see (S29)."""
    repository = checkout_repository(main_root)
    unseen = repository.commits_not_in(branch)
    if unseen:
        source = repository.current_branch() or "HEAD"
        name = branch.removeprefix(RUN_BRANCH_PREFIX)
        typer.echo(f"Aviso: {unseen_commits_note(unseen, source, name)}", err=True)


def _replace_run(
    main_root: Path, run: RunEntry, facts: WorktreeFacts, *, replace: bool
) -> int | None:
    """Make room for a new run on a name the index already has, or refuse having touched nothing.

    What the old run did is kept: its evidence goes to `.lictor/retired/` first, as `retire` does.
    A branch with commits no other branch holds would lose them: only `--replace` takes them.
    A worktree with uncommitted changes is never replaced: they may be the person's.
    """
    name = run.branch.removeprefix(RUN_BRANCH_PREFIX)
    repository = checkout_repository(main_root)
    own = repository.own_commits(run.branch) if repository.branch_exists(run.branch) else 0
    verdict = resumption.resumption(run, facts)
    if own and not replace:
        typer.echo(f"Error: {replace_refusal(verdict, name=name, own=own)}", err=True)
        return int(ExitCode.PRECONDITION)
    tip = repository.branch_tip(run.branch) if own else ""
    refused = _remove_run_worktree(run, name, main_root, abandon=True, quiet=True)
    if refused is not None:
        return refused
    remove_from_run_index(main_root, run.branch)
    if repository.branch_exists(run.branch):
        repository.discard_branch(run.branch)
    kept = aside_dir(main_root, RETIRED_DIR) / retired_name(name, run.run_id)
    shown = f"{relative_to_project(kept, main_root)}/" if kept.is_dir() else None
    typer.echo(replaced_line(verdict, name=name, own=own, tip=tip, kept=shown), err=True)
    return None


def _unusable_runs(
    main_root: Path,
    runs: Sequence[RunEntry],
    facts: dict[str, WorktreeFacts],
    wanted: str | None,
) -> int | None:
    """Refuse the run `--branch` names when it can't go on, and warn of the others that can't.

    A run broken or retired halfway is never resumed: before 0.23.2 it counted as one that goes on,
    and `retire` asked for a `lictor run` that would have spent (G8). An unlinked one is told when
    it is chosen, since it still counts for the choice.
    """
    for run in runs:
        note = _standing_note(main_root, run, facts[run.branch])
        if note is None:
            continue
        if run.branch == wanted:
            typer.echo(f"Error: {note}", err=True)
            return int(ExitCode.PRECONDITION)
        if run_standing(facts[run.branch]) != "unlinked":
            typer.echo(f"Aviso: {note}", err=True)
    return None


def _standing_note(main_root: Path, run: RunEntry, facts: WorktreeFacts) -> str | None:
    return standing_note(
        run_standing(facts),
        facts,
        name=run.branch.removeprefix(RUN_BRANCH_PREFIX),
        worktree=run.worktree,
        checkout=str(main_root),
    )


def _new_run_target(main_root: Path, wanted: str | None) -> RunEntry | int:
    """Create the worktree and its branch from HEAD; what isn't committed stays out."""
    repository = checkout_repository(main_root)
    if not repository.has_commits():
        typer.echo(
            "Error: el repositorio todavía no tiene ningún commit, y la ejecución parte del "
            "último. Confirma el proyecto (`git add` y `git commit`) y vuelve a lanzar.",
            err=True,
        )
        return int(ExitCode.PRECONDITION)
    run_id = new_run_id()
    branch = wanted or run_branch(None, run_id)
    worktree = run_worktree(main_root, branch)
    if repository.branch_exists(branch) or worktree.exists():
        typer.echo(
            f"Error: {foreign_target(branch, str(worktree), repository.branch_exists(branch))}",
            err=True,
        )
        return int(ExitCode.PRECONDITION)
    uncommitted = repository.status()
    if uncommitted:
        typer.echo(f"Aviso: {uncommitted_left_out(uncommitted)}", err=True)
    entry = RunEntry(branch=branch, worktree=str(worktree), run_id=run_id)
    add_to_run_index(main_root, entry)
    repository.add_worktree(worktree, branch)
    return entry


def _run_here(
    resolved_cwd: Path,
    force_new: bool,
    progress: Callable[[Event], None] | None = None,
    run_id: str | None = None,
    budget: _RunBudget | None = None,
    answer: _Answer | None = None,
) -> int:
    """Run or resume in this checkout, holding it: another run would sweep its copy and clone.

    A refusal writes nothing: the journal and `current_run` belong to the run in progress, which
    would read any change to them as tampering.
    """
    with exclusive_run(resolved_cwd, "lictor run"):
        return _run_holding_project(resolved_cwd, force_new, progress, run_id, budget, answer)


def _run_holding_project(
    resolved_cwd: Path,
    force_new: bool,
    progress: Callable[[Event], None] | None,
    run_id: str | None = None,
    budget: _RunBudget | None = None,
    answer: _Answer | None = None,
) -> int:
    lictor_dir = resolved_cwd / ".lictor"
    current_run_file = lictor_dir / "current_run"
    db_path = lictor_dir / "checkpoints.sqlite"

    journal = observed_journal(resolved_cwd, progress) if progress is not None else None
    runtime = bootstrap_runtime(resolved_cwd, event_log=journal)
    given = budget or _RunBudget()
    context = dataclasses.replace(
        runtime.graph_context, budget=given.over(runtime.graph_context.budget)
    )
    runtime = dataclasses.replace(runtime, graph_context=context)
    with writing_checkpoints(db_path) as saver:
        graph = create_graph(context, checkpointer=saver)
        sweep_scratch(resolved_cwd)

        resumable = None if force_new else _resumable_run(graph, current_run_file)
        if resumable is not None:
            run_id, state_snapshot = resumable
            if isinstance(progress, _ProgressPrinter):
                progress.catch_up(runtime.event_log.events(run_id=run_id))
            return _resume_run(runtime, graph, run_id, resolved_cwd, state_snapshot, answer)
        refusal = answer.refusal() if answer is not None else None
        if refusal is not None:
            typer.echo(f"Error: {refusal}", err=True)
            return int(ExitCode.PRECONDITION)

        return _start_new_run(runtime, graph, current_run_file, resolved_cwd, run_id)


def _resumable_run(graph: Any, current_run_file: Path) -> tuple[str, Any] | None:
    """Return the run `lictor run` would resume, with its state, if there is one."""
    if not current_run_file.is_file():
        return None
    run_id = current_run_file.read_text(encoding="utf-8").strip()
    if not run_id:
        return None
    chk_config: RunnableConfig = {"configurable": {"thread_id": run_id}}
    state_snapshot = graph.get_state(config=chk_config)
    if not (state_snapshot and state_snapshot.values):
        return None
    finished = state_snapshot.values.get("exit_code") is not None and not state_snapshot.next
    return None if finished else (run_id, state_snapshot)


@app.command()
def register(
    scenarios: Annotated[
        list[str],
        typer.Argument(
            help="IDs de los escenarios que el código ya cumple, repetidos o separados por comas "
            "(p. ej. IVA-001,IVA-002)"
        ),
    ],
    yes: Annotated[
        bool,
        typer.Option("--yes", help=_YES_HELP, hidden=True),
    ] = False,
    cwd: Annotated[
        Path,
        typer.Option(
            "--cwd",
            help="Directorio de trabajo del proyecto",
            hidden=True,
        ),
    ] = DEFAULT_CWD,
) -> None:
    """Registra en verde escenarios que el código ya cumple y cuyo test ya está en HEAD.

    Ejecuta la aceptación en el entorno de verificación: registra sin preguntar lo que prueba el
    impostor de la interfaz, y el resto como afirmación tuya, tras explicarlo y pedir
    confirmación. Sin test, o con uno que falla o no comprueba el resultado, no registra nada.
    Para adoptar Lictor en un proyecto con código, lanza `lictor run`: su driver escribe los
    tests y, si Lictor no puede probar alguno, te pregunta al final.
    """

    def _execute() -> int:
        resolved_cwd = cwd.resolve()
        lictor_dir = resolved_cwd / ".lictor"
        # It moves the branch, which a run in progress has anchored.
        with exclusive_run(resolved_cwd, "lictor register"):
            runtime = bootstrap_runtime(resolved_cwd)
            with writing_checkpoints(lictor_dir / "checkpoints.sqlite") as saver:
                graph = create_graph(runtime.graph_context, checkpointer=saver)
                resumable = _resumable_run(graph, lictor_dir / "current_run")
            if resumable is not None:
                typer.echo(
                    "Error: hay una ejecución a medias y registrar movería la rama que ancló. "
                    "Termínala con `lictor run` o empieza otra con `lictor run --new`.",
                    err=True,
                )
                return int(ExitCode.PRECONDITION)
            # Before the plan: the probe leaves its evidence under this run's own directory.
            run_id = f"{REGISTER_RUN_PREFIX}{runtime.clock.generate_run_id()}"
            plan = runtime.register_scenarios.plan(scenarios, run_id)
            if plan.problems:
                for problem in plan.problems:
                    typer.echo(f"✗ {problem.message}", err=True)
                typer.echo("No se ha registrado nada.", err=True)
                return precondition_exit_code(plan.problems)
            # Once, from HEAD before what is proved moves it (P3 of 0.38.2).
            head = runtime.vcs.get_head_sha()
            delegated = delegation(head, at_start=runtime.unattended_at(head))
            return _register_planned(runtime.register_scenarios, plan, yes=yes, delegated=delegated)

    _safe_run(_execute)


def _register_planned(
    registering: RegisterScenarios,
    plan: RegistrationPlan,
    *,
    yes: bool,
    delegated: Delegation,
) -> int:
    """Register what the interface proved, said before asking; then what is asserted at a
    terminal (0.38.1), or without one where HEAD's commit allowed it before anything moved
    (0.38.2).

    What is proved stays registered whatever the answer: Lictor proved it (0.33.0).
    """
    proved = registering.register_proved(plan)
    if proved is not None:
        typer.echo(
            f"Registrados en {proved[:12]}, probados por la interfaz: {', '.join(plan.proved)}. "
            "No hace falta que los afirmes."
        )
    for note in plan.notes:
        typer.echo(note)
    waiting = plan.probe.having("unproved") if plan.probe else []
    plan, held = _without_terminal_only(plan, waiting, yes=yes, delegated=delegated)
    for sid in held:
        typer.echo(terminal_only_text(sid, "register"), err=True)
    left = int(ExitCode.PRECONDITION) if held else 0
    return _register_asserted(registering, plan, yes=yes, delegated=delegated) or left


def _register_asserted(
    registering: RegisterScenarios, plan: RegistrationPlan, *, yes: bool, delegated: Delegation
) -> int:
    """Ask for what is left to assert, and register it; nothing to ask is nothing to do."""
    if not plan.unproved:
        return 0
    for statement in plan.statements():
        typer.echo(f"- {statement}")
    via = _answer(yes=yes, delegated=delegated)
    if via is None:
        typer.echo(f"No se ha afirmado nada: {', '.join(plan.unproved)}.", err=True)
        return int(ExitCode.PRECONDITION)
    sha = registering.execute(plan, via)
    told = f"Afirmados en {(sha or '')[:12]}: {', '.join(plan.unproved)}. El informe los mostrará "
    if via == "unattended":
        typer.echo(
            f"{told}como afirmados sin terminal, con tu identidad de git; lo permite "
            f"`lictor.json` del commit `{delegated.sha[:12]}`."
        )
        return 0
    typer.echo(f"{told}como afirmados en un terminal, con tu identidad de git.")
    return 0


@app.command()
def retire(
    name: Annotated[
        str,
        typer.Argument(help="Nombre de la ejecución: la de la rama lictor/<nombre>"),
    ],
    delete_branch: Annotated[
        bool,
        typer.Option(
            "--delete-branch",
            help="Borrar también la rama, solo si ya está integrada (git branch -d)",
        ),
    ] = False,
    abandon: Annotated[
        bool,
        typer.Option(
            "--abandon",
            help="Retirarla aunque no haya terminado, guardando su evidencia",
        ),
    ] = False,
    cwd: Annotated[
        Path,
        typer.Option(
            "--cwd",
            help="Directorio de trabajo del proyecto",
            hidden=True,
        ),
    ] = DEFAULT_CWD,
) -> None:
    """Retira el worktree de una ejecución, después de integrar su rama.

    Nunca borra la rama sin que lo pidas, y se niega si el worktree tiene cambios sin confirmar o
    una ejecución sin terminar, salvo que la abandones con --abandon.
    """

    def _execute() -> int:
        main_root = cwd.resolve()
        found = _indexed_run(main_root, name)
        if isinstance(found, int):
            return found
        with exclusive_run(main_root, "lictor retire"):
            refused = _remove_run_worktree(found, name, main_root, abandon=abandon)
            if refused is not None:
                return refused
            remove_from_run_index(main_root, found.branch)
        return _retire_branch(main_root, found.branch, delete=delete_branch)

    _safe_run(_execute)


def _remove_run_worktree(
    run: RunEntry, name: str, main_root: Path, *, abandon: bool = False, quiet: bool = False
) -> int | None:
    """Take the worktree away, holding it, unless something in it could still be lost.

    Its journal, report and evidence go to the checkout first: without them a retired run left
    nothing to measure or explain (F56). If they can't be copied, nothing is removed. Before the
    first removal the index records that the run is being retired, so whatever a failure leaves,
    the next `retire` knows it found the tree clean and finishes the job (G8 of 0.23.2).
    A run that hasn't finished is retired only when abandoned; otherwise `retire` says whether
    it can go on, as `run` would decide it, and never sends to a resume that would be refused.
    `quiet` is for `run`, whose stdout is its result: it tells what it did in a line of its own.
    """
    worktree = Path(run.worktree)
    repository = checkout_repository(main_root)
    if not worktree.is_dir():
        _forget_in_git(repository, worktree)
        if not quiet:
            _tell_evidence_of_gone(run, name, main_root)
        return None
    with exclusive_run(worktree, "lictor retire"):
        facts = run_facts(main_root, run, probe_lock=False)
        match run_standing(facts):
            case "goes_on" if not abandon:
                verdict = resumption.resumption(run, facts)
                typer.echo(
                    f"Error: {retire_refusal(verdict, name=name, branch=run.branch)}", err=True
                )
                return int(ExitCode.PRECONDITION)
            case "unlinked":
                typer.echo(
                    f"Error: {unlinked_note(run.branch, run.worktree, str(main_root))}", err=True
                )
                return int(ExitCode.PRECONDITION)
            case _ if facts.link == "linked":
                refused = _retire_linked(
                    run, name, main_root, archive=not run.retiring, quiet=quiet
                )
            case _:
                refused = _retire_forgotten(run, name, main_root, facts)
    if refused is not None:
        return refused
    if not quiet:
        typer.echo(f"Worktree retirado: {worktree}")
    return None


def _tell_evidence_of_gone(run: RunEntry, name: str, main_root: Path) -> None:
    """Say where the evidence of a run whose worktree is already gone is, or that it was lost."""
    kept = aside_dir(main_root, RETIRED_DIR) / retired_name(name, run.run_id)
    recover_aside(kept)
    if kept.is_dir():
        shown = relative_to_project(kept, main_root)
        typer.echo(f"El worktree ya no existía; su evidencia está en {shown}.")
        return
    typer.echo(
        f"⚠ El worktree de {run.branch} ya no existía, y su evidencia no se había copiado al "
        "checkout: su evidencia se ha perdido. Retira un run antes de borrar su rama.",
        err=True,
    )


def _retire_linked(
    run: RunEntry, name: str, main_root: Path, *, archive: bool, quiet: bool = False
) -> int | None:
    """Retire a worktree git still has: clean tree, evidence kept, the mark, then git removes it."""
    worktree = Path(run.worktree)
    changed = checkout_repository(worktree).status()
    if changed:
        typer.echo(
            f"Error: el worktree {worktree} tiene cambios sin confirmar: "
            f"{', '.join(changed)}. No se ha tocado nada: confírmalos o descártalos allí y "
            "vuelve a lanzar.",
            err=True,
        )
        return int(ExitCode.PRECONDITION)
    if archive:
        refused = _archive(run, name, main_root, quiet=quiet)
        if refused is not None:
            return refused
    mark_retiring(main_root, run.branch)
    try:
        # What a tool left read-only there (Go's module cache) git can't remove (G7).
        remove_tree(worktree / ".lictor" / VERIFY_ENV_DIR)
        remove_tree(worktree / ".lictor" / DOCTOR_ENV_DIR)
        checkout_repository(main_root).remove_worktree(worktree)
    except (CandidateError, CleanupError) as err:
        typer.echo(
            f"Error: {str(err).rstrip('.')}. El retiro quedó a medias: resuelve lo que se dice y "
            "vuelve a lanzar "
            f"`lictor retire {name}`, que lo termina.",
            err=True,
        )
        return int(ExitCode.ENVIRONMENT_UNAVAILABLE)
    return None


def _retire_forgotten(
    run: RunEntry, name: str, main_root: Path, facts: WorktreeFacts
) -> int | None:
    """Finish a worktree git no longer has, after checking that nothing in it is the person's.

    Marked, `retire` had found its tree clean, so what the branch has is what git was removing;
    unmarked (a removal Lictor didn't leave halfway) only `.lictor/` and a `.git` file are its own.
    """
    worktree = Path(run.worktree)
    repository = checkout_repository(main_root)
    tracked: set[str] | None = None
    if run.retiring and repository.branch_exists(run.branch):
        tracked = {entry.path for entry in repository.tree_entries(f"refs/heads/{run.branch}")}
    foreign = foreign_leftovers(tree_entries_on_disk(worktree), tracked)
    if foreign:
        typer.echo(
            f"Error: {leftovers_problem(str(worktree), foreign, _leftovers_known(run, tracked))}",
            err=True,
        )
        return int(ExitCode.PRECONDITION)
    if not run.retiring:
        refused = _archive(run, name, main_root)
        if refused is not None:
            return refused
        if facts.checkpoint == "open":
            typer.echo(
                f"Aviso: la ejecución de la rama {run.branch} no había terminado, y ya no se puede "
                "reanudar: git no tiene su worktree. Su bitácora y su evidencia se guardan.",
                err=True,
            )
        mark_retiring(main_root, run.branch)
    try:
        remove_tree(worktree)
    except CleanupError as err:
        typer.echo(f"Error: {err}", err=True)
        return int(ExitCode.ENVIRONMENT_UNAVAILABLE)
    _forget_in_git(repository, worktree)
    return None


def _leftovers_known(run: RunEntry, tracked: set[str] | None) -> LeftoversKnown:
    """What Lictor knows of what is left: the branch's paths, a mark without its branch, or none."""
    if tracked is not None:
        return "branch"
    return "no_branch" if run.retiring else "unmarked"


def _archive(run: RunEntry, name: str, main_root: Path, *, quiet: bool = False) -> int | None:
    """Keep the run's evidence in the checkout, or refuse with 40 having removed nothing.

    It replaces the copy each exit of the run left: what came after it (a resume inside the
    worktree, `register`, `report`) is in the worktree only (Fable's I2 of the PR).
    """
    try:
        kept = archive_run_evidence(
            Path(run.worktree),
            main_root,
            retired_name(name, run.run_id),
            retired_runs_kept(main_root),
            replace=True,
        )
    except OSError as exc:
        typer.echo(
            f"Error: no se ha podido guardar la evidencia del run en .lictor/{RETIRED_DIR}/ "
            f"({exc}). No se ha tocado nada: libera espacio o corrige los permisos y vuelve a "
            "lanzar.",
            err=True,
        )
        return int(ExitCode.ENVIRONMENT_UNAVAILABLE)
    if kept is not None and not quiet:
        typer.echo(f"Evidencia guardada en {kept.relative_to(main_root)}/")
    return None


def _forget_in_git(repository: Worktrees, worktree: Path) -> None:
    """Drop git's entry for a worktree whose directory is gone, and only that one.

    `git worktree remove` with the directory absent removes just its entry; `prune` would take
    every entry whose directory isn't there, a person's unmounted disk included. `git branch -d`
    refuses a branch a worktree of git's still has.
    """
    if not worktree.exists() and repository.link_of(worktree) != "orphan":
        repository.remove_worktree(worktree)


def _retire_branch(main_root: Path, branch: str, *, delete: bool) -> int:
    """Delete the branch only when asked, and only if git sees it integrated."""
    asked = delete or (
        sys.stdin.isatty() and typer.confirm(f"¿Borro también la rama {branch}?", default=False)
    )
    if not asked:
        typer.echo(f"La rama {branch} se queda. Cuando ya no la quieras: `git branch -d {branch}`.")
        return 0
    try:
        checkout_repository(main_root).delete_branch(branch)
    except CandidateError as err:
        typer.echo(
            f"Error: {err}. Intégrala primero y bórrala con `git branch -d {branch}`.", err=True
        )
        return int(ExitCode.PRECONDITION)
    typer.echo(f"Rama {branch} borrada.")
    return 0


def _indexed_run(main_root: Path, name: str) -> RunEntry | int:
    """Find, in the index of the person's checkout, the run `--branch <name>` names."""
    if checkout_repository(main_root).is_linked_worktree():
        typer.echo(
            "Error: esto es un worktree enlazado. Lánzalo desde el checkout principal, donde "
            "está el índice de las ejecuciones.",
            err=True,
        )
        return int(ExitCode.PRECONDITION)
    problem = branch_name_problem(name)
    if problem is not None:
        typer.echo(f"Error: {problem}", err=True)
        return int(ExitCode.PRECONDITION)
    branch = run_branch(name, "")
    runs = read_run_index(main_root)
    for run in runs:
        if run.branch == branch:
            return run
    known = ", ".join(run.branch for run in runs) or "ninguna"
    typer.echo(
        f"Error: este checkout no ha lanzado ninguna ejecución en la rama {branch}. "
        f"Las que tiene: {known}.",
        err=True,
    )
    return int(ExitCode.PRECONDITION)


@app.command()
def status(
    as_json: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Mostrar estado en formato JSON",
        ),
    ] = False,
    branch: Annotated[
        str | None,
        typer.Option(
            "--branch",
            help="La ejecución de la rama lictor/<nombre>, lanzada desde este checkout",
        ),
    ] = None,
    cwd: Annotated[
        Path,
        typer.Option(
            "--cwd",
            help="Directorio de trabajo del proyecto",
            hidden=True,
        ),
    ] = DEFAULT_CWD,
) -> None:
    """Muestra el estado de las ejecuciones a partir del checkpoint y la bitácora.

    Desde tu checkout, el de cada ejecución que lanzaste, con su rama; con --branch, solo esa.
    """

    def _execute() -> int:
        resolved_cwd = cwd.resolve()
        if branch is not None:
            found = _indexed_run(resolved_cwd, branch)
            if isinstance(found, int):
                return found
            _show_indexed_runs(resolved_cwd, [found], as_json=as_json)
            return 0
        runs = _indexed_runs(resolved_cwd)
        if runs:
            _show_indexed_runs(resolved_cwd, runs, as_json=as_json)
            return 0
        current_run_file = resolved_cwd / ".lictor" / "current_run"
        if not current_run_file.is_file():
            typer.echo("No hay ninguna ejecución registrada en el proyecto.")
            return 0

        run_id = current_run_file.read_text(encoding="utf-8").strip()
        view, people = _status_view(resolved_cwd, run_id, name=_run_name(resolved_cwd))
        if as_json:
            typer.echo(json.dumps(_status_payload(view, people), indent=2))
        else:
            for line in describe_status(view):
                typer.echo(line)
        return 0

    _safe_run(_execute)


def _indexed_runs(project_root: Path) -> list[RunEntry]:
    """The runs a main checkout started whose worktree is still there; none inside a worktree."""
    if checkout_repository(project_root).is_linked_worktree():
        return []
    return [
        run for run in read_run_index(project_root) if Path(run.worktree).is_dir() or run.retiring
    ]


def _show_indexed_runs(main_root: Path, runs: list[RunEntry], *, as_json: bool) -> None:
    """Tell each run by its branch, the way `lictor run --branch` names it.

    One that can't go on is told by where it stands, without reading its configuration: a broken
    one made the whole listing fail (G8 of 0.23.2).
    """
    payloads: list[dict[str, Any]] = []
    for number, run in enumerate(runs):
        facts = run_facts(main_root, run, probe_lock=True)
        note = _standing_note(main_root, run, facts)
        if note is not None:
            if as_json:
                payloads.append(
                    {
                        "branch": run.branch,
                        "worktree": run.worktree,
                        "standing": run_standing(facts),
                        "reason": note,
                    }
                )
                continue
            if number:
                typer.echo("")
            typer.echo(f"Rama {run.branch} · {run.worktree}")
            typer.echo(note[0].upper() + note[1:])
            continue
        verdict = resumption.resumption(run, facts) if run_standing(facts) == "goes_on" else None
        name = run.branch.removeprefix(RUN_BRANCH_PREFIX)
        view, people = _status_view(Path(run.worktree), run.run_id, verdict, name)
        if as_json:
            payloads.append(
                {"branch": run.branch, "worktree": run.worktree, **_status_payload(view, people)}
            )
            continue
        if number:
            typer.echo("")
        typer.echo(f"Rama {run.branch} · {run.worktree}")
        for line in describe_status(view):
            typer.echo(line)
    if as_json:
        typer.echo(json.dumps({"runs": payloads}, indent=2))


class _People(NamedTuple):
    """The greens of people, for `status --json`: asserted, with the identity and how the answer
    arrived (0.38.1), and registered by hand."""

    by_hand: tuple[str, ...] = ()
    asserted: tuple[dict[str, str | None], ...] = ()
    # Of the asserted, those answered without a terminal (0.38.2): `status` labels them apart.
    unattended: tuple[str, ...] = ()


def _status_view(
    project_root: Path,
    run_id: str,
    verdict: Resumption | None = None,
    name: str | None = None,
) -> tuple[StatusView, _People]:
    """Fold a run's checkpoint and journal, reading both without writing either.

    Whether an unfinished run can go on is `run`'s decision: a run of the index brings it
    (`resumption`), and one in this checkout is asked to the same guard here.
    """
    runtime = bootstrap_runtime(project_root)
    state_snapshot = resumption.read_only_state(project_root, run_id, runtime)
    state_vals = state_snapshot.values if state_snapshot else {}
    next_nodes = list(state_snapshot.next) if state_snapshot else []
    if verdict is None and next_nodes:
        verdict = (
            Resumption("goes_on", held=True)
            if lock_held(project_root)
            else Resumption(
                "goes_on",
                resume_refusal(runtime, project_root, state_vals, next_nodes[0]),
                awaiting=awaited(next_nodes, state_vals),
            )
        )

    progress = RunProgress()
    for event in runtime.event_log.events(run_id=run_id):
        progress.observe(event)
    asserted, people = _greens_of_people(runtime)
    view = StatusView(
        run_id=run_id,
        next_nodes=next_nodes,
        values=state_vals,
        progress=progress,
        by_hand=frozenset(people.by_hand),
        asserted=asserted,
        unattended=frozenset(people.unattended),
        max_attempts=runtime.config.limits.max_attempts,
        max_driver_attempts=runtime.config.limits.max_driver_attempts,
        resumption=verdict,
        name=name,
    )
    return view, people


def _greens_of_people(runtime: BootstrapResult) -> tuple[frozenset[str], _People]:
    """The greens asserted, with or without their run (0.33.0), and those registered by hand,
    whose commit lacks Lictor-Run. Informative: anyone can write a trailer."""
    records = runtime.spec_history.records()
    asserted = {sid: record for sid, record in records.items() if record.asserted_by}
    by_hand = sorted(
        sid for sid, record in records.items() if not record.by_lictor and sid not in asserted
    )
    told = [
        {"id": sid, "by": record.asserted_by, "via": record.asserted_via}
        for sid, record in sorted(asserted.items())
    ]
    unattended = tuple(
        sid for sid, record in sorted(asserted.items()) if record.asserted_via == "unattended"
    )
    return frozenset(asserted), _People(tuple(by_hand), tuple(told), unattended)


def _status_payload(view: StatusView, people: _People) -> dict[str, Any]:
    """The same as the text, for a program: the checkpoint's fields and the journal's counts."""
    values, progress = view.values, view.progress
    driver, refactor = progress.spend("driver"), progress.refactor_spend()
    return {
        "run_id": view.run_id,
        "next_nodes": list(view.next_nodes),
        "exit_code": values.get("exit_code"),
        "exit_reason": values.get("exit_reason"),
        "current": values.get("current") if view.next_nodes else None,
        "attempt": values.get("attempt", 0),
        "max_attempts": view.max_attempts,
        "driver_attempts": values.get("driver_attempts", 0),
        "max_driver_attempts": view.max_driver_attempts,
        "status": values.get("status", {}),
        # What is still in quarantine: the state keeps the reason of one that left it (S70).
        "reasons": standing_reasons(values.get("status", {}), values.get("reasons", {})),
        "totals": values.get("totals", {}),
        "calls": progress.calls,
        "cost_usd": round(progress.cost_usd, 6),
        "driver": {"calls": driver.calls, "cost_usd": round(driver.cost_usd, 6)},
        "refactor": {
            "calls": refactor.calls,
            "cost_usd": round(refactor.cost_usd, 6),
            "outcomes": dict(progress.refactors),
        },
        # Calls, turns and cost by role, model and effort (aip §6.7).
        "by_role_model": progress.by_model.record(),
        "greens": {
            "implemented": progress.implemented,
            "collateral": progress.collateral,
            "already_met": progress.already_met,
            # Those of `already_met` no impostor proved: a sealed driver's test passed (0.36.0).
            "already_met_sealed": progress.already_met_sealed,
            "reregistered": progress.reregistered,
            "asserted": progress.asserted,
            "previous": progress.previous,
            # What turned each collateral green, or that the code already met it (0.36.0).
            "origins": {sid: origin.record() for sid, origin in progress.origins.items()},
        },
        "registered_by_hand": list(people.by_hand),
        # Each asserted green with git's identity and how it was answered; `via` None before
        # 0.38.1 (`Lictor-Asserted-Via` missing).
        "asserted": list(people.asserted),
        "proof": proof_record(progress.proof) if progress.proof is not None else None,
        # What the run leaves out (0.33.0): held by a person on the driver's sealed conflict
        # (0.32.0), with 11 at the end, or sealed without, for a person to assert.
        "excluded": dict(values.get("excluded") or {}),
        # The person's tests that still wait for a scenario, and why a second run held it.
        "person_tests": person_tests_of(view, values.get("status") or {}),
        # Where the test of each scenario went in (ADR-0029); None without entry points.
        "entry_points": progress.entries.outcomes(),
        "awaiting_decision": _awaiting_payload(view),
        "awaiting_assertion": _awaiting_assertion_payload(view),
        **_resumption_payload(view),
    }


def _awaiting_payload(view: StatusView) -> dict[str, Any] | None:
    """The sealed conflict a paused run waits a decision on, and the commands that give it."""
    values = view.values
    if not awaiting_decision(view.next_nodes, values):
        return None
    sealed = values.get("sealed_conflict")
    pending = pausing_ids(sealed, values.get("status", {}))
    return {
        "conflict": sealed,
        "pending": list(pending),
        "commands": list(decision_commands(view.name, pending)),
    }


def _awaiting_assertion_payload(view: StatusView) -> list[dict[str, str]] | None:
    """The tests a paused run waits a person's assertion on, with why Lictor couldn't prove
    each, rebuilt from its kind (0.33.0)."""
    if not awaiting_assertion(view.next_nodes, view.values):
        return None
    return [
        {"id": test.sid, "test": test.test, "why": why_text(test.kind)}
        for test in waiting_tests(view.values.get("assertion_probe"))
    ]


def _resumption_payload(view: StatusView) -> dict[str, Any]:
    """Whether an unfinished run can go on, and why not: None for one that isn't unfinished."""
    verdict = view.resumption if view.next_nodes else None
    refusal = verdict.refusal if verdict is not None else None
    return {
        "resumable": verdict.resumable if verdict is not None else None,
        "resume_refusal": refusal_text(refusal, view.name) if refusal is not None else None,
    }


@app.command()
def report(
    run_id: Annotated[
        str | None,
        typer.Option(
            "--run",
            help="Identificador de la ejecución (por defecto la actual)",
        ),
    ] = None,
    branch: Annotated[
        str | None,
        typer.Option(
            "--branch",
            help="La ejecución de la rama lictor/<nombre>, lanzada desde este checkout",
        ),
    ] = None,
    cwd: Annotated[
        Path,
        typer.Option(
            "--cwd",
            help="Directorio de trabajo del proyecto",
            hidden=True,
        ),
    ] = DEFAULT_CWD,
) -> None:
    """Regenera el informe de una ejecución y muestra su ruta."""

    def _execute() -> int:
        resolved_cwd = cwd.resolve()
        target_run = run_id
        if branch is not None:
            found = _indexed_run(resolved_cwd, branch)
            if isinstance(found, int):
                return found
            note = _standing_note(
                resolved_cwd, found, run_facts(resolved_cwd, found, probe_lock=True)
            )
            if note is not None:
                kept = aside_dir(resolved_cwd, RETIRED_DIR) / retired_name(branch, found.run_id)
                where = (
                    f" Su evidencia está en {kept.relative_to(resolved_cwd)}/."
                    if kept.is_dir()
                    else ""
                )
                typer.echo(f"Error: {note}{where}", err=True)
                return int(ExitCode.PRECONDITION)
            resolved_cwd, target_run = Path(found.worktree), target_run or found.run_id
        chosen = target_run or _current_run(resolved_cwd)
        if isinstance(chosen, int):
            return chosen

        runtime = bootstrap_runtime(resolved_cwd)
        res = runtime.build_report.execute(
            BuildReportRequest(project_root=resolved_cwd, run_id=chosen)
        )
        typer.echo(f"Informe generado en: {res.report_path}")
        return 0

    _safe_run(_execute)


def _current_run(project_root: Path) -> str | int:
    """The run that works in this directory, or the exit code of not knowing which to report: a
    checkout only starts them, and none is guessed, not even an only one (0.38.3)."""
    current_run_file = project_root / ".lictor" / "current_run"
    current = current_run_file.read_text("utf-8").strip() if current_run_file.is_file() else ""
    if current:
        return current
    runs = _indexed_runs(project_root)
    if runs:
        names = [run.branch.removeprefix(RUN_BRANCH_PREFIX) for run in runs]
        commands = ", ".join(f"`lictor report --branch {name}`" for name in names)
        message = f"desde este checkout hay que decir de qué ejecución: {commands}."
    else:
        message = "no hay ninguna ejecución registrada en el proyecto."
    typer.echo(f"Error: {message}", err=True)
    return int(ExitCode.PRECONDITION)


if __name__ == "__main__":
    app()
