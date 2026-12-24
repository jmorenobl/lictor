"""The second run of the blocking controls before a green without its implementer (ADR-0026).

Each pass runs, in a clean clone of the commit and inside `IntegritySnapshot`, the blocking JUnit
controls of the attempt where a test waited for a candidate, with `LICTOR_DUE` the list of the
verification that accepted them plus exactly the candidates still accepted. A pass that holds
some (`held_in_run`) is repeated without them, until one proves the rest or none is left: at
most one pass per candidate. What the tests say never rejects the attempt or the seal; a change
of the run's state or of the environment does, as under any command that runs project code.

Each pass leaves its reports in a folder of its own under the step, so it never overwrites the
first run's `control_<id>.xml`.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from lictor.application.clean_turns import verification_clone
from lictor.application.integrity import IntegritySnapshot, describe_tampering
from lictor.application.ports import ReportReaders, Vcs, VerificationCommands
from lictor.application.run_files import relative_to_project
from lictor.application.usecases.check_project import (
    CheckProject,
    CheckProjectRequest,
    CheckProjectResult,
)
from lictor.application.verification_env import EnvironmentRunner
from lictor.domain.external_service import EXTERNAL_SERVICE
from lictor.domain.person_tests import WaitedProof, WaitingTest, WaitRules
from lictor.domain.services import ServiceDown, ServiceUse, merge_uses
from lictor.domain.waited_proof import (
    SUITE_CRASHED,
    WaitedOutcome,
    WaitedRequest,
    all_waits,
    held_in_run,
    junit_blocking,
    untold,
    untold_reason,
    waited_candidates,
    waited_controls,
)


@dataclass(frozen=True)
class _Rejected:
    """A pass that changed what no test result may, the run's state or its environment; or that a
    service Lictor doesn't start kept from telling anything (0.39.0)."""

    failed_at: str
    reason: str
    services: tuple[ServiceUse, ...]
    downs: tuple[ServiceDown, ...] = ()

    def outcome(self, proof: WaitedProof, uses: tuple[ServiceUse, ...]) -> WaitedOutcome:
        return WaitedOutcome(proof, self.failed_at, self.reason, uses, self.downs)


class WaitedRun:
    """Prove, without any agent, the candidates a person's test waits for (ADR-0026, 3)."""

    def __init__(
        self,
        environment: VerificationCommands,
        readers: ReportReaders,
        vcs: Vcs,
        project_root: Path,
    ) -> None:
        self.environment = environment
        self.readers = readers
        self.vcs = vcs
        self.project_root = project_root

    def prove(self, request: WaitedRequest) -> WaitedOutcome:
        """Hold every candidate no pass with exactly the accepted ones due could prove."""
        waits = request.waits
        uses: tuple[ServiceUse, ...] = ()
        if waits is None:
            # Nothing tells who waits: a pass with the list alone, as the verification had it.
            found = self._pass(request, request.rules, junit_blocking(request.controls), "0")
            if isinstance(found, _Rejected):
                return found.outcome(WaitedProof(()), found.services)
            uses = found.services
            crashed = untold(found.controls)
            if crashed:
                # Fail closed: a test that waits in a control that fell wasn't seen.
                return WaitedOutcome(WaitedProof(()), SUITE_CRASHED, untold_reason(crashed), uses)
            waits = all_waits(found.controls)
        return self._passes(request, waits, uses)

    def _passes(
        self,
        request: WaitedRequest,
        waits: Sequence[WaitingTest],
        uses: tuple[ServiceUse, ...],
    ) -> WaitedOutcome:
        """The passes, one per set of candidates still accepted; `uses` is what the services of
        the one that found the tests did, which theirs add to."""
        candidates = waited_candidates(request.candidates, waits)
        accepted = list(candidates)
        held: dict[str, str] = {}
        rules, passes = request.rules, 0
        while accepted:
            passes += 1
            rules = request.rules.proving_with(accepted)
            controls = waited_controls(waits, accepted, request.controls)
            ran = self._pass(request, rules, controls, str(passes))
            uses = merge_uses(uses, ran.services)
            if isinstance(ran, _Rejected):
                proof = WaitedProof(candidates, held, rules.hash, passes)
                return ran.outcome(proof, uses)
            found = held_in_run(ran.controls, waits, accepted)
            if not found:
                break
            held.update(found)
            accepted = [sid for sid in accepted if sid not in found]
        evidence = self._evidence(request, str(passes)) if passes else None
        shown = relative_to_project(evidence, self.project_root) if evidence else None
        proof = WaitedProof(candidates, held, rules.hash, passes, shown)
        return WaitedOutcome(proof, services=uses)

    def _evidence(self, request: WaitedRequest, name: str) -> Path:
        return request.evidence_dir / name

    def _pass(
        self, request: WaitedRequest, rules: WaitRules, control_ids: Sequence[str], name: str
    ) -> CheckProjectResult | _Rejected:
        """One run of those controls over the commit: its results, or what rejects; with what
        their services did either way."""
        evidence = self._evidence(request, name)
        evidence.mkdir(parents=True, exist_ok=True)
        # A minimum score doesn't apply: only what the tests say decides.
        controls = [replace(control, min_score=None) for control in request.controls]
        snapshot = IntegritySnapshot(self.project_root / ".lictor", self.project_root, self.vcs)
        with verification_clone(self.vcs, request.rev, self.project_root) as clone:
            result = CheckProject(
                EnvironmentRunner(self.environment), self.readers, self.environment, vcs=self.vcs
            ).execute(
                CheckProjectRequest(
                    project_root=self.project_root,
                    controls=controls,
                    control_ids=control_ids,
                    clone=clone,
                    evidence_dir=evidence,
                    keep_going=True,
                    installed_plugins=self.environment.installed_plugins,
                    waits=rules,
                )
            )
        snapshot.verify_and_restore()
        if snapshot.changes:
            return _Rejected("L0-estado", describe_tampering(snapshot.changes), result.services)
        env_problem = self.environment.ensure(request.run_id)
        if env_problem:
            return _Rejected("L0-entorno", env_problem, result.services)
        downs = tuple(result.external.values())
        if downs:
            return _Rejected(EXTERNAL_SERVICE, downs[0].reason, result.services, downs)
        return result
