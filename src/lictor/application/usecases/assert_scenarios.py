"""What passes at the end, judged again before a person asserts it (0.33.0, ADR-0025).

One use case for both moments: the node at the end of a run and `lictor register`. The probe runs
the whole acceptance in a clean clone of a revision, inside `IntegritySnapshot`, as the red check
does, and finds each asked scenario's test by its ID. A new test that passes goes to the impostor
of the interface, the same code the red check proves with; a reopened one never does: its test is
the same one, and only a person knows whether the specification changed only in its wording.

Before a test some person's test waits for is registered as proved or asked about, the blocking
controls of the attempt run again with it due (ADR-0026, point 3): what that second run can't
prove is `waited`, which nobody is asked about either.

The probe judges; it commits nothing. What the interface proved is registered with one empty
commit (`commit_proved`), and what a person asserts with another (`commit_asserted`), each with
the facts the person read, in its body and in its events.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from lictor.application.batches import RedBatches
from lictor.application.entry_check import EntryCheck, Observation, observation, observes
from lictor.application.events import new_event
from lictor.application.integrity import describe_tampering
from lictor.application.interface_check import (
    AcceptanceSetup,
    InterfaceCheck,
    Proving,
    RunBroken,
    ToProve,
)
from lictor.application.ports import AuditSink, ReportReaders, SpecSource, Vcs
from lictor.application.run_files import (
    describe_crash,
    format_output,
    new_step_dir,
    relative_to_project,
    save_output,
    verification_tree,
    write_text,
)
from lictor.application.spec_history import ASSERTED_TRAILER, ASSERTED_VIA_TRAILER, RUN_TRAILER
from lictor.application.verification_env import VerificationEnvironment
from lictor.application.waited_run import WaitedRun
from lictor.domain.assertion import (
    SCENARIO_ASSERTED,
    Asserter,
    Moment,
    ProbedTest,
    asserted_body,
    not_unattended,
    probed,
    proved_body,
    proved_subject,
    terminal_only,
    waited_test,
    why_text,
)
from lictor.domain.controls import Control
from lictor.domain.driver_measures import PROBE_BATCHES, PROBE_CROWDED, Crowded, crowded_record
from lictor.domain.driver_verdict import INTERFACE_FIXABLE
from lictor.domain.entry_points import EntryOutcome, EntryPoint
from lictor.domain.errors import UnattendedAssertionError
from lictor.domain.external_service import (
    EXTERNAL_SERVICE,
    ExternalPause,
    ExternalServiceDownError,
    settle,
)
from lictor.domain.interface_proof import (
    InterfaceImpostor,
    InterfaceProof,
    naming,
    person_notes,
    unproved_reason,
)
from lictor.domain.model import Candidate, TestCaseResult
from lictor.domain.person_tests import (
    WaitedProof,
    WaitingTest,
    WaitRules,
    waited_from_record,
)
from lictor.domain.red_batches import batch_record
from lictor.domain.rules import (
    INTERFACE_PROOF_VALUE,
    MapLink,
    RedOracle,
    registration_subject,
)
from lictor.domain.scenario_tests import ScenarioTest, map_scenario_tests
from lictor.domain.services import ServiceDown, external_ids, raise_it
from lictor.domain.verdicts import Crashed, Execution, trust
from lictor.domain.waited_proof import WaitedRequest

ProbeClass = Literal["new", "reopened"]
SCENARIO_GREEN = "lictor.scenario.green.v1"
PROOF_TRAILER = "Lictor-Proof"


@dataclass(frozen=True)
class AssertionAcceptance:
    """Where the project is, how its acceptance runs and is read, and the impostor that proves:
    the profile's."""

    project_root: Path
    acceptance_run: str
    acceptance_timeout_s: int = 600
    acceptance_failure_exit_codes: Sequence[int] = (1,)
    oracle: RedOracle = field(default_factory=RedOracle)
    link: MapLink = "name"
    interface_impostor: InterfaceImpostor | None = None
    # The project's entry points: a test goes in through the one its scenario names (ADR-0029).
    entry_points: Sequence[EntryPoint] = ()
    targets_variable: str | None = None
    # The `attempt` controls: the blocking JUnit ones run again for what a person's test waits
    # for (ADR-0026, point 3).
    controls: Sequence[Control] = ()
    # The services the acceptance needs (0.38.1).
    acceptance_needs: Sequence[str] = ()

    def setup(self, run_id: str, scenario_files: Mapping[str, str]) -> AcceptanceSetup:
        """How the acceptance runs over a revision, for a run's evidence."""
        return AcceptanceSetup(
            project_root=self.project_root,
            run_id=run_id,
            acceptance_run=self.acceptance_run,
            acceptance_timeout_s=self.acceptance_timeout_s,
            acceptance_failure_exit_codes=self.acceptance_failure_exit_codes,
            scenario_files=scenario_files,
            oracle=self.oracle,
            link=self.link,
            targets_variable=self.targets_variable,
            acceptance_needs=self.acceptance_needs,
        )


@dataclass(frozen=True)
class ProbeRequest:
    """What to judge: these scenarios, by class, over a revision, for a run's evidence.

    `waits` is what is due over that revision; without it, no second run. `person_waits` are the
    tests that wait, as the run's state has them; None finds them with a run of their own.
    """

    run_id: str
    classes: Mapping[str, ProbeClass]
    scenario_ids: Sequence[str]  # the whole specification: a test of another one is no one's
    scenario_files: Mapping[str, str] = field(default_factory=dict)  # relative to the project
    rev: str = "HEAD"
    waits: WaitRules | None = None
    person_waits: Sequence[WaitingTest] | None = None


@dataclass(frozen=True)
class ProbeError:
    """Why the probe could judge nothing: the acceptance or the impostor fell, or tampered.

    `environment` says the verification environment couldn't even be built, or that a service
    Lictor doesn't start didn't answer (`external`, 0.39.0): what only the machine has to fix (40).
    """

    kind: str
    cause: str
    environment: bool = False
    external: ExternalPause | None = None


@dataclass(frozen=True)
class AssertionProbe:
    """What the probe found of each asked scenario over one revision."""

    rev: str
    tests: Mapping[str, ProbedTest] = field(default_factory=dict)
    error: ProbeError | None = None
    waited: WaitedProof | None = None  # the second run, if one ran (ADR-0026)
    # The interface's runs told to judge the new tests alone that ran more (0.36.0).
    crowded: tuple[Crowded, ...] = ()
    # What the impostor saw of each `invalid` test, as the driver's agent is told it (0.38.3).
    # In memory only: `register` tells it, and the state never keeps a text.
    reasons: Mapping[str, str] = field(default_factory=dict)
    # What Lictor saw of each `unproved` one the impostor judged, for the person (0.39.0). In
    # memory only too.
    notes: tuple[str, ...] = ()
    # The services Lictor doesn't start it was judged with (ADR-0031).
    external: tuple[str, ...] = ()

    def having(self, *outcomes: str) -> list[ProbedTest]:
        return [test for test in self.tests.values() if test.outcome in outcomes]

    def record(self) -> dict[str, object]:
        """What the state keeps: the revision, each test's outcome and kind (M3), and the
        second run, if one ran (ADR-0026)."""
        kept: dict[str, object] = {
            "head": self.rev,
            "ids": {sid: t.record() for sid, t in self.tests.items()},
        }
        if self.waited is not None:
            kept["waited"] = self.waited.record()
        if self.external:
            kept["external"] = list(self.external)
        return kept

    @classmethod
    def of(cls, raw: Mapping[str, object], tests: Mapping[str, ProbedTest]) -> "AssertionProbe":
        """The probe the state kept, with these of its tests."""
        told = raw.get("external")
        return cls(
            str(raw.get("head", "")),
            tests,
            waited=waited_from_record(raw.get("waited")),
            external=tuple(str(name) for name in told) if isinstance(told, list) else (),
        )


@dataclass(frozen=True)
class Registered:
    """A registration's commit, the run whose `Lictor-Run` it carries, and its moment."""

    sha: str
    run_id: str
    moment: Moment


@dataclass(frozen=True)
class _Proved:
    """What the probe's interface proved of each new test, and what its control showed of the
    entry points."""

    proofs: Mapping[str, InterfaceProof] = field(default_factory=dict)
    entries: Mapping[str, EntryOutcome] = field(default_factory=dict)


class AssertScenarios:
    """Probe what passes, and register what the interface proved or a person asserted."""

    def __init__(
        self,
        environment: VerificationEnvironment,
        vcs: Vcs,
        readers: ReportReaders,
        audit: AuditSink,
        acceptance: AssertionAcceptance,
        *,
        batches: RedBatches | None = None,
        spec_source: SpecSource | None = None,
    ) -> None:
        self.environment = environment
        self.spec_source = spec_source
        self.vcs = vcs
        self.reader = readers.junit
        self.audit = audit
        self.project_root = acceptance.project_root
        self.acceptance = acceptance
        # The red check's `RedBatches`: an interference it saw keeps the probe in serial (C1).
        self.interface = InterfaceCheck(environment, vcs, readers.junit, batches=batches)
        self.waited = WaitedRun(environment, readers, vcs, acceptance.project_root)

    def probe(self, request: ProbeRequest) -> AssertionProbe:
        """Run the whole acceptance over the revision and judge each scenario asked."""
        rev = self.vcs.get_head_sha() if request.rev == "HEAD" else request.rev
        self.interface.service_uses = []
        try:
            return self._probe(request, rev)
        except ExternalServiceDownError as silent:
            return AssertionProbe(rev, error=_silent_error(silent.downs))

    def _probe(self, request: ProbeRequest, rev: str) -> AssertionProbe:
        env_problem = self.environment.ensure(request.run_id)
        if env_problem:
            return AssertionProbe(rev, error=ProbeError("L0-entorno", env_problem, True))
        setup = self.acceptance.setup(request.run_id, request.scenario_files)
        step_dir = new_step_dir(self.project_root / ".lictor" / "runs" / request.run_id / "assert")
        self.interface.crowded = []
        self.interface.batch_facts = []
        found = self._acceptance(setup, request, step_dir, rev)
        if isinstance(found, ProbeError):
            return AssertionProbe(rev, error=found)
        ran = self._proofs(setup, request, step_dir, rev, found)
        self._tell_crowded(request.run_id)
        self._tell_batches(request.run_id, step_dir)
        if isinstance(ran, ProbeError):
            return AssertionProbe(rev, error=ran)
        tests = {
            sid: probed(sid, cls, found[sid], ran.proofs.get(sid), ran.entries.get(sid))
            for sid, cls in request.classes.items()
        }
        external = external_ids(self.interface.service_uses)
        reasons = self._reasons(tests, ran.proofs)
        final = {sid: p for sid, p in ran.proofs.items() if tests[sid].outcome == "unproved"}
        notes = tuple(person_notes(final, external))
        judged = AssertionProbe(rev, tests, reasons=reasons, notes=notes, external=external)
        return replace(
            self._waited(request, step_dir, judged), crowded=tuple(self.interface.crowded)
        )

    def _reasons(
        self, tests: Mapping[str, ProbedTest], proofs: Mapping[str, InterfaceProof]
    ) -> dict[str, str]:
        """What the impostor saw of each test that has to change: the step, the line, the mode.
        One that goes in beneath an entry point has its reason in its kind."""
        writable = self.acceptance.oracle.writable
        return {
            sid: unproved_reason(sid, test.test, proofs[sid], writable, "pasa en HEAD")
            for sid, test in tests.items()
            if test.kind.startswith(INTERFACE_FIXABLE) and sid in proofs
        }

    def _tell_crowded(self, run_id: str) -> None:
        """The journal hears of the interface's runs that weren't alone, if any (0.36.0)."""
        if self.interface.crowded:
            data: dict[str, object] = {"crowded": crowded_record(self.interface.crowded)}
            event = new_event(self.audit.clock, PROBE_CROWDED, run_id, data=data)
            self.audit.event_log.append(event)

    def _tell_batches(self, run_id: str, step_dir: Path) -> None:
        """The journal hears of the probe's runs side by side, if any, and of an interference
        among them, which left the rest of the invocation in serial (0.38.2, invariant 9). Its
        step tells two probes of one run apart."""
        if self.interface.batch_facts:
            data: dict[str, object] = {
                "step": relative_to_project(step_dir, self.project_root),
                "phases": batch_record(self.interface.batch_facts),
            }
            event = new_event(self.audit.clock, PROBE_BATCHES, run_id, data=data)
            self.audit.event_log.append(event)

    def _waited(
        self, request: ProbeRequest, step_dir: Path, probe: AssertionProbe
    ) -> AssertionProbe:
        """Run the blocking controls again for what would be registered or asked about and a
        person's test waits for: what that run holds is `waited` (ADR-0026, point 3)."""
        candidates = [t.sid for t in probe.having("proved", "unproved")]
        if request.waits is None or not candidates:
            return probe
        outcome = self.waited.prove(
            WaitedRequest(
                run_id=request.run_id,
                rev=probe.rev,
                candidates=candidates,
                controls=self.acceptance.controls,
                rules=request.waits,
                evidence_dir=step_dir / "waited",
                waits=request.person_waits,
            )
        )
        if outcome.downs:
            raise ExternalServiceDownError(outcome.downs)
        if outcome.failed_at is not None:
            error = ProbeError(outcome.failed_at, outcome.reason)
            return replace(probe, tests={}, error=error)
        held = outcome.proof.held
        judged = {
            sid: waited_test(t, held[sid]) if sid in held else t for sid, t in probe.tests.items()
        }
        waited = outcome.proof if outcome.proof.passes else None
        external = tuple(dict.fromkeys((*probe.external, *external_ids(outcome.services))))
        return replace(probe, tests=judged, waited=waited, external=external)

    def _acceptance(
        self, setup: AcceptanceSetup, request: ProbeRequest, step_dir: Path, rev: str
    ) -> dict[str, ScenarioTest] | ProbeError:
        """The whole acceptance in a clean clone of `rev`, each asked scenario's test in it."""
        out_file = step_dir / "acceptance.xml"
        with verification_tree(self.vcs, rev, self.project_root) as clone:
            ran = self.interface.run_suite(setup, out_file, clone)
        if ran.tampered:
            return ProbeError("L0-estado", describe_tampering(ran.tampered))
        output = ran.told
        if output is None:
            # The probe told nothing (D7): no test of it is judged, as with a fallen suite.
            write_text(step_dir / "acceptance.log", f"No se ejecutó: {ran.untold}\n")
            return ProbeError("servicio", ran.untold or "")
        save_output(step_dir / "acceptance.log", ran.command, output)
        execution = Execution.of(output, setup.acceptance_timeout_s)
        trusted = trust(self.reader.read(out_file), execution, setup.acceptance_failure_exit_codes)
        if isinstance(trusted, Crashed):
            cause = describe_crash(trusted.reason, format_output(output))
            return ProbeError("suite_caida", cause)
        env_problem = self.environment.ensure(request.run_id)
        if env_problem:
            return ProbeError("L0-entorno", env_problem)
        return map_scenario_tests(
            trusted.cases,
            list(request.classes),
            list(request.scenario_ids),
            setup.link,
            request.scenario_files,
        )

    def _proofs(
        self,
        setup: AcceptanceSetup,
        request: ProbeRequest,
        step_dir: Path,
        rev: str,
        found: Mapping[str, ScenarioTest],
    ) -> _Proved | ProbeError:
        """What the impostor of the interface proves of each new test that passes; none without
        one in the profile, and never of a reopened one (ADR-0011). Its control observes the
        entry points of those tests, and of no other (ADR-0029)."""
        impostor = self.acceptance.interface_impostor
        to_prove = [
            sid for sid, test in found.items() if request.classes[sid] == "new" and _passes(test)
        ]
        if impostor is None or not to_prove:
            return _Proved()
        # Each test by the identity the probe's report gave it, as the red check does (0.36.0).
        identities = {
            sid: (test.classname, test.name)
            for sid in to_prove
            if isinstance(test := found[sid], TestCaseResult)
        }
        alone = replace(setup, identities=identities)
        points = self.acceptance.entry_points
        proving = Proving(alone, to_prove, step_dir, rev, impostor, ToProve(to_prove), points)
        ran = self.interface.prove(proving)
        if isinstance(ran, RunBroken):
            return ProbeError(ran.kind, ran.reason)
        if ran.untold:
            cause = "El impostor de la interfaz no dio resultado: " + "; ".join(ran.untold)
            return ProbeError("impostor", cause)
        entries = self._entries(impostor, ran.control, to_prove)
        return _Proved(naming(ran.proofs, entries, points), entries)

    def _entries(
        self,
        impostor: InterfaceImpostor,
        control: Mapping[str, TestCaseResult],
        ids: Sequence[str],
    ) -> dict[str, EntryOutcome]:
        """What the control showed of the entry points each test's scenario names; with nothing
        it can observe, only which ones it names, which the declaration alone tells."""
        points = self.acceptance.entry_points
        watched = observes(impostor, points)
        if self.spec_source is None or not (watched or any(not p.in_process for p in points)):
            return {}
        seen = observation(control) if watched else Observation()
        steps = self.spec_source.steps(self.project_root / "features")
        return EntryCheck(self.interface, steps, points).judged(seen, ids)

    def commit_proved(
        self, probe: AssertionProbe, ids: Sequence[str], run_id: str, moment: Moment
    ) -> str:
        """One empty commit on the probe's revision registering what the interface proved.

        It moves the branch from that revision: if it moved meanwhile, `advance_head` refuses.
        """
        names = list(ids)
        trailers: dict[str, str | list[str]] = {
            "Scenario": names,
            "Lictor-Collateral": probe.rev,
            PROOF_TRAILER: INTERFACE_PROOF_VALUE,
            RUN_TRAILER: run_id,
        }
        subject = registration_subject(names, proved_subject(moment))
        sha = self._commit(probe.rev, f"{subject}\n\n{proved_body(moment)}", trailers)
        self.announce_proved(Registered(sha, run_id, moment), names, probe)
        return sha

    def announce_proved(
        self, registered: Registered, ids: Sequence[str], probe: AssertionProbe
    ) -> None:
        """Tell the journal what the commit `sha` registered as proved, once per scenario, with
        the second run that proved it, if a person's test waited for it (ADR-0026), and the
        services Lictor didn't start (ADR-0031).

        `commit_proved` calls it right after its commit; a pass repeated after a kill between
        both calls it again, for what it finds already registered (N1).
        """
        for sid in ids:
            data = {
                "commit": registered.sha,
                "collateral": True,
                "proof": "interface",
                "moment": registered.moment,
                **_waited_of(sid, probe.waited),
                **_external_of(probe),
            }
            self._event(SCENARIO_GREEN, registered.run_id, sid, data)

    def commit_asserted(
        self,
        probe: AssertionProbe,
        ids: Sequence[str],
        asserter: Asserter,
        run_id: str,
        moment: Moment,
    ) -> str:
        """One empty commit on HEAD registering what was asserted, with what was read, and how
        the answer arrived (0.38.1).

        HEAD's tree is the probe's: the caller checks it, and the proved commit may sit between.
        It is the only place that writes how an assertion was answered, so it refuses one without
        a terminal of what only a terminal asserts (0.39.0), whoever let it get here.
        """
        tests = [probe.tests[sid] for sid in ids]
        if asserter.via == "unattended" and (held := terminal_only(tests)):
            raise UnattendedAssertionError(" ".join(not_unattended(sid) for sid in held))
        trailers: dict[str, str | list[str]] = {
            "Scenario": list(ids),
            ASSERTED_TRAILER: asserter.by,
            ASSERTED_VIA_TRAILER: asserter.via,
            RUN_TRAILER: run_id,
        }
        subject = registration_subject(list(ids), asserter.subject())
        body = asserted_body(tests, probe.rev, moment)
        sha = self._commit(self.vcs.get_head_sha(), f"{subject}\n\n{body}", trailers)
        self.announce_asserted(Registered(sha, run_id, moment), probe, ids, asserter)
        return sha

    def announce_asserted(
        self, registered: Registered, probe: AssertionProbe, ids: Sequence[str], asserter: Asserter
    ) -> None:
        """Tell the journal what the commit `sha` registered as asserted, with what was read and
        how it was answered, once per scenario; as `announce_proved`, again after a kill between
        both (N1)."""
        for test in (probe.tests[sid] for sid in ids):
            data = {
                "commit": registered.sha,
                "by": asserter.by,
                "via": asserter.via,
                "test": test.test,
                "passed_at": probe.rev,
                "kind": test.kind,
                "interface": why_text(test.kind),
                **test.entry_point(),
                "moment": registered.moment,
                **_waited_of(test.sid, probe.waited),
                **_external_of(probe),
            }
            self._event(SCENARIO_ASSERTED, registered.run_id, test.sid, data)

    def _commit(self, parent: str, message: str, trailers: Mapping[str, str | list[str]]) -> str:
        """An empty commit on `parent`, and the branch moved to it from there."""
        candidate: Candidate = self.vcs.commit_tree(
            self.vcs.get_tree(parent), message, trailers, parent=parent, empty=True
        )
        self.vcs.advance_head(candidate.sha, expected=parent)
        return candidate.sha

    def _event(self, kind: str, run_id: str, sid: str, data: Mapping[str, object]) -> None:
        """Append the event, unless the journal already tells this scenario of this commit."""
        journal = self.audit.event_log
        told = any(
            event.type == kind
            and event.scenarioid == sid
            and event.data.get("commit") == data["commit"]
            for event in journal.events(run_id=run_id)
        )
        if not told:
            journal.append(
                new_event(self.audit.clock, kind, run_id, scenario_id=sid, data=dict(data))
            )


def _waited_of(sid: str, waited: WaitedProof | None) -> dict[str, object]:
    """The second run a registration's event keeps: the one that proved that scenario."""
    if waited is None or sid not in waited.proved:
        return {}
    return {"waited": waited.record()}


def _external_of(probe: AssertionProbe) -> dict[str, object]:
    """The services Lictor doesn't start a registration's event keeps, if there was one."""
    return {"external": list(probe.external)} if probe.external else {}


def _silent_error(downs: Sequence[ServiceDown]) -> ProbeError:
    """Why nothing was judged: the machine's, and never a candidate's, since HEAD is probed."""
    settled = settle(downs, "", None, ())
    pause = settled if isinstance(settled, ExternalPause) else ExternalPause(downs[0])
    return ProbeError(EXTERNAL_SERVICE, raise_it(pause.down.reason), True, pause)


def _passes(test: ScenarioTest) -> bool:
    return isinstance(test, TestCaseResult) and test.status == "passed"
