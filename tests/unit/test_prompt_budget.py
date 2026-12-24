"""Whether the driver's prompt still leaves the agent room to work, before any call is paid."""

import pytest

from lictor.domain.prompt_budget import (
    BYTES_PER_TOKEN,
    PromptBudget,
    PromptMeasure,
    estimated_tokens,
    prompt_detail,
    prompt_measure,
    prompt_warning,
)

BUDGET = PromptBudget(context_tokens=200_000, model="opus")


def test_tokens_are_estimated_on_the_high_side_and_rounded_up() -> None:
    assert BYTES_PER_TOKEN == 3
    assert estimated_tokens(0) == 0
    assert estimated_tokens(1) == 1
    assert estimated_tokens(3) == 1
    assert estimated_tokens(4) == 2


@pytest.mark.parametrize(
    ("size", "warns"),
    [(300_000, False), (300_001, True), (143_291, False), (1_000_000, True)],
)
def test_the_warning_comes_past_half_the_context(size: int, warns: bool) -> None:
    assert (prompt_warning(size, BUDGET) is not None) is warns


def test_the_warning_says_the_worst_case_the_size_and_what_to_do() -> None:
    warning = prompt_warning(600_000, BUDGET)

    assert warning is not None
    assert "600000 bytes: unos 200000 tokens" in warning
    assert (
        "más de la mitad de los 200000 de contexto que el backend da por defecto a opus" in warning
    )
    assert "`limits.error_max_chars`" in warning
    assert warning == (
        "El prompt del próximo driver ocupa, en el peor caso (el error de un rechazo con "
        "`limits.error_max_chars` caracteres), 600000 bytes: unos 200000 tokens, más de la mitad "
        "de los 200000 de contexto que el backend da por defecto a opus. Al agente le queda poco "
        "sitio para trabajar. Lo "
        "integrado va en una línea por fichero: pesan los escenarios nuevos, `hints` y las "
        "`scoped_hints` de lo pendiente. Confirma los .feature del hito en varias tandas, reparte "
        "`hints` en `scoped_hints` con las rutas a las que vale cada texto, o usa un modelo de más "
        "contexto."
    )


def test_the_detail_tells_the_share_of_the_context_and_the_medium() -> None:
    detail = prompt_detail(143_291, BUDGET)

    assert detail == (
        "en el peor caso, 143291 bytes (unos 47764 tokens, el 24 % de los 200000 de contexto "
        "que el backend da por defecto a opus), por la entrada estándar del agente"
    )


def test_the_share_is_a_percentage_of_the_context() -> None:
    assert "el 75 % de los 200000" in prompt_detail(450_000, BUDGET)


def test_the_measure_keeps_the_bytes_the_tokens_and_the_context_it_was_measured_against() -> None:
    """H4a of P7: `run.started` keeps what the run measured, which the report compares."""
    measure = prompt_measure(143_291, BUDGET)

    assert measure == PromptMeasure(size_bytes=143_291, tokens=47_764, window=200_000)
    assert measure.record() == {"bytes": 143_291, "tokens": 47_764, "window": 200_000}
    assert PromptMeasure.of(measure.record()) == measure


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        {},
        {"tokens": 1, "window": 2},
        {"bytes": 1, "window": 2},
        {"bytes": 1, "tokens": 2},
        {"bytes": "1", "tokens": 2, "window": 3},
        {"bytes": 1, "tokens": 2.0, "window": 3},
        {"bytes": 1, "tokens": 2, "window": None},
    ],
)
def test_a_measure_the_journal_doesnt_hold_whole_reads_as_none(raw: object) -> None:
    assert PromptMeasure.of(raw) is None
