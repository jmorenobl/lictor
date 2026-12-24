"""What Lictor says of the entry points: the rejection, the seal's lines and the run's end."""

import pytest

from lictor.domain.entry_points import (
    Entered,
    EntryFacts,
    EntryPoint,
    EntryTarget,
    ScenarioStep,
    entries_record,
    entry_outcome,
)
from lictor.domain.entry_texts import end_lines, entry_text, sealed_lines

CLI = EntryPoint("cli", "cli", EntryTarget("encina.main", "main"), (), ("con la CLI",), "")
API = EntryPoint("api", "http", EntryTarget("encina.api", "request"), (), ("GET ",), "")
REMOTE = EntryPoint("instalacion", "http", None, ("instancia",), ("en la instalación",), "")
POINTS = (CLI, API, REMOTE)
WHEN = ScenarioStep(0, "when", 14, "Ana crea el proyecto con la CLI")
THEN = ScenarioStep(1, "then", 20, "el proyecto se ve con la CLI")


def _text(*steps: ScenarioStep, entered: tuple[Entered, ...] = ()) -> str:
    return entry_text(entry_outcome(steps, EntryFacts(entered, 9), POINTS), POINTS)


def test_a_when_beneath_its_point_is_told_the_step_the_call_and_the_change() -> None:
    assert _text(WHEN) == (
        "el paso «Cuando Ana crea el proyecto con la CLI» (línea 14) nombra el punto de entrada "
        "`cli` y no entra por él: ninguna llamada que el driver hace en ese paso es a "
        "`encina.main:main`. Llámalo desde ese paso."
    )


def test_a_then_beneath_its_point_may_also_read_what_an_earlier_step_got() -> None:
    assert _text(THEN) == (
        "el paso «Entonces el proyecto se ve con la CLI» (línea 20) nombra el punto de entrada "
        "`cli` y ni él ni un paso anterior entran por él: ninguna llamada que el driver "
        "hace en ellos es a `encina.main:main`. Llámalo desde el paso, o comprueba lo que devolvió "
        "un paso que lo llamó."
    )


def test_a_step_that_names_two_points_may_enter_through_either() -> None:
    """The one outside is no way in: it isn't named."""
    both = ScenarioStep(0, "when", 3, "GET con la CLI en la instalación")

    assert _text(both) == (
        "el paso «Cuando GET con la CLI en la instalación» (línea 3) nombra los puntos de entrada "
        "`cli` y `api` y no entra por ninguno: ninguna llamada que el driver "
        "hace en ese paso es a `encina.main:main` ni a `encina.api:request`. Llama a uno de ellos "
        "desde ese paso."
    )


def test_each_step_beneath_has_its_line_and_the_ones_that_enter_none() -> None:
    assert len(_text(WHEN, THEN).splitlines()) == 2
    assert _text(WHEN, THEN, entered=(Entered(0, "when", "cli"),)) == ""


def test_the_seal_counts_what_enters_what_waits_and_what_is_outside() -> None:
    remote = ScenarioStep(1, "then", 9, "se ve en la instalación")
    entered = (Entered(0, "when", "cli"),)
    sealed = entries_record(
        {
            "A": entry_outcome((WHEN,), EntryFacts(entered, 0), POINTS),
            "B": entry_outcome((WHEN, THEN), EntryFacts(entered, 0), POINTS),
            "C": entry_outcome((WHEN, remote), EntryFacts(entered, 1), POINTS),
            "D": entry_outcome((), EntryFacts((), 0), POINTS),
        }
    )

    assert sealed_lines(sealed) == [
        "Puntos de entrada: 2 entran, 1 por observar al final, 1 fuera del proceso.",
        "⚠ C nombra un punto de entrada fuera del proceso: su verde no probará ese paso.",
    ]
    assert sealed_lines({"entered": {"A": ["cli"]}, "unobserved": [], "outside": []}) == [
        "Puntos de entrada: 1 entra."
    ]


def test_a_seal_says_no_count_that_is_zero() -> None:
    nobody: dict[str, object] = {"entered": {"A": []}, "below": [], "unobserved": []}

    assert sealed_lines({**nobody, "outside": ["A"]}) == [
        "Puntos de entrada: 1 fuera del proceso.",
        "⚠ A nombra un punto de entrada fuera del proceso: su verde no probará ese paso.",
    ]
    assert sealed_lines({**nobody, "outside": []}) == []


def test_a_then_that_names_two_points_may_call_either() -> None:
    both = ScenarioStep(1, "then", 3, "GET con la CLI")

    assert _text(both).endswith(
        "y ni él ni un paso anterior entran por uno de ellos: ninguna llamada que el driver hace "
        "en ellos es a `encina.main:main` ni a `encina.api:request`. Llama a uno de ellos desde el "
        "paso, o comprueba lo que devolvió un paso que lo llamó."
    )


@pytest.mark.parametrize("sealed", [{}, {"to_assert": []}])
def test_a_seal_that_observed_nothing_says_nothing(sealed: dict[str, object]) -> None:
    assert sealed_lines(sealed) == []


def _end(*seen: EntryFacts | None, awaited: dict[str, list[int]]) -> list[str]:
    scenarios = {
        f"ORG-{n}": entry_outcome((WHEN, THEN), facts, POINTS).record()
        for n, facts in enumerate(seen, start=1)
    }
    return end_lines({"scenarios": scenarios, "awaited": awaited, "problem": None})


def test_the_run_s_end_counts_only_the_steps_the_red_didn_t_reach() -> None:
    entered = EntryFacts((Entered(0, "when", "cli"),), 1)

    assert _end(entered, entered, awaited={"ORG-1": [1], "ORG-2": [0, 1]}) == [
        "Puntos de entrada: los 3 pasos que el rojo no alcanzó entran."
    ]
    assert _end(entered, awaited={"ORG-1": [1]}) == [
        "Puntos de entrada: el paso que el rojo no alcanzó entra."
    ]


def test_the_run_s_end_warns_of_each_step_beneath_and_each_one_still_to_be_told() -> None:
    below = EntryFacts((), 0)

    assert _end(below, None, awaited={"ORG-1": [0, 1], "ORG-2": [1]}) == [
        "⚠ ORG-1 no entra por `cli` en el paso de la línea 14.",
        "⚠ ORG-1: el paso de la línea 20 sigue sin observarse.",
        "⚠ ORG-2: el paso de la línea 14 sigue sin observarse.",
        "⚠ ORG-2: el paso de la línea 20 sigue sin observarse.",
    ]


def test_a_step_beneath_two_points_names_both_and_never_one_outside() -> None:
    both = ScenarioStep(0, "when", 3, "GET con la CLI en la instalación")
    record = entry_outcome((both,), EntryFacts((), 0), POINTS).record()

    assert end_lines({"scenarios": {"A": record}, "awaited": {}}) == [
        "⚠ A no entra por `cli` ni por `api` en el paso de la línea 3."
    ]


def test_an_observation_that_told_nothing_says_why() -> None:
    assert end_lines({"problem": "se cayó", "scenarios": {}}) == [
        "⚠ Puntos de entrada: no se pudieron observar al final: se cayó"
    ]


@pytest.mark.parametrize("told", [{}, {"scenarios": [], "awaited": 3}, {"scenarios": {"A": 1}}])
def test_a_record_with_another_shape_says_nothing(told: dict[str, object]) -> None:
    assert end_lines(told) == []
