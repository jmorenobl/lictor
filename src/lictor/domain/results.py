"""What a control and the acceptance end up with, and what the journal keeps of it (ADR-0009).

A result is one of a few variants, each with only what it has: a control that was skipped has a
reason and nothing else, one that ran has what its command left, and one that ran and tampered
with the run's state has no verdict, because nobody gave one. What a verification does with a
result is `consequence`; what the agent reads of a failure is `failure_of`.

The journal keeps a projection of each result (`verify.finished.v2`): the verdict, the score and
how many cases ended how, never the report itself, which is in the evidence with its hash. The
codec lives here, so whoever writes and whoever reads use the same keys.
"""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Final, Literal, assert_never

from lictor.domain.api import break_record, breaks_from_record
from lictor.domain.complexity import over_limit
from lictor.domain.controls import CommandControl, ControlMode, ReaderControl
from lictor.domain.external_service import EXTERNAL_SERVICE, ExternalPause
from lictor.domain.model import Candidate, Score, TestCaseResult
from lictor.domain.person_tests import (
    PersonTests,
    WaitedProof,
    WaitingTest,
    person_tests_record,
)
from lictor.domain.reports import (
    ApiBreak,
    ApiComparison,
    ApiReport,
    ComplexityReport,
    CoverageReport,
    DuplicationReport,
    InvalidReport,
    JUnitReport,
    MissingReport,
    Report,
    ReportOf,
    StructureReport,
)
from lictor.domain.rules import score_from_record
from lictor.domain.services import ServiceUse
from lictor.domain.verdicts import (
    Crashed,
    Execution,
    Failed,
    Passed,
    Reported,
    Verdict,
    coverage_read_verdict,
    enforce_min_score,
    report_cases,
    report_score,
)

VERIFY_FINISHED = "lictor.verify.finished.v2"
# Events whose shape this version no longer reads: a report counts them and leaves them alone.
OLDER_EVENTS = frozenset({"lictor.verify.finished.v1"})


@dataclass(frozen=True)
class Skipped:
    """It wasn't the control's turn: its path isn't there, or its plugin isn't loaded."""

    reason: str


@dataclass(frozen=True)
class NotExecuted:
    """It was its turn and it couldn't run: what it needed was removed by the attempt."""

    reason: str


# How many paths of each kind a command's record names of what it left in the clone (0.38.2).
LEFT_KEPT: Final = 20


@dataclass(frozen=True)
class Leftovers:
    """What a command left in a verification clone that the next one doesn't see (0.38.2).

    `left_behind`: what the commit doesn't have, removed (a directory with its `/`).
    `restored`: versioned files and links it changed or removed, brought back from the commit.
    """

    left_behind: tuple[str, ...] = ()
    restored: tuple[str, ...] = ()

    def merged(self, other: "Leftovers") -> "Leftovers":
        """Both, each path once and in order: a command's second run leaves its own."""
        return Leftovers(
            tuple(sorted({*self.left_behind, *other.left_behind})),
            tuple(sorted({*self.restored, *other.restored})),
        )


def restored_warning(owner: str, restored: Sequence[str]) -> str:
    """The ⚠ of a command that changed versioned files: the only case where starting each
    command from the commit can turn a failure into a pass (C5 of P7-C)."""
    shown = ", ".join(restored[:LEFT_KEPT])
    more = f" y {len(restored) - LEFT_KEPT} más" if len(restored) > LEFT_KEPT else ""
    return (
        f"La orden {owner} cambió ficheros versionados ({shown}{more}): la siguiente no los ve. "
        "Si otro control comprobaba ese cambio, únelos en una orden"
    )


def leftovers_record(left: Leftovers) -> dict[str, object]:
    """What the journal keeps of what a command left: no key when it left nothing."""
    record: dict[str, object] = {}
    for key, paths in (("left_behind", left.left_behind), ("restored", left.restored)):
        if paths:
            record[key] = list(paths[:LEFT_KEPT])
        if len(paths) > LEFT_KEPT:
            record[f"{key}_more"] = len(paths) - LEFT_KEPT
    return record


@dataclass(frozen=True)
class Ran:
    """What a command left: what ran, how it ended, and where its log is."""

    command: tuple[str, ...]
    execution: Execution
    log: str  # relative to the project
    # What it left in the clone that the next command didn't see (0.38.2).
    left: Leftovers = Leftovers()


@dataclass(frozen=True)
class Judged:
    """What the command left was read and judged; its cases and score come from that report."""

    report: Report | None  # None for an exit-code control, which leaves no report
    verdict: Verdict
    # A JUnit report's cases that wait for a scenario, judged with what was due (ADR-0026); None
    # where nothing said what was due.
    people: PersonTests | None = None

    @property
    def cases(self) -> tuple[TestCaseResult, ...]:
        return report_cases(self.report)

    @property
    def score(self) -> Score | None:
        return report_score(self.report)


@dataclass(frozen=True)
class Unjudged:
    """The command changed the run's state: its report wasn't read, and there is no verdict."""

    changes: tuple[str, ...]


@dataclass(frozen=True)
class Executed:
    """The control ran its command."""

    ran: Ran
    judgement: Judged | Unjudged


@dataclass(frozen=True)
class Read:
    """A reader's verdict over the coverage its read control's run left (ADR-0008, point 6).

    It ran nothing, so it has no exit code, duration or log: those are its read control's.
    """

    reads: str
    report: ReportOf[CoverageReport]
    verdict: Verdict

    @property
    def score(self) -> Score | None:
        return report_score(self.report)


type CommandOutcome = Skipped | NotExecuted | Executed
type ReaderOutcome = Skipped | NotExecuted | Read
type Outcome = CommandOutcome | ReaderOutcome


@dataclass(frozen=True)
class CommandEntry:
    """A control that runs a command, and what it ended up with: never a `Read`."""

    control: CommandControl
    outcome: CommandOutcome


@dataclass(frozen=True)
class ReaderEntry:
    """A reader, and what it ended up with: never an `Executed`, because it runs nothing."""

    control: ReaderControl
    outcome: ReaderOutcome


# The mode is the control's, not the result's.
type ControlEntry = CommandEntry | ReaderEntry


@dataclass(frozen=True)
class ReadFact:
    """What a reader reads: the verdict its read control got, and the coverage that run left."""

    judged: "Judged"
    coverage: ReportOf[CoverageReport]


# What a reader finds at its turn. An unjudged read control ended the verification before it.
type ReadSource = Skipped | NotExecuted | ReadFact


def reader_outcome(reader: ReaderControl, source: ReadSource) -> ReaderOutcome:
    """What a reader ends up with, from what its read control ended up with (ADR-0008, point 6).

    A skipped read control skips it with the same reason; one that couldn't run leaves it
    without a run to read. Otherwise it scores whatever report there is, whatever the verdict
    of its read control, and its own `min_score` applies.
    """
    match source:
        case Skipped(reason=reason):
            return Skipped(reason)
        case NotExecuted(reason=reason):
            return NotExecuted(f"{reader.reads} no se ejecutó: {reason}")
        case ReadFact(judged=judged, coverage=coverage):
            verdict = coverage_read_verdict(coverage, ran_no_case=_ran_no_case(judged))
            return Read(
                reader.reads,
                coverage,
                enforce_min_score(verdict, report_score(coverage), reader.min_score),
            )
        case _:
            assert_never(source)


def _ran_no_case(judged: "Judged") -> bool:
    """Whether a JUnit control passed with no case: how it counts a run with no tests."""
    return (
        isinstance(judged.verdict, Passed)
        and isinstance(judged.report, JUnitReport)
        and not judged.report.cases
    )


@dataclass(frozen=True)
class AcceptanceRun:
    """The acceptance, which is no control: no mode, and no `ok` that means the same everywhere.

    In a run its verdict is the scenarios'; in `lictor check`, `acceptance_verdict`.
    """

    ran: Ran
    judgement: Unjudged | Crashed | Reported


# What judged no attempt: an environment that couldn't be built, an acceptance that didn't end, or
# a service Lictor doesn't start that didn't answer.
# A conflict the agent declares is judged by its attempt (F54, S37), so neither decides it.
UNJUDGED_FAILURES: Final[frozenset[str]] = frozenset(
    {"L0-entorno", "suite_caida", EXTERNAL_SERVICE}
)


def judges_conflict(failed_at: str | None) -> bool:
    """Whether an attempt that failed there can judge the conflict its agent declared."""
    return failed_at not in UNJUDGED_FAILURES


@dataclass(frozen=True)
class FixRecord:
    """What Lictor's one fix of an attempt did (S71): the profile's `agent_fix` it ran, and why.

    A fix that was taken (`discarded` None) gave the tree the verification judged whole again;
    one that wasn't leaves the first failure, with the reason. `enough` is False when the fixed
    tree failed again at a control with a fix: there is no second one.
    """

    controls: tuple[str, ...]  # whose `agent_fix` ran, in order
    commands: tuple[str, ...]
    first_failed_at: str  # where the attempt failed before the fix
    first_error_path: str | None
    files: tuple[str, ...] = ()  # what the fix changed
    discarded: str | None = None  # why the fixed tree wasn't taken
    outside: tuple[str, ...] = ()  # what it changed that the attempt hadn't
    enough: bool = True

    @property
    def applied(self) -> bool:
        return self.discarded is None

    def note(self) -> str:
        """What the agent reads besides the error: Lictor's fix is the agent's to know of."""
        named = ", ".join(self.controls)
        if self.discarded is not None:
            return f"Lictor no aplicó el arreglo de {named}: {self.discarded}."
        if not self.enough:
            return (
                f"Lictor aplicó el arreglo de {named} y la verificación vuelve a fallar en un "
                "control que tiene arreglo: el arreglo no basta, y no se aplica dos veces."
            )
        return f"Lictor aplicó el arreglo de {named} y verificó de nuevo el árbol entero."

    def record(self) -> dict[str, object]:
        """What the journal keeps, in `verify.finished` and the green it gave."""
        return {
            "controls": list(self.controls),
            "commands": list(self.commands),
            "files": list(self.files),
            "first_failed_at": self.first_failed_at,
            "first_error_path": self.first_error_path,
            "discarded": self.discarded,
            "outside": list(self.outside),
            "enough": self.enough,
        }


def fix_failed_reason(command: str, returncode: int, *, timed_out: bool = False) -> str:
    """Why a fix whose command didn't end well is not taken."""
    if timed_out:
        return f"`{command}` no acabó en el tiempo de su control"
    return f"`{command}` salió con {returncode}"


FIX_UNCHANGED: Final = "no cambió nada"
# The files go to the journal and the report, where the person reads them; the agent, only this.
FIX_OUTSIDE: Final = "cambió ficheros que el intento no tocó"
FIX_SCOPE_HINT: Final = (
    "su `agent_fix` mira más ficheros que su `run`: acota los dos a los mismos en lictor.json"
)


@dataclass(frozen=True)
class VerifyResult:
    """Aggregated result of all verification steps for an attempt."""

    ok: bool
    failed_at: str | None = None
    condensed_error: str | None = None
    controls: tuple[ControlEntry, ...] = ()
    acceptance: AcceptanceRun | None = None  # None when the verification stopped before it
    scenario_results: dict[str, str] = field(default_factory=dict)
    reverted_files: tuple[str, ...] = field(default_factory=tuple)
    error_path: str | None = None
    candidate: Candidate | None = None
    evidence: dict[str, str] = field(default_factory=dict)
    # Where the verification that decided wrote its reports, relative to the project: the step's
    # directory, or the one of the verification of Lictor's fix inside it (S71).
    reports: str | None = None
    collateral: tuple[str, ...] = ()  # pending scenarios the candidate also turns green
    failure: tuple[str, str] | None = None  # kind and origin of the scenario's failed test
    # The signature of that test's failure once the acceptance judged it (S69): "" if it didn't
    # fail or has none; None if the verification stopped before judging it.
    failure_sign: str | None = None
    # The scenario the sealed driver's report gave several cases, with their names (G1 of 0.23.2).
    ambiguous: tuple[str, tuple[str, ...]] | None = None
    fixed: FixRecord | None = None  # Lictor's one fix of the attempt, if it ran one (S71)
    # What waits for a scenario once this verification passed (ADR-0026): what its blocking
    # controls found, and the rest as before; None when it didn't pass.
    person_waits: tuple[WaitingTest, ...] | None = None
    # The second run before its collaterals turned green, if one ran (ADR-0026, point 3).
    waited: WaitedProof | None = None
    # What each service its commands needed did in this verification (0.38.1); empty without.
    services: tuple[ServiceUse, ...] = ()
    # The pause for a service Lictor doesn't start that didn't answer (0.39.0): nothing was
    # judged, so nothing of this result counts against the attempt.
    external_pause: ExternalPause | None = None

    @property
    def judged(self) -> bool:
        """Whether the attempt was judged: an environment that couldn't be built or an acceptance
        that didn't end proves nothing of it, and so decides nothing of a conflict it declared."""
        crashed = self.acceptance is not None and isinstance(self.acceptance.judgement, Crashed)
        return judges_conflict(self.failed_at) and not crashed

    def outcome(self, control_id: str) -> Outcome | None:
        """What the control with that id ended up with, if the verification reached it."""
        return next((e.outcome for e in self.controls if e.control.id == control_id), None)


@dataclass(frozen=True)
class Proceed:
    """The verification goes on."""


@dataclass(frozen=True)
class Block:
    """The verification fails at this control."""

    reason: str
    cases: tuple[TestCaseResult, ...] = ()


@dataclass(frozen=True)
class StateTampered:
    """The verification ends at `L0-estado`, whatever the control's mode."""

    changes: tuple[str, ...]


type Consequence = Proceed | Block | StateTampered


def passed(outcome: Outcome) -> bool:
    """Whether a result is a pass: skipped, or judged and passed. Unjudged is no pass."""
    match outcome:
        case Skipped():
            return True
        case NotExecuted():
            return False
        case Executed(judgement=judgement):
            return isinstance(judgement, Judged) and isinstance(judgement.verdict, Passed)
        case Read(verdict=verdict):
            return isinstance(verdict, Passed)
        case _:
            assert_never(outcome)


def failure_of(outcome: Outcome, output: str = "") -> Block | None:
    """What the agent reads of a failed result, or None if there was no failure to read.

    The output joins the reason when only it can explain the failure: the command left no report,
    an unreadable one, or a JUnit report with no case. An unjudged result has no failure: its
    reason is `L0-estado`'s. A reader's failure is its reason alone: it printed nothing, and the
    output of the run it read belongs to its read control.
    """
    match outcome:
        case NotExecuted(reason=reason):
            return Block(reason)
        case Read(verdict=verdict):
            return Block(verdict.reason) if isinstance(verdict, Failed) else None
        case Executed(judgement=judgement):
            if not isinstance(judgement, Judged) or not isinstance(judgement.verdict, Failed):
                return None
            reason = judgement.verdict.reason
            if _only_the_output_explains(judgement.report) and output:
                reason = f"{reason}\n{output}"
            return Block(reason, judgement.cases)
        case Skipped():
            return None
        case _:
            assert_never(outcome)


def _only_the_output_explains(report: Report | None) -> bool:
    if isinstance(report, MissingReport | InvalidReport):
        return True
    return isinstance(report, JUnitReport) and not report.cases


def consequence(entry: ControlEntry, output: str = "") -> Consequence:
    """What a verification does with a control's result: go on, fail there, or end at L0-estado.

    A control that tampered ends it whatever its mode: a `measure` control can't let that pass.
    """
    outcome = entry.outcome
    if isinstance(outcome, Executed) and isinstance(outcome.judgement, Unjudged):
        return StateTampered(outcome.judgement.changes)
    failure = failure_of(outcome, output)
    if failure is None or entry.control.mode == "measure":
        return Proceed()
    return failure


def failed_run_mark(reads: str) -> str:
    """What a score read from a run whose own verdict failed carries (ADR-0008, point 8)."""
    return f" (de un {reads} fallido)"


def from_failed_run(read: Read, entries: Sequence[ControlEntry]) -> bool:
    """Whether a reader read a run whose control failed, from both results of one verification.

    It is one fact, kept once: in the read control's result, never copied into the reader's.
    """
    source = next((e.outcome for e in entries if e.control.id == read.reads), None)
    return (
        isinstance(source, Executed)
        and isinstance(source.judgement, Judged)
        and isinstance(source.judgement.verdict, Failed)
    )


def acceptance_cases(acceptance: AcceptanceRun) -> tuple[TestCaseResult, ...]:
    """The cases of an acceptance report that could be trusted; a crashed one gives none."""
    return acceptance.judgement.cases if isinstance(acceptance.judgement, Reported) else ()


def verification_duration(
    controls: Sequence[ControlEntry], acceptance: AcceptanceRun | None
) -> int:
    """How long the commands of a verification took: what ran, and nothing that didn't."""
    durations = [
        entry.outcome.ran.execution.duration_ms
        for entry in controls
        if isinstance(entry.outcome, Executed)
    ]
    if acceptance is not None:
        durations.append(acceptance.ran.execution.duration_ms)
    return sum(durations)


def whole_acceptance_ms(acceptance: AcceptanceRun | None) -> int | None:
    """How long a whole run of the acceptance took, for the agent's prompt (0.38.0), or None
    when there was none or it didn't end: a cut or crashed suite says nothing of its cost."""
    if acceptance is None or isinstance(acceptance.judgement, Crashed):
        return None
    execution = acceptance.ran.execution
    return None if execution.timed_out else execution.duration_ms


# The journal's projection of each result, and how it reads back.

type JudgementKind = Literal["judged", "unjudged"]


@dataclass(frozen=True)
class RecordedSkipped:
    mode: ControlMode
    reason: str


@dataclass(frozen=True)
class RecordedNotExecuted:
    mode: ControlMode
    reason: str


@dataclass(frozen=True)
class RecordedRun:
    """How a recorded command ended, and where its log is."""

    exit_code: int
    duration_ms: int
    timed_out: bool
    output_path: str
    # The suite's budget it ran with (0.38.0), kept so the report needn't read today's config.
    budget_s: int | None = None
    # What it left in the clone (0.38.2), as its record names it, and how many more of each.
    left_behind: tuple[str, ...] = ()
    left_behind_more: int = 0
    restored: tuple[str, ...] = ()
    restored_more: int = 0


@dataclass(frozen=True)
class RecordedComplexity:
    """What the journal keeps of a complexity report: its limit and what is above it."""

    limit: int
    over: int  # functions above the limit
    excess: int
    peak: int


@dataclass(frozen=True)
class RecordedDuplication:
    """What the journal keeps of a duplication report: how much is repeated (ADR-0014)."""

    clones: int
    in_clones: int  # tokens in a clone, every copy counted
    code_tokens: int


@dataclass(frozen=True)
class RecordedApi:
    """What the journal keeps of an API report: how many public names, and against its base
    (ADR-0017) what broke, what the person accepted, or why it couldn't compare."""

    symbols: int
    base: str | None = None
    broken: tuple[ApiBreak, ...] = ()
    accepted: tuple[ApiBreak, ...] = ()
    problem: str | None = None


@dataclass(frozen=True)
class SkippedCase:
    """A case a JUnit report skipped, and the reason it gave, if any."""

    name: str
    reason: str | None = None


# How many skipped cases a control's record names: the count is in `cases` (S33).
SKIPPED_KEPT = 10


@dataclass(frozen=True)
class RecordedJudged:
    passed: bool
    reason: str | None
    score: Score | None
    cases: Mapping[str, int]
    complexity: RecordedComplexity | None = None
    duplication: RecordedDuplication | None = None
    api: RecordedApi | None = None
    # The first skipped cases of a JUnit report; a journal from before 0.27.0 has none (S33).
    skipped: tuple[SkippedCase, ...] = ()
    structure: int | None = None  # the dead modules of a structure report (0.36.0)


@dataclass(frozen=True)
class RecordedUnjudged:
    changes: tuple[str, ...]


@dataclass(frozen=True)
class RecordedExecuted:
    mode: ControlMode
    ran: RecordedRun
    judgement: RecordedJudged | RecordedUnjudged


@dataclass(frozen=True)
class RecordedRead:
    """A reader's verdict, and the control whose run it read: no exit code, duration or log."""

    mode: ControlMode
    reads: str
    passed: bool
    reason: str | None
    score: Score | None


type RecordedControl = RecordedSkipped | RecordedNotExecuted | RecordedExecuted | RecordedRead


@dataclass(frozen=True)
class RecordedAcceptance:
    ran: RecordedRun
    judgement: Literal["unjudged", "crashed", "reported"]
    reason: str | None = None
    changes: tuple[str, ...] = ()
    cases: Mapping[str, int] = field(default_factory=dict)


def _case_counts(cases: Sequence[TestCaseResult]) -> dict[str, int]:
    return dict(Counter(case.status for case in cases))


def _skipped_record(cases: Sequence[TestCaseResult]) -> dict[str, object]:
    skipped = [case for case in cases if case.status == "skipped"][:SKIPPED_KEPT]
    if not skipped:
        return {}
    return {"skipped_cases": [{"name": case.name, "reason": case.message} for case in skipped]}


def _run_record(ran: Ran, budget_s: int | None = None) -> dict[str, object]:
    """How a command ended; its budget only when it has one, so a record without is as before."""
    budget = {} if budget_s is None else {"budget_s": budget_s}
    return {
        "exit_code": ran.execution.exit_code,
        "duration_ms": ran.execution.duration_ms,
        "timed_out": ran.execution.timed_out,
        "output_path": ran.log,
        **budget,
        **leftovers_record(ran.left),
    }


def _budget(entry: ControlEntry) -> int | None:
    """The suite budget of an entry's control: only a command has one."""
    return entry.control.budget_s if isinstance(entry.control, CommandControl) else None


def control_record(entry: ControlEntry) -> dict[str, object]:
    """What the journal keeps of a control's result."""
    mode = entry.control.mode
    match entry.outcome:
        case Skipped(reason=reason):
            return {"outcome": "skipped", "mode": mode, "reason": reason}
        case NotExecuted(reason=reason):
            return {"outcome": "not_executed", "mode": mode, "reason": reason}
        case Executed(ran=ran, judgement=judged):
            record = {"outcome": "executed", "mode": mode, **_run_record(ran, _budget(entry))}
            if isinstance(judged, Unjudged):
                return {**record, "judgement": "unjudged", "changes": list(judged.changes)}
            verdict = judged.verdict
            return {
                **record,
                "judgement": "judged",
                "passed": isinstance(verdict, Passed),
                "reason": verdict.reason if isinstance(verdict, Failed) else None,
                "score": asdict(judged.score) if judged.score else None,
                "cases": _case_counts(judged.cases),
                **_skipped_record(judged.cases),
                **_people_record(judged.people),
                **_complexity_record(entry.control, judged.report),
                **_duplication_record(judged.report),
                **_api_record(judged.report),
                **_structure_record(judged.report),
            }
        case Read(reads=reads, verdict=verdict) as read:
            return {
                "outcome": "read",
                "mode": mode,
                "reads": reads,
                "passed": isinstance(verdict, Passed),
                "reason": verdict.reason if isinstance(verdict, Failed) else None,
                "score": asdict(read.score) if read.score else None,
            }
        case _:
            assert_never(entry.outcome)


def _people_record(people: PersonTests | None) -> dict[str, object]:
    return {} if people is None else {"person_tests": person_tests_record(people)}


def _complexity_record(
    control: CommandControl | ReaderControl, report: Report | None
) -> dict[str, object]:
    if not isinstance(report, ComplexityReport) or not isinstance(control, CommandControl):
        return {}
    if control.limit is None:
        return {}
    over = over_limit(report, control.limit)
    return {
        "complexity": {
            "limit": over.limit,
            "over": len(over.functions),
            "excess": over.excess,
            "peak": over.peak,
        }
    }


def _duplication_record(report: Report | None) -> dict[str, object]:
    if not isinstance(report, DuplicationReport):
        return {}
    return {
        "duplication": {
            "clones": len(report.clones),
            "in_clones": report.in_clones,
            "code_tokens": report.code_tokens,
        }
    }


def _structure_record(report: Report | None) -> dict[str, object]:
    if not isinstance(report, StructureReport):
        return {}
    return {"structure": {"modules": len(report.modules)}}


def _structure_from(raw: object) -> int | None:
    return _int(raw, "modules") if isinstance(raw, dict) else None


def _api_record(report: Report | None) -> dict[str, object]:
    if isinstance(report, ApiReport):
        return {"api": {"symbols": len(report.symbols), "base": None}}
    if not isinstance(report, ApiComparison):
        return {}
    return {
        "api": {
            "symbols": len(report.report.symbols),
            "base": report.base,
            "broken": [break_record(b) for b in report.broken],
            "accepted": [break_record(b) for b in report.accepted],
            "problem": report.problem,
        }
    }


def _api_from(raw: object) -> RecordedApi | None:
    if not isinstance(raw, dict):
        return None
    symbols, base, problem = _int(raw, "symbols"), raw.get("base"), raw.get("problem")
    if symbols is None or not (base is None or isinstance(base, str)):
        return None
    if not (problem is None or isinstance(problem, str)):
        return None
    broken = breaks_from_record(raw.get("broken", []))
    accepted = breaks_from_record(raw.get("accepted", []))
    if broken is None or accepted is None:
        return None
    return RecordedApi(symbols, base, broken, accepted, problem)


def _duplication_from(raw: object) -> RecordedDuplication | None:
    if not isinstance(raw, dict):
        return None
    clones, in_clones = _int(raw, "clones"), _int(raw, "in_clones")
    code_tokens = _int(raw, "code_tokens")
    if clones is None or in_clones is None or code_tokens is None:
        return None
    return RecordedDuplication(clones, in_clones, code_tokens)


def _complexity_from(raw: object) -> RecordedComplexity | None:
    if not isinstance(raw, dict):
        return None
    limit, over = _int(raw, "limit"), _int(raw, "over")
    excess, peak = _int(raw, "excess"), _int(raw, "peak")
    if limit is None or over is None or excess is None or peak is None:
        return None
    return RecordedComplexity(limit, over, excess, peak)


def acceptance_record(
    acceptance: AcceptanceRun | None, budget_s: int | None = None
) -> dict[str, object] | None:
    """What the journal keeps of the acceptance, or None if the verification stopped before it;
    with the suite's budget it ran with, if it has one (0.38.0)."""
    if acceptance is None:
        return None
    record = _run_record(acceptance.ran, budget_s)
    match acceptance.judgement:
        case Unjudged(changes=changes):
            return {**record, "judgement": "unjudged", "changes": list(changes)}
        case Crashed(reason=reason):
            return {**record, "judgement": "crashed", "reason": reason}
        case Reported(cases=cases):
            return {**record, "judgement": "reported", "cases": _case_counts(cases)}
        case _:
            assert_never(acceptance.judgement)


def _mode(raw: Mapping[str, object]) -> ControlMode | None:
    match raw.get("mode"):
        case "block":
            return "block"
        case "measure":
            return "measure"
        case _:
            return None


def _text(raw: Mapping[str, object], key: str) -> str | None:
    value = raw.get(key)
    return value if isinstance(value, str) else None


def _int(raw: Mapping[str, object], key: str) -> int | None:
    value = raw.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _counts(raw: object) -> dict[str, int] | None:
    if not isinstance(raw, dict):
        return None
    counts = {k: v for k, v in raw.items() if isinstance(k, str) and isinstance(v, int)}
    return counts if len(counts) == len(raw) else None


def _ran_from(raw: Mapping[str, object]) -> RecordedRun | None:
    exit_code, duration = _int(raw, "exit_code"), _int(raw, "duration_ms")
    output_path, timed_out = _text(raw, "output_path"), raw.get("timed_out")
    if exit_code is None or duration is None or output_path is None:
        return None
    if not isinstance(timed_out, bool):
        return None
    return RecordedRun(
        exit_code,
        duration,
        timed_out,
        output_path,
        _int(raw, "budget_s"),
        _changes(raw.get("left_behind", [])) or (),
        _int(raw, "left_behind_more") or 0,
        _changes(raw.get("restored", [])) or (),
        _int(raw, "restored_more") or 0,
    )


def _changes(raw: object) -> tuple[str, ...] | None:
    if not isinstance(raw, list) or not all(isinstance(c, str) for c in raw):
        return None
    return tuple(raw)


def control_from_record(raw: object) -> RecordedControl | None:
    """A control's record read back, or None if it doesn't follow the schema of this version."""
    if not isinstance(raw, dict) or (mode := _mode(raw)) is None:
        return None
    match outcome := raw.get("outcome"):
        case "skipped" | "not_executed":
            reason = _text(raw, "reason")
            kind = RecordedSkipped if outcome == "skipped" else RecordedNotExecuted
            return None if reason is None else kind(mode, reason)
        case "executed":
            ran, judgement = _ran_from(raw), _judgement_from(raw)
            return (
                None if ran is None or judgement is None else RecordedExecuted(mode, ran, judgement)
            )
        case "read":
            return _read_from(mode, raw)
        case _:
            return None


def _read_from(mode: ControlMode, raw: Mapping[str, object]) -> RecordedRead | None:
    reads, was_passed = _text(raw, "reads"), raw.get("passed")
    if reads is None or not isinstance(was_passed, bool):
        return None
    score_raw = raw.get("score")
    score = score_from_record(score_raw) if score_raw is not None else None
    if score_raw is not None and score is None:
        return None
    return RecordedRead(mode, reads, was_passed, _text(raw, "reason"), score)


def _judgement_from(raw: Mapping[str, object]) -> RecordedJudged | RecordedUnjudged | None:
    if raw.get("judgement") == "unjudged":
        changes = _changes(raw.get("changes"))
        return RecordedUnjudged(changes) if changes is not None else None
    if raw.get("judgement") != "judged":
        return None
    was_passed, cases = raw.get("passed"), _counts(raw.get("cases"))
    if not isinstance(was_passed, bool) or cases is None:
        return None
    measured = _measured_from(raw)
    if measured is None:
        return None
    skipped = _skipped_from(raw.get("skipped_cases", []))
    if skipped is None:
        return None
    score, complexity, duplication, api, structure = measured
    return RecordedJudged(
        was_passed,
        _text(raw, "reason"),
        score,
        cases,
        complexity,
        duplication,
        api,
        skipped,
        structure,
    )


def _skipped_from(raw: object) -> tuple[SkippedCase, ...] | None:
    """The skipped cases a record names, or None if any is out of its shape."""
    if not isinstance(raw, list):
        return None
    found = [_skipped_case(item) for item in raw]
    return tuple(case for case in found if case is not None) if None not in found else None


def _skipped_case(item: object) -> SkippedCase | None:
    name = item.get("name") if isinstance(item, Mapping) else None
    reason = item.get("reason") if isinstance(item, Mapping) else None
    if isinstance(name, str) and (reason is None or isinstance(reason, str)):
        return SkippedCase(name, reason)
    return None


type _Measured = tuple[
    Score | None,
    RecordedComplexity | None,
    RecordedDuplication | None,
    RecordedApi | None,
    int | None,
]


def _measured_from(raw: Mapping[str, object]) -> _Measured | None:
    """What a judged record keeps of what it measured; None if one is there and unreadable."""
    score_raw = raw.get("score")
    complexity_raw, duplication_raw = raw.get("complexity"), raw.get("duplication")
    api_raw, structure_raw = raw.get("api"), raw.get("structure")
    score = score_from_record(score_raw) if score_raw is not None else None
    complexity = _complexity_from(complexity_raw)
    duplication = _duplication_from(duplication_raw)
    api = _api_from(api_raw)
    structure = _structure_from(structure_raw)
    found = (
        (score_raw, score),
        (complexity_raw, complexity),
        (duplication_raw, duplication),
        (api_raw, api),
        (structure_raw, structure),
    )
    if any((written is None) != (read is None) for written, read in found):
        return None
    return score, complexity, duplication, api, structure


def recorded_from_failed_run(read: RecordedRead, recorded: Mapping[str, RecordedControl]) -> bool:
    """`from_failed_run` over what the journal kept of one verification."""
    source = recorded.get(read.reads)
    return (
        isinstance(source, RecordedExecuted)
        and isinstance(source.judgement, RecordedJudged)
        and not source.judgement.passed
    )


def recorded_controls(raw: object) -> dict[str, RecordedControl]:
    """The controls of a recorded verification, by id; a record that doesn't follow is left out."""
    if not isinstance(raw, dict):
        return {}
    return {
        control_id: recorded
        for control_id, control in raw.items()
        if isinstance(control_id, str) and (recorded := control_from_record(control)) is not None
    }


def acceptance_from_record(raw: object) -> RecordedAcceptance | None:
    """The acceptance's record read back, or None if there is none or it doesn't follow it."""
    if not isinstance(raw, dict):
        return None
    ran = _ran_from(raw)
    if ran is None:
        return None
    match raw.get("judgement"):
        case "unjudged":
            changes = _changes(raw.get("changes"))
            return None if changes is None else RecordedAcceptance(ran, "unjudged", changes=changes)
        case "crashed":
            reason = _text(raw, "reason")
            return RecordedAcceptance(ran, "crashed", reason=reason) if reason else None
        case "reported":
            cases = _counts(raw.get("cases"))
            return RecordedAcceptance(ran, "reported", cases=cases) if cases is not None else None
        case _:
            return None


def recorded_duration(
    controls: Mapping[str, RecordedControl], acceptance: RecordedAcceptance | None
) -> int:
    """How long the commands of a recorded verification took, as `verification_duration` says."""
    durations = [c.ran.duration_ms for c in controls.values() if isinstance(c, RecordedExecuted)]
    if acceptance is not None:
        durations.append(acceptance.ran.duration_ms)
    return sum(durations)


def recorded_failed(recorded: RecordedControl) -> bool:
    """Whether a recorded control's result is a failure: anything but a pass or a skip, a state
    it changed included."""
    match recorded:
        case RecordedSkipped():
            return False
        case RecordedExecuted(judgement=RecordedJudged() as judged):
            return not judged.passed
        case RecordedRead() as read:
            return not read.passed
        case _:
            return True


def nothing_to_measure(entry: ControlEntry) -> bool:
    """Whether a coverage control's report measured nothing: a project with no code yet (S18).

    Its minimum can't be met before there is code, and the first green has to meet it: where
    nothing an agent wrote is judged (HEAD, `check`) and nothing was ever green, it doesn't
    block. In an attempt it still fails.

    A command whose run failed is a failure whatever its report says: tests that fail and measure
    nothing aren't a project without code (Fable's B1 of the PR). A reader ran nothing: the
    tests' own control judges how they ended.
    """
    if isinstance(entry, ReaderEntry):
        report: object = entry.outcome.report if isinstance(entry.outcome, Read) else None
    else:
        report = _measured_if_ended_well(entry)
    return isinstance(report, CoverageReport) and not report.measured


def _measured_if_ended_well(entry: CommandEntry) -> Report | None:
    """The report of a command that finished in time with 0, or with a code that means
    nothing to run; None otherwise."""
    outcome = entry.outcome
    if not isinstance(outcome, Executed) or not isinstance(outcome.judgement, Judged):
        return None
    execution = outcome.ran.execution
    if execution.timed_out or execution.exit_code not in (0, *entry.control.empty_exit_codes):
        return None
    return outcome.judgement.report
