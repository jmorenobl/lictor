"""What a fresh driver's red check saw, scenario by scenario, for the journal and the report.

The red, the stubs' impostors and the interface's report in which kind of Gherkin step each test
failed, and the interface's how many calls each step made and how many it altered. These functions
keep those facts, with what each rule decided of them: C for the stubs (`stub_proof`, ADR-0012)
and the proof of the interface. They decide nothing themselves.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from typing import Final, Literal, TypeGuard, get_args

from lictor.domain.basic_stub_proof import (
    BasicOutcome,
    BasicVerdict,
    VariantFact,
    basic_verdict,
)
from lictor.domain.entry_points import EntryOutcome
from lictor.domain.gherkin_proof import GherkinFacts
from lictor.domain.given_effect import GivenFacts
from lictor.domain.interface_proof import ALTERED_STEPS, InterfaceProof, ProofOutcome, provoked_in
from lictor.domain.model import (
    STEPS,
    InterfaceCount,
    Step,
    StepCounts,
    StepValue,
    TestCaseResult,
    statements_from_text,
    statements_text,
)
from lictor.domain.red_batches import PhaseBatch, batch_record
from lictor.domain.stub_proof import (
    Caught,
    StubOutcome,
    StubProof,
    StubVerdict,
    caught,
    stub_verdict,
)


@dataclass(frozen=True)
class RedMeasure:
    """How a pending scenario's test failed at the red."""

    step: Step | None
    caught: Caught
    # The case's status in the JUnit report, which is all a profile without the classes of each
    # failure can tell (ADR-0020): "failure", "error", "passed", or "" without a case.
    status: str = ""


@dataclass(frozen=True)
class StubMeasure:
    """How a pending scenario's test fared with each constant in place of the stubs, what C made
    of it and, if it went there, what the interface proved of it."""

    by_constant: Mapping[str, Caught]
    outcome: StubOutcome
    interface: ProofOutcome | None = None

    @property
    def verdict(self) -> StubVerdict:
        proof = None if self.interface is None else InterfaceProof(self.interface)
        return stub_verdict(StubProof(self.outcome), proof)


VariantWord = Literal["pasa", "falla", "marca", "no_cuenta"]


@dataclass(frozen=True)
class DeclaredMeasure:
    """How a pending scenario's test fared with each variant of the driver's own constants, and
    what the basic rule made of it (ADR-0021)."""

    by_variant: tuple[VariantWord, ...]
    outcome: BasicOutcome

    @property
    def verdict(self) -> BasicVerdict:
        return basic_verdict(self.outcome)


def variant_word(fact: VariantFact | None) -> VariantWord:
    """One variant's fact, as the journal and the report say it."""
    if fact is None:
        return "no_cuenta"
    if fact.passed:
        return "pasa"
    return "marca" if fact.marked else "falla"


@dataclass(frozen=True)
class InterfaceMeasure:
    """What the impostor of the interface proved of one scenario, and what it saw step by step."""

    outcome: ProofOutcome
    calls: StepCounts  # in the control
    altered: Mapping[str, StepCounts]  # by mode
    failed_step: Mapping[str, Step | None]  # by mode
    # In the control: the calls a library made for the test, never altered, and which libraries
    # it reached the interface through from the When on.
    via: StepCounts = field(default_factory=StepCounts)
    handed: StepCounts = field(default_factory=StepCounts)
    libraries: tuple[str, ...] = ()
    # What the interface alone said, before the scenario's values weighed it (ADR-0016), the
    # modes in which an altered value made the code raise, and what the Gherkin's impostor saw.
    interface: ProofOutcome | None = None
    provoked: tuple[str, ...] = ()
    gherkin: GherkinFacts | None = None


@dataclass(frozen=True)
class Crowded:
    """A run told to judge some tests alone whose report had more (0.36.0): the plugin couldn't
    tell those tests apart, and the whole acceptance ran, as long as a whole run."""

    run: str  # its evidence directory, as `impostor-1-solos`
    told: int  # the tests it was told to run
    ran: int  # the cases its report had


@dataclass(frozen=True)
class DriverMeasures:
    """Every measure of one red check of a fresh driver; None where its impostor didn't run."""

    red: Mapping[str, RedMeasure]
    stubs: Mapping[str, StubMeasure] | None = None
    interface: Mapping[str, InterfaceMeasure] | None = None
    declared: Mapping[str, DeclaredMeasure] | None = None
    given: Mapping[str, GivenFacts] | None = None  # what the Given values reach (S55)
    # The new tests that ended otherwise alone than in the whole acceptance, with the first
    # constant: the other constants ran the whole acceptance for them. None: not compared.
    apart: tuple[str, ...] | None = None
    # The new tests that failed with their red's signature under every constant (S69): a warning
    # at the seal would fire on each of them. None: no constant ran. Recorded, never judged.
    same_as_red: tuple[str, ...] | None = None
    # The runs told to judge tests alone that ran more of them. Empty: each was alone, or none
    # was told to.
    crowded: tuple[Crowded, ...] = ()
    # What each observed test showed of the entry points (ADR-0029). None: nothing observed them,
    # and the record keeps no field.
    entry: Mapping[str, EntryOutcome] | None = None


def lone_catches(stubs: Mapping[str, StubMeasure]) -> dict[str, str]:
    """The tests proved by one constant alone, with its name (S50).

    Only that constant's run made an assertion of a Then fail: the test is proved, but by a single
    assertion's reach, as a negative Then («ninguno contiene…») with a check that the result isn't
    empty. Lose that assertion, or change the doubles, and nothing proves it any more.
    """
    lone: dict[str, str] = {}
    for sid, measure in stubs.items():
        catching = [name for name, how in measure.by_constant.items() if how == "entonces"]
        if measure.outcome == "probado" and len(catching) == 1:
            lone[sid] = catching[0]
    return lone


def red_measures(
    pending: Sequence[str], mapped: Mapping[str, TestCaseResult], driver: Sequence[str]
) -> dict[str, RedMeasure]:
    """How each pending scenario's test failed at the red."""
    return {
        sid: RedMeasure(
            mapped[sid].failed_step if sid in mapped else None,
            caught(mapped.get(sid), driver),
            mapped[sid].status if sid in mapped else "",
        )
        for sid in pending
    }


def stub_measures(
    pending: Sequence[str],
    runs: Sequence[tuple[str, Mapping[str, TestCaseResult]]],
    driver: Sequence[str],
    proofs: Mapping[str, StubProof],
    interface: Mapping[str, InterfaceProof],
) -> dict[str, StubMeasure]:
    """How each pending scenario's test fared with each constant (`runs`: name, results), with
    what C and the interface decided of it."""
    return {
        sid: StubMeasure(
            {name: caught(cases.get(sid), driver) for name, cases in runs},
            proofs[sid].outcome,
            interface[sid].outcome if sid in interface else None,
        )
        for sid in pending
        if sid in proofs
    }


def interface_measures(
    proofs: Mapping[str, InterfaceProof],
    control: Mapping[str, TestCaseResult],
    modes: Mapping[str, Mapping[str, TestCaseResult]],
    unweighed: Mapping[str, InterfaceProof] | None = None,
    gherkin: Mapping[str, GherkinFacts] | None = None,
) -> dict[str, InterfaceMeasure]:
    """What the impostor of the interface proved of each scenario it judged, and what it saw;
    with the Gherkin's, `unweighed` is what the interface alone said."""
    alone, seen = unweighed or {}, gherkin or {}
    measures: dict[str, InterfaceMeasure] = {}
    for sid, proof in proofs.items():
        cases = {mode: run.get(sid) for mode, run in modes.items()}
        own = alone.get(sid)
        measures[sid] = replace(
            _seen_by_the_interface(proof, control.get(sid), cases),
            interface=own.outcome if own is not None else None,
            gherkin=seen.get(sid),
        )
    return measures


def _seen_by_the_interface(
    proof: InterfaceProof,
    case: TestCaseResult | None,
    cases: Mapping[str, TestCaseResult | None],
) -> InterfaceMeasure:
    """What the control (`case`) and each mode's run (`cases`) told of one test."""
    return InterfaceMeasure(
        outcome=proof.outcome,
        calls=_by_step(case, "calls"),
        altered={mode: _by_step(run, "altered") for mode, run in cases.items()},
        failed_step={mode: run.failed_step if run else None for mode, run in cases.items()},
        via=_by_step(case, "via"),
        handed=_by_step(case, "handed"),
        libraries=case.interface_entries(ALTERED_STEPS) if case is not None else (),
        provoked=tuple(
            mode for mode, run in cases.items() if case and provoked_in(mode, run, case)
        ),
    )


def _by_step(case: TestCaseResult | None, count: InterfaceCount) -> StepCounts:
    return case.interface_by_step(count) if case is not None else StepCounts()


# The journal's record: what `measures_record` writes and `measures_from_record` reads back.


def _counts_record(counts: StepCounts) -> dict[str, int]:
    return {
        "given": counts.given,
        "when": counts.when,
        "then": counts.then,
        "outside": counts.outside,
    }


def measures_record(measures: DriverMeasures) -> dict[str, object]:
    """The measures as the journal keeps them."""
    return {
        "red": {
            sid: {"step": m.step, "caught": m.caught, "status": m.status}
            for sid, m in sorted(measures.red.items())
        },
        "stubs": _section(measures.stubs, _stub_record),
        "interface": _section(measures.interface, _interface_record),
        "declared": _section(measures.declared, _declared_record),
        "given": _section(measures.given, _given_record),
        "apart": None if measures.apart is None else list(measures.apart),
        "same_as_red": None if measures.same_as_red is None else list(measures.same_as_red),
        "crowded": crowded_record(measures.crowded),
        **_entry_record(measures.entry),
    }


def _entry_record(entry: Mapping[str, EntryOutcome] | None) -> dict[str, object]:
    if entry is None:
        return {}
    return {"entry": {sid: outcome.record() for sid, outcome in sorted(entry.items())}}


def _section[M](
    measured: Mapping[str, M] | None, record: Callable[[M], dict[str, object]]
) -> dict[str, dict[str, object]] | None:
    """One impostor's measures by scenario, in order; None where it didn't run."""
    if measured is None:
        return None
    return {sid: record(m) for sid, m in sorted(measured.items())}


def _stub_record(m: StubMeasure) -> dict[str, object]:
    return {
        "by_constant": dict(m.by_constant),
        "outcome": m.outcome,
        "interface": m.interface,
        "verdict": m.verdict,
    }


def _declared_record(m: DeclaredMeasure) -> dict[str, object]:
    return {"by_variant": list(m.by_variant), "outcome": m.outcome, "verdict": m.verdict}


def _interface_record(m: InterfaceMeasure) -> dict[str, object]:
    return {
        "outcome": m.outcome,
        "calls": _counts_record(m.calls),
        "altered": {mode: _counts_record(c) for mode, c in m.altered.items()},
        "failed_step": dict(m.failed_step),
        "via": _counts_record(m.via),
        "handed": _counts_record(m.handed),
        "libraries": list(m.libraries),
        "interface": m.interface,
        "provoked": list(m.provoked),
        "gherkin": None if m.gherkin is None else _gherkin_record(m.gherkin),
    }


def _given_record(facts: GivenFacts) -> dict[str, object]:
    return {
        "values": facts.values,
        "unused": [[u.step, u.parameter, u.value] for u in facts.unused],
        "unjudged": facts.unjudged,
    }


def _gherkin_record(facts: GherkinFacts) -> dict[str, object]:
    return {
        "values": facts.values,
        "unread": [[u.step, u.parameter, u.value] for u in facts.unread],
        "unreceived": facts.unreceived,
        "read": list(facts.read),
        "inputs": list(facts.inputs),
        "survived": list(facts.survived),
        "errors": list(facts.errors),
        "place": facts.place,
        "read_at": [statements_text(chain) for chain in facts.read_at],
        "unsettled": list(facts.unsettled),
    }


def measures_from_record(raw: object) -> DriverMeasures | None:
    """Read back what `measures_record` wrote, or None if it doesn't follow its schema."""
    if not isinstance(raw, dict):
        return None
    red = _each(raw.get("red"), _red_from)
    if red is None:
        return None
    try:
        return DriverMeasures(
            red,
            _optional(raw.get("stubs"), _stub_from),
            _optional(raw.get("interface"), _interface_from),
            _optional(raw.get("declared"), _declared_from),
            _optional(raw.get("given"), _given_from),
            crowded=_crowded_from(raw.get("crowded")),
        )
    except _UnreadableSectionError:
        return None


def _crowded_from(raw: object) -> tuple[Crowded, ...]:
    """The runs that weren't alone, as `measures_record` wrote them; none if absent."""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise _UnreadableSectionError
    found: list[Crowded] = []
    for entry in raw:
        run, told, ran = (entry.get(k) if isinstance(entry, dict) else None for k in _CROWDED)
        if not (isinstance(run, str) and isinstance(told, int) and isinstance(ran, int)):
            raise _UnreadableSectionError
        found.append(Crowded(run, told, ran))
    return tuple(found)


_CROWDED: Final = ("run", "told", "ran")
# The probe at the end of a run that ran more than the tests it was told to (0.36.0).
PROBE_CROWDED: Final = "lictor.assertion.crowded.v1"
# The batches of the probe at the end of a run, as `driver.measured` keeps a red check's
# (0.38.2): an interference it saw turns `acceptance.parallel` off, and is told.
PROBE_BATCHES: Final = "lictor.assertion.batches.v1"


def crowded_record(crowded: Sequence[Crowded]) -> list[dict[str, object]]:
    """The runs that weren't alone, as the journal keeps them."""
    return [{"run": c.run, "told": c.told, "ran": c.ran} for c in crowded]


def crowded_from_record(raw: object) -> tuple[Crowded, ...] | None:
    """Read back what `crowded_record` wrote; None if it doesn't follow its schema."""
    try:
        return _crowded_from(raw)
    except _UnreadableSectionError:
        return None


def crowded_text(crowded: Sequence[Crowded]) -> str | None:
    """What the report and the terminal say of the runs that weren't alone, if any (0.36.0)."""
    if not crowded:
        return None
    runs = ", ".join(f"`{c.run}` corrió {c.ran} tests de {c.told}" for c in crowded)
    return f"Ejecuciones que debían juzgar solos los tests nuevos y corrieron más: {runs}."


class _UnreadableSectionError(Exception):
    """A section of the record is there and doesn't follow its schema."""


def _optional[T](
    raw: object, read: Callable[[Mapping[str, object]], T | None]
) -> dict[str, T] | None:
    """A section that may be absent (None); one that is there and doesn't follow raises."""
    if raw is None:
        return None
    read_back = _each(raw, read)
    if read_back is None:
        raise _UnreadableSectionError
    return read_back


def _each[T](raw: object, read: Callable[[Mapping[str, object]], T | None]) -> dict[str, T] | None:
    """Every entry read by `read`, or None if any of them doesn't follow the schema."""
    return _by_key(raw, lambda value: read(value) if isinstance(value, dict) else None)


def _by_key[T](raw: object, read: Callable[[object], T | None]) -> dict[str, T] | None:
    if not isinstance(raw, dict):
        return None
    read_back: dict[str, T] = {}
    for key, value in raw.items():
        entry = read(value)
        if not isinstance(key, str) or entry is None:
            return None
        read_back[key] = entry
    return read_back


_CAUGHT: tuple[Caught, ...] = get_args(Caught)
_PROOF_OUTCOMES: tuple[ProofOutcome, ...] = get_args(ProofOutcome)
_STUB_OUTCOMES: tuple[StubOutcome, ...] = get_args(StubOutcome)


def _one_of[T](value: object, values: tuple[T, ...]) -> T | None:
    """`value` as one of `values`, or None if it is none of them."""
    return next((known for known in values if known == value), None)


def _caught(value: object) -> Caught | None:
    return _one_of(value, _CAUGHT)


def _step(value: object) -> Step | None:
    return _one_of(value, STEPS)


def _red_from(raw: Mapping[str, object]) -> RedMeasure | None:
    found = _caught(raw.get("caught"))
    status = raw.get("status", "")
    if found is None or not isinstance(status, str):
        return None
    return RedMeasure(_step(raw.get("step")), found, status)


def _stub_from(raw: Mapping[str, object]) -> StubMeasure | None:
    by_constant: dict[str, Caught] | None = _by_key(raw.get("by_constant"), _caught)
    outcome = _one_of(raw.get("outcome"), _STUB_OUTCOMES)
    interface = raw.get("interface")
    proof = None if interface is None else _one_of(interface, _PROOF_OUTCOMES)
    if by_constant is None or outcome is None or (interface is not None and proof is None):
        return None
    return StubMeasure(by_constant, outcome, proof)


_VARIANT_WORDS: tuple[VariantWord, ...] = get_args(VariantWord)
_BASIC_OUTCOMES: tuple[BasicOutcome, ...] = get_args(BasicOutcome)


def _declared_from(raw: Mapping[str, object]) -> DeclaredMeasure | None:
    words = raw.get("by_variant")
    outcome = _one_of(raw.get("outcome"), _BASIC_OUTCOMES)
    if not isinstance(words, list) or outcome is None:
        return None
    read = [_one_of(word, _VARIANT_WORDS) for word in words]
    if any(word is None for word in read):
        return None
    return DeclaredMeasure(tuple(w for w in read if w is not None), outcome)


def _counts_from(raw: object) -> StepCounts | None:
    if not isinstance(raw, dict):
        return None
    values = [raw.get(name) for name in ("given", "when", "then", "outside")]
    counts = [v for v in values if isinstance(v, int) and not isinstance(v, bool) and v >= 0]
    return StepCounts(*counts) if len(counts) == len(values) else None


def _interface_from(raw: Mapping[str, object]) -> InterfaceMeasure | None:
    outcome = _one_of(raw.get("outcome"), _PROOF_OUTCOMES)
    calls = _counts_from(raw.get("calls"))
    altered = _by_key(raw.get("altered"), _counts_from)
    steps = _by_key(
        raw.get("failed_step"), lambda v: (_step(v),) if v is None or _step(v) else None
    )
    through = _through_from(raw)
    weighed = _weighed_from(raw)
    if outcome is None or calls is None or altered is None or steps is None or through is None:
        return None
    if weighed is None:
        return None
    failed = {mode: step for mode, (step,) in steps.items()}
    return InterfaceMeasure(outcome, calls, altered, failed, *through, *weighed)


def _weighed_from(
    raw: Mapping[str, object],
) -> tuple[ProofOutcome | None, tuple[str, ...], GherkinFacts | None] | None:
    """What weighed the interface's verdict: its own outcome, the provoked modes, the Gherkin."""
    alone, provoked, gherkin = raw.get("interface"), raw.get("provoked"), raw.get("gherkin")
    outcome = None if alone is None else _one_of(alone, _PROOF_OUTCOMES)
    facts = None if gherkin is None else _gherkin_from(gherkin)
    if (alone is not None and outcome is None) or not _names(provoked):
        return None
    if gherkin is not None and facts is None:
        return None
    return outcome, tuple(provoked), facts


_GHERKIN_COUNTS = ("values", "unreceived")
_GHERKIN_NUMBERS = ("read", "inputs", "survived", "errors")


def _given_from(raw: Mapping[str, object]) -> GivenFacts | None:
    values, unjudged = raw.get("values"), raw.get("unjudged")
    unused = _step_values_from(raw.get("unused"))
    if not (_count(values) and _count(unjudged)) or unused is None:
        return None
    return GivenFacts(values, unused, unjudged)


def _gherkin_from(raw: object) -> GherkinFacts | None:
    if not isinstance(raw, dict):
        return None
    counts = _every(raw, _GHERKIN_COUNTS, _count)
    numbers = _every(raw, _GHERKIN_NUMBERS, _numbers)
    unread, place = _step_values_from(raw.get("unread")), raw.get("place")
    read_at = raw.get("read_at", [])
    unsettled = raw.get("unsettled", [])  # absent before 0.29.0
    if counts is None or numbers is None or unread is None or not isinstance(place, str):
        return None
    if not _numbers(unsettled):
        return None
    if not _names(read_at):
        return None
    values, unreceived = counts
    read, inputs, survived, errors = (tuple(n) for n in numbers)
    chains = tuple(statements_from_text(chain) for chain in read_at)
    return GherkinFacts(
        values, unread, unreceived, read, inputs, survived, errors, place, chains, tuple(unsettled)
    )


def _every[T](
    raw: Mapping[str, object], names: Sequence[str], check: Callable[[object], TypeGuard[T]]
) -> list[T] | None:
    """The fields `names` of `raw`, in order, if each passes `check`; else None."""
    found = [raw.get(name) for name in names]
    passed = [value for value in found if check(value)]
    return passed if len(passed) == len(found) else None


def _step_values_from(raw: object) -> tuple[StepValue, ...] | None:
    if not isinstance(raw, list):
        return None
    if not all(_names(u) and len(u) == len(fields(StepValue)) for u in raw):
        return None
    return tuple(StepValue(*u) for u in raw)


def _count(raw: object) -> TypeGuard[int]:
    return isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0


def _numbers(raw: object) -> TypeGuard[list[int]]:
    return isinstance(raw, list) and all(_count(n) for n in raw)


def _through_from(
    raw: Mapping[str, object],
) -> tuple[StepCounts, StepCounts, tuple[str, ...]] | None:
    """What reached the interface through a library in the control: `via`, `handed`, which."""
    via = _counts_from(raw.get("via"))
    handed = _counts_from(raw.get("handed"))
    libraries = raw.get("libraries")
    if via is None or handed is None or not _names(libraries):
        return None
    return via, handed, tuple(libraries)


def _names(raw: object) -> TypeGuard[list[str]]:
    return isinstance(raw, list) and all(isinstance(name, str) for name in raw)


# The phases of a red check, as `report.md` and the journal name them, in the order they run.
RED_PHASES = ("red", "entry", "stubs", "interface", "gherkin", "controls")


# Where a run that observes the entry points leaves its evidence.
ENTRY_RUN: Final = "entrada-control"
_GHERKIN_RUNS = re.compile("gherkin|dado")


def red_check_phase(run_dir_name: str, step_dir_name: str) -> str:
    """Tell which phase of the red check a run of the acceptance belongs to, by its evidence.

    The red itself writes in its step's own directory; every other run has one inside it:
    `impostor-<n>` for the constants that replace the stubs, `interfaz-<mode>` and
    `stubs-interfaz-<mode>` for the interface's impostor, and the Gherkin's ones (ADR-0016),
    those of the Given values among them (`stubs-dado-<run>`, S55). `entrada-control` observes
    the entry points (ADR-0029), and is the Given values' control too.
    """
    if run_dir_name == step_dir_name:
        return "red"
    if run_dir_name == ENTRY_RUN:
        return "entry"
    if _GHERKIN_RUNS.search(run_dir_name):
        return "gherkin"
    if "interfaz" in run_dir_name:
        return "interface"
    return "stubs"


def last_red_ms(runs: Sequence[tuple[str, int]]) -> int | None:
    """How long the red's own run of the acceptance took, the last one, or None: the whole
    acceptance on the driver, which tells the agent's prompt what one costs (0.38.0)."""
    return next((took for phase, took in reversed(runs) if phase == "red"), None)


def red_check_timing(
    runs: Sequence[tuple[str, int]], duration_ms: int, batches: Sequence[PhaseBatch] = ()
) -> dict[str, object]:
    """Record how long a red check took, whole and by phase, with how many runs each had (F52).

    A phase that ran in a batch (0.38.2) says too how many went at once, the control and the
    repetitions it added, the runs past its cut, whether they interfered, and its clock: the runs
    are those serial would have made, whatever ran beside them. Without a batch, as before.
    """
    counted: dict[str, tuple[int, int]] = {}
    for phase, took in runs:
        times, total = counted.get(phase, (0, 0))
        counted[phase] = (times + 1, total + took)
    batched = batch_record(batches)
    ordered: dict[str, dict[str, object]] = {}
    for phase in RED_PHASES:
        if phase in counted or phase in batched:
            times, total = counted.get(phase, (0, 0))
            ordered[phase] = {"runs": times, "duration_ms": total, **batched.get(phase, {})}
    return {"duration_ms": duration_ms, "phases": ordered}
