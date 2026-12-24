"""Entry points (0.39.0, ADR-0029): which steps name one, and whether they went in through it."""

import unicodedata

import pytest

from lictor.domain.entry_points import (
    FORMS,
    STATES,
    Entered,
    EntryFacts,
    EntryOutcome,
    EntryPoint,
    EntryTarget,
    NamedStep,
    ScenarioStep,
    StepFinding,
    best_state,
    entries_record,
    entry_outcome,
    leading_space_literals,
    named_steps,
    names,
    names_in_process,
    parse_entered,
    parse_states,
    unmatched_literals,
)


def _inside(entry: str, *named_by: str) -> EntryPoint:
    return EntryPoint(entry, "cli", EntryTarget("app.main", entry), (), named_by, "")


CLI = _inside("cli", "con la CLI", '"encina ')
API = _inside("api", " /v1/")
REMOTE = EntryPoint("instalacion", "http", None, ("instancia",), ("en la instalación",), "")
POINTS = (CLI, API, REMOTE)


def _steps(*written: tuple[str, str]) -> tuple[ScenarioStep, ...]:
    """Steps with their index, each on the line `index + 10`."""
    return tuple(
        ScenarioStep(index, kind, index + 10, text) for index, (kind, text) in enumerate(written)
    )


def _saw(last_step: int, *entered: tuple[int, str, str]) -> EntryFacts:
    return EntryFacts(tuple(Entered(*entry) for entry in entered), last_step)


GIVEN = ("given", "una organización")
WHEN_CLI = ("when", "crea el proyecto con la CLI")
WHEN = ("when", "crea el proyecto")
THEN_CLI = ("then", "con la CLI se ve el proyecto")
THEN = ("then", "el proyecto existe")


def test_a_point_with_enters_runs_in_process_and_one_with_needs_outside() -> None:
    assert CLI.in_process
    assert not REMOTE.in_process
    assert str(CLI.enters) == "app.main:cli"
    assert FORMS == ("cli", "http", "worker", "ui", "mcp")


@pytest.mark.parametrize(
    ("text", "literal", "named"),
    [
        ("crea el proyecto con la CLI", "con la CLI", True),
        ("crea el proyecto con la cli", "con la CLI", False),
        ("pide GET /v1/projects", " /v1/", True),
        ("/v1/projects responde", " /v1/", False),
        (unicodedata.normalize("NFD", "en la instalación"), "instalación", True),
        ("en la instalación", unicodedata.normalize("NFD", "instalación"), True),
    ],
)
def test_a_step_names_a_literal_as_written_once_both_are_in_nfc(
    text: str, literal: str, named: bool
) -> None:
    assert names(text, literal) is named


def test_only_a_when_or_a_then_names_a_point() -> None:
    steps = _steps(("given", "un proyecto creado con la CLI"), WHEN_CLI, THEN, THEN_CLI)

    assert named_steps(steps, POINTS) == (
        NamedStep(steps[1], ("cli",)),
        NamedStep(steps[3], ("cli",)),
    )


def test_a_step_names_every_point_in_the_order_they_are_declared() -> None:
    steps = _steps(("when", 'pide GET /v1/x y ejecuta "encina x" con la CLI en la instalación'))

    assert named_steps(steps, POINTS) == (NamedStep(steps[0], ("cli", "api", "instalacion")),)


def test_a_point_without_literals_is_named_by_no_step() -> None:
    assert named_steps(_steps(WHEN_CLI), (_inside("cli"),)) == ()


BOTH = ("when", "con la CLI pide GET /v1/projects")
CLI_AND_REMOTE = ("when", "con la CLI en la instalación")
ONLY_REMOTE = ("then", "en la instalación hay un proyecto")


@pytest.mark.parametrize(
    ("steps", "facts", "outcome", "findings"),
    [
        pytest.param(
            (GIVEN, WHEN_CLI), _saw(0), "sin_observar", ["sin_observar"], id="not reached"
        ),
        pytest.param((WHEN_CLI,), _saw(-1), "sin_observar", ["sin_observar"], id="nothing began"),
        pytest.param((WHEN_CLI,), _saw(0, (0, "when", "cli")), "entra", ["entra"], id="when in"),
        pytest.param((WHEN_CLI,), _saw(0), "por_debajo", ["por_debajo"], id="when below"),
        pytest.param(
            (WHEN_CLI,), _saw(0, (0, "when", "api")), "por_debajo", ["por_debajo"], id="by another"
        ),
        pytest.param(
            (WHEN, WHEN_CLI),
            _saw(1, (0, "when", "cli")),
            "por_debajo",
            ["por_debajo"],
            id="a when reads nothing from before",
        ),
        pytest.param(
            (WHEN, THEN_CLI), _saw(1, (1, "then", "cli")), "entra", ["entra"], id="then in"
        ),
        pytest.param(
            (WHEN, THEN_CLI),
            _saw(1, (0, "when", "cli")),
            "entra_antes",
            ["entra_antes"],
            id="then reads a when that names nothing",
        ),
        pytest.param(
            (WHEN, THEN, THEN_CLI),
            _saw(2, (1, "then", "cli")),
            "entra_antes",
            ["entra_antes"],
            id="then reads a then",
        ),
        pytest.param(
            (WHEN, THEN_CLI, THEN),
            _saw(2, (2, "then", "cli")),
            "por_debajo",
            ["por_debajo"],
            id="then reads nothing from after",
        ),
        pytest.param((WHEN, THEN_CLI), _saw(1), "por_debajo", ["por_debajo"], id="then below"),
        pytest.param(
            (WHEN, THEN_CLI),
            _saw(1, (0, "when", "api")),
            "por_debajo",
            ["por_debajo"],
            id="then after another point",
        ),
        pytest.param(
            (GIVEN, THEN_CLI),
            _saw(1, (0, "given", "cli")),
            "por_debajo",
            ["por_debajo"],
            id="only a given entered",
        ),
        pytest.param(
            (WHEN, THEN_CLI),
            _saw(1, (-1, "", "cli")),
            "por_debajo",
            ["por_debajo"],
            id="entered outside of any step",
        ),
        pytest.param(
            (BOTH,), _saw(0, (0, "when", "api")), "entra", ["entra"], id="in by the second it names"
        ),
        pytest.param(
            (CLI_AND_REMOTE,), _saw(0), "por_debajo", ["por_debajo"], id="one of each is judged"
        ),
        pytest.param((WHEN, ONLY_REMOTE), _saw(1), "fuera", ["fuera"], id="only outside"),
        pytest.param(
            (WHEN_CLI, ONLY_REMOTE),
            _saw(1, (0, "when", "cli")),
            "entra",
            ["entra", "fuera"],
            id="outside is told and not judged",
        ),
        pytest.param((GIVEN, WHEN, THEN), _saw(2), "sin_nombrar", [], id="names none"),
        pytest.param((WHEN, THEN), None, "sin_nombrar", [], id="names none, not observed"),
        pytest.param((WHEN, ONLY_REMOTE), None, "fuera", ["fuera"], id="outside, not observed"),
        pytest.param((WHEN_CLI,), None, "sin_medir", ["sin_medir"], id="not observed"),
        pytest.param(
            (WHEN_CLI, ONLY_REMOTE),
            None,
            "sin_medir",
            ["sin_medir", "fuera"],
            id="one of each, not observed",
        ),
    ],
)
def test_each_step_is_judged_by_the_table_of_the_adr(
    steps: tuple[tuple[str, str], ...],
    facts: EntryFacts | None,
    outcome: str,
    findings: list[str],
) -> None:
    judged = entry_outcome(_steps(*steps), facts, POINTS)

    assert judged.outcome == outcome
    assert [step.finding for step in judged.steps] == findings


# When by `cli` (0), then by `cli` (1), when by `api` (2), then by `api` (3).
FOUR = _steps(
    WHEN_CLI, THEN_CLI, ("when", "pide GET /v1/projects"), ("then", "GET /v1/projects da 200")
)


@pytest.mark.parametrize(
    ("facts", "outcome"),
    [
        (_saw(2, (0, "when", "cli")), "por_debajo"),
        (_saw(1, (0, "when", "cli")), "sin_observar"),
        (_saw(3, (0, "when", "cli"), (1, "then", "cli"), (2, "when", "api")), "entra_antes"),
        (
            _saw(3, (0, "when", "cli"), (1, "then", "cli"), (2, "when", "api"), (3, "then", "api")),
            "entra",
        ),
    ],
)
def test_a_test_keeps_the_worst_of_its_steps(facts: EntryFacts, outcome: str) -> None:
    assert entry_outcome(FOUR, facts, POINTS).outcome == outcome


def test_a_then_says_the_line_of_the_last_step_that_entered_before_it() -> None:
    steps = _steps(WHEN, WHEN, THEN, THEN_CLI)
    facts = _saw(3, (0, "when", "cli"), (1, "when", "cli"), (2, "then", "api"))

    judged = entry_outcome(steps, facts, POINTS)

    assert judged.steps == (
        StepFinding(NamedStep(steps[3], ("cli",)), "entra_antes", read_from=11),
    )
    assert judged.entered == ("cli", "api")


def test_an_entry_of_a_step_that_is_not_given_has_no_line() -> None:
    then = _steps(WHEN, THEN_CLI)[1:]

    judged = entry_outcome(then, _saw(1, (0, "when", "cli")), POINTS)

    assert judged.outcome == "entra_antes"
    assert judged.steps[0].read_from is None


def test_a_step_that_entered_reads_from_no_other() -> None:
    steps = _steps(WHEN, THEN_CLI)
    facts = _saw(1, (0, "when", "cli"), (1, "then", "cli"))

    assert entry_outcome(steps, facts, POINTS).steps[0].read_from is None


def test_a_test_says_the_points_its_when_and_then_entered_named_or_not() -> None:
    facts = _saw(2, (-1, "", "cli"), (0, "given", "cli"), (1, "when", "api"), (2, "then", "api"))

    assert entry_outcome(_steps(GIVEN, WHEN, THEN), facts, POINTS) == EntryOutcome(
        "sin_nombrar", (), ("api",)
    )


def test_the_record_has_each_step_whole() -> None:
    facts = _saw(0, (0, "when", "api"), (0, "when", "cli"))

    assert entry_outcome(_steps(CLI_AND_REMOTE), facts, POINTS).record() == {
        "outcome": "entra",
        "entered": ["api", "cli"],
        "steps": [
            {
                "index": 0,
                "kind": "when",
                "line": 10,
                "entries": ["cli", "instalacion"],
                "finding": "entra",
                "entered": ["api", "cli"],
                "read_from": None,
                "outside": ["instalacion"],
            }
        ],
    }


def test_the_record_says_where_a_then_read_from() -> None:
    record = entry_outcome(_steps(WHEN, THEN_CLI), _saw(1, (0, "when", "cli")), POINTS).record()

    steps = record["steps"]
    assert isinstance(steps, list)
    assert steps[0]["read_from"] == 10
    assert steps[0]["entered"] == []


def test_a_literal_only_a_given_holds_names_no_step() -> None:
    scenarios = [_steps(("given", "hay GET /v1/x"), WHEN_CLI), _steps(ONLY_REMOTE)]

    assert unmatched_literals(scenarios, POINTS) == (("cli", '"encina '), ("api", " /v1/"))


def test_a_literal_that_begins_with_a_space_is_told() -> None:
    assert leading_space_literals(POINTS) == (("api", " /v1/"),)


@pytest.mark.parametrize(
    ("text", "entered"),
    [
        ("", ()),
        ("0:when:cli", (Entered(0, "when", "cli"),)),
        (
            "-1::cli,12:then:a-b_1,0:given:api",
            (Entered(-1, "", "cli"), Entered(12, "then", "a-b_1"), Entered(0, "given", "api")),
        ),
        ("basura,0:when,x:when:cli,-2:when:cli,0:otra:cli,0:when:,0:when:CLI,1:when:api", None),
    ],
)
def test_what_a_run_wrote_is_read_and_what_is_no_entry_is_left_out(
    text: str, entered: tuple[Entered, ...] | None
) -> None:
    expected = (Entered(1, "when", "api"),) if entered is None else entered
    assert parse_entered(text) == expected


def test_the_states_are_read_and_what_is_no_state_is_left_out() -> None:
    text = "cli:envuelta,api:sin_cargar,x:otra,,CLI:fija,solo"

    assert parse_states(text) == {"cli": "envuelta", "api": "sin_cargar"}
    assert parse_states("") == {}


def test_the_best_state_of_a_point_is_the_first_in_their_order() -> None:
    assert STATES == ("envuelta", "fija", "sin_nombre", "sin_cargar")
    assert best_state(["sin_cargar", "fija", "sin_nombre"]) == "fija"
    assert best_state(["sin_cargar", "envuelta"]) == "envuelta"
    assert best_state(["sin_cargar", "sin_nombre"]) == "sin_nombre"
    assert best_state([]) == "sin_cargar"


def test_what_the_end_of_a_red_says_of_its_tests() -> None:
    """By which points each entered, and which went in beneath, are still to be told (their step
    never began, or nothing observed them) or name a point outside, whatever their outcome."""
    both = ("then", "en la instalación se ve con la CLI")
    outcomes = {
        "A": entry_outcome(_steps(WHEN_CLI, both), _saw(1, (0, "when", "cli")), POINTS),
        "B": entry_outcome(_steps(WHEN_CLI, THEN_CLI), _saw(0, (0, "when", "cli")), POINTS),
        "C": entry_outcome(_steps(WHEN_CLI, THEN_CLI), _saw(0), POINTS),
        "D": entry_outcome(_steps(WHEN, THEN_CLI), None, POINTS),
        "E": entry_outcome(_steps(WHEN), _saw(0), POINTS),
    }

    assert entries_record(outcomes) == {
        "entered": {"A": ["cli"], "B": ["cli"], "C": [], "D": [], "E": []},
        "below": ["C"],
        "unobserved": ["B", "C", "D"],
        "outside": ["A"],
    }
    blind = entries_record(outcomes, awaited=False)
    assert blind == {**entries_record(outcomes), "unobserved": []}
    assert [outcomes[sid].untold for sid in "ABCDE"] == [(), (1,), (1,), (1,), ()]


def test_only_a_when_or_a_then_that_names_a_point_in_process_can_be_observed() -> None:
    assert names_in_process(_steps(GIVEN, THEN_CLI), POINTS)
    assert not names_in_process(_steps(("given", "con la CLI"), WHEN), POINTS)
    assert not names_in_process(_steps(("when", "entra en la instalación")), POINTS)
