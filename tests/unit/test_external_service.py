"""What a service Lictor doesn't start costs when it doesn't answer, and whom (0.39.0, ADR-0031)."""

from dataclasses import replace

import pytest

from lictor.domain.external_service import (
    ExternalPause,
    ExternalPauseError,
    ExternalServiceDownError,
    PauseSubject,
    Unanswered,
    Unanswering,
    answering,
    gravest,
    greens_with_external,
    left_unanswering,
    pause_subject,
    repeated_call,
    settle,
    silent_line,
    unanswering,
    unjudged,
)
from lictor.domain.services import ServiceDown, ServiceUse, service_not_answering

REASON = service_not_answering("app", 10, "conexión rechazada")
BEFORE = ServiceDown("app", REASON, external=True)
FAILED = ServiceDown("app", REASON, external=True, answered=True, order="unit", after=True)
NEXT = ServiceDown("app", REASON, external=True, answered=True, order="unit")
SAME = Unanswered("app", "t1")


@pytest.mark.parametrize(
    ("down", "passed", "tree", "previous", "found"),
    [
        pytest.param(BEFORE, False, "t1", None, "pause", id="nunca respondió"),
        pytest.param(BEFORE, False, "t1", SAME, "pause", id="nunca, y ya calló con este árbol"),
        pytest.param(BEFORE, True, "", None, "pause", id="nunca, sin candidato"),
        pytest.param(FAILED, True, "t1", None, "note", id="calló tras una orden que pasó"),
        pytest.param(FAILED, True, "t1", SAME, "note", id="pasó, aunque ya callara"),
        pytest.param(FAILED, False, "t1", None, "remember", id="calló y la orden falló"),
        pytest.param(NEXT, False, "t1", None, "remember", id="calló antes de la siguiente"),
        pytest.param(NEXT, True, "t1", None, "remember", id="antes de la siguiente nada pasó"),
        pytest.param(FAILED, False, "t2", SAME, "remember", id="otro árbol"),
        pytest.param(FAILED, False, "t1", Unanswered("otro", "t1"), "remember", id="otro servicio"),
        pytest.param(FAILED, False, "", Unanswered("app", ""), "remember", id="sin candidato"),
        pytest.param(FAILED, False, "t1", SAME, "fail", id="segunda vez, tras la orden"),
        pytest.param(NEXT, False, "t1", SAME, "fail", id="segunda vez, antes de la siguiente"),
    ],
)
def test_what_a_silent_service_means(
    down: ServiceDown, passed: bool, tree: str, previous: Unanswered | None, found: Unanswering
) -> None:
    assert unanswering(down, passed=passed, tree=tree, previous=previous) == found


@pytest.mark.parametrize(
    ("results", "found"),
    [
        (["note"], "note"),
        (["note", "pause"], "pause"),
        (["pause", "remember"], "remember"),
        (["remember", "pause", "note"], "remember"),
        (["remember", "fail", "pause"], "fail"),
        (["fail", "note"], "fail"),
    ],
)
def test_the_gravest_of_several_sessions_counts(
    results: list[Unanswering], found: Unanswering
) -> None:
    assert gravest(results) == found


def test_only_an_external_service_keeps_an_order_from_being_judged() -> None:
    assert unjudged(None, passed=False) is None
    assert unjudged(ServiceDown("db", "murió"), passed=False) is None
    assert unjudged(FAILED, passed=True) is None
    assert unjudged(FAILED, passed=False) is FAILED
    assert unjudged(BEFORE, passed=True) is BEFORE


def test_the_first_silence_pauses_and_the_second_fails_the_same_tree() -> None:
    assert settle([BEFORE], "t1", SAME, ()) == ExternalPause(BEFORE)
    assert settle([FAILED], "t1", None, ()) == ExternalPause(FAILED, SAME)
    assert settle([FAILED], "", None, ()) == ExternalPause(FAILED, Unanswered("app", ""))
    assert settle([FAILED], "t1", SAME, ()) == left_unanswering(FAILED)


def test_runs_at_once_are_settled_by_the_one_that_saw_it_fall() -> None:
    """P3-1: the run that starts once it is down would pause for ever, and nobody would pay."""
    assert settle([BEFORE, FAILED], "t1", None, ()) == ExternalPause(FAILED, SAME)
    assert settle([BEFORE, FAILED], "t1", SAME, ()) == left_unanswering(FAILED)


def test_one_heard_earlier_in_the_verification_had_answered() -> None:
    """O3 of P3: the session that asks next never heard it, but the verification did."""
    heard = replace(BEFORE, answered=True)

    assert settle([BEFORE], "t1", None, ("app",)) == ExternalPause(heard, SAME)
    assert settle([BEFORE], "t1", SAME, ("app",)) == left_unanswering(heard)
    assert settle([BEFORE], "t1", SAME, ("otro",)) == ExternalPause(BEFORE)
    assert settle([FAILED], "t1", None, ("app",)) == ExternalPause(FAILED, SAME)


def test_only_a_service_that_answered_some_probe_was_heard() -> None:
    uses = [
        ServiceUse("app", probes=2, unanswered=1),
        ServiceUse("otra", probes=1, unanswered=1),
        ServiceUse("db", starts=1),
        ServiceUse("cola", probes=1),
    ]

    assert answering(uses) == ("app", "cola")


def test_the_error_of_several_silences_tells_the_first() -> None:
    error = ExternalServiceDownError([BEFORE, ServiceDown("otra", "calla", external=True)])

    assert str(error) == BEFORE.reason
    assert [down.service for down in error.downs] == ["app", "otra"]


def test_a_pause_for_one_heard_in_another_session_names_no_order() -> None:
    heard = replace(BEFORE, answered=True)

    told = ExternalPause(heard, SAME).text(pause_subject("verify", "ORG-003"))

    assert told.startswith(
        "Ejecución detenida: el servicio de fuera 'app' respondía en esta misma verificación y ya "
        "no responde; la orden siguiente no llegó a correr. El intento de ORG-003 pudo tirarlo."
    )


def test_what_the_state_keeps_comes_back() -> None:
    assert SAME.record() == {"service": "app", "tree": "t1"}
    assert Unanswered.of(SAME.record()) == SAME
    assert Unanswered.of(None) is None
    assert Unanswered.of({}) == Unanswered("", "")


def test_a_pause_nobody_is_to_blame_for_says_nothing_is_spent() -> None:
    pause = ExternalPause(BEFORE)

    assert pause.service == "app"
    assert pause.text(pause_subject("verify", "ORG-003")) == (
        "Ejecución detenida: el servicio de fuera 'app' no responde (`ready` no terminó con 0 en "
        "10 s). Lictor no lo arranca: levántalo y relanza `lictor run`; ORG-003 se verifica de "
        "nuevo, sin gastar el intento.\nFinal de su log:\nconexión rechazada"
    )


def test_a_pause_that_remembers_says_what_a_second_time_costs() -> None:
    told = ExternalPause(FAILED, SAME).text(pause_subject("verify", "ORG-003"))
    follows = ExternalPause(NEXT, SAME).text(pause_subject("verify_refactor", "ORG-003"))

    assert told == (
        "Ejecución detenida: el servicio de fuera 'app' respondía antes de `unit` y no después; "
        "la orden falló. El intento de ORG-003 pudo tirarlo. Levántalo y relanza `lictor run`: "
        "se verifica de nuevo lo mismo, y si vuelve a dejarlo sin responder, el intento falla."
        "\nFinal de su log:\nconexión rechazada"
    )
    assert "la orden siguiente no llegó a correr. El refactor de ORG-003 pudo tirarlo." in follows
    assert "sin responder, el refactor se descarta." in follows


@pytest.mark.parametrize("node", ["assert_scenarios", "verify"])
def test_without_a_candidate_a_pause_promises_no_failure(node: str) -> None:
    told = ExternalPause(FAILED, Unanswered("app", "")).text(pause_subject(node, "ORG-003"))

    assert "pudo tirarlo" not in told
    assert "Levántalo y relanza `lictor run`; " in told


def test_a_remembering_pause_over_a_tree_blames_nobody_without_a_subject() -> None:
    told = ExternalPause(FAILED, SAME).text(PauseSubject("se repite"))

    assert "Levántalo y relanza `lictor run`; se repite." in told


def test_each_node_says_what_it_verifies() -> None:
    assert pause_subject("verify", "A-1") == PauseSubject(
        "A-1 se verifica de nuevo, sin gastar el intento", "El intento de A-1"
    )
    assert pause_subject("red_check", "") == PauseSubject(
        "el driver se juzga de nuevo, sin gastar el intento", "El intento del driver"
    )
    assert pause_subject("verify_refactor", "A-1") == PauseSubject(
        "el refactor de A-1 se verifica de nuevo", "El refactor de A-1", "el refactor se descarta"
    )
    assert pause_subject("verify_consolidation", "") == PauseSubject(
        "la consolidación se verifica de nuevo", "La consolidación", "ese intento se descarta"
    )
    assert pause_subject("assert_scenarios", "") == PauseSubject(
        "lo que queda por afirmar se juzga de nuevo"
    )


def test_a_candidate_that_takes_it_down_twice_hears_why() -> None:
    assert left_unanswering(FAILED) == (
        "el servicio de fuera 'app' respondía antes de la orden y no después, dos veces con este "
        "mismo intento: lo deja sin responder.\nFinal de su log:\nconexión rechazada"
    )
    assert left_unanswering(ServiceDown("app", "x", True)).endswith("lo deja sin responder.")


def test_without_a_log_the_pause_is_one_line() -> None:
    down = ServiceDown("app", service_not_answering("app", 5, ""), external=True)

    assert "\n" not in ExternalPause(down).text(pause_subject("verify", "A-1"))


@pytest.mark.parametrize(
    ("node", "state", "told"),
    [
        ("verify", {"attempt": 2}, {"resume_to": "implement", "attempt": 1}),
        ("verify", {"attempt": 0}, {"resume_to": "implement", "attempt": 0}),
        ("verify", {}, {"resume_to": "implement"}),
        ("red_check", {"driver_attempts": 1}, {"resume_to": "build_driver", "driver_attempts": 0}),
        ("red_check", {"driver_fresh": False, "driver_attempts": 1}, {}),
        ("verify", {"driver_fresh": False}, {"resume_to": "implement"}),
        ("verify_refactor", {"attempt": 2}, {"resume_to": "refactor"}),
        (
            "verify_consolidation",
            {"consolidation_attempt": 2},
            {"resume_to": "consolidate", "consolidation_attempt": 1},
        ),
        ("assert_scenarios", {"attempt": 2}, {}),
    ],
)
def test_a_lost_tree_repeats_the_call_that_left_it(
    node: str, state: dict[str, object], told: dict[str, object]
) -> None:
    assert repeated_call(node, state) == told


def test_the_errors_carry_what_silenced_them() -> None:
    down = ExternalServiceDownError([BEFORE, FAILED])
    paused = ExternalPauseError(ExternalPause(FAILED))

    assert (down.downs, down.message) == ((BEFORE, FAILED), REASON)
    assert (paused.pause, paused.message) == (ExternalPause(FAILED), REASON)


def test_the_terminal_and_the_report_say_it_in_one_line() -> None:
    assert silent_line("app") == "⏸ el servicio de fuera 'app' no responde"
    assert greens_with_external(3, 2, ["app", "cola"]) == (
        "3 verdes y 2 afirmaciones se verificaron con servicios de fuera (app, cola): Lictor "
        "comprobó que respondían, no qué ejecutan."
    )
    assert greens_with_external(1, 0, ["app"]).startswith("1 verde y 0 afirmaciones se verificó ")
    assert greens_with_external(0, 1, ["app"]).startswith("0 verdes y 1 afirmación se verificó ")
