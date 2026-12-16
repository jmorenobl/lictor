"""The impostor of the interface's proof, and the runs of the acceptance it is made of.

The red check uses it to judge a fresh driver's new tests (ADR-0011, ADR-0012, ADR-0016); the
same code, over the IDs it is given, judges what passes at the end of a run. Each run is the whole
acceptance (or `targets` alone) in a clean clone of a revision, inside `IntegritySnapshot`: one
that tampers or leaves the environment changed is told apart (`RunBroken`), for the caller to
reject as it rejects any such run.
"""

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from lictor.application.integrity import IntegritySnapshot, describe_tampering
from lictor.application.ports import ReportReader, Vcs
from lictor.application.run_files import (
    fill_report_paths,
    save_output,
    verification_tree,
    write_text,
)
from lictor.application.verification_env import VerificationEnvironment
from lictor.domain.controls import ACCEPTANCE_ID
from lictor.domain.driver_measures import Crowded
from lictor.domain.errors import DriverError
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
from lictor.domain.services import Consumer, ServiceDown, ServiceUse, service_untold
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

    def evidence(self, impostor: str, run: str) -> Path:
        prefix = impostor if self.judged.stubs_at is None else f"stubs-{impostor}"
        return self.step_dir / f"{prefix}-{run}"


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


class InterfaceCheck:
    """Run the acceptance in clean clones, and prove with the impostor of the interface."""

    def __init__(
        self,
        environment: VerificationEnvironment,
        vcs: Vcs,
        reader: ReportReader[JUnitReport],
        on_run: Callable[[Path, int], None] | None = None,
    ) -> None:
        self.environment = environment
        self.vcs = vcs
        self.reader = reader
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
        proofs = interface_proofs(judged.scenario_ids, control_run, runs, setup.oracle.driver)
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
        runs: dict[str, Mapping[str, TestCaseResult] | str] = {}
        for mode in (impostor.control, *impostor.modes):
            control = mode == impostor.control
            told = Told(mode, trace=control, gherkin={"mode": mode} if control else None)
            ran = self.impostor_run(proving, proving.evidence("interfaz", mode), told)
            if isinstance(ran, RunBroken):
                return ran
            runs[mode] = self._interface_results(proving.setup, ran, proving.ids)
        return runs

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
            proving, "gherkin", groups, {"mode": face.control}, Changes(face.modes)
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
        them alone: each run is compared with the control of the same tests (ADR-0016)."""
        found = ValueRuns()
        for index, group in enumerate(groups, start=1):
            bis = f"{proving.impostor.control}-bis" + ("" if index == 1 else f"-{index}")
            again = self.gherkin_run(proving, proving.evidence(impostor, bis), control, group.tests)
            if isinstance(again, RunBroken):
                return again
            for number in group.numbers:
                found.again[number] = again
                for mode in changes.modes:
                    where = proving.evidence(impostor, f"{mode}-{number}")
                    told = changes.told(mode, number)
                    ran = self.gherkin_run(proving, where, told, group.tests)
                    if isinstance(ran, RunBroken):
                        return ran
                    found.changed[(mode, number)] = ran
        return found

    def gherkin_run(
        self,
        proving: Proving,
        run_dir: Path,
        gherkin: Mapping[str, object],
        targets: Sequence[str],
    ) -> Mapping[str, TestCaseResult] | RunBroken:
        """One run of `targets` alone, with the interface in control, tracing, and the Gherkin
        told `gherkin`; a run that told nothing counts for none of them."""
        told = Told(proving.impostor.control, trace=True, gherkin=gherkin, targets=targets)
        ran = self.impostor_run(proving, run_dir, told)
        if isinstance(ran, RunBroken):
            return ran
        results = self._interface_results(proving.setup, ran, targets)
        return {} if isinstance(results, str) else results

    def impostor_run(self, proving: Proving, run_dir: Path, told: Told) -> Ran | RunBroken:
        """Run the acceptance in a clean clone of the revision, with the impostors told `told`."""
        setup, impostor = proving.setup, proving.impostor
        run_dir.mkdir()
        with verification_tree(self.vcs, proving.rev, setup.project_root) as clone:
            stubs = self.stubs_at(clone, setup, proving.judged.stubs_at)
            face = {
                "mode": told.mode,
                "writable": [str(clone / root.strip("/")) for root in setup.oracle.writable],
                "driver": [str(clone / root.strip("/")) for root in setup.oracle.driver],
                "steps": list(ALTERED_STEPS),
                "stubs": {str(clone / rel): lines for rel, lines in proving.judged.told(stubs)},
                "trace": told.trace,
                "root": str(clone),
            }
            env = {impostor.variable: json.dumps(face), **targets_env(setup, told.targets)}
            if told.gherkin is not None and impostor.gherkin is not None:
                env[impostor.gherkin] = json.dumps(told.gherkin)
            ran = self.run_suite(setup, run_dir / "acceptance.xml", clone, env)
        broken = self.after_run(setup, run_dir, ran)
        if broken is not None:
            return broken
        return Ran(run_dir, ran, told.mode)

    def after_run(self, setup: AcceptanceSetup, run_dir: Path, ran: SuiteRun) -> RunBroken | None:
        """Keep a run's log, and say if it tampered or changed the environment.

        `ran` is what `run_suite` gave: the command, its output and what it changed.
        """
        if ran.output is None:
            reason = ran.untold or ""
            write_text(run_dir / "acceptance.log", f"No se ejecutó: {reason}\n")
        else:
            save_output(run_dir / "acceptance.log", ran.command, ran.output)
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
        try:
            return map_test_cases_to_scenarios(
                trusted.cases, list(ids), setup.link, setup.scenario_files
            )
        except DriverError as exc:
            return f"la aceptación con el modo {mode} del impostor no se pudo emparejar: {exc}"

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
        cmd_args = fill_report_paths([(setup.acceptance_run, out_file)])
        lictor_dir = setup.project_root / ".lictor"
        snapshot = IntegritySnapshot(lictor_dir, setup.project_root, self.vcs)
        plan = [Consumer(ACCEPTANCE_ID, tuple(setup.acceptance_needs))]
        output: CommandOutput | None = None
        with self.environment.services(tree, plan, out_file.parent) as session:
            told = session.before(ACCEPTANCE_ID)
            if isinstance(told, ServiceDown):
                down: ServiceDown | None = told
            else:
                env = {**ACCEPTANCE_ENV, **(extra_env or {}), **told}
                output = self.environment.run(cmd_args, tree, setup.acceptance_timeout_s, env)
                down = session.after(ACCEPTANCE_ID)
        snapshot.verify_and_restore()
        self.service_uses.extend(session.uses)
        if output is not None and self._on_run is not None:
            self._on_run(out_file, output.duration_ms)
        if output is not None:
            self._count_alone(setup, out_file, extra_env or {})
        return SuiteRun(cmd_args, output, snapshot.changes, down)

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
