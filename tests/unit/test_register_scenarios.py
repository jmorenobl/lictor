"""Unit tests for registering scenarios as a person's assertion, with a test in HEAD (0.33.0)."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from lictor.application.ports import AuditSink, Clock, EventLog, SpecSource, Vcs
from lictor.application.spec_history import SpecHistory
from lictor.application.usecases.assert_scenarios import (
    AssertionProbe,
    AssertScenarios,
    ProbeError,
)
from lictor.application.usecases.register_scenarios import RegisterScenarios
from lictor.domain.assertion import Asserter, ProbedTest
from lictor.domain.errors import EnvironmentUnavailableError, SpecError
from lictor.domain.model import PreconditionProblem, Scenario, ScenarioId
from lictor.domain.rules import precondition_exit_code

SCENARIOS = [
    Scenario(ScenarioId("IVA-001"), "a", "features/iva.feature", 1, "h1"),
    Scenario(ScenarioId("IVA-002"), "b", "features/iva.feature", 2, "h2"),
    Scenario(ScenarioId("IVA-003"), "c", "features/iva.feature", 3, "h3"),
]
UNPROVED = ProbedTest("IVA-001", "unproved", "no_interface_impostor", "test_iva_001")
REOPENED = ProbedTest("IVA-002", "unproved", "respecified", "test_iva_002")
PROVED = ProbedTest("IVA-003", "proved", "proved", "test_iva_003")


def _use_case(
    *tests: ProbedTest, error: ProbeError | None = None
) -> tuple[RegisterScenarios, MagicMock, MagicMock, MagicMock]:
    vcs = MagicMock(spec=Vcs)
    vcs.status.return_value = []
    vcs.committer_identity.return_value = "Ana <ana@example.com>"
    history = MagicMock(spec=SpecHistory)
    history.spec_source = MagicMock(spec=SpecSource)
    history.spec_source.load.return_value = SCENARIOS
    history.classify.return_value = {"IVA-001": "new", "IVA-002": "reopened", "IVA-003": "new"}
    asserting = MagicMock(spec=AssertScenarios)
    asserting.project_root = Path("/p")
    asserting.probe.return_value = AssertionProbe("head", {test.sid: test for test in tests}, error)
    asserting.commit_proved.return_value = "probado"
    asserting.commit_asserted.return_value = "afirmado"
    audit = AuditSink(MagicMock(spec=EventLog), MagicMock(spec=Clock))
    return RegisterScenarios(vcs, history, audit, asserting), vcs, history, asserting


def test_the_plan_judges_the_tests_in_head_and_says_what_each_asserts() -> None:
    use_case, _, history, asserting = _use_case(UNPROVED, REOPENED)

    plan = use_case.plan(["IVA-002", "IVA-001", "IVA-002"], "register-1")

    assert plan.problems == ()
    assert plan.identity == "Ana <ana@example.com>"
    request = asserting.probe.call_args.args[0]
    assert request.run_id == "register-1"
    assert request.classes == {"IVA-002": "reopened", "IVA-001": "new"}
    assert request.scenario_ids == ["IVA-001", "IVA-002", "IVA-003"]
    assert request.scenario_files["IVA-001"] == "features/iva.feature"
    new, reopened = plan.statements()
    assert new.startswith(
        "Afirmas que el código de HEAD cumple IVA-001 y su test `test_iva_001` lo comprueba"
    )
    assert reopened.startswith("Afirmas que solo cambió la redacción de IVA-002")
    assert new.endswith("el test lo escribió una persona: Lictor no lo ha juzgado frente al rojo.")
    history.classify.assert_called_once_with({"IVA-001": "h1", "IVA-002": "h2", "IVA-003": "h3"})


def test_the_ids_go_separated_by_commas_as_run_assert_takes_them() -> None:
    """P-A6 of the 0.33.0 pass: `register PLZ-005,PLZ-006` looked for «PLZ-005,PLZ-006»."""
    use_case, _, _, asserting = _use_case(UNPROVED, REOPENED)

    plan = use_case.plan(["IVA-002, IVA-001", "IVA-002,"], "register-1")

    assert plan.problems == ()
    request = asserting.probe.call_args.args[0]
    assert request.classes == {"IVA-002": "reopened", "IVA-001": "new"}


def test_only_commas_ask_for_a_scenario() -> None:
    use_case, _, _, asserting = _use_case()

    (problem,) = use_case.plan([","], "r").problems

    assert problem.message == "Indica al menos un escenario que registrar."
    asserting.probe.assert_not_called()


def test_a_dirty_tree_is_the_repositorys_problem() -> None:
    use_case, vcs, _, asserting = _use_case()
    vcs.status.return_value = ["src/a.py"]

    (problem,) = use_case.plan(["IVA-001"], "r").problems

    assert problem.kind == "repository"
    assert "src/a.py" in problem.message
    vcs.committer_identity.assert_not_called()
    asserting.probe.assert_not_called()


def test_no_identity_is_the_machines_problem() -> None:
    use_case, vcs, _, _ = _use_case()
    vcs.committer_identity.side_effect = EnvironmentUnavailableError("sin identidad")

    assert use_case.plan(["IVA-001"], "r").problems == (
        PreconditionProblem("environment", "sin identidad"),
    )


def test_an_invalid_spec_is_the_projects_problem() -> None:
    use_case, _, history, _ = _use_case()
    history.spec_source.load.side_effect = SpecError("ID repetido")

    assert use_case.plan(["IVA-001"], "r").problems == (
        PreconditionProblem("config", "Spec inválida: ID repetido"),
    )


def test_one_scenario_that_cant_be_registered_registers_none() -> None:
    use_case, _, history, asserting = _use_case()
    history.classify.return_value = {"IVA-001": "new", "IVA-002": "green"}

    plan = use_case.plan(["IVA-001", "IVA-002"], "r")

    assert plan.probe is None
    assert [p.kind for p in plan.problems] == ["config"]
    assert "IVA-002 ya está en verde" in plan.problems[0].message
    asserting.probe.assert_not_called()


def test_a_scenario_without_a_test_sends_to_the_run() -> None:
    use_case, _, _, _ = _use_case(UNPROVED, ProbedTest("IVA-002", "no_test", "no_test"))

    plan = use_case.plan(["IVA-001", "IVA-002"], "r")

    assert plan.probe is None, "all or none: IVA-001 isn't registered either"
    assert [p.message for p in plan.problems] == [
        "IVA-002 no tiene test en HEAD. Si el código ya lo cumple, lanza `lictor run`: su driver "
        "escribirá el test y, si Lictor no puede probarlo, el run te preguntará al final"
    ]
    assert precondition_exit_code(plan.problems) == 10


@pytest.mark.parametrize(
    ("found", "told"),
    [
        (ProbedTest("IVA-001", "invalid", "interface_fixable:sobrevive", "t"), "corrígelo"),
        (ProbedTest("IVA-001", "failing", "failing:failure", "t"), "su test no pasa en HEAD"),
        (ProbedTest("IVA-001", "ambiguous", "ambiguous"), "no se puede atribuir"),
    ],
)
def test_a_test_that_cant_be_asserted_registers_nothing(found: ProbedTest, told: str) -> None:
    use_case, _, _, _ = _use_case(found, PROVED)

    plan = use_case.plan(["IVA-001", "IVA-003"], "r")

    assert plan.probe is None
    assert told in plan.problems[0].message
    assert precondition_exit_code(plan.problems) == 10


@pytest.mark.parametrize(("environment", "code"), [(True, 40), (False, 10)])
def test_a_probe_that_judged_nothing_registers_nothing(environment: bool, code: int) -> None:
    use_case, _, _, _ = _use_case(error=ProbeError("suite_caida", "se cayó", environment))

    plan = use_case.plan(["IVA-001"], "r")

    assert plan.probe is None
    assert plan.problems[0].message == "No se pudo juzgar el test en HEAD: se cayó"
    assert precondition_exit_code(plan.problems) == code


def test_what_is_proved_is_registered_apart_and_the_rest_is_asserted() -> None:
    use_case, _, _, asserting = _use_case(UNPROVED, PROVED)
    plan = use_case.plan(["IVA-001", "IVA-003"], "register-1")

    assert use_case.register_proved(plan) == "probado"
    assert use_case.execute(plan, "terminal") == "afirmado"

    asserting.commit_proved.assert_called_once_with(
        plan.probe, ["IVA-003"], "register-1", "register"
    )
    asserting.commit_asserted.assert_called_once_with(
        plan.probe,
        ["IVA-001"],
        Asserter("Ana <ana@example.com>", "terminal"),
        "register-1",
        "register",
    )


def test_nothing_to_commit_commits_nothing() -> None:
    use_case, _, _, asserting = _use_case(UNPROVED)
    plan = use_case.plan(["IVA-001"], "r")

    assert use_case.register_proved(plan) is None
    asserting.commit_proved.assert_not_called()
    proved, _, _, only = _use_case(PROVED)
    assert proved.execute(proved.plan(["IVA-003"], "r"), "terminal") is None
    only.commit_asserted.assert_not_called()


def test_a_test_the_impostor_objects_to_is_told_with_what_it_saw() -> None:
    """E11 of encina: three `register` of FIA-003 without a step, an exception or a value."""
    invalid = ProbedTest("IVA-001", "invalid", "interface_fixable:no_aserta", "t")
    failing = ProbedTest("IVA-003", "failing", "failing:failure", "t3")
    use_case, _, _, asserting = _use_case()
    asserting.probe.return_value = AssertionProbe(
        "head",
        {"IVA-001": invalid, "IVA-003": failing},
        reasons={"IVA-001": "lo que vio, en a.py:3"},
    )

    plan = use_case.plan(["IVA-001", "IVA-003"], "r")

    assert plan.probe is None
    assert plan.problems == (
        PreconditionProblem("config", "lo que vio, en a.py:3"),
        PreconditionProblem("config", "IVA-003: su test no pasa en HEAD (failure), `t3`"),
    )


def test_a_silent_service_from_outside_is_the_machines_problem() -> None:
    """0.39.0: `register` ends with 40, and registers nothing."""
    error = ProbeError("external_service", "el servicio de fuera 'app' no responde", True)
    use_case, _, _, asserting = _use_case(error=error)

    plan = use_case.plan(["IVA-001"], "r")

    assert precondition_exit_code(plan.problems) == 40
    assert "'app' no responde" in plan.problems[0].message
    asserting.commit_asserted.assert_not_called()
