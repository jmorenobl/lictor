"""The refactor step after each implemented scenario (ADR-0010): what it may end in, and why.

A refactor changes no behaviour, so what the oracle measured when the scenario turned green must
not go down: no JUnit control may pass fewer cases, and no scored control may leave more untested
than it did (lines and branches not covered, mutants not killed), no complexity control may
leave more above its limit (ADR-0013), and no duplication control more tokens in clones
(ADR-0014). Without that, a refactor could delete the agent's unit
tests and pass: a control that runs no case may pass, and a coverage that only measures doesn't
block. The percentage is no guard: removing covered code lowers it while leaving untested exactly
what was (F61), and that is the simplification a refactor is for.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from lictor.domain.api import break_line, break_record, breaks_from_record
from lictor.domain.complexity import OverLimit, over_limit
from lictor.domain.controls import CommandControl, ReaderControl
from lictor.domain.duplication import Duplication, duplication_of
from lictor.domain.model import AgentSignal, AgentStatus, CoverageScore, Score
from lictor.domain.open_findings import OpenFinding
from lictor.domain.reports import (
    ApiBreak,
    ApiComparison,
    Clone,
    CloneOccurrence,
    ComplexityReport,
    DeadModule,
    DuplicationReport,
    FunctionComplexity,
    JUnitReport,
    StructureReport,
)
from lictor.domain.results import ControlEntry, Executed, Judged, Read
from lictor.domain.rewritten import NOTHING_REWRITTEN, Rewritten
from lictor.domain.structure import Structure, structure_of

RefactorOutcome = Literal["applied", "discarded", "unchanged", "skipped"]
# Why a refactor was never called: the measures of the code found nothing on its green's lines,
# or nothing measures the code (amendment of 0.31.0 of ADR-0010).
SkipReason = Literal["no_findings", "no_measures"]
REFACTOR_REGRESSION: Final[str] = "L0-regresión"
REFACTORED: Final[str] = "lictor.scenario.refactored.v1"
# A call cut short that left nothing: there is no tree to judge, and nothing says it was done.
CUT_SHORT: Final[str] = "La llamada de refactor se cortó sin dejar cambios"
_FINISHED_TURN: Final[frozenset[str]] = frozenset({"ok"})


@dataclass(frozen=True)
class Added:
    """The public names and the modules of them a refactor adds: told, never judged (S42).

    New names aren't a regression: an extraction that removes a clone adds one. Three refactors
    that each add a module of helpers are what the person reviewing wants to see.
    """

    names: tuple[str, ...] = ()
    modules: tuple[str, ...] = ()

    def record(self) -> dict[str, object]:
        """What `scenario.refactored` keeps."""
        return {"names": list(self.names), "modules": list(self.modules)}

    @staticmethod
    def of(value: object) -> "Added":
        """Read back what `record` wrote; a record of 0.27.0, or one that can't be read, adds
        nothing."""
        names = _strings_or_none(value.get("names")) if isinstance(value, Mapping) else None
        modules = _strings_or_none(value.get("modules")) if isinstance(value, Mapping) else None
        if names is None or modules is None:
            return NOTHING_ADDED
        return Added(names, modules)

    def report_lines(self) -> list[str]:
        """What `report.md` says under the refactor: one line for each kind with any."""
        kinds = (("Nombres públicos nuevos", self.names), ("Módulos nuevos", self.modules))
        return [
            f"  - {what}: {', '.join(f'`{n}`' for n in found)}" for what, found in kinds if found
        ]


NOTHING_ADDED: Final = Added()


@dataclass(frozen=True)
class Outside:
    """What the measures found outside a refactor's scope, counted: what it wasn't asked for."""

    functions: int = 0  # above a complexity limit
    clones: int = 0

    def record(self) -> dict[str, int]:
        """What `scenario.refactored` keeps."""
        return {"functions": self.functions, "clones": self.clones}

    @staticmethod
    def of(value: object) -> "Outside":
        """Read back what `record` wrote; a field that can't be read counts nothing."""
        if not isinstance(value, Mapping):
            return NOTHING_OUTSIDE
        functions, clones = value.get("functions"), value.get("clones")
        return Outside(
            functions if isinstance(functions, int) else 0,
            clones if isinstance(clones, int) else 0,
        )

    def text(self) -> str:
        """`N funciones, M clones`, or nothing when both are none."""
        if not self.functions and not self.clones:
            return ""
        functions = f"{self.functions} {'función' if self.functions == 1 else 'funciones'}"
        clones = f"{self.clones} {'clon' if self.clones == 1 else 'clones'}"
        return f"{functions}, {clones}"


NOTHING_OUTSIDE: Final = Outside()

# How a skipped refactor is told, by why: in the report's cell and the progress line.
SKIPPED_TEXT: Final[Mapping[SkipReason, str]] = {
    "no_findings": "sin hallazgos",
    "no_measures": "sin medidas",
}


def skip_reason_of(value: object) -> SkipReason | None:
    """Read back the reason a `scenario.refactored` gives for a skipped refactor."""
    match value:
        case "no_findings" | "no_measures":
            return value
        case _:
            return None


@dataclass(frozen=True)
class RefactorRecord:
    """What came of the refactor of a scenario, as `scenario.refactored` tells it."""

    scenario_id: str
    outcome: RefactorOutcome
    attempt: int
    commit: str | None = None  # the refactor's own commit, when it was applied
    failed_at: str | None = None  # where a discarded one failed
    collateral: tuple[str, ...] = ()  # pending scenarios its tree also turned green
    added: Added = NOTHING_ADDED  # to the public interface (S42)
    # What an applied one rewrote that its scenario didn't write (S63, S43, S88).
    rewritten: Rewritten = NOTHING_REWRITTEN
    skipped: SkipReason | None = None  # why a skipped one was never called
    outside: Outside = NOTHING_OUTSIDE  # what a skipped one wasn't asked for, counted
    # What it was asked and left open, measured on what it left (0.36.0); None: nothing measured.
    open: tuple[OpenFinding, ...] | None = ()
    # The reasons it declared on `LICTOR: OPEN`, by the id it was shown: only a person reads them.
    declared: Mapping[str, str] | None = None
    # Why reading what it left open failed, when it did: told, never swallowed (M3).
    open_error: str | None = None

    def data(self) -> dict[str, object]:
        """The event's data: every field but the scenario, which the event carries apart.

        A skipped refactor adds why, and what the measures found outside its scope.
        """
        skipped = (
            {"skipped": self.skipped, "outside": self.outside.record()}
            if self.skipped is not None
            else {}
        )
        return {
            "outcome": self.outcome,
            "attempt": self.attempt,
            "commit": self.commit,
            "failed_at": self.failed_at,
            "collateral": list(self.collateral),
            "rewritten": self.rewritten.record(),
            "added": self.added.record(),
            "open": None if self.open is None else [f.record() for f in self.open],
            "declared": dict(self.declared or {}),
            **({"open_error": self.open_error} if self.open_error else {}),
            **skipped,
        }


# The trailer of a refactor's commit that names the green it refactored (ADR-0010).
REFACTOR_OF_TRAILER: Final[str] = "Lictor-Refactor-Of"


def refactor_subject(scenario_id: str) -> str:
    """The subject of a refactor commit: Lictor writes it, never the agent."""
    return f"refactor({scenario_id}): mejorar el código sin cambiar el comportamiento"


# What a control leaves undone, by kind: what a score leaves untested, what a complexity report
# leaves above its limit, or what a duplication report leaves repeated. The checkpoint keeps the
# kind, a message its words.
MissKind = Literal["lines", "branches", "mutants", "excess", "peak", "duplicated", "modules"]
_MISS_WORDS: Final[Mapping[MissKind, str]] = {
    "lines": "líneas sin cubrir",
    "branches": "ramas sin cubrir",
    "mutants": "mutantes sin matar",
    "excess": "complejidad por encima del límite, sumada",
    "peak": "complejidad por encima del límite en la peor función",
    "duplicated": "tokens en clones",
    "modules": "módulos muertos",
}

# What a measure of the code names for the refactor's prompt: the functions above a limit, the
# clones (ADR-0013, ADR-0014), or the dead modules (0.36.0).
type Findings = OverLimit | Duplication | Structure


@dataclass(frozen=True)
class Measure:
    """What one control measured: cases that passed, and what it left undone.

    A control that measures the code also keeps what it found, which the refactor's prompt names:
    the functions above a limit (ADR-0013) or the clones (ADR-0014). One of the API keeps what
    breaks against the run's base (ADR-0017): a set, which a refactor may not add to; and every
    public name, by file, which the report compares to say what a refactor adds (S42).
    """

    passed: int | None = None
    misses: tuple[tuple[MissKind, int], ...] | None = None
    findings: Findings | None = None
    breaks: frozenset[ApiBreak] | None = None
    public: frozenset[tuple[str, str]] | None = None  # (file, name)


_TESTED: Final[frozenset[MissKind]] = frozenset({"lines", "branches", "mutants"})


def guards_tests(baseline: Mapping[str, Measure]) -> bool:
    """Tell whether a control of the green counts its tests or what they leave untested.

    Without one `refactor_regressions` compares nothing of the tests, and the refactor's prompt
    mustn't say that fewer of them discards it (ADR-0020).
    """
    return any(
        m.passed is not None or any(kind in _TESTED for kind, _ in m.misses or ())
        for m in baseline.values()
    )


def unit_tests_rule(guarded: bool) -> str:
    """The refactor's rule on the unit tests, as far as the verification guards them."""
    if not guarded:
        return "- Puedes reorganizar los tests unitarios para que sigan al código."
    return (
        "- Puedes reorganizar los tests unitarios para que sigan al código, pero no quites ninguno "
        "que pase\n  ni dejes más código sin probar: un refactor que pase menos tests, o deje más "
        "sin probar que el\n  verde, se descarta. Quitar código que ya estaba probado no cuenta en "
        "contra."
    )


def discards_text(guarded: bool, scope: str = "lo que cambió el escenario") -> str:
    """The end of the sentence on what discards a refactor; `scope` names where it may work."""
    if not guarded:
        return f" o salga de {scope}"
    return (
        f", salga de {scope} o deje más sin probar que el verde; quitar código\n"
        "probado no cuenta en contra"
    )


def complexity_misses(over: OverLimit) -> tuple[tuple[MissKind, int], ...]:
    """What a complexity report leaves above its limit: two counts a refactor may not raise."""
    return (("excess", over.excess), ("peak", over.peak))


def duplication_misses(duplication: Duplication) -> tuple[tuple[MissKind, int], ...]:
    """What a duplication report leaves repeated: one count a refactor may not raise."""
    return (("duplicated", duplication.in_clones),)


def structure_misses(structure: Structure) -> tuple[tuple[MissKind, int], ...]:
    """What a structure report leaves dead: one count a refactor may not raise."""
    return (("modules", len(structure.modules)),)


def score_misses(score: Score) -> tuple[tuple[MissKind, int], ...]:
    """What a score leaves untested: counts, which removing tested code never raises."""
    if isinstance(score, CoverageScore):
        return (
            ("lines", score.num_statements - score.covered_lines),
            ("branches", score.num_branches - score.covered_branches),
        )
    # Skipped mutants were never tried, as in `mutation_score`: only the rest can be left alive.
    return (("mutants", score.total - score.skipped - score.killed),)


def oracle_measures(entries: Sequence[ControlEntry]) -> dict[str, Measure]:
    """What each control of a verification measured, by id, if it measured anything."""
    found: dict[str, Measure] = {}
    for entry in entries:
        measure = _measure_of(entry)
        if measure is not None:
            found[entry.control.id] = measure
    return found


def _measure_of(entry: ControlEntry) -> Measure | None:
    outcome = entry.outcome
    if isinstance(outcome, Read):
        return Measure(misses=score_misses(outcome.score)) if outcome.score is not None else None
    if not isinstance(outcome, Executed) or not isinstance(outcome.judgement, Judged):
        return None
    judged = outcome.judgement
    if isinstance(judged.report, ComplexityReport | DuplicationReport | StructureReport):
        return _code_measure(entry.control, judged.report)
    if isinstance(judged.report, ApiComparison):
        # A base that couldn't be measured compares nothing: there is no set to keep.
        return _api_measure(judged.report) if judged.report.problem is None else None
    return _judged_measure(judged)


def _code_measure(
    control: CommandControl | ReaderControl,
    report: ComplexityReport | DuplicationReport | StructureReport,
) -> Measure | None:
    """What a measure of the code leaves, and what it found: its functions, clones or modules."""
    if isinstance(report, ComplexityReport):
        return _complexity_measure(control, report)
    if isinstance(report, DuplicationReport):
        duplication = duplication_of(report)
        return Measure(misses=duplication_misses(duplication), findings=duplication)
    structure = structure_of(report)
    return Measure(misses=structure_misses(structure), findings=structure)


def _api_measure(comparison: ApiComparison) -> Measure:
    public = frozenset((s.file, s.name) for s in comparison.report.symbols)
    return Measure(breaks=comparison.breaks, public=public)


def _judged_measure(judged: Judged) -> Measure | None:
    """The cases a JUnit report passed and what a score left untested, if either is there."""
    passed = (
        sum(1 for case in judged.cases if case.status == "passed")
        if isinstance(judged.report, JUnitReport)
        else None
    )
    misses = score_misses(judged.score) if judged.score is not None else None
    if passed is None and misses is None:
        return None
    return Measure(passed=passed, misses=misses)


def _complexity_measure(
    control: CommandControl | ReaderControl, report: ComplexityReport
) -> Measure | None:
    """What a complexity report leaves above its control's limit, and which functions."""
    if not isinstance(control, CommandControl) or control.limit is None:
        return None
    over = over_limit(report, control.limit)
    return Measure(misses=complexity_misses(over), findings=over)


def measures_record(measures: Mapping[str, Measure]) -> dict[str, dict[str, object]]:
    """The measures as the checkpoint keeps them."""
    return {
        cid: {
            "passed": m.passed,
            "misses": None if m.misses is None else dict(m.misses),
            **({} if m.findings is None else {"findings": _findings_record(m.findings)}),
            **({} if m.breaks is None else _api_record(m.breaks, m.public)),
        }
        for cid, m in measures.items()
    }


def _api_record(
    breaks: frozenset[ApiBreak], public: frozenset[tuple[str, str]] | None
) -> dict[str, object]:
    ordered = sorted(breaks, key=lambda b: (b.name, b.change, b.param))
    return {
        "api_breaks": [break_record(b) for b in ordered],
        "api_public": [list(name) for name in sorted(public or ())],
    }


def _public_or_none(value: object) -> frozenset[tuple[str, str]] | None:
    if not isinstance(value, list):
        return None
    pairs = [_pair_or_none(item) for item in value]
    return None if None in pairs else frozenset(p for p in pairs if p is not None)


def _pair_or_none(item: object) -> tuple[str, str] | None:
    match item:
        case [str(file), str(name)]:
            return file, name
        case _:
            return None


def _breaks_or_none(value: object) -> frozenset[ApiBreak] | None:
    found = breaks_from_record(value)
    return None if found is None else frozenset(found)


def _findings_record(findings: Findings) -> dict[str, object]:
    if isinstance(findings, Duplication):
        return _duplication_record(findings)
    if isinstance(findings, Structure):
        return {
            "kind": "structure",
            "modules": [[m.file, m.kind, m.by] for m in findings.modules],
        }
    return {
        "kind": "complexity",
        "limit": findings.limit,
        "total": findings.total,
        "functions": [
            {
                "file": f.file,
                "function": f.function,
                "line": f.line,
                "last_line": f.last_line,
                "complexity": f.complexity,
            }
            for f in findings.functions
        ],
    }


def _duplication_record(duplication: Duplication) -> dict[str, object]:
    return {
        "kind": "duplication",
        "min_tokens": duplication.min_tokens,
        "in_clones": duplication.in_clones,
        "clones": [
            [[o.file, o.first_line, o.last_line, o.start, o.end] for o in clone.occurrences]
            for clone in duplication.clones
        ],
    }


def measures_from_record(record: Mapping[str, Mapping[str, object]]) -> dict[str, Measure]:
    """Read back what `measures_record` wrote; a field of another type counts as absent."""
    return {
        cid: Measure(
            passed=_int_or_none(fields.get("passed")),
            misses=_misses_or_none(fields),
            findings=_findings_or_none(fields.get("findings")),
            breaks=_breaks_or_none(fields.get("api_breaks")),
            public=_public_or_none(fields.get("api_public")),
        )
        for cid, fields in record.items()
    }


def _findings_or_none(value: object) -> Findings | None:
    if not isinstance(value, Mapping):
        return None
    if value.get("kind") == "duplication":
        return _duplication_or_none(value)
    if value.get("kind") == "complexity":
        return _over_or_none(value)
    if value.get("kind") == "structure":
        return _structure_or_none(value.get("modules"))
    return None


def _structure_or_none(raw: object) -> Structure | None:
    if not isinstance(raw, list):
        return None
    modules: list[DeadModule] = []
    for item in raw:
        match item:
            case [str(file), "empty", None]:
                modules.append(DeadModule(file, "empty"))
            case [str(file), "shadowed", str(by)]:
                modules.append(DeadModule(file, "shadowed", by))
            case _:
                return None
    return Structure(tuple(modules))


def _duplication_or_none(value: Mapping[str, object]) -> Duplication | None:
    min_tokens, in_clones = (
        _int_or_none(value.get("min_tokens")),
        _int_or_none(value.get("in_clones")),
    )
    raw = value.get("clones")
    if min_tokens is None or in_clones is None or not isinstance(raw, list):
        return None
    clones: list[Clone] = []
    for item in raw:
        occurrences = _occurrences_or_none(item)
        if occurrences is None:
            return None
        clones.append(Clone(occurrences))
    return Duplication(min_tokens, in_clones, tuple(clones))


def _occurrences_or_none(item: object) -> tuple[CloneOccurrence, ...] | None:
    if not isinstance(item, list) or len(item) < _PLACES:
        return None
    found = [_place_or_none(place) for place in item]
    if any(place is None for place in found):
        return None
    return tuple(place for place in found if place is not None)


def _place_or_none(place: object) -> CloneOccurrence | None:
    if not isinstance(place, list) or len(place) != _PLACE_FIELDS:
        return None
    file, *numbers = place
    values = [_int_or_none(n) for n in numbers]
    if not isinstance(file, str) or any(v is None for v in values):
        return None
    first, last, start, end = (v for v in values if v is not None)
    return CloneOccurrence(file, first, last, start, end)


_PLACE_FIELDS: Final[int] = 5  # file, first line, last line, start, end
_PLACES: Final[int] = 2  # a clone has two places at least


def _over_or_none(value: Mapping[str, object]) -> OverLimit | None:
    limit, raw = _int_or_none(value.get("limit")), value.get("functions")
    if limit is None or not isinstance(raw, list):
        return None
    functions: list[FunctionComplexity] = []
    for item in raw:
        if not isinstance(item, Mapping):
            return None
        file, name = item.get("file"), item.get("function")
        line, complexity = _int_or_none(item.get("line")), _int_or_none(item.get("complexity"))
        last = _int_or_none(item.get("last_line"))
        if not isinstance(file, str) or not isinstance(name, str):
            return None
        if line is None or complexity is None or last is None:
            return None
        functions.append(FunctionComplexity(file, name, line, complexity, last))
    return OverLimit(limit, tuple(functions), _int_or_none(value.get("total")))


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _misses_or_none(fields: Mapping[str, object]) -> tuple[tuple[MissKind, int], ...] | None:
    value = fields.get("misses")
    if not isinstance(value, Mapping):
        return None
    found: list[tuple[MissKind, int]] = []
    for kind in _MISS_WORDS:
        count = _int_or_none(value.get(kind))
        if count is not None:
            found.append((kind, count))
    return tuple(found)


def refactor_regressions(baseline: Mapping[str, Measure], now: Mapping[str, Measure]) -> list[str]:
    """Say, for each control, what the refactor measures below the green it started from."""
    found: list[str] = []
    for cid, before in baseline.items():
        after = now.get(cid, Measure())
        if before.passed is not None and (after.passed or 0) < before.passed:
            found.append(
                f"{cid}: pasan {after.passed or 0} casos, y en el verde pasaban {before.passed}"
            )
        if before.misses is not None:
            found.extend(_more_untested(cid, before.misses, after.misses))
        if before.breaks is not None:
            found.extend(_more_broken(cid, before.breaks, after.breaks))
    return found + _more_complex(baseline, now)


# What a refactor may raise the total complexity for: removing repetition or what is above a limit.
_SIMPLER: Final[frozenset[MissKind]] = frozenset({"duplicated", "excess"})


def _more_complex(baseline: Mapping[str, Measure], now: Mapping[str, Measure]) -> list[str]:
    """The complexity controls whose total the refactor raised without removing anything (S42).

    Each helper adds one to the total: three layers of indirection that remove nothing raise it
    and are discarded, an extraction that removes a clone or brings a function under the limit
    doesn't. Function by function nothing is judged: a refactor may move complexity around.
    """
    before, after = _totals(baseline), _totals(now)
    risen = [(cid, after[cid], total) for cid, total in before.items() if after.get(cid, 0) > total]
    if not risen or _removes(baseline, now):
        return []
    return [
        f"{cid}: complejidad total {now_total}, y en el verde {total}: solo puede subir si el "
        "refactor quita código repetido o complejidad por encima del límite"
        for cid, now_total, total in risen
    ]


def _totals(measures: Mapping[str, Measure]) -> dict[str, int]:
    return {
        cid: m.findings.total
        for cid, m in measures.items()
        if isinstance(m.findings, OverLimit) and m.findings.total is not None
    }


def _removes(baseline: Mapping[str, Measure], now: Mapping[str, Measure]) -> bool:
    """Whether the refactor lowered some count of repetition or of excess over a limit."""
    for cid, before in baseline.items():
        after = dict(now.get(cid, Measure()).misses or ())
        if any(
            kind in _SIMPLER and after.get(kind, count) < count
            for kind, count in before.misses or ()
        ):
            return True
    return False


def _more_broken(
    cid: str, before: frozenset[ApiBreak], after: frozenset[ApiBreak] | None
) -> list[str]:
    """What the refactor breaks of the public API that its green didn't (ADR-0017).

    Sets, not a count: a refactor that mends one break and makes another is caught.
    """
    if after is None:
        return [f"{cid}: sin medida, y en el verde la tenía"]
    new = sorted(after - before, key=lambda b: (b.name, b.change, b.param))
    return [f"{cid}: rompe {break_line(b)}, y el verde no" for b in new]


def _more_untested(
    cid: str,
    before: tuple[tuple[MissKind, int], ...],
    after: tuple[tuple[MissKind, int], ...] | None,
) -> list[str]:
    if after is None:
        return [f"{cid}: sin medida, y en el verde la tenía"]
    now = dict(after)
    found: list[str] = []
    for kind, count in before:
        left = now.get(kind)
        if left is None:
            found.append(f"{cid}: no cuenta {_MISS_WORDS[kind]}, y en el verde sí")
        elif left > count:
            found.append(f"{cid}: {_MISS_WORDS[kind]}: {left}, y en el verde {count}")
    return found


def regression_reason(regressions: Sequence[str]) -> str:
    """The reason of a refactor that measures worse than its green."""
    return "El refactor deja peor que el verde lo que miden los controles:\n" + "\n".join(
        f"- {line}" for line in regressions
    )


def settled_without_verifying(
    signal: AgentSignal, status: AgentStatus, changed: bool
) -> RefactorOutcome | None:
    """What a refactor call ends in before any verification, or None if its tree is verified.

    A call the run state rejected, or whose copy can't be read, is discarded. A call that finished
    its turn and changed nothing had nothing to improve; one cut short that changed nothing is
    discarded. Any other tree is verified: what decides is whether it passes.
    """
    if signal == "rejected":
        return "discarded"
    if changed:
        return None
    return "unchanged" if status in _FINISHED_TURN else "discarded"


def refactor_additions(baseline: Mapping[str, Measure], now: Mapping[str, Measure]) -> Added:
    """The public names the refactor's tree has that its green's didn't, and the files of them
    that held no public name before. Without an interface measured on both sides, nothing."""
    before, after = _public(baseline), _public(now)
    if before is None or after is None:
        return NOTHING_ADDED
    files = {file for file, _ in before}
    return Added(
        tuple(sorted({name for _, name in after - before})),
        tuple(sorted({file for file, _ in after} - files)),
    )


def _public(measures: Mapping[str, Measure]) -> frozenset[tuple[str, str]] | None:
    found = [m.public for m in measures.values() if m.public is not None]
    return frozenset().union(*found) if found else None


def _strings_or_none(value: object) -> tuple[str, ...] | None:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        return None
    return tuple(value)
