"""The impostor of the interface's proof, and the runs of the acceptance it is made of.

The red check uses it to judge a fresh driver's new tests (ADR-0011, ADR-0012, ADR-0016); the
same code, over the IDs it is given, judges what passes at the end of a run. Each run is the whole
acceptance (or `targets` alone) in a clean clone of a revision, inside `IntegritySnapshot`: one
that tampers or leaves the environment changed is told apart (`RunBroken`), for the caller to
reject as it rejects any such run.
"""

import contextlib
import functools
import json
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from lictor.application.batches import RedBatches, run_batch
from lictor.application.integrity import IntegritySnapshot, describe_tampering
from lictor.application.ports import ReportReader, ServiceGate, Vcs
from lictor.application.run_files import (
    fill_report_paths,
    own_tmp_dir,
    save_output,
    unused_path,
    verification_tree,
    write_text,
)
from lictor.application.verification_env import VerificationEnvironment
from lictor.domain.controls import ACCEPTANCE_ID
from lictor.domain.driver_measures import Crowded, red_check_phase
from lictor.domain.entry_points import EntryPoint, told_entries
from lictor.domain.errors import AbandonedError, DriverError
from lictor.domain.external_service import ExternalServiceDownError, unjudged
from lictor.domain.gherkin_proof import GherkinFacts, gherkin_facts, static_facts, to_change
from lictor.domain.interface_proof import (
    ALTERED_STEPS,
    InterfaceImpostor,
    InterfaceProof,
    interface_proofs,
    weighed_proof,
    weighs_the_gherkin,
)
from lictor.domain.model import CommandOutput, ScenarioId, TestCaseResult
from lictor.domain.red_batches import (
    BatchRun,
    Endings,
    PhaseBatch,
    interfered,
    stops_phase,
    suspects,
    with_repeats,
)
from lictor.domain.reports import JUnitReport
from lictor.domain.rules import (
    ACCEPTANCE_ENV,
    Impostors,
    MapLink,
    RedOracle,
    StubConstant,
    impostor_source,
    map_test_cases_to_scenarios,
    stub_lines,
)
from lictor.domain.scenario_tests import map_scenario_tests
from lictor.domain.services import (
    Consumer,
    ServiceDown,
    ServiceUse,
    service_untold,
    services_by_port,
)
from lictor.domain.stub_proof import caught
from lictor.domain.value_runs import ValueGroup, value_groups
from lictor.domain.verdicts import Crashed, Execution, report_cases, trust


@dataclass(frozen=True)
class AcceptanceSetup:
    """How the acceptance runs and how its report is read: what every run of it shares."""

    project_root: Path
    run_id: str
    acceptance_run: str
    acceptance_timeout_s: int = 600
    acceptance_failure_exit_codes: Sequence[int] = (1,)
    scenario_files: Mapping[str, str] = field(default_factory=dict)  # relative to the project
    oracle: RedOracle = field(default_factory=RedOracle)
    link: MapLink = "name"
    impostors: Impostors | None = None
    # The variable that tells the profile's plugins the scenarios a run judges (None: run them all).
    targets_variable: str | None = None
    # Each scenario's test as the red run's report named it, (classname, name): what the plugins
    # select a run's tests by, whatever marks the project leaves (0.36.0). Empty: by the IDs.
    identities: Mapping[str, tuple[str, str]] = field(default_factory=dict)
    # The services the acceptance needs (0.38.1): each run starts them in its own clone.
    acceptance_needs: Sequence[str] = ()


@dataclass(frozen=True)
class RunBroken:
    """A run that tampered with what it can't touch, or left the environment changed."""

    kind: Literal["L0-estado", "L0-entorno"]
    reason: str
    ran: bool = True  # False: the environment had already changed, and nothing ran


@dataclass(frozen=True)
class InterfaceRuns:
    """What the impostor of the interface proved, and what each of its runs reported."""

    proofs: dict[str, InterfaceProof]
    control: Mapping[str, TestCaseResult]  # empty when the run told nothing
    modes: Mapping[str, Mapping[str, TestCaseResult]]
    gherkin: Mapping[str, GherkinFacts] = field(default_factory=dict)  # ADR-0016
    unweighed: Mapping[str, InterfaceProof] = field(default_factory=dict)  # the interface's alone
    # Why each run of the control or a mode that told nothing didn't: it crashed or didn't map.
    untold: tuple[str, ...] = ()


@dataclass(frozen=True)
class ToProve:
    """What the impostor of the interface judges: these tests, over the stubs at a constant or,
    without one, over the code as it is."""

    scenario_ids: Sequence[str]
    stubs_at: StubConstant | None = None
    # Wrap the stubs too, as any function: only to trace what reaches them, never to alter (S55).
    wrap_stubs: bool = False

    def told(self, stubs: Mapping[str, list[int]]) -> list[tuple[str, list[int]]]:
        """The stubs' lines the impostor of the interface leaves unwrapped."""
        return [] if self.wrap_stubs else list(stubs.items())


@dataclass(frozen=True)
class Proving:
    """One proof by the impostors: what is judged, over which revision, which IDs each run maps,
    and where its evidence goes (`interfaz-<modo>`, `gherkin-<modo>-<n>`; `stubs-` before them
    over the stubs)."""

    setup: AcceptanceSetup
    ids: Sequence[str]
    step_dir: Path
    rev: str
    impostor: InterfaceImpostor
    judged: ToProve
    # The project's entry points, which its runs in control observe (ADR-0029): empty, the
    # impostor is told nothing of them.
    entries: Sequence[EntryPoint] = ()

    def evidence(self, impostor: str, run: str) -> Path:
        prefix = impostor if self.judged.stubs_at is None else f"stubs-{impostor}"
        return self.step_dir / f"{prefix}-{run}"

    @property
    def calls(self) -> dict[str, str]:
        """The call that enters each entry point in process, by its id."""
        return {point.id: str(point.enters) for point in self.entries if point.enters is not None}

    def observed(self, mode: str) -> dict[str, object]:
        """What a run is told of the entry points: only in control, since a run that alters
        nothing is the only one that may wrap a library (ADR-0029)."""
        if mode != self.impostor.control or not self.impostor.entries:
            return {}
        told = told_entries(self.entries)
        return {"entries": told} if told else {}


@dataclass(frozen=True)
class Told:
    """What one run of the impostors is told: the interface's mode, whether it traces the
    driver's calls, and what the impostor of the Gherkin does (None: it isn't told)."""

    mode: str
    trace: bool = False
    gherkin: Mapping[str, object] | None = None
    targets: Sequence[str] | None = None  # the tests it runs alone (None: the whole acceptance)


@dataclass(frozen=True)
class Changes:
    """What the runs of one value change: in which modes, and whether it is a Given's (S55)."""

    modes: tuple[str, ...]
    given: bool = False
    # The control that ran before, alone: each second control of a batch ends as it (0.38.2).
    before: Mapping[str, TestCaseResult] | None = None

    def told(self, mode: str, number: int) -> dict[str, object]:
        if self.given:
            return {"mode": mode, "given": True, "given_target": number}
        return {"mode": mode, "target": number}


@dataclass
class ValueRuns:
    """What the runs of the values reported: each number's second control, and each change, by
    mode and number."""

    again: dict[int, Mapping[str, TestCaseResult]] = field(default_factory=dict)
    changed: dict[tuple[str, int], Mapping[str, TestCaseResult]] = field(default_factory=dict)


@dataclass(frozen=True)
class SuiteRun:
    """What one run of the acceptance gave: the command, its output and what it changed.

    `down` is a service it needed that didn't start, and then it never ran and has no output, or
    that died while it ran (0.38.1): either way the run told nothing, whatever it left (D7).
    """

    command: list[str]
    output: CommandOutput | None
    tampered: list[str]
    down: ServiceDown | None = None
    uses: tuple[ServiceUse, ...] = ()
    # The services Lictor started for it, by the port it gave each.
    services: Mapping[int, str] = field(default_factory=dict)

    @property
    def told(self) -> CommandOutput | None:
        """The run's output, if it told anything: none when a service it needed was down."""
        return self.output if self.down is None else None

    @property
    def untold(self) -> str | None:
        """Why the run told nothing because of a service, if that is why."""
        if self.down is None:
            return None
        return service_untold(self.down.service, self.down.reason)


@dataclass(frozen=True)
class Ran:
    """Where one run of the impostors left its report, and how it ended."""

    run_dir: Path
    suite: SuiteRun
    mode: str

    @property
    def output(self) -> CommandOutput:
        if self.suite.output is None:
            raise DriverError("La aceptación no llegó a ejecutarse")
        return self.suite.output


@dataclass(frozen=True)
class RunFacts:
    """What one run left to read once its clone is gone: where it wrote, what it gave, the clone
    it ran in, what it was told, and its own `TMPDIR` with the root it stands for (S69, D6)."""

    run_dir: Path
    suite: SuiteRun
    clone: Path
    env: Mapping[str, str] = field(default_factory=dict)
    moved: tuple[tuple[str, str], ...] = ()
    uses: tuple[ServiceUse, ...] = ()


@dataclass(frozen=True)
class BatchItem[T]:
    """One run of the impostors: where its evidence goes, how its clone is set up (giving what it
    is told), and how what it told is read. Nothing of it touches the use case's state."""

    run_dir: Path
    prepare: Callable[[Path], Mapping[str, str]]
    read: Callable[[RunFacts], T]


def _never[T](_value: T) -> bool:
    return False


@dataclass(frozen=True)
class BatchPlan[T]:
    """How the runs of a phase are read: what stops the phase, each run's endings, and what each
    control is known to end as, by its index. `added` is a control serial never runs, first in
    the batch: compared with a reference that ran alone, never counted (D1, C4)."""

    endings: Callable[[T], Endings | None]
    stops: Callable[[T], bool] = _never
    expected: Mapping[int, Endings] = field(default_factory=dict)
    added: bool = False

    def counted(self, index: int) -> bool:
        return not (self.added and index == 0)


@dataclass(frozen=True)
class _Command:
    """A run of the acceptance to make: its tokens, where its services' logs go, what Lictor
    tells it, and its own `TMPDIR` (None in serial without `parallel`)."""

    args: list[str]
    log_dir: Path
    extra_env: Mapping[str, str] | None = None
    tmp: Path | None = None


@dataclass(frozen=True)
class _Alone:
    """How one run alone goes: what Lictor tells it, its own `TMPDIR`, and whether it counts."""

    extra_env: Mapping[str, str] | None = None
    tmp: Path | None = None
    count: bool = True


@dataclass(frozen=True)
class Executed:
    """One run of the acceptance as its task gives it back: nothing of it touched the use case."""

    command: list[str]
    output: CommandOutput | None
    down: ServiceDown | None
    uses: tuple[ServiceUse, ...]
    services: Mapping[int, str] = field(default_factory=dict)

    @property
    def silenced(self) -> bool:
        """Whether a service Lictor doesn't start kept it from telling anything."""
        return self.down is not None and self.down.external


@dataclass(frozen=True)
class _Done[T]:
    """A run of a batch, read: its place in the batch, what it left and what it told."""

    index: int
    facts: RunFacts
    value: T


class InterfaceCheck:
    """Run the acceptance in clean clones, and prove with the impostor of the interface."""

    def __init__(
        self,
        environment: VerificationEnvironment,
        vcs: Vcs,
        reader: ReportReader[JUnitReport],
        on_run: Callable[[Path, int], None] | None = None,
        batches: RedBatches | None = None,
    ) -> None:
        self.environment = environment
        self.vcs = vcs
        self.reader = reader
        # How many runs of the impostors go at once (0.38.2): one, unless the person said more.
        self.batches = batches or RedBatches()
        # What each batch did; only the main thread adds to it, the caller resets it.
        self.batch_facts: list[PhaseBatch] = []
        # Told of each run of the acceptance, with its report and how long it took.
        self._on_run = on_run
        # The runs told to judge tests alone that ran more of them (0.36.0); the caller resets it.
        self.crowded: list[Crowded] = []
        # What each run's services did (0.38.1); only the main thread adds to it, the caller
        # resets it.
        self.service_uses: list[ServiceUse] = []

    def prove(self, proving: Proving) -> InterfaceRuns | RunBroken:
        """Run the acceptance once per mode of the impostor, each in a clean clone of its revision.

        Each run maps the tests of `proving.ids`. With `stubs_at`, each clone has its stubs at
        that constant, and the impostor is told their lines so that it leaves them unwrapped
        (ADR-0012). The control traces the driver's calls and, with the impostor of the Gherkin,
        numbers what each Then receives: what the interface can't prove is then weighed with the
        scenario's values (ADR-0016).
        """
        impostor, judged, setup = proving.impostor, proving.judged, proving.setup
        runs = self._interface_runs(proving)
        if isinstance(runs, RunBroken):
            return runs
        untold = _untold(runs)
        control_run = runs.pop(impostor.control)
        proofs = interface_proofs(
            judged.scenario_ids, control_run, runs, setup.oracle.driver, proving.calls
        )
        control_cases = {} if isinstance(control_run, str) else control_run
        modes = {mode: {} if isinstance(run, str) else run for mode, run in runs.items()}
        if impostor.gherkin is None or not control_cases:
            return InterfaceRuns(proofs, control_cases, modes, untold=untold)
        facts = self._weigh_the_gherkin(proving, proofs, control_cases)
        if isinstance(facts, RunBroken):
            return facts
        weighed = {
            sid: weighed_proof(proof, facts.get(sid), control_cases.get(sid))
            for sid, proof in proofs.items()
        }
        return InterfaceRuns(weighed, control_cases, modes, facts, proofs, untold)

    def _interface_runs(
        self, proving: Proving
    ) -> dict[str, Mapping[str, TestCaseResult] | str] | RunBroken:
        """The control, which traces and tells the Gherkin's impostor to count, and each mode."""
        impostor = proving.impostor
        modes = (impostor.control, *impostor.modes)
        items = [
            self._interface_item(
                proving,
                proving.evidence("interfaz", mode),
                Told(mode, trace=index == 0, gherkin={"mode": mode} if index == 0 else None),
            )
            for index, mode in enumerate(modes)
        ]
        judged = proving.judged.scenario_ids
        plan: BatchPlan[Mapping[str, TestCaseResult] | str] = BatchPlan(
            endings=functools.partial(_endings, judged, proving.setup.oracle.driver),
            # Each test it judges passes with the interface in control: what a mode is read
            # against (`interface_proof`), and so the control of its batch (D1).
            expected={0: dict.fromkeys(judged, "pasa")},
        )
        ran = self.batch(proving.setup, proving.rev, items, plan)
        if isinstance(ran, RunBroken):
            return ran
        return dict(zip(modes, ran, strict=True))

    def _interface_item(
        self, proving: Proving, run_dir: Path, told: Told
    ) -> BatchItem[Mapping[str, TestCaseResult] | str]:
        def read(facts: RunFacts) -> Mapping[str, TestCaseResult] | str:
            ran = Ran(facts.run_dir, facts.suite, told.mode)
            return self._interface_results(proving.setup, ran, proving.ids)

        return BatchItem(run_dir, functools.partial(self._told_env, proving, told), read)

    def _weigh_the_gherkin(
        self,
        proving: Proving,
        proofs: Mapping[str, InterfaceProof],
        control: Mapping[str, TestCaseResult],
    ) -> dict[str, GherkinFacts] | RunBroken:
        """Change each value the Then steps of an unproved test read from the Gherkin, alone and
        once per mode, each run over the tests with a value of its number; a second control of
        the same tests tells what changes by itself.

        A test with a value its Then never reads needs no run: that is a fact of its code.
        """
        ids = proving.judged.scenario_ids
        facts = {sid: static_facts(control[sid]) for sid in ids if sid in control}
        targets = _gherkin_targets(facts, proofs, control)
        if not targets:
            return facts
        face = proving.impostor
        groups = value_groups({sid: to_change(control[sid]) for sid in targets})
        ran = self.value_runs(
            proving, "gherkin", groups, {"mode": face.control}, Changes(face.modes, before=control)
        )
        if isinstance(ran, RunBroken):
            return ran
        for sid in targets:
            facts[sid] = gherkin_facts(
                control[sid],
                {n: run.get(sid) for n, run in ran.again.items()},
                {key: run.get(sid) for key, run in ran.changed.items()},
                face.modes,
                proving.setup.oracle.driver,
            )
        return facts

    def value_runs(
        self,
        proving: Proving,
        impostor: str,
        groups: Sequence[ValueGroup],
        control: Mapping[str, object],
        changes: Changes,
    ) -> ValueRuns | RunBroken:
        """For each group, a second control of its tests, then one run per number and mode over
        them alone: each run is compared with the control of the same tests (ADR-0016).

        Side by side (0.38.2), each second control is the control of its batch: it ends as the
        control `changes.before` it, which ran first, or the runs stepped on each other.
        """
        items: list[BatchItem[Mapping[str, TestCaseResult] | str]] = []
        # Each run's place in what the values reported: a second control holds its numbers, a
        # change its mode and number.
        keys: list[tuple[int, ...] | tuple[str, int]] = []
        expected: dict[int, Endings] = {}
        driver = proving.setup.oracle.driver
        for index, group in enumerate(groups, start=1):
            bis = f"{proving.impostor.control}-bis" + ("" if index == 1 else f"-{index}")
            if changes.before is not None:
                before = changes.before
                expected[len(items)] = {sid: caught(before.get(sid), driver) for sid in group.tests}
            items.append(
                self._gherkin_item(proving, proving.evidence(impostor, bis), control, group)
            )
            keys.append(tuple(group.numbers))
            for number in group.numbers:
                for mode in changes.modes:
                    where = proving.evidence(impostor, f"{mode}-{number}")
                    items.append(
                        self._gherkin_item(proving, where, changes.told(mode, number), group)
                    )
                    keys.append((mode, number))
        plan: BatchPlan[Mapping[str, TestCaseResult] | str] = BatchPlan(
            endings=functools.partial(_ran_endings, driver), expected=expected
        )
        ran = self.batch(proving.setup, proving.rev, items, plan)
        if isinstance(ran, RunBroken):
            return ran
        return _values_found(keys, ran)

    def _gherkin_item(
        self,
        proving: Proving,
        run_dir: Path,
        gherkin: Mapping[str, object],
        group: ValueGroup,
    ) -> BatchItem[Mapping[str, TestCaseResult] | str]:
        """One run of the group's tests alone, the Gherkin told `gherkin`: what it reported of
        them, or why it told nothing (which counts for none of them)."""
        told = Told(proving.impostor.control, trace=True, gherkin=gherkin, targets=group.tests)

        def read(facts: RunFacts) -> Mapping[str, TestCaseResult] | str:
            ran = Ran(facts.run_dir, facts.suite, told.mode)
            return self._interface_results(proving.setup, ran, group.tests)

        return BatchItem(run_dir, functools.partial(self._told_env, proving, told), read)

    def gherkin_run(
        self,
        proving: Proving,
        run_dir: Path,
        gherkin: Mapping[str, object],
        targets: Sequence[str],
    ) -> Mapping[str, TestCaseResult] | RunBroken:
        """One run of `targets` alone, with the interface in control, tracing, and the Gherkin
        told `gherkin`; a run that told nothing counts for none of them."""
        ran = self._control_run(proving, run_dir, gherkin, targets)
        if isinstance(ran, RunBroken):
            return ran
        results = self._interface_results(proving.setup, ran, targets)
        return {} if isinstance(results, str) else results

    def observing_run(
        self,
        proving: Proving,
        run_dir: Path,
        gherkin: Mapping[str, object],
        targets: Sequence[str],
    ) -> Mapping[str, TestCaseResult] | str | RunBroken:
        """`gherkin_run`, each test of `targets` read on its own: one without a case, or that
        can't be told from another's, is left out, and the rest still count. Or why the run told
        nothing."""
        ran = self._control_run(proving, run_dir, gherkin, targets)
        if isinstance(ran, RunBroken):
            return ran
        setup = proving.setup
        cases = self._trusted_cases(setup, ran)
        if isinstance(cases, str):
            return cases
        found = map_scenario_tests(cases, targets, proving.ids, setup.link, setup.scenario_files)
        return {sid: case for sid, case in found.items() if isinstance(case, TestCaseResult)}

    def _control_run(
        self, proving: Proving, run_dir: Path, gherkin: Mapping[str, object], targets: Sequence[str]
    ) -> Ran | RunBroken:
        """A run of `targets` alone in control, tracing, with the Gherkin told `gherkin`."""
        told = Told(proving.impostor.control, trace=True, gherkin=gherkin, targets=targets)
        return self.impostor_run(proving, run_dir, told)

    def impostor_run(self, proving: Proving, run_dir: Path, told: Told) -> Ran | RunBroken:
        """Run the acceptance in a clean clone of the revision, with the impostors told `told`."""

        def read(facts: RunFacts) -> Ran:
            return Ran(facts.run_dir, facts.suite, told.mode)

        item = BatchItem(run_dir, functools.partial(self._told_env, proving, told), read)
        ran = self.run_alone(proving.setup, proving.rev, item)
        return ran if isinstance(ran, RunBroken) else ran[0]

    def _told_env(self, proving: Proving, told: Told, clone: Path) -> dict[str, str]:
        """Put the clone's stubs at their constant, if any, and say what the impostors are told."""
        setup, impostor = proving.setup, proving.impostor
        stubs = self.stubs_at(clone, setup, proving.judged.stubs_at)
        face = {
            "mode": told.mode,
            "writable": [str(clone / root.strip("/")) for root in setup.oracle.writable],
            "driver": [str(clone / root.strip("/")) for root in setup.oracle.driver],
            "steps": list(ALTERED_STEPS),
            "stubs": {str(clone / rel): lines for rel, lines in proving.judged.told(stubs)},
            "trace": told.trace,
            "root": str(clone),
            **proving.observed(told.mode),
        }
        env = {impostor.variable: json.dumps(face), **targets_env(setup, told.targets)}
        if told.gherkin is not None and impostor.gherkin is not None:
            env[impostor.gherkin] = json.dumps(told.gherkin)
        return env

    def run_alone[T](
        self, setup: AcceptanceSetup, rev: str, item: BatchItem[T], *, count: bool = True
    ) -> tuple[T, RunFacts] | RunBroken:
        """One run of the impostors alone, as in serial: in a clean clone of `rev`, inside its
        own `IntegritySnapshot`, the environment checked after it. With `parallel` above 1 it
        has a `TMPDIR` of its own (D4). Without `count`, its run isn't told yet (a repetition)."""
        with self._prepared(setup, rev, item) as (tmp, clone, env):
            out_file = item.run_dir / "acceptance.xml"
            ran = self._suite(setup, out_file, clone, _Alone(env, tmp, count))
        broken = self.after_run(setup, item.run_dir, ran)
        if broken is not None:
            return broken
        facts = RunFacts(item.run_dir, ran, clone, env, self._moved(tmp), ran.uses)
        return item.read(facts), facts

    @contextlib.contextmanager
    def _prepared[T](
        self, setup: AcceptanceSetup, rev: str, item: BatchItem[T]
    ) -> Iterator[tuple[Path | None, Path, Mapping[str, str]]]:
        """A run's directory, its own `TMPDIR` if any, a clean clone of `rev` and what the run
        is told in it: everything a run alone and a run of a batch start from."""
        item.run_dir.mkdir()
        with (
            self._own_tmp(setup) as tmp,
            verification_tree(self.vcs, rev, setup.project_root) as clone,
        ):
            yield tmp, clone, item.prepare(clone)

    def batch[T](
        self, setup: AcceptanceSetup, rev: str, items: Sequence[BatchItem[T]], plan: BatchPlan[T]
    ) -> list[T] | RunBroken:
        """The runs of a phase, read as serial reads them: alone one after the other, or side by
        side when the person allows it and the batch has a control (0.38.2). What it gives is
        what serial would have given; an added control is never among it."""
        proving = len(items) - len(plan.expected)
        workers = self.batches.workers(proving, control=bool(plan.expected))
        if workers == 1:
            return self._in_serial(setup, rev, items, plan)
        return self._side_by_side(setup, rev, items, plan, workers)

    def _in_serial[T](
        self, setup: AcceptanceSetup, rev: str, items: Sequence[BatchItem[T]], plan: BatchPlan[T]
    ) -> list[T] | RunBroken:
        values: list[T] = []
        for index, item in enumerate(items):
            if not plan.counted(index):
                continue
            ran = self.run_alone(setup, rev, item)
            if isinstance(ran, RunBroken):
                return ran
            values.append(ran[0])
            if plan.stops(ran[0]):
                break
        return values

    def _side_by_side[T](
        self,
        setup: AcceptanceSetup,
        rev: str,
        items: Sequence[BatchItem[T]],
        plan: BatchPlan[T],
        workers: int,
    ) -> list[T] | RunBroken:
        """One batch under one snapshot; then each suspect alone, and the verdict (D2)."""
        began = time.monotonic()
        read = self._guarded_batch(setup, rev, items, plan, workers)
        if isinstance(read, RunBroken):
            return read
        done, discarded = read
        runs = [
            BatchRun(
                plan.endings(d.value), plan.expected.get(d.index), alone=not plan.counted(d.index)
            )
            for d in done
        ]
        again = self._suspects_alone(setup, rev, items, suspects(runs))
        if isinstance(again, RunBroken):
            return again
        repeated = {index: plan.endings(d.value) for index, d in again.items()}
        fact = PhaseBatch(
            _phase(items),
            workers,
            control=int(plan.added),
            repeated=len(again),
            discarded=discarded,
            service_down=_service_down([*done, *again.values()]),
        )
        if interfered(runs, repeated):
            values = self._after_interference(setup, rev, items, plan)
            self.batch_facts.append(_with_clock(_interfering(fact), began))
            return values
        final = with_repeats(done, again, functools.partial(_stops_at, plan))
        for unread in done[len(final) :]:
            _aside(unread.facts.run_dir)
        self.batch_facts.append(
            _with_clock(_with_discarded(fact, discarded + len(done) - len(final)), began)
        )
        return self._counted(setup, plan, final)

    def _suspects_alone[T](
        self, setup: AcceptanceSetup, rev: str, items: Sequence[BatchItem[T]], which: Sequence[int]
    ) -> dict[int, _Done[T]] | RunBroken:
        """Each suspect of a batch again, alone and not yet told, its batch run set aside."""
        again: dict[int, _Done[T]] = {}
        for index in which:
            _aside(items[index].run_dir)
            alone = self.run_alone(setup, rev, items[index], count=False)
            if isinstance(alone, RunBroken):
                return alone
            again[index] = _Done(index, alone[1], alone[0])
        return again

    def _counted[T](
        self, setup: AcceptanceSetup, plan: BatchPlan[T], final: Sequence[_Done[T]]
    ) -> list[T]:
        """Tell each run of a batch that counts, in task order, from the main thread (invariant
        7), and give what they found; an added control is never among them. Their services' uses
        are theirs alone: a run set aside, repeated or added uses nothing that is told."""
        counted = [d for d in final if plan.counted(d.index)]
        for d in counted:
            facts = d.facts
            self.service_uses.extend(facts.uses)
            out_file = facts.run_dir / "acceptance.xml"
            self._count_run(setup, out_file, (facts.suite.output, facts.env))
        return [d.value for d in counted]

    def _guarded_batch[T](
        self,
        setup: AcceptanceSetup,
        rev: str,
        items: Sequence[BatchItem[T]],
        plan: BatchPlan[T],
        workers: int,
    ) -> tuple[list[_Done[T]], int] | RunBroken:
        """Run the batch inside one `IntegritySnapshot`, and check the environment once it ended:
        a tampering by any of its runs, past the cut too, breaks it (question 5, C5)."""
        snapshot = IntegritySnapshot(setup.project_root / ".lictor", setup.project_root, self.vcs)
        silent: list[Executed] = []
        tasks = [
            functools.partial(self._task, (setup, rev, silent), index, item)
            for index, item in enumerate(items)
        ]
        ordered = run_batch(tasks, workers, functools.partial(_stops_at, plan))
        snapshot.verify_and_restore()
        done = list(ordered.read)
        for item in items[len(done) :]:
            if item.run_dir.exists():
                _aside(item.run_dir)
        if snapshot.changes:
            return RunBroken("L0-estado", describe_tampering(snapshot.changes))
        env_problem = self.environment.ensure(setup.run_id)
        if env_problem:
            return RunBroken("L0-entorno", env_problem)
        self._raise_silent(silent)
        return done, ordered.discarded

    def _raise_silent(self, silent: Sequence[Executed]) -> None:
        """Runs that a service Lictor doesn't start kept from telling anything leave no verdict:
        whoever verifies a candidate says what it costs it, over all of them (ADR-0031)."""
        if silent:
            for executed in silent:
                self.service_uses.extend(executed.uses)
            raise ExternalServiceDownError([e.down for e in silent if e.down is not None])

    def _task[T](
        self,
        batch: tuple[AcceptanceSetup, str, list[Executed]],
        index: int,
        item: BatchItem[T],
        cancel: threading.Event | None,
    ) -> _Done[T]:
        """One run of a batch, in its own clone and `TMPDIR`: it keeps its log and gives back what
        it told, and touches nothing of the use case (invariant 7). One that a service Lictor
        doesn't start silenced goes to the batch's list too, which outlives a cut."""
        setup, rev, silent = batch
        with self._prepared(setup, rev, item) as (tmp, clone, env):
            cmd_args = fill_report_paths([(setup.acceptance_run, item.run_dir / "acceptance.xml")])
            command = _Command(cmd_args, item.run_dir, env, tmp)
            executed = self._execute(setup, command, clone, cancel)
        if executed.silenced:
            silent.append(executed)
        suite = SuiteRun(cmd_args, executed.output, [], executed.down, services=executed.services)
        _keep_log(item.run_dir, suite)
        facts = RunFacts(item.run_dir, suite, clone, env, self._moved(tmp), executed.uses)
        return _Done(index, facts, item.read(facts))

    def _after_interference[T](
        self,
        setup: AcceptanceSetup,
        rev: str,
        items: Sequence[BatchItem[T]],
        plan: BatchPlan[T],
    ) -> list[T] | RunBroken:
        """The runs stepped on each other: none of the batch counts, the phase runs again in
        serial, and so does the rest of the invocation (D2)."""
        self.batches.interference()
        for item in items:
            if item.run_dir.exists():
                _aside(item.run_dir)
        return self._in_serial(setup, rev, items, plan)

    def _own_tmp(self, setup: AcceptanceSetup) -> AbstractContextManager[Path | None]:
        if self.batches.own_tmp:
            return own_tmp_dir(setup.project_root)
        return contextlib.nullcontext(None)

    def _moved(self, tmp: Path | None) -> tuple[tuple[str, str], ...]:
        """The run's own `TMPDIR`, as made and resolved, each with the root it stands for."""
        serial = None if tmp is None else self.environment.serial_temp_root()
        if tmp is None or serial is None:
            return ()
        return ((str(tmp), serial), (str(tmp.resolve()), str(Path(serial).resolve())))

    def after_run(self, setup: AcceptanceSetup, run_dir: Path, ran: SuiteRun) -> RunBroken | None:
        """Keep a run's log, and say if it tampered or changed the environment.

        `ran` is what `run_suite` gave: the command, its output and what it changed.
        """
        _keep_log(run_dir, ran)
        if ran.tampered:
            return RunBroken("L0-estado", describe_tampering(ran.tampered))
        env_problem = self.environment.ensure(setup.run_id)
        if env_problem:
            return RunBroken("L0-entorno", env_problem)
        return None

    def _interface_results(
        self, setup: AcceptanceSetup, ran: Ran, ids: Sequence[str]
    ) -> Mapping[str, TestCaseResult] | str:
        """What one run of the impostor reported of each of `ids`, or why it told nothing."""
        cases = self._trusted_cases(setup, ran)
        if isinstance(cases, str):
            return cases
        try:
            return map_test_cases_to_scenarios(cases, list(ids), setup.link, setup.scenario_files)
        except DriverError as exc:
            return f"la aceptación con el modo {ran.mode} del impostor no se pudo emparejar: {exc}"

    def _trusted_cases(self, setup: AcceptanceSetup, ran: Ran) -> Sequence[TestCaseResult] | str:
        """The cases of one run of the impostor, or why it told nothing."""
        mode = ran.mode
        untold = ran.suite.untold
        if untold is not None:
            return f"modo {mode} del impostor: {untold}"
        junit = self.reader.read(ran.run_dir / "acceptance.xml")
        execution = Execution.of(ran.output, setup.acceptance_timeout_s)
        trusted = trust(junit, execution, setup.acceptance_failure_exit_codes)
        if isinstance(trusted, Crashed):
            return f"la aceptación con el modo {mode} del impostor no dejó un informe válido: " + (
                trusted.reason
            )
        services = ran.suite.services
        return [replace(case, services=services) for case in trusted.cases]

    def impersonate(
        self, clone: Path, oracle: RedOracle, pattern: str, replacement: str | None
    ) -> int:
        """Replace the stubs in the code the agent may write, never in the driver.

        Return how many lines matched; with no replacement, only count them.
        """
        total = 0
        for path, _ in writable_files(clone, oracle):
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            changed, count = impostor_source(text, pattern, replacement or "")
            total += count
            if count and replacement is not None:
                path.write_text(changed, encoding="utf-8")
        return total

    def stubs_at(
        self, clone: Path, setup: AcceptanceSetup, constant: StubConstant | None
    ) -> dict[str, list[int]]:
        """Put the stubs at `constant`, and say which lines they are, by path in the project."""
        if constant is None or setup.impostors is None:
            return {}
        pattern = setup.impostors.pattern
        found: dict[str, list[int]] = {}
        for path, rel in writable_files(clone, setup.oracle):
            try:
                lines = stub_lines(path.read_text(encoding="utf-8"), pattern)
            except UnicodeDecodeError:
                continue
            if lines:
                found[rel] = lines
        self.impersonate(clone, setup.oracle, pattern, constant.code)
        return found

    def run_suite(
        self,
        setup: AcceptanceSetup,
        out_file: Path,
        tree: Path,
        extra_env: Mapping[str, str] | None = None,
    ) -> SuiteRun:
        """Run the acceptance over `tree` inside `IntegritySnapshot`, its report to `out_file`.

        The services it needs start in `tree` and stop before the snapshot is checked, so it
        watches them whole (D5). The impostors' variables never reach a service (D8).
        """
        return self._suite(setup, out_file, tree, _Alone(extra_env))

    def _suite(self, setup: AcceptanceSetup, out_file: Path, tree: Path, alone: _Alone) -> SuiteRun:
        """`run_suite`, with a run's own `TMPDIR`, which reaches its services too, and without
        telling `on_run` when it doesn't count yet."""
        cmd_args = fill_report_paths([(setup.acceptance_run, out_file)])
        lictor_dir = setup.project_root / ".lictor"
        snapshot = IntegritySnapshot(lictor_dir, setup.project_root, self.vcs)
        command = _Command(cmd_args, out_file.parent, alone.extra_env, alone.tmp)
        executed = self._execute(setup, command, tree, None)
        snapshot.verify_and_restore()
        if alone.count:
            self.service_uses.extend(executed.uses)
            self._count_run(setup, out_file, (executed.output, alone.extra_env or {}))
        suite = SuiteRun(
            cmd_args,
            executed.output,
            snapshot.changes,
            executed.down,
            executed.uses,
            executed.services,
        )
        if executed.silenced and not snapshot.changes:
            _keep_log(out_file.parent, suite)
            self._raise_silent([replace(executed, uses=() if alone.count else executed.uses)])
        return suite

    def _execute(
        self,
        setup: AcceptanceSetup,
        command: _Command,
        tree: Path,
        cancel: threading.Event | None,
    ) -> Executed:
        """The acceptance over `tree`, its services up for it: what it gave, nothing more.

        A run abandoned with its batch leaves by `AbandonedError`: it never reaches a result.
        """
        plan = [Consumer(ACCEPTANCE_ID, tuple(setup.acceptance_needs))]
        own = {} if command.tmp is None else {"TMPDIR": str(command.tmp)}
        output: CommandOutput | None = None
        ports: dict[int, str] = {}
        with self._services(tree, plan, command.log_dir, own, cancel) as session:
            told = session.before(ACCEPTANCE_ID)
            if isinstance(told, ServiceDown):
                down: ServiceDown | None = told
            else:
                env = {**ACCEPTANCE_ENV, **(command.extra_env or {}), **own, **told}
                ports = services_by_port(self.environment.spec.services.declared, told)
                output = self._run(command.args, tree, setup.acceptance_timeout_s, env, cancel)
                down = _after(session, output)
        if output is not None and output.abandoned:
            raise AbandonedError("La aceptación se abandonó con su lote")
        return Executed(command.args, output, down, session.uses, ports)

    def _services(
        self,
        tree: Path,
        plan: Sequence[Consumer],
        log_dir: Path,
        own: Mapping[str, str],
        cancel: threading.Event | None,
    ) -> AbstractContextManager[ServiceGate]:
        """The run's services; its own `TMPDIR` and `cancel` reach them only when there are."""
        if not own and cancel is None:
            return self.environment.services(tree, plan, log_dir)
        return self.environment.services(tree, plan, log_dir, own or None, cancel=cancel)

    def _run(
        self,
        cmd: list[str],
        tree: Path,
        timeout_s: int,
        env: Mapping[str, str],
        cancel: threading.Event | None,
    ) -> CommandOutput:
        if cancel is None:
            return self.environment.run(cmd, tree, timeout_s, env)
        return self.environment.run(cmd, tree, timeout_s, env, cancel=cancel)

    def _count_run(
        self,
        setup: AcceptanceSetup,
        out_file: Path,
        ran: tuple[CommandOutput | None, Mapping[str, str]],
    ) -> None:
        """Tell `on_run` of a run that counts, and note it if it wasn't alone (main thread)."""
        output, env = ran
        if output is None:
            return
        if self._on_run is not None:
            self._on_run(out_file, output.duration_ms)
        self._count_alone(setup, out_file, env)

    def _count_alone(self, setup: AcceptanceSetup, out_file: Path, env: Mapping[str, str]) -> None:
        """Note a run told to judge some tests alone whose report had more: a fact of its
        report, never of the plugin's word.

        Tests, not cases: a runner may write two cases for a test that fails in its call and errors
        in its teardown. A case whose identity is a target's is that target's; the targets told
        by their bare ID (no identity) leave room for as many other tests.
        """
        told = env.get(setup.targets_variable) if setup.targets_variable else None
        if told is None:
            return
        targets = json.loads(told)
        known = {
            (t["classname"], t["name"]) for t in targets if isinstance(t, dict) and "name" in t
        }
        ran = {(case.classname, case.name) for case in report_cases(self.reader.read(out_file))}
        if len(ran - known) > len(targets) - len(known):
            self.crowded.append(Crowded(out_file.parent.name, len(targets), len(ran)))


def _after(session: ServiceGate, output: CommandOutput) -> ServiceDown | None:
    """The service that keeps a run of the acceptance from telling anything, once it ended: one
    of Lictor's that died, or one it doesn't start that no longer answers after a run that
    failed. After one that passed it is only counted (ADR-0031)."""
    down = session.after(ACCEPTANCE_ID)
    if down is None or not down.external:
        return down
    return unjudged(down, passed=output.returncode == 0 and not output.timed_out)


def targets_env(setup: AcceptanceSetup, targets: Sequence[str] | None) -> dict[str, str]:
    """The variable that tells the profile's plugins which tests a run judges alone: each
    scenario's by the identity the red run's report gave it, or its bare ID without one."""
    if targets is None or setup.targets_variable is None:
        return {}
    return {setup.targets_variable: json.dumps([_target(setup, sid) for sid in targets])}


def _target(setup: AcceptanceSetup, sid: str) -> str | dict[str, str]:
    identity = setup.identities.get(sid)
    if identity is None:
        return sid
    return {"id": sid, "classname": identity[0], "name": identity[1]}


def _gherkin_targets(
    facts: Mapping[str, GherkinFacts],
    proofs: Mapping[str, InterfaceProof],
    control: Mapping[str, TestCaseResult],
) -> list[str]:
    """The tests the scenario's values can still decide: unproved, every value read in their code,
    and some value the impostor of the Gherkin can change."""
    return [
        sid
        for sid, fact in facts.items()
        if weighs_the_gherkin(proofs[sid]) and not fact.unread and to_change(control[sid])
    ]


def scenario_str(sid: ScenarioId | str) -> str:
    return str(sid.value if isinstance(sid, ScenarioId) else sid)


def writable_files(tree: Path, oracle: RedOracle) -> list[tuple[Path, str]]:
    """The files the agent may write, outside the driver, with their path in the project."""
    found: list[tuple[Path, str]] = []
    for root in oracle.writable:
        for path in sorted((tree / root).rglob("*")):
            rel = path.relative_to(tree).as_posix()
            if path.is_file() and not path.is_symlink() and not inside(rel, oracle.driver):
                found.append((path, rel))
    return found


def inside(path: str, roots: Sequence[str]) -> bool:
    return any(path == r.strip("/") or path.startswith(f"{r.strip('/')}/") for r in roots)


def _untold(runs: Mapping[str, Mapping[str, TestCaseResult] | str]) -> tuple[str, ...]:
    """Why each run of the impostor that told nothing didn't: it crashed, or didn't map."""
    return tuple(run for run in runs.values() if isinstance(run, str))


def _endings(
    ids: Sequence[str], driver: Sequence[str], run: Mapping[str, TestCaseResult] | str
) -> Endings | None:
    """How each of `ids` ended in a run, or None for one that told nothing."""
    if isinstance(run, str):
        return None
    return {sid: caught(run.get(sid), driver) for sid in ids}


def _ran_endings(driver: Sequence[str], run: Mapping[str, TestCaseResult] | str) -> Endings | None:
    """How each test a run of some tests alone reported ended, or None if it told nothing."""
    if isinstance(run, str):
        return None
    return {sid: caught(case, driver) for sid, case in run.items()}


def _stops_at[T](plan: BatchPlan[T], done: _Done[T]) -> bool:
    """Whether a run stops its phase: never a control, which is only compared (C4), nor one a
    service Lictor doesn't start silenced: the runs beside it may say it was the candidate."""
    down = done.facts.suite.down
    if down is not None and down.external:
        return False
    return stops_phase(done.index, plan.expected, plan.stops(done.value))


def _keep_log(run_dir: Path, ran: SuiteRun) -> None:
    """A run's log, or why it never ran."""
    if ran.output is None:
        write_text(run_dir / "acceptance.log", f"No se ejecutó: {ran.untold or ''}\n")
    else:
        save_output(run_dir / "acceptance.log", ran.command, ran.output)


def _aside(run_dir: Path) -> None:
    """Keep the evidence of a run of a batch that doesn't count under `<name>-lote`, so that
    the canonical name holds the one that counts (C5)."""
    run_dir.rename(unused_path(run_dir.with_name(f"{run_dir.name}-lote")))


def _phase[T](items: Sequence[BatchItem[T]]) -> str:
    last = items[-1].run_dir
    return red_check_phase(last.name, last.parent.name)


def _service_down[T](done: Sequence[_Done[T]]) -> str | None:
    """The first service that didn't start or died in a run of the batch (P1)."""
    return next((d.facts.suite.down.service for d in done if d.facts.suite.down), None)


def _with_discarded(fact: PhaseBatch, discarded: int) -> PhaseBatch:
    return replace(fact, discarded=discarded)


def _interfering(fact: PhaseBatch) -> PhaseBatch:
    return replace(fact, interfered=True)


def _with_clock(fact: PhaseBatch, began: float) -> PhaseBatch:
    return replace(fact, wall_ms=int((time.monotonic() - began) * 1000))


def _values_found(
    keys: Sequence[tuple[int, ...] | tuple[str, int]],
    ran: Sequence[Mapping[str, TestCaseResult] | str],
) -> ValueRuns:
    """What each run of the values reported, in its place: a second control under each of its
    numbers, a change under its mode and number; a run that told nothing reports nothing."""
    found = ValueRuns()
    for key, run in zip(keys, ran, strict=True):
        results = {} if isinstance(run, str) else run
        match key:
            case (str() as mode, int() as number):
                found.changed[(mode, number)] = results
            case _:
                for number in key:
                    found.again[int(number)] = results
    return found
