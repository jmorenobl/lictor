"""The probe at the end of a run and of `register`, and the commits it leaves (0.33.0).

Against doubles of the environment, the repository and the impostor's runs: the acceptance's
report is real JUnit, read by the real reader. The graph's tests and the repro cases run it whole.
"""

from dataclasses import replace
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from lictor.adapters.readers.junit import JUnitReader
from lictor.application.interface_check import InterfaceRuns, RunBroken, SuiteRun
from lictor.application.ports import AuditSink, Clock, EventLog, SpecSource, Vcs
from lictor.application.usecases.assert_scenarios import (
    AssertionAcceptance,
    AssertionProbe,
    AssertScenarios,
    ProbeClass,
    ProbeError,
    ProbeRequest,
    Registered,
)
from lictor.application.verification_env import VerificationEnvironment
from lictor.domain.assertion import Asserter, ProbedTest
from lictor.domain.departures import Departure
from lictor.domain.driver_measures import (
    PROBE_BATCHES,
    PROBE_CROWDED,
    Crowded,
    crowded_from_record,
)
from lictor.domain.entry_points import EntryPoint, EntryTarget, ScenarioStep
from lictor.domain.errors import UnattendedAssertionError
from lictor.domain.external_service import ExternalServiceDownError, Unanswered
from lictor.domain.interface_proof import (
    HANDED,
    ONLY_FROM_A_GIVEN,
    InterfaceImpostor,
    InterfaceProof,
    out_of_process_note,
    unproved_reason,
)
from lictor.domain.model import Candidate, CommandOutput, TestCaseResult
from lictor.domain.person_tests import HELD_FAILED, WaitedProof, WaitRules
from lictor.domain.progress import red_interference_text
from lictor.domain.red_batches import PhaseBatch, batch_record
from lictor.domain.services import ServiceDown, ServiceUse, service_not_answering
from lictor.domain.waited_proof import WaitedOutcome
from tests.readers import all_readers

IDS = ["IVA-001", "IVA-002", "IVA-003"]
PASSED = '<testcase name="test_{n}" classname="t" />'
FAILED = '<testcase name="test_{n}" classname="t"><failure message="m">x</failure></testcase>'


def _report(**cases: str) -> str:
    body = "".join(case.format(n=name) for name, case in cases.items())
    return f'<testsuites><testsuite name="s">{body}</testsuite></testsuites>'


def _use_case(
    tmp_path: Path,
    report: str,
    *,
    impostor: bool = True,
    returncode: int = 0,
    tampered: list[str] | None = None,
) -> tuple[AssertScenarios, MagicMock, MagicMock, MagicMock]:
    environment = MagicMock(spec=VerificationEnvironment)
    environment.ensure.return_value = None
    vcs = MagicMock(spec=Vcs)
    vcs.get_head_sha.return_value = "head"
    vcs.get_tree.return_value = "arbol"
    vcs.commit_tree.return_value = Candidate("nuevo", "arbol", "head")
    event_log = MagicMock(spec=EventLog)
    event_log.events.return_value = []
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-12-08T10:00:00Z"
    face = InterfaceImpostor(variable="V", control="control", modes=("cero",))
    use_case = AssertScenarios(
        environment,
        vcs,
        replace(all_readers(), junit=JUnitReader()),
        AuditSink(event_log, clock),
        AssertionAcceptance(
            project_root=tmp_path,
            acceptance_run="acceptance-runner {out}",
            interface_impostor=face if impostor else None,
        ),
    )
    interface = MagicMock()

    def run_suite(_setup: Any, out_file: Path, _tree: Path) -> Any:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(report, encoding="utf-8")
        return SuiteRun(["acceptance-runner"], CommandOutput(returncode, "", ""), tampered or [])

    interface.run_suite.side_effect = run_suite
    interface.prove.return_value = InterfaceRuns({}, {}, {})
    use_case.interface = interface
    return use_case, vcs, event_log, interface


def _probe(use_case: AssertScenarios, **classes: Any) -> AssertionProbe:
    return use_case.probe(ProbeRequest("r1", classes, IDS))


def test_a_new_test_that_passes_goes_to_the_interface_and_only_it(tmp_path: Path) -> None:
    report = _report(iva_001=PASSED, iva_002=PASSED, iva_003=FAILED)
    use_case, _, _, interface = _use_case(tmp_path, report)
    interface.prove.return_value = InterfaceRuns({"IVA-001": InterfaceProof("probado")}, {}, {})

    probe = _probe(use_case, **{"IVA-001": "new", "IVA-002": "reopened", "IVA-003": "new"})

    assert probe.error is None
    assert probe.rev == "head"
    assert probe.tests == {
        "IVA-001": ProbedTest("IVA-001", "proved", "proved", "test_iva_001"),
        "IVA-002": ProbedTest("IVA-002", "unproved", "respecified", "test_iva_002"),
        "IVA-003": ProbedTest("IVA-003", "failing", "failing:failure", "test_iva_003"),
    }
    proving = interface.prove.call_args.args[0]
    assert list(proving.ids) == ["IVA-001"], "never a reopened one, nor one that fails"
    assert proving.rev == "head"
    assert (tmp_path / ".lictor" / "runs" / "r1" / "assert" / "acceptance.log").is_file()


def test_without_an_impostor_nothing_is_proved(tmp_path: Path) -> None:
    use_case, _, _, interface = _use_case(tmp_path, _report(iva_001=PASSED), impostor=False)

    probe = _probe(use_case, **{"IVA-001": "new"})

    assert probe.tests["IVA-001"].kind == "no_interface_impostor"
    interface.prove.assert_not_called()


def test_a_test_missing_or_shared_is_found_by_its_id(tmp_path: Path) -> None:
    use_case, _, _, _ = _use_case(tmp_path, _report(iva_001_iva_002=PASSED))

    probe = _probe(use_case, **{"IVA-001": "new", "IVA-003": "new"})

    assert probe.having("ambiguous") == [ProbedTest("IVA-001", "ambiguous", "ambiguous")]
    assert probe.having("no_test") == [ProbedTest("IVA-003", "no_test", "no_test")]


def test_a_suite_that_crashed_judges_nothing(tmp_path: Path) -> None:
    use_case, _, _, _ = _use_case(tmp_path, "no es xml", returncode=2)

    probe = _probe(use_case, **{"IVA-001": "new"})

    assert probe.error is not None
    assert (probe.error.kind, probe.error.environment) == ("suite_caida", False)
    assert probe.tests == {}


def test_a_probe_whose_service_was_not_there_told_nothing(tmp_path: Path) -> None:
    use_case, _, _, interface = _use_case(tmp_path, _report(iva_001=PASSED))
    down = ServiceDown("db", "no respondió")
    interface.run_suite.side_effect = None
    interface.run_suite.return_value = SuiteRun(["acceptance-runner"], None, [], down)

    probe = _probe(use_case, **{"IVA-001": "new"})

    assert probe.error is not None
    assert (probe.error.kind, probe.error.environment) == ("servicio", False)
    assert "no dijo nada" in probe.error.cause
    assert "'db'" in probe.error.cause
    assert probe.tests == {}
    interface.prove.assert_not_called()


def test_a_suite_that_tampered_judges_nothing(tmp_path: Path) -> None:
    use_case, _, _, _ = _use_case(tmp_path, _report(iva_001=PASSED), tampered=[".git/config"])

    probe = _probe(use_case, **{"IVA-001": "new"})

    assert probe.error is not None
    assert probe.error.kind == "L0-estado"


def test_an_environment_that_cant_be_built_is_the_machines(tmp_path: Path) -> None:
    use_case, _, _, interface = _use_case(tmp_path, _report(iva_001=PASSED))
    environment = use_case.environment
    assert isinstance(environment, MagicMock)
    environment.ensure.return_value = "sin entorno"

    probe = _probe(use_case, **{"IVA-001": "new"})

    assert probe.error is not None
    assert (probe.error.cause, probe.error.environment) == ("sin entorno", True)
    interface.run_suite.assert_not_called()


@pytest.mark.parametrize(
    "ran",
    [
        RunBroken("L0-entorno", "cambió el entorno"),
        InterfaceRuns({}, {}, {}, untold=("el control se cayó",)),
    ],
)
def test_an_impostor_that_broke_or_told_nothing_judges_nothing(
    tmp_path: Path, ran: InterfaceRuns | RunBroken
) -> None:
    use_case, _, _, interface = _use_case(tmp_path, _report(iva_001=PASSED))
    interface.prove.return_value = ran

    probe = _probe(use_case, **{"IVA-001": "new"})

    assert probe.error is not None
    assert probe.tests == {}


def test_the_proved_commit_carries_the_proof_and_the_run(tmp_path: Path) -> None:
    use_case, vcs, event_log, _ = _use_case(tmp_path, "")
    probe = AssertionProbe("probada", {})

    sha = use_case.commit_proved(probe, ["IVA-001"], "r1", "pause")

    assert sha == "nuevo"
    _, message, trailers = vcs.commit_tree.call_args.args
    assert vcs.commit_tree.call_args.kwargs == {"parent": "probada", "empty": True}
    vcs.get_tree.assert_called_once_with("probada")
    assert message.endswith(
        "Probado por el impostor de la interfaz al final (pausa al final de la ejecución)."
    )
    assert trailers == {
        "Scenario": ["IVA-001"],
        "Lictor-Collateral": "probada",
        "Lictor-Proof": "interfaz",
        "Lictor-Run": "r1",
    }
    vcs.advance_head.assert_called_once_with("nuevo", expected="probada")
    [green] = [call.args[0] for call in event_log.append.call_args_list]
    assert (green.type, green.scenarioid) == ("lictor.scenario.green.v1", "IVA-001")
    assert green.data["proof"] == "interface"


ANA_AT_TERMINAL = Asserter("Ana <ana@x>", "terminal")


def test_the_asserted_commit_carries_who_how_and_what_they_read(tmp_path: Path) -> None:
    """0.38.1: with git's identity, how the answer arrived, in the trailers and in the event."""
    use_case, vcs, event_log, _ = _use_case(tmp_path, "")
    test = ProbedTest("IVA-002", "unproved", "respecified", "test_iva_002")
    probe = AssertionProbe("0123456789abcdef", {"IVA-002": test})

    use_case.commit_asserted(probe, ["IVA-002"], ANA_AT_TERMINAL, "r1", "pause")

    _, message, trailers = vcs.commit_tree.call_args.args
    assert vcs.commit_tree.call_args.kwargs == {"parent": "head", "empty": True}
    assert trailers == {
        "Scenario": ["IVA-002"],
        "Lictor-Asserted-By": "Ana <ana@x>",
        "Lictor-Asserted-Via": "terminal",
        "Lictor-Run": "r1",
    }
    assert message.startswith("test(IVA-002): afirmado en un terminal\n\n")
    assert "IVA-002: test `test_iva_002`; pasó en 0123456789ab; interfaz: cambió su" in message
    [asserted] = [call.args[0] for call in event_log.append.call_args_list]
    assert asserted.type == "lictor.scenario.asserted.v1"
    assert asserted.data["by"] == "Ana <ana@x>"
    assert asserted.data["via"] == "terminal"
    assert asserted.data["test"] == "test_iva_002"
    assert asserted.data["passed_at"] == "0123456789abcdef"
    assert asserted.data["kind"] == "respecified"
    assert asserted.data["moment"] == "pause"


def test_a_registration_is_told_once_per_scenario_and_commit(tmp_path: Path) -> None:
    """N1: a pass repeated after a kill tells the journal what it missed, and nothing twice."""
    use_case, _, event_log, _ = _use_case(tmp_path, "")
    told = use_case.commit_proved(AssertionProbe("probada", {}), ["IVA-001"], "r1", "pause")
    [green] = [call.args[0] for call in event_log.append.call_args_list]
    event_log.events.return_value = [green]

    use_case.announce_proved(
        Registered(told, "r1", "pause"), ["IVA-001", "IVA-003"], AssertionProbe("x")
    )
    use_case.announce_proved(Registered("otro", "r1", "pause"), ["IVA-001"], AssertionProbe("x"))

    appended = [call.args[0] for call in event_log.append.call_args_list]
    assert [(e.scenarioid, e.data["commit"]) for e in appended] == [
        ("IVA-001", told),
        ("IVA-003", told),
        ("IVA-001", "otro"),
    ]
    event_log.events.assert_called_with(run_id="r1")


_PROVED = WaitedProof(("IVA-001", "IVA-002"), {"IVA-002": HELD_FAILED}, "h", 2, "w/2")


def _waited_use_case(tmp_path: Path, outcome: WaitedOutcome) -> tuple[AssertScenarios, MagicMock]:
    use_case, _, _, _ = _use_case(tmp_path, _report(iva_001=PASSED, iva_002=PASSED))
    waited = MagicMock()
    waited.prove.return_value = outcome
    use_case.waited = waited
    return use_case, waited


def _waited_probe(use_case: AssertScenarios) -> AssertionProbe:
    rules = WaitRules.of([], IDS)
    classes: dict[str, ProbeClass] = {"IVA-001": "reopened", "IVA-002": "reopened"}
    return use_case.probe(ProbeRequest("r1", classes, IDS, waits=rules))


@pytest.mark.parametrize("kind", ["L0-estado", "L0-entorno", "suite_caida"])
def test_a_second_run_that_changed_the_state_or_told_nothing_judges_nothing(
    tmp_path: Path, kind: str
) -> None:
    """M16 of the review of 0.34.0 B: what the probe does with a second run that rejects."""
    use_case, _ = _waited_use_case(tmp_path, WaitedOutcome(WaitedProof(()), kind, "cambió"))

    probe = _waited_probe(use_case)

    assert probe.error == ProbeError(kind, "cambió")
    assert probe.tests == {}


def test_what_the_second_run_holds_waits_and_what_it_proved_stays(tmp_path: Path) -> None:
    use_case, waited = _waited_use_case(tmp_path, WaitedOutcome(_PROVED))

    probe = _waited_probe(use_case)

    assert list(waited.prove.call_args.args[0].candidates) == ["IVA-001", "IVA-002"]
    assert probe.tests["IVA-001"].outcome == "unproved"
    assert probe.tests["IVA-002"].outcome == "waited"
    assert probe.waited == _PROVED
    assert AssertionProbe.of(probe.record(), probe.tests) == probe, "the state keeps it whole"


def test_a_registration_keeps_the_second_run_that_proved_it(tmp_path: Path) -> None:
    """M7 of the review of 0.34.0 B: the journal tells why a green a person's test waited for
    is green without its implementer, at the end of a run and in `register`."""
    use_case, _, event_log, _ = _use_case(tmp_path, "")
    test = ProbedTest("IVA-001", "unproved", "respecified", "test_iva_001")
    probe = AssertionProbe("head", {"IVA-001": test, "IVA-003": test}, waited=_PROVED)

    use_case.commit_proved(probe, ["IVA-001", "IVA-003"], "r1", "register")
    use_case.commit_asserted(probe, ["IVA-001"], ANA_AT_TERMINAL, "r1", "pause")

    events = [call.args[0] for call in event_log.append.call_args_list]
    assert [(e.scenarioid, e.data.get("waited")) for e in events] == [
        ("IVA-001", _PROVED.record()),
        ("IVA-003", None),  # no test waited for it
        ("IVA-001", _PROVED.record()),
    ]


def test_the_probe_names_each_test_by_its_identity_and_tells_a_run_that_ran_more(
    tmp_path: Path,
) -> None:
    report = _report(iva_001=PASSED, iva_002=PASSED)
    use_case, _, event_log, interface = _use_case(tmp_path, report)
    interface.crowded = [Crowded("viejo", 1, 9)]
    seen: list[Any] = []

    def prove(proving: Any) -> InterfaceRuns:
        seen.append(proving.setup.identities)
        interface.crowded.append(Crowded("impostor-1-solos", 2, 7))
        return InterfaceRuns({"IVA-001": InterfaceProof("probado")}, {}, {})

    interface.prove.side_effect = prove

    probe = _probe(use_case, **{"IVA-001": "new", "IVA-002": "new"})

    assert seen == [{"IVA-001": ("t", "test_iva_001"), "IVA-002": ("t", "test_iva_002")}]
    assert probe.crowded == (Crowded("impostor-1-solos", 2, 7),), "never one of an earlier step"
    told = [
        e for e in [c.args[0] for c in event_log.append.call_args_list] if e.type == PROBE_CROWDED
    ]
    assert len(told) == 1
    assert crowded_from_record(told[0].data["crowded"]) == probe.crowded


def test_a_probe_whose_runs_were_alone_tells_nothing(tmp_path: Path) -> None:
    use_case, _, event_log, interface = _use_case(tmp_path, _report(iva_001=PASSED))
    interface.crowded = [Crowded("viejo", 1, 9)]

    probe = _probe(use_case, **{"IVA-001": "new"})

    assert probe.crowded == ()
    assert not [
        e for e in [c.args[0] for c in event_log.append.call_args_list] if e.type == PROBE_CROWDED
    ]


def test_the_probe_tells_its_batches_and_an_interference_among_them(tmp_path: Path) -> None:
    """0.38.2, invariant 9: an interference the probe saw turned parallel off; it is told, and
    a batch of an earlier step is never among them."""
    use_case, _, event_log, interface = _use_case(tmp_path, _report(iva_001=PASSED))
    interface.batch_facts = [PhaseBatch("stubs", 3)]

    def prove(_proving: Any) -> InterfaceRuns:
        interface.batch_facts.append(PhaseBatch("interface", 3, interfered=True))
        return InterfaceRuns({"IVA-001": InterfaceProof("probado")}, {}, {})

    interface.prove.side_effect = prove

    _probe(use_case, **{"IVA-001": "new"})

    events = [c.args[0] for c in event_log.append.call_args_list]
    [told] = [e for e in events if e.type == PROBE_BATCHES]
    assert told.data["phases"] == batch_record([PhaseBatch("interface", 3, interfered=True)])
    assert str(told.data["step"]).startswith(".lictor/runs/")
    assert "se pisaron (interfaz)" in (red_interference_text(told.data) or "")


def test_a_probe_without_batches_tells_none(tmp_path: Path) -> None:
    use_case, _, event_log, interface = _use_case(tmp_path, _report(iva_001=PASSED))
    interface.batch_facts = [PhaseBatch("stubs", 3)]

    _probe(use_case, **{"IVA-001": "new"})

    assert not [
        e for e in [c.args[0] for c in event_log.append.call_args_list] if e.type == PROBE_BATCHES
    ]


@pytest.mark.parametrize(
    "proof",
    [
        InterfaceProof("no_llama"),
        InterfaceProof("no_llama", ONLY_FROM_A_GIVEN),
        InterfaceProof("no_llama", HANDED, ("typer",)),
        InterfaceProof("sobrevive", "cero"),
        InterfaceProof("no_aserta", "ValidationError en un Cuando, en engine.py:38"),
        InterfaceProof("fuera_del_entonces", "una aserción de un Cuando"),
        InterfaceProof("ignora_el_valor", "un Entonces recibe «3»"),
    ],
    ids=lambda proof: f"{proof.outcome}-{proof.detail[:7]}",
)
def test_what_the_impostor_saw_is_kept_in_memory_as_the_driver_is_told_it(
    tmp_path: Path, proof: InterfaceProof
) -> None:
    """0.38.3, E11: the text of `unproved_reason`, and the state still keeps none."""
    use_case, _, _, interface = _use_case(tmp_path, _report(iva_001=PASSED, iva_002=PASSED))
    oracle = replace(use_case.acceptance.oracle, writable=("src/",))
    use_case.acceptance = replace(use_case.acceptance, oracle=oracle)
    proofs = {"IVA-001": proof, "IVA-002": InterfaceProof("probado")}
    interface.prove.return_value = InterfaceRuns(proofs, {}, {})

    probe = _probe(use_case, **{"IVA-001": "new", "IVA-002": "new", "IVA-003": "new"})

    told = unproved_reason("IVA-001", "test_iva_001", proof, ("src/",), "pasa en HEAD")
    assert probe.reasons == {"IVA-001": told}
    assert told.startswith("El test test_iva_001 del escenario IVA-001 pasa en HEAD")
    record = probe.record()
    assert record == replace(probe, reasons={}).record()
    assert AssertionProbe.of(record, probe.tests).reasons == {}


def test_what_only_a_person_decides_has_no_reason(tmp_path: Path) -> None:
    use_case, _, _, interface = _use_case(tmp_path, _report(iva_001=PASSED))
    interface.prove.return_value = InterfaceRuns({"IVA-001": InterfaceProof("a_traves")}, {}, {})

    probe = _probe(use_case, **{"IVA-001": "new"})

    assert probe.tests["IVA-001"].outcome == "unproved"
    assert probe.reasons == {}


@pytest.mark.parametrize(
    ("classes", "outcome"),
    [
        ({"IVA-001": "new"}, WaitedOutcome(_PROVED)),
        ({"IVA-001": "new", "IVA-002": "reopened"}, WaitedOutcome(_PROVED)),
        (
            {"IVA-001": "new", "IVA-002": "reopened"},
            WaitedOutcome(WaitedProof(()), "suite_caida", "se cayó"),
        ),
    ],
    ids=["no-second-run", "held", "rejected"],
)
def test_the_second_run_keeps_what_the_impostor_saw(
    tmp_path: Path, classes: dict[str, ProbeClass], outcome: WaitedOutcome
) -> None:
    use_case, waited = _waited_use_case(tmp_path, outcome)
    interface = cast(MagicMock, use_case.interface)
    interface.prove.return_value = InterfaceRuns(
        {"IVA-001": InterfaceProof("sobrevive", "cero")}, {}, {}
    )

    probe = use_case.probe(ProbeRequest("r1", classes, IDS, waits=WaitRules.of([], IDS)))

    assert waited.prove.called is (len(classes) > 1)
    assert list(probe.reasons) == ["IVA-001"]


# --- 0.39.0 (ADR-0031): a service Lictor doesn't start --------------------------------------
_SILENT = ServiceDown("app", service_not_answering("app", 10, ""), external=True)


def test_a_probe_without_its_service_from_outside_is_the_machines(tmp_path: Path) -> None:
    use_case, _, _, interface = _use_case(tmp_path, _report(iva_001=PASSED))
    fell = replace(_SILENT, answered=True, order="acceptance", after=True)
    interface.run_suite.side_effect = ExternalServiceDownError([_SILENT, fell])

    probe = _probe(use_case, **{"IVA-001": "new"})

    assert probe.error is not None
    assert (probe.error.kind, probe.error.environment) == ("external_service", True)
    assert "levántalo y vuelve a lanzar" in probe.error.cause
    assert probe.error.external is not None
    assert probe.error.external.remember == Unanswered("app", ""), "HEAD never pays"
    assert probe.tests == {}


def test_what_a_probe_registers_names_the_services_from_outside(tmp_path: Path) -> None:
    use_case, _, event_log, interface = _use_case(tmp_path, _report(iva_001=PASSED))
    interface.prove.return_value = InterfaceRuns({"IVA-001": InterfaceProof("probado")}, {}, {})
    run_suite = interface.run_suite.side_effect

    def used(*args: Any) -> Any:
        interface.service_uses = [ServiceUse("app", probes=2), ServiceUse("db", starts=1)]
        return run_suite(*args)

    interface.run_suite.side_effect = used
    probe = _probe(use_case, **{"IVA-001": "new", "IVA-003": "new"})
    kept = AssertionProbe.of(probe.record(), probe.tests)
    use_case.commit_proved(kept, ["IVA-001"], "r1", "pause")
    use_case.commit_asserted(kept, ["IVA-003"], ANA_AT_TERMINAL, "r1", "pause")

    assert probe.external == ("app",)
    told = [call.args[0] for call in event_log.append.call_args_list]
    assert [(e.type.split(".")[-2], e.data["external"]) for e in told] == [
        ("green", ["app"]),
        ("asserted", ["app"]),
    ]


def test_without_one_nothing_is_told_of_it(tmp_path: Path) -> None:
    use_case, _, event_log, _ = _use_case(tmp_path, _report(iva_001=PASSED))
    probe = AssertionProbe("head", {})

    use_case.commit_proved(probe, ["IVA-001"], "r1", "pause")

    assert "external" not in probe.record()
    assert "external" not in event_log.append.call_args.args[0].data


_CLI = EntryPoint("cli", "cli", EntryTarget("app.main", "main"), (), ("con la CLI",), "")


@pytest.mark.parametrize(
    ("points", "observed", "outcomes"),
    [
        ((_CLI,), True, {"IVA-001": "invalid", "IVA-002": "proved", "IVA-003": "unproved"}),
        ((_CLI,), False, {"IVA-001": "proved", "IVA-002": "proved", "IVA-003": "unproved"}),
        ((), True, {"IVA-001": "proved", "IVA-002": "proved", "IVA-003": "unproved"}),
    ],
    ids=["beneath", "a profile that can't observe", "no points"],
)
def test_the_probe_s_control_says_which_new_tests_go_in_beneath_their_point(
    tmp_path: Path, points: tuple[EntryPoint, ...], observed: bool, outcomes: dict[str, str]
) -> None:
    """0.39.0 (ADR-0029): with no run of its own, and never of a reopened one."""
    report = _report(iva_001=PASSED, iva_002=PASSED, iva_003=PASSED)
    use_case, _, _, interface = _use_case(tmp_path, report)
    face = InterfaceImpostor("V", "control", ("cero",), entries=observed)
    use_case.acceptance = replace(use_case.acceptance, interface_impostor=face, entry_points=points)
    use_case.spec_source = MagicMock(spec=SpecSource)
    use_case.spec_source.steps.return_value = {
        sid: (ScenarioStep(0, "when", 7, "entra con la CLI"),) for sid in IDS
    }
    seen = {
        sid: TestCaseResult(
            "t",
            properties={
                "lictor.interface.entered": entered,
                "lictor.interface.last_step": "0",
                "lictor.interface.entries": "cli:envuelta",
            },
        )
        for sid, entered in (("IVA-001", ""), ("IVA-002", "0:when:cli"))
    }
    proofs = {sid: InterfaceProof("probado") for sid in seen}
    interface.prove.return_value = InterfaceRuns(proofs, seen, {})

    probe = _probe(use_case, **{"IVA-001": "new", "IVA-002": "new", "IVA-003": "reopened"})

    assert {sid: test.outcome for sid, test in probe.tests.items()} == outcomes
    proving = interface.prove.call_args.args[0]
    assert list(proving.ids) == ["IVA-001", "IVA-002"], "its selection is what it was"
    assert tuple(proving.entries) == points
    assert probe.reasons == {}, "the reason of an entry is in its kind"
    if "invalid" in outcomes.values():
        assert probe.tests["IVA-001"].kind == "entry_point:cli:7"
    else:
        use_case.spec_source.steps.assert_not_called()


_REMOTE = EntryPoint("instalacion", "http", None, ("instancia",), ("en la instalación",), "")


@pytest.mark.parametrize("points", [(_REMOTE,), (_CLI, _REMOTE)], ids=["alone", "beside-one"])
def test_an_assertion_names_the_point_outside_its_scenario_names(
    tmp_path: Path, points: tuple[EntryPoint, ...]
) -> None:
    """P4b: in what is asked, the event and the commit; with nothing to observe too."""
    use_case, vcs, event_log, interface = _use_case(
        tmp_path, _report(iva_001=PASSED, iva_002=PASSED)
    )
    face = InterfaceImpostor("V", "control", ("cero",), entries=True)
    use_case.acceptance = replace(use_case.acceptance, interface_impostor=face, entry_points=points)
    use_case.spec_source = MagicMock(spec=SpecSource)
    use_case.spec_source.steps.return_value = {
        "IVA-001": (ScenarioStep(0, "when", 7, "entra en la instalación"),),
        "IVA-002": (ScenarioStep(0, "when", 9, "entra"),),
    }
    left = InterfaceProof(
        "fuera_del_proceso", "sin_valores", left=(Departure("when", "launch", "kubectl"),)
    )
    seen = {sid: TestCaseResult("t") for sid in ("IVA-001", "IVA-002")}
    interface.prove.return_value = InterfaceRuns(dict.fromkeys(seen, left), seen, {})

    probe = _probe(use_case, **{"IVA-001": "new", "IVA-002": "new"})

    assert {sid: test.by for sid, test in probe.tests.items()} == {
        "IVA-001": ("instalacion",),
        "IVA-002": (),
    }
    assert "Su escenario nombra `instalacion`, que corre" in probe.notes[0]
    assert "Su escenario nombra" not in probe.notes[1]
    use_case.commit_asserted(probe, ["IVA-001", "IVA-002"], ANA_AT_TERMINAL, "r1", "pause")
    told = {
        event.scenarioid: event.data.get("entry_point")
        for call in event_log.append.call_args_list
        if (event := call.args[0]).type == "lictor.scenario.asserted.v1"
    }
    assert told == {"IVA-001": ["instalacion"], "IVA-002": None}
    assert "afirmado por `instalacion`" in str(vcs.commit_tree.call_args)


def test_no_commit_says_nobody_answered_for_what_only_a_terminal_asserts(tmp_path: Path) -> None:
    """The third closure (0.39.0): whoever signs refuses it, whatever let it get there."""
    use_case, vcs, event_log, _ = _use_case(tmp_path, "")
    tests = {
        "IVA-001": ProbedTest("IVA-001", "unproved", "respecified", "t1"),
        "IVA-002": ProbedTest("IVA-002", "unproved", "interface_final:pasa_con_otro_valor", "t2"),
    }
    probe = AssertionProbe("head", tests)
    unattended = replace(ANA_AT_TERMINAL, via="unattended")

    with pytest.raises(UnattendedAssertionError, match="IVA-002 no se afirma sin terminal"):
        use_case.commit_asserted(probe, ["IVA-001", "IVA-002"], unattended, "r1", "pause")

    vcs.commit_tree.assert_not_called()
    event_log.append.assert_not_called()
    assert use_case.commit_asserted(probe, ["IVA-001"], unattended, "r1", "pause") == "nuevo"
    assert use_case.commit_asserted(probe, ["IVA-002"], ANA_AT_TERMINAL, "r1", "pause") == "nuevo"


def test_what_lictor_saw_of_what_a_person_asserts_is_kept_in_memory(tmp_path: Path) -> None:
    use_case, _, _, interface = _use_case(tmp_path, _report(iva_001=PASSED, iva_002=PASSED))
    outside = InterfaceProof(
        "fuera_del_proceso", "sin_valores", left=(Departure("when", "launch", "kubectl"),)
    )
    proofs = {"IVA-001": outside, "IVA-002": InterfaceProof("sobrevive", "cero")}

    def prove(*_args: Any) -> InterfaceRuns:
        interface.service_uses = [ServiceUse("instancia", probes=2)]
        return InterfaceRuns(proofs, {}, {})

    interface.prove.side_effect = prove

    probe = _probe(use_case, **{"IVA-001": "new", "IVA-002": "new"})

    assert probe.notes == (out_of_process_note("IVA-001", outside, ("instancia",)),)
    assert probe.record() == replace(probe, notes=()).record()
