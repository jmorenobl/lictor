"""An attempt that changes nothing stops its scenario with its reason (ADR-0004, 0.36.0)."""

import pytest

from lictor.domain.idle import (
    IDLE_LIMIT,
    IDLE_RETRY,
    answer_excerpt,
    idle_note,
    idle_streak,
    is_idle,
    quarantine_class,
    stops_idle,
)
from lictor.domain.rules import error_for_agent

NO_CHANGES = "L0-sin-cambios"


@pytest.mark.parametrize(
    ("signal", "failed_at", "idle"),
    [
        ("ok", NO_CHANGES, True),  # finished its turn, changed nothing, declared nothing
        ("ok", "acceptance", False),  # it changed something, which failed
        ("ok", "L0-rutas", False),
        ("ok", None, False),
        ("spec_conflict", NO_CHANGES, False),  # a declaration: already a stop
        ("error", NO_CHANGES, False),  # cut short (`max_turns`, a backend error)
        ("rate_limited", NO_CHANGES, False),
        ("unavailable", NO_CHANGES, False),
        ("rejected", NO_CHANGES, False),
        (None, NO_CHANGES, False),
    ],
)
def test_only_a_finished_turn_that_changed_nothing_is_idle(
    signal: str | None, failed_at: str | None, idle: bool
) -> None:
    assert is_idle(signal, failed_at) is idle


def test_the_count_is_a_streak_real_work_breaks() -> None:
    """With five attempts, idle, lint, lint, idle must not stop on the fourth."""
    count = 0
    seen = []
    for failed_at in (NO_CHANGES, "lint", "lint", NO_CHANGES, NO_CHANGES):
        count = idle_streak(count, "ok", failed_at)
        seen.append(count)
    assert seen == [1, 0, 0, 1, 2]
    assert [stops_idle(n) for n in seen] == [False, False, False, False, True]
    assert IDLE_LIMIT == 2
    assert idle_streak(1, "error", NO_CHANGES) == 0


@pytest.mark.parametrize(
    ("conflict", "idle", "suspicious", "kind"),
    [
        (True, 2, True, "conflict"),
        (False, 2, True, "sin_cambios"),
        (False, 3, False, "sin_cambios"),
        (False, 1, True, "driver_sospechoso"),
        (False, 1, False, "intentos agotados"),
        (False, 0, False, "intentos agotados"),
    ],
)
def test_the_quarantines_class_goes_by_precedence(
    conflict: bool, idle: int, suspicious: bool, kind: str
) -> None:
    assert quarantine_class(conflict=conflict, idle_attempts=idle, suspicious=suspicious) == kind


def test_the_note_of_sin_cambios_is_neutral_and_says_what_to_do() -> None:
    assert idle_note(2) == (
        "el agente terminó 2 intentos seguidos sin cambiar nada y sin declarar un conflicto: "
        "lee lo que respondió; si pregunta algo, respóndelo en la especificación o en `hints` "
        "y lanza `lictor run --new`."
    )


def test_the_retry_after_an_idle_attempt_asks_to_implement_first_then_to_declare() -> None:
    assert error_for_agent(NO_CHANGES, "El intento no cambia nada", idle=True) == IDLE_RETRY
    assert IDLE_RETRY.index("Implementa") < IDLE_RETRY.index("declara")
    assert "Lictor no lee tu respuesta" in IDLE_RETRY
    assert error_for_agent(NO_CHANGES, "El intento no cambia nada") == "El intento no cambia nada"


def test_the_answer_keeps_its_end_within_the_cap() -> None:
    assert answer_excerpt("  corto  \n", 100) == "corto"
    long = "\n".join(f"línea {n}" for n in range(1, 21)) + "\nDime A o B."
    kept = answer_excerpt(long, 30)
    assert kept.startswith("…")
    assert kept.endswith("Dime A o B.")
    assert len(kept) <= 30
    assert "línea 1\n" not in kept
    assert kept == "…línea 20\nDime A o B."
    assert answer_excerpt(long, 22) == "…línea 20\nDime A o B."
    assert answer_excerpt(long, 21) == "…Dime A o B."
    assert answer_excerpt("x" * 20, 20) == "x" * 20


def test_an_answer_of_one_long_line_keeps_its_end() -> None:
    kept = answer_excerpt("x" * 50 + "¿A o B?", 20)
    assert kept == "…" + ("x" * 50 + "¿A o B?")[-19:]
