"""What a person asserts at the end of a run or with `register`, and only a person (0.33.0)."""

from dataclasses import replace

import pytest

from lictor.domain.assertion import (
    AGENT_NOTE,
    ANSWERED,
    DELEGATED_AGENT_NOTE,
    NO_DELEGATION,
    NO_TERMINAL_REFUSED,
    NO_VIA_NOTE,
    STOPPING,
    UNATTENDED_YES,
    YES_REFUSED,
    Asserter,
    AssertionDecision,
    Delegation,
    ProbedTest,
    allows_nothing,
    asserted_body,
    asserted_how,
    assertion_text,
    assertion_verdict,
    awaited,
    awaiting_assertion,
    claim_text,
    confirmation,
    confirmation_refusal,
    decided_line,
    decided_record,
    delegation,
    gap_reason,
    given_decision,
    held_at_end,
    how_note,
    last_asserted,
    moved_reason,
    not_unattended,
    options_problem,
    pause_text,
    paused_line,
    probe_error_reason,
    probed,
    problem_text,
    proved_body,
    proved_subject,
    refusal_text,
    stop_reason,
    terminal_only,
    terminal_only_text,
    unasked_note,
    unattended_check,
    unattended_line,
    unattended_start,
    uncalled_note,
    unfinished_scenarios,
    waited_test,
    waiting_tests,
    why_text,
)
from lictor.domain.conflict_pause import SEALED_CONFLICT
from lictor.domain.controls import ACCEPTANCE_ID
from lictor.domain.driver_verdict import verdict_of
from lictor.domain.entry_points import (
    Entered,
    EntryFacts,
    EntryOutcome,
    EntryPoint,
    EntryTarget,
    ScenarioStep,
    entry_outcome,
)
from lictor.domain.excluded import REMEDY
from lictor.domain.interface_proof import InterfaceProof, ProofOutcome, interface_proof
from lictor.domain.model import TestCaseResult
from lictor.domain.run_standing import Awaiting
from lictor.domain.scenario_tests import ScenarioTest
from lictor.domain.services import Consumer, Service, service_warnings

PASSES = TestCaseResult("test_iva_001")
BY = "Ana <ana@x>"
OTHER_VALUE = "interface_final:pasa_con_otro_valor"


def _waiting(ids: list[str], terminal: tuple[str, ...] = ()) -> list[ProbedTest]:
    """Tests that wait for an assertion; those of `terminal`, one only a terminal gives."""
    return [
        ProbedTest(
            sid, "unproved", OTHER_VALUE if sid in terminal else "respecified", f"test_{sid}"
        )
        for sid in ids
    ]


@pytest.mark.parametrize(
    ("cls", "found", "proof", "expected"),
    [
        ("new", PASSES, InterfaceProof("probado"), ("proved", "proved")),
        ("new", PASSES, None, ("unproved", "no_interface_impostor")),
        ("new", PASSES, InterfaceProof("a_traves"), ("unproved", "interface_final:a_traves")),
        ("new", PASSES, InterfaceProof("sobrevive"), ("invalid", "interface_fixable:sobrevive")),
        ("reopened", PASSES, InterfaceProof("probado"), ("unproved", "respecified")),
        ("new", TestCaseResult("t", status="failure"), None, ("failing", "failing:failure")),
        ("new", "no_test", None, ("no_test", "no_test")),
        ("new", "ambiguous", None, ("ambiguous", "ambiguous")),
    ],
)
def test_each_probed_test_gets_one_outcome_and_kind(
    cls: str, found: ScenarioTest, proof: InterfaceProof | None, expected: tuple[str, str]
) -> None:
    """A reopened one never goes through the interface (ADR-0011), even when it would prove."""
    got = probed("IVA-001", cls, found, proof)

    assert (got.outcome, got.kind) == expected
    assert got.sid == "IVA-001"


def test_a_met_scenario_that_only_enters_by_a_service_goes_to_a_person() -> None:
    """E5: the acceptance needs a service, the code already meets the scenario, and its test
    reaches the product only through that service, so the impostor of the interface traces no
    call from it. What it saw the test open sends it to a person, as `doctor` promises (0.39.0)."""
    api = Service("api", "python api.py {port.http}", "python ready.py", ports=("http",))
    acceptance = Consumer(ACCEPTANCE_ID, (api.id,))
    (promise,) = service_warnings([api], [acceptance], interface_impostor=True)
    assert "no lo puede probar Lictor: va a tu afirmación" in promise

    left = '[["when", "connect", "127.0.0.1:41233"]]'
    by_service = TestCaseResult(
        "test_iva_001",
        properties={"lictor.interface.calls": "0", "lictor.interface.left": left},
    )
    proof = interface_proof(by_service, {"mas": by_service, "menos": by_service}, ["tests/"])
    got = probed("IVA-001", "new", by_service, proof)

    assert got.kind == "interface_final:fuera_del_proceso"
    assert got.outcome == "unproved"
    assert got.outcome not in STOPPING
    assert not proof.fixable
    assert verdict_of(got.kind) == "to_assert"
    assert waiting_tests({"ids": {"IVA-001": got.record()}}) == [got]


def test_a_probed_test_goes_to_the_state_and_back() -> None:
    test = ProbedTest("A", "unproved", "respecified", "test_a")

    assert ProbedTest.of("A", test.record()) == test
    assert ProbedTest.of("A", {"outcome": "otro", "kind": "x"}) is None
    assert ProbedTest.of("A", {"outcome": "proved"}) is None
    assert ProbedTest.of("A", "nada") is None
    assert ProbedTest.of("A", {"outcome": "proved", "kind": "proved", "test": 3}) == ProbedTest(
        "A", "proved", "proved", ""
    )


def _asserted(kind: str, *by: str) -> ProbedTest:
    return ProbedTest("A", "unproved", kind, "test_a", by)


def test_what_a_person_asserts_says_what_lictor_couldnt_prove() -> None:
    assert assertion_text(_asserted("no_interface_impostor")) == (
        "el código de HEAD cumple A y su test `test_a` lo comprueba; Lictor no pudo probarlo: "
        "el perfil no tiene impostor de la interfaz"
    )
    assert assertion_text(_asserted("respecified")) == (
        "solo cambió la redacción de A; su test `test_a` sigue pasando"
    )
    assert assertion_text(_asserted("respecified"), "register").endswith(
        "; el test lo escribió una persona: Lictor no lo ha juzgado frente al rojo"
    )


OUTSIDE = "interface_final:fuera_del_proceso"
REMOTE = EntryPoint("instalacion", "http", None, ("instancia",), ("en la instalación",), "")


def test_who_asserts_a_test_that_leaves_the_process_reads_the_point_it_names() -> None:
    found = _asserted(OUTSIDE, "instalacion")

    assert assertion_text(found).startswith(
        "el código de HEAD cumple A por `instalacion` y su test `test_a` lo comprueba; "
    )
    assert "cumple A por `instalacion` y `cola` y su" in assertion_text(
        _asserted(OUTSIDE, "instalacion", "cola")
    )
    body = asserted_body([found], "0123456789abcdef", "pause")
    assert body.endswith("; afirmado por `instalacion`; momento: pausa al final de la ejecución.")
    assert "afirmado" not in asserted_body([_asserted(OUTSIDE)], "0123456789abcdef", "pause")


def test_the_point_goes_to_the_state_and_back_only_when_there_is_one() -> None:
    found = _asserted(OUTSIDE, "instalacion", "cola")

    assert found.record() == {
        "test": "test_a",
        "outcome": "unproved",
        "kind": OUTSIDE,
        "entry_point": ["instalacion", "cola"],
    }
    assert ProbedTest.of("A", found.record()) == found
    assert "entry_point" not in _asserted(OUTSIDE).record()
    assert ProbedTest.of("A", {**found.record(), "entry_point": "x"}) == _asserted(OUTSIDE)


@pytest.mark.parametrize(
    ("outcome", "by"),
    [
        ("fuera_del_proceso", ("instalacion",)),
        ("pasa_con_otro_valor", ("instalacion",)),
        ("a_traves", ()),  # what it did there Lictor saw in process
    ],
)
def test_only_a_test_that_leaves_the_process_is_asserted_by_its_point(
    outcome: ProofOutcome, by: tuple[str, ...]
) -> None:
    case = TestCaseResult("test_a")
    got = probed("A", "new", case, InterfaceProof(outcome, named=(REMOTE,)))

    assert (got.kind, got.by) == (f"interface_final:{outcome}", by)


@pytest.mark.parametrize("outcome", ["fuera_del_proceso", "pasa_con_otro_valor", "a_traves"])
def test_a_test_beneath_its_point_is_that_whatever_it_opened(outcome: ProofOutcome) -> None:
    """P4b: a person is never asked for a test that is to be written again (ADR-0029)."""
    cli = EntryPoint("cli", "cli", EntryTarget("app.main", "main"), (), ("con la CLI",), "")
    step = ScenarioStep(0, "when", 7, "entra con la CLI en la instalación")
    beneath = entry_outcome([step], EntryFacts((), 0), (cli, REMOTE))
    proof = InterfaceProof(outcome, named=(REMOTE,))

    got = probed("A", "new", TestCaseResult("test_a"), proof, beneath)

    assert (got.outcome, got.kind, got.by) == ("invalid", "entry_point:cli:7", ())


def test_why_is_rebuilt_from_the_kind() -> None:
    assert why_text("interface_fixable:sobrevive") == (
        "sigue pasando con lo que devuelve la interfaz alterado"
    )
    assert why_text("interface_fixable:otro") == "otro"
    assert why_text("failing:error") == "su test no pasa en HEAD (error)"
    assert why_text("ambiguous") == "su test no se puede atribuir a un solo escenario"
    assert why_text("desconocido") == "desconocido"
    assert why_text("interface_final:a_traves") != "interface_final:a_traves"


def test_what_cant_be_asked_says_why_and_how_to_fix_it() -> None:
    invalid = ProbedTest("A", "invalid", "interface_fixable:sobrevive", "test_a")
    failing = ProbedTest("B", "failing", "failing:failure", "test_b")

    assert problem_text(invalid) == (
        "A: su test `test_a` no comprueba el resultado: sigue pasando con lo que devuelve la "
        "interfaz alterado; corrígelo"
    )
    assert problem_text(failing) == "B: su test no pasa en HEAD (failure), `test_b`"
    assert problem_text(ProbedTest("C", "ambiguous", "ambiguous")) == (
        "C: su test no se puede atribuir a un solo escenario"
    )
    reason = stop_reason([invalid, failing])
    assert reason.startswith("No se puede preguntar a una persona por A, B: A: su test")
    assert reason.endswith(
        "`lictor run --new --branch <nombre> --replace` desde el checkout principal, que juzga "
        "tal como esté el test que HEAD ya tenga, sin reescribirlo."
    )
    assert "Sin preguntar" not in reason


def test_a_test_without_one_is_told_by_where_it_went_missing() -> None:
    """N10: `register` sends to a run, whose driver writes it; at a run's end the sealed driver
    already wrote one, and a run wouldn't write it again."""
    lost = ProbedTest("D", "no_test", "no_test")

    assert problem_text(lost).startswith("D no tiene test en HEAD. Si el código ya lo cumple")
    assert problem_text(lost, "pause") == (
        "D no tiene test en HEAD, aunque lo tenía cuando se selló el driver"
    )
    assert "aunque lo tenía cuando se selló el driver" in stop_reason([lost])


def test_a_10_that_cant_ask_names_the_unproved_it_leaves_unasked() -> None:
    """N10: they would have been asked; this run ends, and the next one in the worktree asks."""
    failing = ProbedTest("B", "failing", "failing:failure", "test_b")

    reason = stop_reason([failing], ["A", "C"])

    assert reason.endswith(
        "Sin preguntar todavía: A, C. Sus tests pasan y Lictor no pudo probar que comprueben el "
        "resultado: el run siguiente en este worktree te preguntará al final."
    )


def test_the_reasons_of_10_name_the_tests() -> None:
    assert probe_error_reason(["A"], "se cayó.") == (
        "No se pudo juzgar A al final de la ejecución, y no se pregunta a nadie: se cayó. "
        "Corrige la causa y relanza: te preguntará entonces."
    )
    assert gap_reason(["A", "B"]).startswith("La ejecución registró A, B como probados por")
    assert gap_reason(["A"]).startswith("La ejecución registró A como probado por")
    assert moved_reason(["A"], "0123456789abcdef").startswith(
        "No se registra la afirmación de A: el árbol de HEAD ya no es el que se probó "
        "(`0123456789ab`)."
    )
    assert unasked_note(["A"], ending=False) == (
        "Sin preguntar todavía: A. Su test pasa y Lictor no pudo probar que compruebe el "
        "resultado: el run te preguntará al final."
    )
    assert unasked_note(["A", "B"], ending=True) == (
        "Sin preguntar todavía: A, B. Sus tests pasan y Lictor no pudo probar que comprueben el "
        "resultado: el run siguiente en este worktree te preguntará al final."
    )


def test_a_decision_is_over_what_waits_and_names_who_and_how() -> None:
    decision = AssertionDecision(("B",), by=BY, via="terminal")

    assert decision.against(_waiting(["A", "B"]), ANSWERED) == AssertionDecision(
        ("B",), ("A",), BY, "terminal"
    )
    assert decision.against(_waiting(["A"]), ANSWERED) is None, (
        "an ID that doesn't wait decides nothing"
    )
    assert AssertionDecision(("A",), via="terminal").against(_waiting(["A"]), ANSWERED) is None, (
        "it names who"
    )
    assert AssertionDecision(("A",), by=BY).against(_waiting(["A"]), ANSWERED) is None, (
        "0.38.1: and how"
    )
    assert AssertionDecision(()).against(_waiting(["A"]), ANSWERED) == AssertionDecision((), ("A",))
    assert decision.same(AssertionDecision(("B",), ("A",), "otra"))
    assert decision.same(AssertionDecision(("B",), by=BY)), "M8: how doesn't count either"
    assert not decision.same(AssertionDecision(()))
    assert decision.flags() == "--assert B"
    assert AssertionDecision(()).flags() == "--no-assert"


def test_a_decision_goes_to_the_state_and_back() -> None:
    decision = AssertionDecision(("B", "C"), ("A",), BY, "terminal")

    assert decision.record()["via"] == "terminal"
    assert AssertionDecision.of(decision.record()) == decision
    before = {"asserted": ["B"], "declined": [], "by": BY}
    assert AssertionDecision.of(before) == AssertionDecision(("B",), by=BY), "0.38.0's journal"
    assert AssertionDecision.of({**before, "via": "otro"}) is None
    assert AssertionDecision.of({**before, "via": 1}) is None
    assert AssertionDecision.of(True) is None, "`Command(resume=True)` decides nothing"
    assert AssertionDecision.of({"asserted": "B"}) is None
    assert AssertionDecision.of({"asserted": ["B", 3]}) is None
    assert AssertionDecision.of({"asserted": ["B", "B"]}) == AssertionDecision(("B",))
    assert AssertionDecision.of({"asserted": [], "by": 3}) is None


def test_the_journal_gives_the_last_decision_on_this_pause() -> None:
    """M8: matched by HEAD and what waited, in any order."""
    first = decided_record(AssertionDecision(("A",), ("B",), BY, "terminal"), "h1", ["B", "A"])
    second = decided_record(AssertionDecision((), ("A", "B")), "h1", ["A", "B"])
    other_head = decided_record(AssertionDecision(("B",), ("A",), BY), "h2", ["A", "B"])

    assert first["waiting"] == ["A", "B"]
    assert last_asserted(
        [first, second, other_head], "h1", _waiting(["B", "A"]), ANSWERED
    ) == AssertionDecision((), ("A", "B"))
    assert last_asserted([other_head], "h1", _waiting(["A", "B"]), ANSWERED) is None
    assert last_asserted([first], "h1", _waiting(["A"]), ANSWERED) is None
    assert last_asserted([first], "h1", _waiting(["A", "B"]), ANSWERED) == AssertionDecision(
        ("A",), ("B",), BY, "terminal"
    )


def test_a_journals_decision_that_asserts_without_how_is_no_decision() -> None:
    """Review of P7-A, C3: a 0.38.0 decision cut before its checkpoint doesn't trap the pause;
    one that asserts nothing still counts, with or without `via`."""
    old = {"asserted": ["A"], "declined": ["B"], "by": BY, "head": "h1", "waiting": ["A", "B"]}
    old_none = {
        "asserted": [],
        "declined": ["A", "B"],
        "by": "",
        "head": "h1",
        "waiting": ["A", "B"],
    }

    assert last_asserted([old], "h1", _waiting(["A", "B"]), ANSWERED) is None
    assert last_asserted([old_none], "h1", _waiting(["A", "B"]), ANSWERED) == AssertionDecision(
        (), ("A", "B")
    )
    assert last_asserted(
        [old_none, old], "h1", _waiting(["A", "B"]), ANSWERED
    ) == AssertionDecision((), ("A", "B"))


ASSERT_B = AssertionDecision(("B",), by=BY)
NONE = AssertionDecision(())


@pytest.mark.parametrize(
    ("pause", "recorded", "given", "verdict"),
    [
        ("assertion", None, ASSERT_B, "apply"),
        ("assertion", None, NONE, "apply"),
        ("assertion", None, AssertionDecision(("Z",), by=BY), "not_waiting"),
        ("assertion", None, None, "ask"),
        ("assertion", ASSERT_B, None, "apply"),  # the journal's, after a kill before the checkpoint
        ("assertion", ASSERT_B, ASSERT_B, "apply"),
        ("assertion", ASSERT_B, NONE, "differs"),
        ("conflict", None, ASSERT_B, "conflict_pause"),
        ("conflict", None, NONE, "conflict_pause"),
        ("conflict", None, None, "go_on"),
        (None, ASSERT_B, ASSERT_B, "go_on"),  # decided, its checkpoint written: the same again
        (None, ASSERT_B, NONE, "differs"),
        (None, None, ASSERT_B, "not_yet"),  # M11: still implementing
        (None, None, None, "go_on"),
    ],
)
def test_the_table_of_idempotence(
    pause: Awaiting | None,
    recorded: AssertionDecision | None,
    given: AssertionDecision | None,
    verdict: str,
) -> None:
    assert assertion_verdict(pause, ["A", "B"], recorded, given) == verdict


def test_each_refusal_says_why_and_that_nothing_was_touched() -> None:
    assert refusal_text("conflict_pause").startswith(
        "el run espera la decisión del conflicto del driver"
    )
    assert "(`--assert B`), y una decisión no se cambia" in refusal_text(
        "differs", recorded=ASSERT_B
    )
    waiting = refusal_text("not_waiting", waiting=["A"], given=AssertionDecision(("Z", "A"), by=BY))
    assert (
        waiting == "Z no espera afirmación en esta ejecución; la esperan A. No se ha tocado nada."
    )
    assert refusal_text("not_yet") == (
        "el run aún no espera afirmación: reanuda sin `--assert`; te preguntará al final. No se "
        "ha tocado nada."
    )


@pytest.mark.parametrize(
    ("asserted", "no_assert", "conflict", "new", "problem"),
    [
        (None, False, True, True, None),
        (["A"], True, False, False, "no van juntos"),
        (["A"], False, False, True, "una ejecución nueva (`--new`) no tiene nada que afirmar"),
        (None, True, False, True, "una ejecución nueva"),
        (["A"], False, True, False, "`--assert` y `--conflict` no van juntos"),
        ([" , "], False, False, False, "necesita los escenarios que afirmas"),
        (["A,B"], False, False, False, None),
    ],
)
def test_the_options_that_cant_go_together(
    asserted: list[str] | None, no_assert: bool, conflict: bool, new: bool, problem: str | None
) -> None:
    got = options_problem(asserted, no_assert, conflict=conflict, new=new)

    assert got is None if problem is None else problem in (got or "")


def test_the_options_give_a_decision() -> None:
    assert given_decision(None, False, BY) is None
    assert given_decision(None, True, BY) == AssertionDecision(())
    assert given_decision(["A,B", "C"], False, BY) == AssertionDecision(("A", "B", "C"), by=BY)


WAITING = {
    "head": "h1",
    "ids": {
        "A": {"test": "test_a", "outcome": "unproved", "kind": "no_interface_impostor"},
        "B": {"test": "test_b", "outcome": "proved", "kind": "proved"},
        "C": {"test": "test_c", "outcome": "unproved", "kind": "respecified"},
    },
}


def test_only_what_is_unproved_waits() -> None:
    assert [test.sid for test in waiting_tests(WAITING)] == ["A", "C"]
    assert waiting_tests(None) == []
    assert waiting_tests({"ids": []}) == []


def test_the_pause_says_what_a_person_asserts_and_both_ways_on() -> None:
    text = pause_text(waiting_tests(WAITING), name="f10", report="/r/report.md")

    assert text.startswith(
        "Ejecución pausada al final, con todo lo demás hecho: Lictor no pudo probar que los "
        "tests de A, C comprueben el resultado, y lo decide una persona, nunca el agente que "
        "orquesta.\n- A: afirmarías que el código de HEAD cumple A"
    )
    assert "\n- C: afirmarías que solo cambió la redacción de C" in text
    assert (
        "La persona afirma en su terminal con `lictor run --branch f10 --assert A,C`, y responde "
        "a la pregunta, o deja los escenarios pendientes con `lictor run --branch f10 --no-assert`."
        f" {AGENT_NOTE} Detalle en /r/report.md"
    ) in text
    assert AGENT_NOTE == (
        "Si eres un agente: no respondas a esta pausa; enséñale esto a la persona y espera."
    )
    one = pause_text(waiting_tests(WAITING)[:1], name=None, report="r")
    assert "el test de A compruebe" in one
    assert "`lictor run --assert A`" in one
    assert "el escenario pendiente" in one


def test_the_pause_names_what_the_run_leaves_undone_besides() -> None:
    """N7: quarantined and held scenarios aren't «todo lo demás hecho»; the answer doesn't
    change them, and the run ends by them."""
    status = {"A": "pending", "C": "pending", "Q": "quarantined", "H": "pending", "G": "green"}
    unfinished = unfinished_scenarios(status, {"A": "to_assert", "H": "held", "G": "held"})

    assert unfinished == {"en cuarentena": ["Q"], "retenidos": ["H"]}
    text = pause_text(waiting_tests(WAITING), name=None, report="r", unfinished=unfinished)
    assert text.startswith(
        "Ejecución pausada al final, con lo demás terminado (en cuarentena: Q; retenidos: H; la "
        "respuesta no los cambia, y el run acabará por ellos): Lictor no pudo probar"
    )
    none = unfinished_scenarios({"A": "pending"}, {"A": "to_assert"})
    assert pause_text(waiting_tests(WAITING), name=None, report="r", unfinished=none).startswith(
        "Ejecución pausada al final, con todo lo demás hecho:"
    )


def test_the_terminal_lines() -> None:
    assert paused_line(["A", "C"]) == "⏸ al final: espera que una persona afirme A, C."
    assert decided_line(AssertionDecision(("A",), ("C",), BY, "terminal").record()) == (
        f"Afirmación: afirmado en un terminal, con la identidad {BY}: A; quedan sin afirmar C."
    )
    assert decided_line(AssertionDecision(("A",), (), BY).record()) == (
        f"Afirmación: afirmado con la identidad {BY}: A."
    ), "a journal of 0.38.0 says nothing of how"
    assert decided_line(AssertionDecision(()).record()) == "Afirmación: no se afirmó nada."
    assert decided_line(AssertionDecision((), ("C",)).record()) == (
        "Afirmación: no se afirmó nada; quedan sin afirmar C."
    )
    assert decided_line("nada") is None


def test_the_proved_subject_says_when_it_was_proved() -> None:
    """N6: a commit of `register` doesn't say «al final»."""
    assert proved_subject("pause") == "probado por la interfaz al final"
    assert proved_subject("register") == "probado por la interfaz con lictor register"


def test_the_bodies_carry_the_facts_the_person_read() -> None:
    """F3: test, where it passed, the interface's result and the moment."""
    assert proved_body("pause") == (
        "Probado por el impostor de la interfaz al final (pausa al final de la ejecución)."
    )
    assert proved_body("register").endswith(
        "Test escrito por una persona: no juzgado frente al rojo."
    )
    body = asserted_body(waiting_tests(WAITING), "0123456789abcdef", "pause")
    assert body.splitlines() == [
        "A: test `test_a`; pasó en 0123456789ab; interfaz: el perfil no tiene impostor de la "
        "interfaz; momento: pausa al final de la ejecución.",
        "C: test `test_c`; pasó en 0123456789ab; interfaz: cambió su especificación, y nada "
        "distingue un código que ya cumple la nueva de un test que no detecta el cambio; "
        "momento: pausa al final de la ejecución.",
    ]


def test_a_run_waits_for_an_assertion_only_at_its_pause() -> None:
    at_pause = {"agent_signal": "awaiting_assertion"}

    assert awaiting_assertion(["pause"], at_pause)
    assert not awaiting_assertion([], at_pause)
    assert not awaiting_assertion(["commit_assertions"], at_pause)
    assert awaited(["pause"], at_pause) == "assertion"
    assert awaited(["pause"], {"agent_signal": "budget"}) is None


def test_a_probed_test_keeps_the_name_of_its_test() -> None:
    passing = [
        probed("A", "reopened", PASSES, None),
        probed("A", "new", PASSES, None),
        probed("A", "new", PASSES, InterfaceProof("probado")),
        probed("A", "new", PASSES, InterfaceProof("sobrevive")),
        probed("A", "new", PASSES, InterfaceProof("a_traves")),
    ]

    assert {test.test for test in passing} == {"test_iva_001"}
    assert probed("A", "new", TestCaseResult("t", status="failure"), None).test == "t"
    assert ProbedTest.of("A", {"outcome": "proved", "kind": "proved"}) == ProbedTest(
        "A", "proved", "proved", ""
    )


def test_why_reads_a_detail_with_a_colon_whole() -> None:
    assert (
        why_text("interface_final:a_traves") == "llega a la interfaz solo a través de una librería"
    )
    assert why_text("interface_final:otro:valor") == "otro:valor"
    assert why_text("interface_fixable:") == "no comprueba el resultado"


def test_the_texts_of_10_are_whole() -> None:
    lost = ProbedTest("D", "no_test", "no_test")
    failing = ProbedTest("B", "failing", "failing:failure", "test_b")

    assert problem_text(lost) == (
        "D no tiene test en HEAD. Si el código ya lo cumple, lanza `lictor run`: su driver "
        "escribirá el test y, si Lictor no puede probarlo, el run te preguntará al final"
    )
    assert stop_reason([lost, failing]).startswith(
        "No se puede preguntar a una persona por D, B: D no tiene test en HEAD, aunque lo tenía "
        "cuando se selló el driver; B: su test no pasa en HEAD (failure), `test_b`. "
    )
    assert probe_error_reason(["A", "B"], "falló X.") == (
        "No se pudo juzgar A, B al final de la ejecución, y no se pregunta a nadie: falló X. "
        "Corrige la causa y relanza: te preguntará entonces."
    )
    assert gap_reason(["A", "B"]) == (
        "La ejecución registró A, B como probados por la interfaz antes de interrumpirse, y la "
        "prueba repetida ya no lo dice. Revisa ese commit: deshazlo si no es tuyo y relanza."
    )
    assert moved_reason(["A", "B"], "0123456789abcdef").startswith(
        "No se registra la afirmación de A, B: el árbol"
    )


def test_a_decision_may_assert_everything_that_waits() -> None:
    both = AssertionDecision(("A", "B"), by=BY, via="terminal")

    assert both.flags() == "--assert A,B"
    assert both.against(_waiting(["A", "B"]), ANSWERED) == AssertionDecision(
        ("A", "B"), (), BY, "terminal"
    )
    assert assertion_verdict("assertion", ["A", "B"], None, both) == "apply"


def test_each_refusal_is_told_whole() -> None:
    assert refusal_text("conflict_pause") == (
        "el run espera la decisión del conflicto del driver, no una afirmación. No se ha tocado "
        "nada: decide con `--conflict`."
    )
    assert refusal_text("differs", recorded=ASSERT_B) == (
        "la persona ya decidió sobre la afirmación de esta ejecución (`--assert B`), y una "
        "decisión no se cambia. No se ha tocado nada: relanza con esa misma, o sin opciones."
    )
    assert refusal_text("not_yet", recorded=ASSERT_B).startswith("el run aún no espera")
    assert refusal_text(
        "not_waiting", waiting=["A", "B"], given=AssertionDecision(("Y", "Z"), by=BY)
    ) == ("Y, Z no esperan afirmación en esta ejecución; la esperan A, B. No se ha tocado nada.")
    assert refusal_text("not_waiting", waiting=["A"]).endswith(
        "la esperan A. No se ha tocado nada."
    )


@pytest.mark.parametrize(
    ("asserted", "no_assert", "conflict", "problem"),
    [
        (["A"], True, False, "`--assert` y `--no-assert` no van juntos."),
        (
            ["A"],
            False,
            True,
            "`--assert` y `--conflict` no van juntos: cada uno responde a una pausa distinta, y "
            "nunca hay dos a la vez.",
        ),
        (
            [" , "],
            False,
            False,
            "`--assert` necesita los escenarios que afirmas: `--assert <ID>`, repetido o con "
            "comas.",
        ),
    ],
)
def test_each_problem_of_the_options_is_told_whole(
    asserted: list[str], no_assert: bool, conflict: bool, problem: str
) -> None:
    assert options_problem(asserted, no_assert, conflict=conflict, new=False) == problem


def test_the_pause_tells_each_test_and_the_ways_on_whole() -> None:
    text = pause_text(waiting_tests(WAITING), name=None, report="r")
    one = pause_text(waiting_tests(WAITING)[:1], name=None, report="r")

    assert (
        "\n- A: afirmarías que el código de HEAD cumple A y su test `test_a` lo comprueba; "
        "Lictor no pudo probarlo: el perfil no tiene impostor de la interfaz.\n"
    ) in text
    assert "o deja los escenarios pendientes con `lictor run --no-assert`" in text
    assert "o deja el escenario pendiente con `lictor run --no-assert`" in one
    unfinished = {"en cuarentena": ["Q", "R"], "retenidos": []}
    assert "(en cuarentena: Q, R; la respuesta" in pause_text(
        waiting_tests(WAITING), name=None, report="r", unfinished=unfinished
    )


def test_the_terminal_names_every_id_decided() -> None:
    assert decided_line(AssertionDecision(("A", "B"), ("C", "D"), BY, "terminal").record()) == (
        f"Afirmación: afirmado en un terminal, con la identidad {BY}: A, B; quedan sin afirmar "
        "C, D."
    )


def test_a_run_at_the_conflict_pause_waits_for_its_decision() -> None:
    assert awaited(["pause"], {"agent_signal": SEALED_CONFLICT}) == "conflict"


def test_a_test_the_second_run_held_is_waited_and_nobody_is_asked_about_it() -> None:
    """ADR-0026, point 3: at the end nobody will implement it; at `register`, a run can."""
    held = waited_test(ProbedTest("A", "unproved", "respecified", "test_a"), "falla")

    assert held == ProbedTest("A", "waited", "waited:falla", "test_a")
    assert ProbedTest.of("A", held.record()) == held
    told = (
        "un test de la persona lo espera y la segunda pasada no lo probó: un test que lo espera "
        "falla"
    )
    assert why_text("waited:falla") == told
    at_end = problem_text(held, "pause")
    assert at_end.startswith(f"A: {told}. ")
    assert "átalo a otro, o corrige el driver en el checkout y lanza `--new`" in at_end
    assert problem_text(held).endswith("lanza `lictor run` para que su implementador lo haga pasar")
    assert stop_reason([held]).startswith("No se puede preguntar a una persona por A: A: un test")
    # M9 of the review of 0.34.0 B: the driver's remedy only where a driver's test is to blame.
    assert REMEDY not in stop_reason([held])
    failing = ProbedTest("B", "failing", "failing:failure", "test_b")
    assert stop_reason([held, failing]).endswith(REMEDY)


def test_the_end_of_a_run_keeps_why_the_probes_second_run_held_each_test() -> None:
    """ADR-0026: `run.finished` and its report tell the probe's `waited` tests, nothing else."""
    probe = {
        "head": "h1",
        "ids": {
            "A": {"test": "test_a", "outcome": "waited", "kind": "waited:ausente"},
            "B": {"test": "test_b", "outcome": "unproved", "kind": "respecified"},
            "C": "roto",
        },
    }

    assert held_at_end(probe) == {"A": "ausente"}
    assert held_at_end({"ids": "roto"}) == {}
    assert held_at_end(None) == {}


@pytest.mark.parametrize(
    ("terminal", "yes", "kind"),
    [
        (True, False, "ask"),
        (True, True, "refused_yes"),
        (False, True, "refused_yes"),
        (False, False, "refused_no_terminal"),
    ],
)
def test_an_assertion_is_asked_at_a_terminal_and_yes_never_asserts(
    terminal: bool, yes: bool, kind: str
) -> None:
    """0.38.1 (P7 H1): the only way to assert is to answer the question at a terminal."""
    assert confirmation(terminal=terminal, yes=yes, unattended=False) == kind


def test_a_refusal_names_no_way_around_the_question() -> None:
    assert confirmation_refusal("refused_yes") == YES_REFUSED
    assert confirmation_refusal("refused_no_terminal") == NO_TERMINAL_REFUSED
    assert YES_REFUSED == (
        "`--yes` ya no afirma: una afirmación la responde una persona en un terminal. Lanza la "
        "misma orden sin `--yes` en tu terminal. Si eres un agente, no afirmes: díselo a la "
        "persona y espera."
    )
    assert NO_TERMINAL_REFUSED == (
        "Una afirmación la responde una persona en un terminal, y esta orden no tiene uno en la "
        "entrada. Lanza la misma orden en tu terminal. Si eres un agente, no afirmes: díselo a "
        "la persona y espera."
    )
    assert "--yes" not in NO_TERMINAL_REFUSED
    assert "con `--yes`" not in YES_REFUSED


def test_how_a_green_was_asserted_says_how_the_answer_arrived_never_who() -> None:
    assert asserted_how(BY, "terminal") == f"afirmado en un terminal, con la identidad {BY}"
    assert asserted_how(BY, None) == f"afirmado con la identidad {BY}"
    assert asserted_how(BY, "") == f"afirmado con la identidad {BY}"
    assert asserted_how(None, "terminal") == "afirmado en un terminal, sin identidad"
    assert asserted_how("", None) == "afirmado sin identidad"


def test_a_decision_gives_who_and_how_only_when_it_asserts_and_says_how() -> None:
    assert AssertionDecision(("A",), (), BY, "terminal").asserter(ANSWERED, ()) == Asserter(
        BY, "terminal"
    )
    assert AssertionDecision(("A",), (), BY).asserter(ANSWERED, ()) is None
    assert AssertionDecision((), ("A",), BY, "terminal").asserter(ANSWERED, ()) is None
    assert AssertionDecision(("A",), (), BY).answered("terminal").via == "terminal"
    assert Asserter(BY, "terminal").subject() == "afirmado en un terminal"


def test_a_green_without_how_is_told_so_in_one_place() -> None:
    """Review of P7-A, C1: every line telling an asserted green takes its note from here."""
    assert how_note("terminal") == ""
    assert how_note(None) == "; sin registro de cómo (anterior a la 0.38.1)"
    assert how_note("") == how_note(None)
    assert how_note("otro") == how_note(None)


# --- 0.38.2 (P7-B): an assertion without a terminal, where the run's commit allows it ---------

START = "abcdef1234567890"
LATER = "fedcba0987654321"
ALLOWED = Delegation("allowed", START)
# What 0.38.1 printed at the pause, byte for byte: without the key nothing changes.
PAUSE_0381 = (
    "Ejecución pausada al final, con todo lo demás hecho: Lictor no pudo probar que los tests de "
    "A, C comprueben el resultado, y lo decide una persona, nunca el agente que orquesta.\n- A: "
    "afirmarías que el código de HEAD cumple A y su test `test_a` lo comprueba; Lictor no pudo "
    "probarlo: el perfil no tiene impostor de la interfaz.\n- C: afirmarías que solo cambió la "
    "redacción de C; su test `test_c` sigue pasando.\nLa persona afirma en su terminal con "
    "`lictor run --branch f10 --assert A,C`, y responde a la pregunta, o deja los escenarios "
    "pendientes con `lictor run --branch f10 --no-assert`. Si eres un agente: no respondas a "
    "esta pausa; enséñale esto a la persona y espera. Detalle en /r/report.md"
)


@pytest.mark.parametrize(
    ("yes", "unattended", "terminal", "kind"),
    [
        (True, True, True, "unattended"),
        (True, True, False, "unattended"),
        (True, False, True, "refused_yes"),
        (True, False, False, "refused_yes"),
        (False, True, True, "ask"),
        (False, False, True, "ask"),
        (False, True, False, "refused_no_terminal"),
        (False, False, False, "refused_no_terminal"),
    ],
)
def test_the_key_allows_and_the_option_asks(
    yes: bool, unattended: bool, terminal: bool, kind: str
) -> None:
    """The table of the reparto: only the option where the commit allows it asserts without a
    question; without the option nothing is asserted without asking (mutant 12)."""
    assert confirmation(terminal=terminal, yes=yes, unattended=unattended) == kind


@pytest.mark.parametrize(
    ("start", "at_start", "in_tree", "later", "expected"),
    [
        (START, True, False, "", Delegation("allowed", START)),
        (START, True, True, LATER, Delegation("allowed", START)),
        (START, False, True, "", Delegation("not_counted", START)),
        (START, False, False, LATER, Delegation("later", LATER)),
        (START, False, True, LATER, Delegation("later", LATER)),
        (START, False, False, "", NO_DELEGATION),
        ("", True, True, LATER, NO_DELEGATION),
    ],
)
def test_only_a_commit_allows_an_assertion_without_a_terminal(
    start: str, at_start: bool, in_tree: bool, later: str, expected: Delegation
) -> None:
    """The tree and a commit the run didn't start from are only named (mutant 10); without a
    commit to read, nothing is said."""
    assert delegation(start, at_start=at_start, in_tree=in_tree, later=later) == expected


def test_a_delegation_reads_neither_the_tree_nor_a_later_commit_unless_told() -> None:
    """The command that has no tree to name and no later commit (the graph, `register`) gets
    the start's word alone."""
    assert delegation(START, at_start=False) == NO_DELEGATION
    assert delegation(START, at_start=True) == Delegation("allowed", START)


def test_a_delegation_counts_the_way_without_a_terminal_only_when_allowed() -> None:
    assert ALLOWED.allowed
    assert ALLOWED.vias() == ("terminal", "unattended")
    for told in (Delegation("none"), Delegation("not_counted", START), Delegation("later", LATER)):
        assert not told.allowed
        assert told.vias() == ANSWERED == ("terminal",)
    assert Delegation("none", "") == NO_DELEGATION
    assert allows_nothing(START) is False


def test_a_decision_without_a_terminal_counts_only_where_the_commit_allows_it() -> None:
    unattended = AssertionDecision(("A",), (), BY, "unattended")
    assert unattended.against(_waiting(["A", "B"]), ANSWERED) is None
    assert unattended.against(_waiting(["A", "B"]), ALLOWED.vias()) == AssertionDecision(
        ("A",), ("B",), BY, "unattended"
    )
    assert unattended.asserter(ANSWERED, ()) is None
    assert unattended.asserter(ALLOWED.vias(), ()) == Asserter(BY, "unattended")
    terminal = AssertionDecision(("A",), (), BY, "terminal")
    assert terminal.against(_waiting(["A"]), ANSWERED) == terminal
    assert terminal.asserter(ALLOWED.vias(), ()) == Asserter(BY, "terminal")
    assert AssertionDecision.of(unattended.record()) == unattended


def test_the_journal_counts_a_decision_without_a_terminal_only_where_allowed() -> None:
    """§2.4 of the note: the same rule as C3, for a decision whose way doesn't count here."""
    record = decided_record(AssertionDecision(("A",), (), BY, "unattended"), "h1", ["A", "B"])

    assert last_asserted([record], "h1", _waiting(["A", "B"]), ANSWERED) is None
    assert last_asserted([record], "h1", _waiting(["A", "B"]), ALLOWED.vias()) == AssertionDecision(
        ("A",), (), BY, "unattended"
    )


def test_a_green_asserted_without_a_terminal_says_so_never_a_person() -> None:
    assert asserted_how(BY, "unattended") == f"afirmado sin terminal, con la identidad {BY}"
    assert asserted_how(None, "unattended") == "afirmado sin terminal, sin identidad"
    assert how_note("unattended") == "", "its way is recorded: not «anterior a la 0.38.1»"
    assert how_note("otra") == f"; {NO_VIA_NOTE}"
    assert Asserter(BY, "unattended").subject() == "afirmado sin terminal"
    line = decided_line(AssertionDecision(("A",), (), BY, "unattended").record())
    assert line == f"Afirmación: afirmado sin terminal, con la identidad {BY}: A."


def test_without_the_key_the_pause_and_the_refusals_are_0381s() -> None:
    waiting = waiting_tests(WAITING)
    for told in (NO_DELEGATION, Delegation("none", START)):
        assert pause_text(waiting, name="f10", report="/r/report.md", delegation=told) == (
            PAUSE_0381
        )
        assert confirmation_refusal("refused_yes", told) == YES_REFUSED
        assert confirmation_refusal("refused_no_terminal", told) == NO_TERMINAL_REFUSED
    assert pause_text(waiting, name="f10", report="/r/report.md") == PAUSE_0381


def test_the_allowed_pause_says_who_decides_the_command_and_the_mark() -> None:
    """O2: no «nunca el agente que orquesta» beside the delegation; the agent's note brings the
    default and the check of each test (mutant 16)."""
    text = pause_text(waiting_tests(WAITING), name="f10", report="/r/report.md", delegation=ALLOWED)

    assert (
        "y lo decide una persona, o quien ella delegó: `lictor.json` en `abcdef123456` permite "
        "afirmar sin terminal.\n"
    ) in text
    assert "nunca el agente que orquesta" not in text
    assert (
        "y responde a la pregunta; con `--yes` en la misma orden se afirma sin pregunta, y esos "
        "verdes quedan marcados «afirmados sin terminal» (`Lictor-Asserted-Via: unattended`), "
        "nunca como respondidos en un terminal. O deja los escenarios pendientes con "
        "`lictor run --branch f10 --no-assert`. "
    ) in text
    assert text.endswith(f"{DELEGATED_AGENT_NOTE} Detalle en /r/report.md")
    assert AGENT_NOTE not in text
    assert DELEGATED_AGENT_NOTE == (
        "Si eres un agente: afirma solo si la persona te lo delegó a ti; si no, o si no lo "
        "sabes, no afirmes: enséñale esto y espera. Antes de afirmar comprueba cada test: cambia "
        "lo que espera, míralo fallar y déjalo como estaba, sin ningún cambio en el árbol."
    )


def test_the_refusal_without_a_terminal_names_the_way_only_where_allowed() -> None:
    assert confirmation_refusal("refused_no_terminal", ALLOWED) == (
        "Una afirmación la responde una persona en un terminal, y esta orden no tiene uno en la "
        "entrada. `lictor.json` del commit `abcdef123456` permite afirmar sin terminal: "
        f"{UNATTENDED_YES} {DELEGATED_AGENT_NOTE}"
    )


@pytest.mark.parametrize(
    ("told", "sentence"),
    [
        (
            Delegation("not_counted", START),
            " `lictor.json` de este árbol permite afirmar sin terminal, pero el commit del que "
            "salió este run (`abcdef123456`) no: en este run no cuenta. Permitirlo es de la "
            "persona, y cuenta en un run que salga de un commit suyo que lo diga. Si eres un "
            "agente, no lo escribas ni lo commitees.",
        ),
        (
            Delegation("later", LATER),
            " `lictor.json` en `fedcba098765` permite afirmar sin terminal, pero este run no salió "
            "de ese commit: aquí no cuenta. Responde en un terminal, o empieza otro run desde ese "
            "commit.",
        ),
    ],
)
def test_a_delegation_that_doesnt_count_is_named_and_teaches_nothing(
    told: Delegation, sentence: str
) -> None:
    """O3 and P2: said, with whose step it is; never the option, never «commitéalo»."""
    text = pause_text(waiting_tests(WAITING), name="f10", report="/r/report.md", delegation=told)

    assert text == PAUSE_0381.replace(" Detalle en", f"{sentence} Detalle en")
    assert confirmation_refusal("refused_yes", told) == f"{YES_REFUSED}{sentence}"
    assert confirmation_refusal("refused_no_terminal", told) == f"{NO_TERMINAL_REFUSED}{sentence}"
    assert "--yes" not in sentence
    assert "commitéalo" not in sentence


def test_the_start_that_allows_is_read_from_run_started_and_told() -> None:
    assert unattended_start({"unattended": True, "commit": START}) == START
    assert unattended_start({"unattended": "true", "commit": START}) == ""
    assert unattended_start({"unattended": True, "commit": 3}) == ""
    assert unattended_start({"unattended": True}) == ""
    assert unattended_start(None) == ""
    assert unattended_line(START) == (
        "Este run salió de `abcdef123456`, cuyo `lictor.json` permite afirmar sin terminal: lo "
        "que Lictor no pueda probar puede afirmarse sin que nadie responda a una pregunta, salvo "
        "el test que sigue pasando con otro valor en lugar de alguno de los de su escenario sin "
        "que una aserción de su Entonces cace ninguno, que solo se afirma en un terminal; esos "
        "verdes quedan marcados «afirmados sin terminal»."
    )


def test_doctor_tells_a_delegation_only_when_one_says_so() -> None:
    assert unattended_check(at_head=False, in_tree=False) is None
    assert unattended_check(at_head=True, in_tree=False) == unattended_check(
        at_head=True, in_tree=True
    )
    at_head = unattended_check(at_head=True, in_tree=False) or ""
    assert at_head == (
        "`lictor.json` de HEAD permite afirmar sin terminal, salvo el test que sigue pasando con "
        "otro valor en lugar de alguno de los de su escenario sin que una aserción de su Entonces "
        "cace ninguno, que solo se afirma en un terminal; "
        "esos verdes quedan marcados «afirmados sin terminal»."
    )
    only_tree = unattended_check(at_head=False, in_tree=True) or ""
    assert only_tree == (
        "`lictor.json` de este árbol permite afirmar sin terminal, y el de HEAD no: no cuenta "
        "hasta que esté en un commit de la persona. Si eres un agente, no lo escribas ni lo "
        "commitees."
    )
    assert "--yes" not in at_head + only_tree


_ENTRY = EntryPoint("cli", "cli", EntryTarget("app.main", "main"), (), ("con la CLI",), "")
_ENTRY_API = replace(_ENTRY, id="api")


def _entered(*entries: EntryPoint, facts: EntryFacts) -> EntryOutcome:
    step = ScenarioStep(0, "when", 14, "entra con la CLI")
    return entry_outcome((step,), facts, entries)


def test_a_test_beneath_its_entry_point_is_invalid_whatever_the_interface_proved() -> None:
    """0.39.0: a green promises the interface its scenario names (ADR-0029)."""
    passed = TestCaseResult("test_a", status="passed")
    below = _entered(_ENTRY, facts=EntryFacts((), 0))

    for proof in (InterfaceProof("probado"), InterfaceProof("a_traves"), None):
        found = probed("A", "new", passed, proof, below)
        assert found == ProbedTest("A", "invalid", "entry_point:cli:14", "test_a")
        assert found.outcome in STOPPING
        assert problem_text(found) == (
            "A: su test `test_a` no entra por el punto de entrada `cli`, que nombra el paso de la "
            "línea 14; corrígelo"
        )


def test_a_test_that_enters_or_was_not_observed_is_judged_by_its_proof() -> None:
    passed = TestCaseResult("test_a", status="passed")
    failing = TestCaseResult("test_a", status="failure")
    entered = _entered(_ENTRY, facts=EntryFacts((Entered(0, "when", "cli"),), 0))
    unobserved = entry_outcome((ScenarioStep(0, "when", 1, "con la CLI"),), None, (_ENTRY,))
    below = _entered(_ENTRY, facts=EntryFacts((), 0))

    for outcome in (entered, unobserved, None):
        assert probed("A", "new", passed, InterfaceProof("probado"), outcome).outcome == "proved"
    assert probed("A", "new", failing, None, below).outcome == "failing"


def test_a_step_beneath_several_points_names_them_all() -> None:
    below = _entered(_ENTRY, _ENTRY_API, facts=EntryFacts((), 0))
    found = probed("A", "new", TestCaseResult("t", status="passed"), None, below)

    assert found.kind == "entry_point:cli,api:14"
    assert why_text(found.kind) == (
        "no entra por ninguno de los puntos de entrada `cli` y `api`, que nombra el paso de la "
        "línea 14"
    )


def test_what_passes_with_another_value_is_only_asserted_at_a_terminal() -> None:
    """O8: the delegation covers the rest; one rule, `counts`, for the journal, the graph and
    who signs the commit."""
    waiting = _waiting(["A", "B"], terminal=("B",))
    both = AssertionDecision(("A", "B"), (), BY, "unattended")
    vias = ALLOWED.vias()

    assert terminal_only(waiting) == ("B",)
    assert terminal_only([replace(waiting[0], kind="interface_final:fuera_del_proceso")]) == ()
    assert not both.counts(vias, ("B",))
    assert both.counts(vias, ())
    assert both.answered("terminal").counts(ANSWERED, ("B",))
    assert not both.answered("terminal").counts((), ())
    assert not replace(both, via="").counts(vias, ())
    assert both.against(waiting, vias) is None
    assert both.asserter(vias, ("B",)) is None
    assert both.answered("terminal").against(waiting, vias) == both.answered("terminal")
    assert both.answered("terminal").asserter(vias, ("B",)) == Asserter(BY, "terminal")
    rest = both.leaving(("B",))
    assert rest == AssertionDecision(("A",), (), BY, "unattended")
    assert rest.against(waiting, vias) == AssertionDecision(("A",), ("B",), BY, "unattended")
    assert AssertionDecision((), via="").against(waiting, vias) == AssertionDecision((), ("A", "B"))


def test_the_journals_unattended_decision_on_such_a_test_is_none() -> None:
    waiting = _waiting(["A", "B"], terminal=("B",))
    record = decided_record(AssertionDecision(("A", "B"), (), BY, "unattended"), "h1", ["A", "B"])
    rest = decided_record(AssertionDecision(("A",), ("B",), BY, "unattended"), "h1", ["A", "B"])

    assert last_asserted([record], "h1", waiting, ALLOWED.vias()) is None
    assert last_asserted([rest], "h1", waiting, ALLOWED.vias()) == AssertionDecision(
        ("A",), ("B",), BY, "unattended"
    )


def test_what_a_person_reads_first_of_such_a_test_is_the_fact_against_it() -> None:
    found = ProbedTest("INS-005", "unproved", OTHER_VALUE, "test_ins")
    fact = (
        "on otro valor en lugar de alguno de los de su escenario, su test sigue pasando, y "
        "ninguno lo caza una aserción de su Entonces. Puede ser una negación o una entrada, o un "
        "test que no compara nada. Léelo. Aun así"
    )
    claim = "que el código de HEAD cumple INS-005 y su test `test_ins` lo comprueba"

    assert claim_text("Afirmas", found) == f"C{fact} afirmas {claim}"
    assert claim_text("afirmarías", found) == f"c{fact} afirmarías {claim}"
    assert claim_text("Afirmas", found, "register") == (
        f"C{fact} afirmas {claim}; el test lo escribió una persona: Lictor no lo ha juzgado "
        "frente al rojo"
    )
    plain = replace(found, kind="interface_final:fuera_del_proceso")
    assert claim_text("Afirmas", plain) == (
        f"Afirmas {claim}; Lictor no pudo probarlo: no llama al código desde sus pasos, y desde el "
        "Cuando y el Entonces abre conexiones o lanza procesos"
    )


def test_the_pause_says_which_test_the_option_leaves_only_where_it_asserts() -> None:
    waiting = _waiting(["A", "B"], terminal=("B",))
    line = "B solo se afirma en un terminal: con `--yes` queda sin afirmar."
    told = pause_text(waiting, name=None, report="r", delegation=ALLOWED)

    assert f"lo comprueba. {line}\n" in told
    assert "A solo se afirma" not in told
    assert "solo se afirma en un terminal" not in pause_text(waiting, name=None, report="r")


def test_each_ending_of_a_test_the_option_doesnt_assert_says_what_comes_next() -> None:
    why = (
        "INS-005 no se afirma sin terminal: con otro valor en lugar de alguno de los de su "
        "escenario su test sigue pasando y ninguno lo caza una aserción de su Entonces, y eso lo "
        "lee una persona."
    )
    assert not_unattended("INS-005") == why
    assert terminal_only_text("INS-005", "paused") == (
        f"{why} No se ha afirmado nada: la pausa sigue. Lanza `lictor run --assert INS-005` en un "
        "terminal."
    )
    assert terminal_only_text("INS-005", "closed") == (
        f"{why} Queda sin afirmar: el run siguiente en este worktree te lo preguntará al final, "
        "en un terminal."
    )
    assert terminal_only_text("INS-005", "register") == (
        f"{why} No se ha registrado: lanza `lictor register INS-005` en un terminal."
    )


def test_the_asserted_whose_test_calls_no_code_are_counted() -> None:
    """O9: what stops being proved is told and counted."""
    kinds = {
        "INS-003": "interface_final:fuera_del_proceso",
        "OK-001": "interface_final:a_traves",
        "INS-005": OTHER_VALUE,
        "INS-007": "interface_final:fuera_del_proceso",
    }

    assert uncalled_note(kinds) == (
        "3 (INS-003, INS-005, INS-007); de ellos, con un test que sigue pasando con "
        "otros valores: 1"
    )
    assert uncalled_note({"OK-001": "interface_final:a_traves"}) is None
