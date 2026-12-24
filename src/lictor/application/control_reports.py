"""Run a control, read what its command left, and ask the domain for its verdict (ADR-0009).

The format picks the reader, and each branch pairs that reader with the verdict of its kind, so
no report can reach the verdict of another format. Running and reading are I/O; deciding is the
domain's. The run and `lictor check` both go through `run_control` and `Readings`.

A control may be read by another (ADR-0008): its command then carries the reader's arguments, and
the reader's report is read as soon as that command ends, under the same conditions as its own.
The reader only gives its verdict at its turn, over what was read then.

A control with the suite's budget (`budget_s`, 0.38.0) that `lictor check` sees above it with the
work closed runs once more, only timed, and fails if both runs were above it (`enforce_budget`).
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import assert_never

from lictor.application.clean_turns import CleanTurns
from lictor.application.ports import ReportReader, ReportReaders, ServiceGate
from lictor.application.run_files import (
    fill_report_paths,
    format_output,
    relative_to_project,
    save_output,
)
from lictor.domain.api import ApiBase, compare_api
from lictor.domain.controls import (
    CommandControl,
    Control,
    ReaderControl,
    ReadStep,
    RunStep,
    Step,
    executed_as,
    lent_by_reader,
)
from lictor.domain.durations import OverBudget
from lictor.domain.errors import InternalLictorError
from lictor.domain.generated import without_generated
from lictor.domain.model import CommandOutput
from lictor.domain.person_tests import PersonTests, WaitRules, judge_person_tests, with_overdue
from lictor.domain.reports import (
    ComplexityReport,
    DuplicationReport,
    JUnitReport,
    ReportOf,
    StructureReport,
)
from lictor.domain.results import (
    CommandEntry,
    CommandOutcome,
    ControlEntry,
    Executed,
    Judged,
    NotExecuted,
    Ran,
    ReaderEntry,
    ReadFact,
    ReadSource,
    Skipped,
    Unjudged,
    reader_outcome,
)
from lictor.domain.rules import plugin_skip_reason
from lictor.domain.services import ServiceDown, service_unavailable
from lictor.domain.verdicts import (
    Execution,
    Failed,
    Passed,
    Verdict,
    VerdictRule,
    api_verdict,
    complexity_verdict,
    coverage_verdict,
    duplication_verdict,
    enforce_budget,
    enforce_max_skipped,
    enforce_min_score,
    exit_code_verdict,
    junit_verdict,
    mutation_verdict,
    over_budget,
    structure_verdict,
)


def read_and_judge(
    readers: ReportReaders,
    rule: VerdictRule,
    report_path: Path,
    output: CommandOutput,
    api_base: ApiBase | None = None,
) -> Judged:
    """What a control's command left, read with the reader of its format, and its verdict.

    An API report is compared with `api_base`, the run's base, when there is one (ADR-0017).
    """
    run = Execution.of(output, rule.timeout_s)
    empty_exit_codes = rule.empty_exit_codes
    match rule.report:
        case "exit-code":
            return Judged(None, exit_code_verdict(format_output(output), run, empty_exit_codes))
        case "junit":
            junit = readers.junit.read(report_path)
            return Judged(junit, junit_verdict(junit, run, empty_exit_codes))
        case "coverage":
            coverage = readers.coverage.read(report_path)
            return Judged(coverage, coverage_verdict(coverage, run, empty_exit_codes))
        case "mutation":
            mutation = readers.mutation.read(report_path)
            return Judged(mutation, mutation_verdict(mutation, run))
        case "complexity" | "lizard" | "duplication" | "structure" | "api":
            return _judge_the_code(readers, rule, report_path, run, api_base)
        case _:
            assert_never(rule.report)


def _judge_the_code(
    readers: ReportReaders,
    rule: VerdictRule,
    report_path: Path,
    run: Execution,
    api_base: ApiBase | None,
) -> Judged:
    """A control that measures the code itself: its complexity, its clones or its public API."""
    if rule.report == "duplication":
        duplication = readers.duplication.read(report_path)
        return Judged(duplication, duplication_verdict(duplication, run))
    if rule.report == "structure":
        structure = readers.structure.read(report_path)
        return Judged(structure, structure_verdict(structure, run))
    if rule.report == "api":
        api = compare_api(readers.api.read(report_path), api_base)
        return Judged(api, api_verdict(api, run))
    if rule.limit is None:  # a CommandControl can't be built so
        raise InternalLictorError("Un control de complejidad sin límite")
    reader = readers.lizard if rule.report == "lizard" else readers.complexity
    complexity = reader.read(report_path)
    return Judged(complexity, complexity_verdict(complexity, run, rule.limit))


@dataclass(frozen=True)
class Judging:
    """What judges what a control left: a reader per format, the base an API report is compared
    with in this verification (ADR-0017), if there is one, and whether it judges the closed work,
    as `lictor check` does: only then does a control's `max_skipped` apply (S33). `waits` says
    what was due where the control ran, to judge the cases that wait for a scenario (ADR-0026);
    without it none is judged."""

    readers: ReportReaders
    api_base: ApiBase | None = None
    closed_work: bool = False
    waits: WaitRules | None = None

    @property
    def budget_decides(self) -> bool:
        """Whether a run above its budget runs again and may fail (0.38.0): only with the work
        closed, and none of the specification's scenarios left without a green (ADR-0026)."""
        return self.closed_work and not (self.waits is not None and self.waits.open_work)


@dataclass(frozen=True)
class ControlEvidence:
    """Where a control leaves its report and its log, and the project they are relative to."""

    report: Path
    log: Path
    project_root: Path


# Runs a command with its timeout; says what it changed of the run's state, if anybody watched.
type Execute = Callable[[Sequence[str], int], tuple[CommandOutput, tuple[str, ...]]]
# Where the control with that id leaves its report and its log.
type EvidenceOf = Callable[[str], ControlEvidence]


@dataclass(frozen=True)
class ControlRun:
    """A control after its turn, with what its command printed, which a failure may need, and,
    in `lictor check`, how it went against its budget if it went above it."""

    entry: ControlEntry
    output: str = ""
    over_budget: OverBudget | None = None


@dataclass
class Readings:
    """What each reader of one verification will find at its turn; a retry starts a new one.

    It is kept from the moment its read control's turn ends: a skipped or unrunnable control
    leaves the same to its reader, one that ran leaves its verdict and the coverage it wrote,
    and one that tampered leaves nothing, because the verification ends there.
    """

    _found: dict[str, ReadSource] = field(default_factory=dict)

    def keep(self, step: RunStep, source: ReadSource) -> None:
        if step.read_by is not None:
            self._found[step.read_by.id] = source

    def turn(self, step: ReadStep) -> ControlRun:
        """A reader's turn: skipped without its plugin, or its verdict over what was kept.

        Its read control always comes before it and has a turn; one that tampered ended the
        verification before this one.
        """
        reader = step.control
        if step.missing is not None:
            return ControlRun(ReaderEntry(reader, Skipped(plugin_skip_reason(step.missing))))
        source = self._found.get(reader.id)
        if source is None:
            msg = f"El lector '{reader.id}' llegó a su turno antes que '{reader.reads}'"
            raise InternalLictorError(msg)
        return ControlRun(ReaderEntry(reader, reader_outcome(reader, source)))


def take_turn(step: Step, readings: Readings, run: Callable[[RunStep], ControlRun]) -> ControlRun:
    """A step's turn, as both the run and `lictor check` take it: `run` does a control's."""
    match step:
        case ReadStep():
            return readings.turn(step)
        case RunStep():
            return run(step)
        case _:
            assert_never(step)


def not_run(step: RunStep, outcome: Skipped | NotExecuted, readings: Readings) -> ControlRun:
    """A control whose turn came and that didn't run: its reader finds the same."""
    readings.keep(step, outcome)
    return ControlRun(CommandEntry(step.control, outcome))


@dataclass(frozen=True)
class Place:
    """Where the commands of a verification run: the services they need, the clone each of them
    starts from, and what each command found of a service that wasn't there."""

    session: ServiceGate
    turns: CleanTurns
    # Why a service each command needed died while it ran, by the command's id.
    died: dict[str, str] = field(default_factory=dict)
    # The service Lictor doesn't start that didn't answer, before or after each command (0.39.0).
    silent: dict[str, ServiceDown] = field(default_factory=dict)

    def before(self, order: str) -> Mapping[str, str] | str:
        """The environment its services give a command, or why it can't run."""
        told = self.session.before(order)
        if not isinstance(told, ServiceDown):
            return told
        self._silence(order, told)
        return service_unavailable(order, told.service, told.reason)

    def after(self, order: str) -> None:
        """The command ended: keep what became of its services meanwhile."""
        down = self.session.after(order)
        if down is not None:
            self.died[order] = down.reason
            self._silence(order, down)

    def _silence(self, order: str, down: ServiceDown) -> None:
        if down.external:
            self.silent[order] = down

    def unjudged(self, failed_at: str | None, controls: Sequence[Control]) -> ServiceDown | None:
        """The service Lictor doesn't start to blame for a command that failed or didn't run: its
        own, or for a reader, that of the control it reads. None if the failure is its own."""
        reads = {c.id: c.reads for c in controls if isinstance(c, ReaderControl)}
        order = failed_at or ""
        return self.silent.get(reads.get(order, order))


def served(step: RunStep, place: Place, readings: Readings) -> Mapping[str, str] | ControlRun:
    """The environment the services of `step`'s control give it; or the control unrun, with
    why, if one of them isn't there (0.38.1)."""
    told = place.before(step.control.id)
    return not_run(step, NotExecuted(told), readings) if isinstance(told, str) else told


def run_control(
    step: RunStep,
    judging: Judging,
    evidence_of: EvidenceOf,
    execute: Execute,
    readings: Readings,
) -> ControlRun:
    """Run a control's effective command, keep its log, then read and judge what it left.

    A command that changed the run's state is not judged: none of its reports is even read.
    Its reader's report is read right then, under the same conditions as its own.
    """
    control = step.control
    evidence = evidence_of(control.id)
    parts = [(part.text, evidence_of(part.owner).report) for part in step.command.parts]
    command = fill_report_paths(parts)
    output, tampered = execute(command, control.timeout_s)
    save_output(evidence.log, command, output)
    ran = Ran(
        tuple(command),
        Execution.of(output, control.timeout_s),
        relative_to_project(evidence.log, evidence.project_root),
    )
    if tampered:
        unjudged: CommandOutcome = Executed(ran, Unjudged(tampered))
        return ControlRun(CommandEntry(control, unjudged), format_output(output))
    readers = judging.readers
    judged = read_and_judge(
        readers, control.verdict_rule, evidence.report, output, judging.api_base
    )
    verdict = enforce_min_score(judged.verdict, judged.score, control.min_score)
    people = _people(judged, judging.waits)
    if people is not None:
        verdict = with_overdue(verdict, people)
    if judging.closed_work:
        waiting = people.waiting_identities if people is not None else frozenset()
        verdict = enforce_max_skipped(verdict, judged.report, control.max_skipped, waiting)
    if step.read_by is not None:
        coverage = readers.coverage.read(evidence_of(step.read_by.id).report)
        # What its reader reads was left by the first run: the second is only timed.
        readings.keep(step, ReadFact(Judged(judged.report, verdict, people), coverage))
    # A control that failed says why itself: time adds nothing to it, with the work open or not.
    passed = isinstance(verdict, Passed)
    over = _above_budget(control, judging, output.duration_ms) if passed else None
    if over is not None and judging.budget_decides:
        verdict, over = _run_again(step, evidence_of, execute, over)
    judgement = Judged(judged.report, verdict, people)
    entry = CommandEntry(control, Executed(ran, judgement))
    return ControlRun(entry, format_output(output), over)


def _above_budget(control: CommandControl, judging: Judging, took_ms: int) -> OverBudget | None:
    """A run above its control's budget, where it is judged (`lictor check`); none in a run."""
    budget = control.budget_s
    if not judging.closed_work or budget is None or not over_budget(took_ms, budget):
        return None
    return OverBudget(control.id, budget, took_ms)


def _run_again(
    step: RunStep, evidence_of: EvidenceOf, execute: Execute, over: OverBudget
) -> tuple[Verdict, OverBudget]:
    """A control that passed above its budget in `lictor check` with the work closed: the same
    command in the same clone once more, timed and never read, failed if both runs were above it.
    Its reports go beside the first run's, which stays the evidence."""
    control = step.control
    parts = [
        (part.text, second_path(evidence_of(part.owner).report)) for part in step.command.parts
    ]
    command = fill_report_paths(parts)
    second, tampered = execute(command, control.timeout_s)
    save_output(second_path(evidence_of(control.id).log), command, second)
    timed = replace(over, second_ms=second.duration_ms)
    if tampered:
        # Never hidden behind a time: what changed the state fails the control.
        return Failed(
            f"La segunda ejecución, por el presupuesto, cambió: {', '.join(tampered)}"
        ), timed
    decided = enforce_budget(Passed(), over.first_ms, second.duration_ms, over.budget_s)
    return decided, replace(timed, failed=isinstance(decided, Failed))


def second_path(path: Path) -> Path:
    """Where a second run leaves what the first left at `path`: `<id>.second.<ext>`."""
    return path.with_name(f"{path.stem}.second{path.suffix}")


def _people(judged: Judged, waits: WaitRules | None) -> PersonTests | None:
    """The cases of a JUnit report that wait for a scenario, judged with what was due."""
    if waits is None or not isinstance(judged.report, JUnitReport):
        return None
    return judge_person_tests(judged.report.cases, waits)


def failure_reason(step: Step, entry: ControlEntry, reason: str) -> str:
    """A failure's reason, with the command it ran when that isn't its `run` (ADR-0008, 4)."""
    if not isinstance(step, RunStep):
        return reason
    note = executed_as(step.command, ran=isinstance(entry.outcome, Executed))
    return f"{note}\n{reason}" if note else reason


def lent_note(step: Step, entry: ControlEntry) -> str | None:
    """The mark of a control that ran with the arguments of a reader of a later moment, if it
    ran at all."""
    if not isinstance(step, RunStep) or not isinstance(entry.outcome, Executed):
        return None
    return lent_by_reader(step.command)


@dataclass(frozen=True)
class _WithoutGenerated[R: (ComplexityReport, DuplicationReport, StructureReport)]:
    """A reader of a measure of the code that leaves out the generated paths (ADR-0024)."""

    reader: ReportReader[R]
    patterns: tuple[str, ...]

    def read(self, path: Path) -> ReportOf[R]:
        return without_generated(self.reader.read(path), self.patterns)


def measuring_without(readers: ReportReaders, generated: Sequence[str]) -> ReportReaders:
    """The readers, with complexity and clones measured as if the generated files weren't there:
    every verification of the run, HEAD's and `lictor check`'s too, sees the same measure."""
    if not generated:
        return readers
    patterns = tuple(generated)
    return replace(
        readers,
        complexity=_WithoutGenerated(readers.complexity, patterns),
        lizard=_WithoutGenerated(readers.lizard, patterns),
        duplication=_WithoutGenerated(readers.duplication, patterns),
        structure=_WithoutGenerated(readers.structure, patterns),
    )
