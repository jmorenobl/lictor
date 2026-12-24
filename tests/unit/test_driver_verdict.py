"""The fresh driver judged test by test (0.33.0, ADR-0025)."""

from collections.abc import Mapping, Sequence

import pytest

from lictor.domain.driver_verdict import (
    BASIC_IMPOSTOR,
    ENTRY_POINT,
    FINAL_INTERFACE_RESULTS,
    INTERFACE_FIXABLE,
    KEPT_STUB,
    NO_IMPOSTOR_REMEDY,
    NO_INTERFACE_IMPOSTOR,
    PROVED,
    RED,
    RED_RULE,
    RESPECIFIED,
    SCENARIOS_KIND,
    SEALED_WITHOUT,
    STUB_IMPOSTOR,
    STUB_UNCHECKED,
    UNDEFINED_STEP,
    DriverJudgement,
    ScenarioJudgement,
    WholeProblem,
    interface_final,
    judged,
    judgement_text,
    kind_text,
    next_step,
    regressions,
    sealed_unproved_kind,
    to_assert_text,
    verdict_of,
)


def _causes(
    judgement: DriverJudgement, details: Mapping[str, str]
) -> dict[str, list[tuple[str, str]]]:
    """Each test with the one cause that stands, and its facts."""
    return {sid: [(judgement.scenarios[sid].kind, told)] for sid, told in details.items()}


def _told(
    judgement: DriverJudgement,
    details: Mapping[str, str],
    accepted_before: Sequence[str],
    max_chars: int,
) -> str:
    return judgement_text(judgement, _causes(judgement, details), accepted_before, max_chars)


def _told_to_person(judgement: DriverJudgement, details: Mapping[str, str]) -> str:
    return to_assert_text(judgement, _causes(judgement, details))


@pytest.mark.parametrize(
    ("kind", "verdict"),
    [
        (RED_RULE, "to_fix"),
        (UNDEFINED_STEP, "to_fix"),
        (STUB_IMPOSTOR, "to_fix"),
        (BASIC_IMPOSTOR, "to_fix"),
        (KEPT_STUB, "to_fix"),
        (INTERFACE_FIXABLE, "to_fix"),
        (ENTRY_POINT, "to_fix"),
        (NO_INTERFACE_IMPOSTOR, "to_assert"),
        (RESPECIFIED, "to_assert"),
        (STUB_UNCHECKED, "unchecked"),
        (RED, "accepted"),
        (PROVED, "accepted"),
        ("cualquier_otro", "accepted"),
    ],
)
def test_each_cause_leads_to_one_verdict(kind: str, verdict: str) -> None:
    assert verdict_of(kind) == verdict


@pytest.mark.parametrize("result", sorted(FINAL_INTERFACE_RESULTS))
def test_what_the_interface_can_t_prove_for_good_goes_to_a_person(result: str) -> None:
    assert interface_final(result) == f"interface_final:{result}"
    assert verdict_of(interface_final(result)) == "to_assert"


def test_the_final_results_are_those_the_spec_names() -> None:
    assert {
        "sin_alterar",
        "a_traves",
        "no_concluyente",
        "provocada",
        "solo_el_valor",
        "ilegible",
        "fuera_del_proceso",
        "pasa_con_otro_valor",
    } == FINAL_INTERFACE_RESULTS


def test_a_kind_that_only_starts_like_the_family_is_not_one() -> None:
    assert verdict_of("interface_finalista") == "accepted"


def test_a_later_phase_may_only_make_a_test_worse() -> None:
    found = judged(
        [
            ("A", RED),
            ("A", STUB_IMPOSTOR),
            ("B", RED),
            ("B", STUB_UNCHECKED),
            ("C", STUB_UNCHECKED),
            ("C", RED),
            ("D", RED_RULE),
            ("D", RESPECIFIED),
            ("E", RESPECIFIED),
            ("E", RED_RULE),
            ("F", NO_INTERFACE_IMPOSTOR),
            ("F", PROVED),
        ]
    )

    assert {sid: j.kind for sid, j in found.scenarios.items()} == {
        "A": STUB_IMPOSTOR,
        "B": STUB_UNCHECKED,
        "C": STUB_UNCHECKED,
        "D": RED_RULE,  # between two problems, the first stands
        "E": RESPECIFIED,
        "F": NO_INTERFACE_IMPOSTOR,
    }
    assert list(found.scenarios) == ["A", "B", "C", "D", "E", "F"]


def test_the_judgement_lists_each_verdict_and_its_record() -> None:
    judgement = judged(
        [("A", RED), ("B", RED_RULE), ("C", RESPECIFIED), ("D", STUB_UNCHECKED)],
        [WholeProblem("control", "no pasa el lint")],
    )

    assert judgement.accepted == ("A",)
    assert judgement.to_fix == ("B",)
    assert judgement.to_assert == ("C",)
    assert judgement.having("unchecked") == ("D",)
    assert judgement.reason == "control"
    assert judgement.record() == {
        "A": {"verdict": "accepted", "kind": RED},
        "B": {"verdict": "to_fix", "kind": RED_RULE},
        "C": {"verdict": "to_assert", "kind": RESPECIFIED},
        "D": {"verdict": "unchecked", "kind": STUB_UNCHECKED},
    }
    assert judgement.causes() == {"B": RED_RULE, "C": RESPECIFIED}


def test_without_a_problem_of_the_whole_the_reason_is_its_tests() -> None:
    assert judged([("A", RED_RULE)]).reason == SCENARIOS_KIND == "escenarios"
    assert DriverJudgement().reason == "escenarios"


@pytest.mark.parametrize(
    ("whole", "kinds", "attempt", "step"),
    [
        ((), [("A", RED)], 1, "seal"),
        ((), [("A", RED), ("B", RESPECIFIED)], 1, "seal"),
        ((), [("A", RED), ("B", RESPECIFIED)], 2, "seal"),
        ((), [("A", STUB_UNCHECKED)], 2, "seal"),
        ((), [], 1, "seal"),
        ((), [("A", RED_RULE)], 1, "retry"),
        ((), [("A", RED_RULE), ("B", RESPECIFIED)], 1, "retry"),
        ((), [("A", RED_RULE)], 2, "stop"),
        ((), [("A", RED_RULE)], 3, "stop"),
        ((WholeProblem("mapeo", "x"),), [], 1, "retry"),
        ((WholeProblem("mapeo", "x"),), [("A", RESPECIFIED)], 2, "stop"),
    ],
)
def test_next_step(
    whole: tuple[WholeProblem, ...], kinds: list[tuple[str, str]], attempt: int, step: str
) -> None:
    assert next_step(judged(kinds, whole), attempt, max_attempts=2) == step


def test_the_verdict_never_depends_on_the_attempt() -> None:
    """M2: the same cause leads to the same verdict in the first attempt and in the last."""
    for attempt in (1, 2, 5):
        judgement = judged([("A", NO_INTERFACE_IMPOSTOR)])
        assert judgement.scenarios["A"] == ScenarioJudgement(
            "A", "to_assert", NO_INTERFACE_IMPOSTOR
        )
        assert next_step(judgement, attempt, max_attempts=2) == "seal"


def test_regressions_are_what_the_attempt_before_accepted_and_this_one_doesn_t() -> None:
    judgement = judged([("A", RED_RULE), ("B", RED), ("C", RESPECIFIED), ("D", STUB_UNCHECKED)])

    assert regressions(judgement, ["A", "B", "C", "D", "Z"]) == ("A", "C", "D")
    assert regressions(judgement, []) == ()


def test_each_kind_is_told_in_a_few_words() -> None:
    assert kind_text(RED_RULE) == "su test no falla por un rojo válido"
    assert kind_text(interface_final("solo_el_valor")).endswith(
        "no pudo probarlo: solo se probó que lee el valor de su escenario"
    )
    assert kind_text(interface_final("otro")).endswith("no pudo probarlo: otro")
    assert NO_IMPOSTOR_REMEDY in kind_text(NO_INTERFACE_IMPOSTOR)
    assert kind_text("desconocido") == "desconocido"


def test_the_text_tells_the_whole_first_then_each_test_with_the_regressions_first() -> None:
    judgement = judged(
        [("A", RED_RULE), ("B", STUB_IMPOSTOR), ("C", RESPECIFIED), ("D", RED)],
        [WholeProblem("control", "No pasa el control 'lint'.")],
    )
    details = {"A": "El test de A falla con error", "B": "El test de B pasa\ncon None"}

    text = _told(judgement, details, accepted_before=["B"], max_chars=4000)

    assert text == (
        "No pasa el control 'lint'.\n\n"
        "Tests por corregir:\n"
        "- B (un intento anterior lo aceptó): su test no comprueba lo que devuelven los stubs.\n"
        "  El test de B pasa\n"
        "  con None\n\n"
        "- A: su test no falla por un rojo válido.\n"
        "  El test de A falla con error\n\n"
        "Tests que Lictor no puede probar (otro intento no lo cambia; si el resto se corrige, el "
        "driver se sella sin ellos y los decide una persona):\n"
        f"- C: {kind_text(RESPECIFIED)}."
    )
    assert "- D" not in text


def test_the_text_is_bounded_and_names_the_tests_it_leaves_out() -> None:
    ids = [f"S-{n:03}" for n in range(1, 41)]
    judgement = judged([(sid, RED_RULE) for sid in ids])
    details = dict.fromkeys(ids, "x" * 200)

    text = _told(judgement, details, [], max_chars=1500)

    assert len(text) <= 1500
    assert "- S-001:" in text
    shown = [sid for sid in ids if f"- {sid}:" in text]
    left = [sid for sid in ids if sid not in shown]
    assert left
    assert text.endswith(f"… y {len(left)} más: {', '.join(left)}")


def test_one_tests_long_facts_leave_room_for_the_rest() -> None:
    """M6: when the whole doesn't fit, each test's facts take at most a quarter of the text, so
    one long trace doesn't push the other tests into «y N más»; it keeps its head and its tail,
    where the assertion is (N7 of the second review)."""
    judgement = judged([("A", RED_RULE), ("B", RED_RULE)])
    details = {"A": f"Traceback{'a' * 5000}AssertionError: 3 != 4", "B": "El test de B falla"}

    text = _told(judgement, details, [], max_chars=2000)

    assert "  Traceback" in text
    assert "AssertionError: 3 != 4" in text
    assert "\n  …\n" in text
    assert "a" * 500 not in text
    assert "  El test de B falla" in text
    assert "más:" not in text


def test_one_long_trace_that_fits_is_told_whole() -> None:
    """N7: the share per test applies only when the whole doesn't fit."""
    judgement = judged([("A", RED_RULE)])
    trace = f"Traceback{'a' * 2990}AssertionError"

    text = _told(judgement, {"A": trace}, [], max_chars=4000)

    assert trace in text


def test_the_text_for_runs_keeps_every_fact() -> None:
    judgement = judged([("A", RED_RULE)])

    assert "a" * 5000 in _told(judgement, {"A": "a" * 5000}, [], max_chars=10**9)


def test_everything_that_fits_is_told_whole() -> None:
    judgement = judged([("A", RED_RULE), ("B", RED_RULE)])

    text = _told(judgement, {}, [], max_chars=120)

    assert "más:" not in text
    assert text.count("su test no falla") == 2


def test_a_whole_problem_longer_than_the_limit_is_cut() -> None:
    judgement = judged([("A", RED_RULE)], [WholeProblem("mapeo", "m" * 50)])

    assert _told(judgement, {}, [], max_chars=20) == "m" * 20
    assert _told(judgement, {}, [], max_chars=50) == "m" * 50


def test_what_a_person_reads_of_the_tests_left_out_of_the_seal() -> None:
    judgement = judged([("A", RED), ("B", NO_INTERFACE_IMPOSTOR)])

    text = _told_to_person(judgement, {"B": "El test test_b pasa con un driver nuevo."})

    assert text == (
        f"- B: {kind_text(NO_INTERFACE_IMPOSTOR)}.\n  El test test_b pasa con un driver nuevo."
    )


@pytest.mark.parametrize(
    ("kind", "read"),
    [
        (RESPECIFIED, RESPECIFIED),
        (NO_INTERFACE_IMPOSTOR, NO_INTERFACE_IMPOSTOR),
        (interface_final("ilegible"), interface_final("ilegible")),
        (RED, SEALED_WITHOUT),
        (PROVED, SEALED_WITHOUT),
        ("", SEALED_WITHOUT),
        (None, SEALED_WITHOUT),
        (3, SEALED_WITHOUT),
    ],
)
def test_what_a_seal_was_sealed_without_is_always_a_person_s(kind: object, read: str) -> None:
    """Nothing a seal holds turns an unproved test into an accepted one (0.33.0)."""
    assert sealed_unproved_kind(kind) == read
    assert verdict_of(sealed_unproved_kind(kind)) == "to_assert"


def test_a_result_of_the_interface_with_a_colon_is_told_whole() -> None:
    assert kind_text(interface_final("otro:resultado")).endswith("no pudo probarlo: otro:resultado")


def test_a_blank_line_of_a_detail_stays_blank() -> None:
    judgement = judged([("A", RED_RULE)])

    text = _told(judgement, {"A": "uno\n\ndos"}, [], max_chars=4000)

    assert text == (f"Tests por corregir:\n- A: {kind_text(RED_RULE)}.\n  uno\n\n  dos")


def test_every_problem_of_the_whole_is_told_before_the_tests() -> None:
    judgement = judged(
        [("A", RED_RULE)], [WholeProblem("control", "Uno."), WholeProblem("mapeo", "Dos.")]
    )

    text = _told(judgement, {}, [], max_chars=4000)

    assert text == f"Uno.\n\nDos.\n\nTests por corregir:\n- A: {kind_text(RED_RULE)}."


def test_a_text_exactly_at_the_limit_is_told_whole() -> None:
    judgement = judged([("A", RED_RULE), ("B", RED_RULE)])
    full = _told(judgement, {}, [], max_chars=4000)

    assert _told(judgement, {}, [], max_chars=len(full)) == full
    assert _told(judgement, {}, [], max_chars=len(full) - 1) != full


def _three_pieces() -> tuple[DriverJudgement, dict[str, str], list[str]]:
    judgement = judged([("A", RED_RULE), ("B", RED_RULE), ("C", RED_RULE)])
    details = {"C": "c" * 300}
    pieces = _told(judgement, details, [], max_chars=10_000).split("\n\n")
    assert len(pieces) == 3
    return judgement, details, pieces


def test_a_test_is_told_only_if_it_fits_with_the_names_of_the_rest() -> None:
    """The first entry needs its own length, its separator and the reserve for «y N más» with the
    IDs left after it: 80 characters and each ID with its separator."""
    judgement, details, (a, _b, _c) = _three_pieces()
    shown_a = len(a) + 2 + 80 + 2 * (1 + 2)

    assert _told(judgement, details, [], shown_a - 1) == "… y 3 más: A, B, C"
    assert _told(judgement, details, [], shown_a) == f"{a}\n\n… y 2 más: B, C"


def test_each_test_told_counts_with_its_separator() -> None:
    judgement, details, (a, b, _c) = _three_pieces()
    shown_b = len(a) + 2 + len(b) + 2 + 80 + (1 + 2)

    assert _told(judgement, details, [], shown_b - 1) == f"{a}\n\n… y 2 más: B, C"
    assert _told(judgement, details, [], shown_b) == f"{a}\n\n{b}\n\n… y 1 más: C"


def test_each_test_left_out_of_the_seal_is_told_apart() -> None:
    judgement = judged([("A", RESPECIFIED), ("B", NO_INTERFACE_IMPOSTOR)])

    text = _told_to_person(judgement, {"B": "Detalle de B."})

    assert text == (
        f"- A: {kind_text(RESPECIFIED)}.\n\n"
        f"- B: {kind_text(NO_INTERFACE_IMPOSTOR)}.\n  Detalle de B."
    )


def test_a_test_with_two_causes_to_fix_is_told_both_at_once() -> None:
    """0.39.0: told one at a time, the second would cost the driver another attempt. The cause
    that stands goes first, whatever the order, and what a person decides is no cause to fix."""
    judgement = judged([("A", RED), ("A", ENTRY_POINT), ("A", STUB_IMPOSTOR)])
    causes = {
        "A": [
            (STUB_IMPOSTOR, "Detalle del stub."),
            (ENTRY_POINT, "El paso no entra."),
            (RESPECIFIED, "Lo decide una persona."),
        ]
    }

    text = judgement_text(judgement, causes, [], max_chars=4000)

    assert text == (
        f"Tests por corregir:\n- A: {kind_text(ENTRY_POINT)}.\n  El paso no entra.\n"
        f"  Además: {kind_text(STUB_IMPOSTOR)}.\n  Detalle del stub."
    )
    assert judgement.record() == {"A": {"verdict": "to_fix", "kind": ENTRY_POINT}}


def test_two_long_causes_share_what_one_test_may_take() -> None:
    judgement = judged([("A", ENTRY_POINT), ("A", STUB_IMPOSTOR), ("B", RED_RULE)])
    causes = {"A": [(ENTRY_POINT, "e" * 3000), (STUB_IMPOSTOR, "s" * 3000)]}

    text = judgement_text(judgement, causes, [], max_chars=2000)

    # A quarter of the limit for the test, half of it for each cause, the cut among them.
    assert (text.count("e" * 122), text.count("s" * 122)) == (2, 2)
    assert "e" * 125 not in text
    assert "Además: su test no comprueba" in text
    assert "- B:" in text


def test_what_a_person_decides_is_told_with_the_cause_that_stands_alone() -> None:
    judgement = judged([("A", RESPECIFIED), ("A", interface_final("a_traves"))])
    causes = {"A": [(RESPECIFIED, "Uno."), (interface_final("a_traves"), "Dos.")]}

    assert to_assert_text(judgement, causes) == f"- A: {kind_text(RESPECIFIED)}.\n  Uno."


def test_a_person_never_reads_what_the_agent_would_have_to_fix() -> None:
    judgement = judged([("A", RESPECIFIED)])
    causes = {"A": [(RESPECIFIED, "Uno."), (STUB_IMPOSTOR, "Dos.")]}

    assert to_assert_text(judgement, causes) == f"- A: {kind_text(RESPECIFIED)}.\n  Uno."
