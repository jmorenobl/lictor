"""What `report.md` tells of the entry points, the unmoved greens and the test base (0.39.0)."""

from collections.abc import Collection

import pytest

from lictor.application.entry_report import EntryReport, base_lines
from lictor.domain.declared_decisions import CallDecisions
from lictor.domain.entry_points import (
    Entered,
    EntryFacts,
    EntryOutcome,
    EntryPoint,
    EntryTarget,
    ScenarioStep,
    entries_record,
    entry_outcome,
)
from lictor.domain.model import Decision, Event

CLI = EntryPoint("cli", "cli", EntryTarget("p.cli", "main"), (), ("con la CLI",), "")
WEB = EntryPoint("web", "http", None, ("instancia",), ("en la web",), "")
WHEN = ScenarioStep(0, "when", 5, "crea con la CLI")
THEN = ScenarioStep(1, "then", 6, "se ve con la CLI")
ACCEPTED = {"verdict": "accepted", "kind": "red"}
NO_SEAL = "- *Sin medir: este run no selló ningún driver.*"
TABLE = "| Escenario | Paso | Nombra | Resultado | Entró por | Observado |"
RULE = (
    "*Un paso que nombra un punto de entrada en proceso tiene que entrar por él o, si es un "
    "Entonces, leer lo que obtuvo un paso anterior que entró. La tabla dice lo que se vio de cada "
    "paso: en el rojo del driver o, lo que el rojo no alcanzó, al final del run.*"
)
STARTED: dict[str, object] = {"profile": "generic", "entry_points": {"points": [], "below": []}}


def _event(name: str, sid: str | None = None, **data: object) -> Event:
    return Event(
        id=name,
        type=f"lictor.{name}.v1",
        source="t",
        time="2026-12-24T10:00:00Z",
        data=data,
        scenarioid=sid,
    )


def _outcome(
    *steps: ScenarioStep, last: int = 1, entered: Collection[int] = (0,), seen: bool = True
) -> EntryOutcome:
    """The domain's own outcome: what each step in `entered` did was to enter by the CLI."""
    facts = EntryFacts(tuple(Entered(i, "when", "cli") for i in entered), last)
    return entry_outcome(steps, facts if seen else None, (CLI, WEB))


def _red(*, awaited: bool = True, stubs: int = 1, **outcomes: EntryOutcome) -> list[Event]:
    entry = {sid: outcome.record() for sid, outcome in outcomes.items()}
    return [
        _event("run.started", **STARTED),
        _event("driver.measured", attempt=1, entry=entry, same_as_red=[]),
        _event(
            "driver.sealed",
            attempt=1,
            stub_impostors=stubs,
            scenarios=dict.fromkeys(outcomes, ACCEPTED),
            phases={"entry": {"runs": 1}} if awaited else {},
            **entries_record(outcomes, awaited=awaited),
        ),
    ]


def _end(problem: str | None = None, **outcomes: EntryOutcome) -> Event:
    scenarios = {sid: outcome.record() for sid, outcome in outcomes.items()}
    return _event("run.entries", head="h", scenarios=scenarios, problem=problem)


def _report(*events: Event) -> EntryReport:
    report = EntryReport()
    for event in events:
        report.observe(event)
    return report


def _entry_lines(*events: Event) -> list[str]:
    return _report(*events).entry_lines(CallDecisions())


# Por dónde entra cada escenario.


def test_a_scenario_that_enters_has_the_rule_the_count_and_a_row_per_step() -> None:
    assert _entry_lines(*_red(A=_outcome(WHEN, THEN))) == [
        RULE,
        "",
        "1 escenario nombra un punto de entrada: 1 entra por él.",
        "",
        TABLE,
        "|---|---|---|---|---|---|",
        "| A | Cuando, línea 5 | `cli` | entra | `cli` | en el rojo |",
        "| A | Entonces, línea 6 | `cli` | entró antes, en la línea 5 | - | en el rojo |",
    ]


def test_a_step_observed_at_the_end_says_so_and_one_beneath_too() -> None:
    red = _red(A=_outcome(WHEN, THEN, last=0), B=_outcome(WHEN, THEN, last=0))
    end = _end(A=_outcome(WHEN, THEN), B=_outcome(WHEN, THEN, entered=()))

    lines = _entry_lines(*red, end)

    assert lines[0] == RULE
    assert "| A | Entonces, línea 6 | `cli` | entró antes, en la línea 5 | - | al final |" in lines
    assert "| B | Entonces, línea 6 | `cli` | no entra | - | al final |" in lines
    assert "1 entra por él, 1 no entra por él." in lines[2]


@pytest.mark.parametrize(
    ("end", "why"),
    [
        ([], "se observa al final del run, si el escenario está en verde, y no se ha llegado"),
        ([_end("no\narrancó")], "la observación del final no dio resultado (no arrancó)"),
        ([_end()], "al final del run solo se observaron los escenarios que estaban en verde"),
    ],
)
def test_a_step_still_untold_says_why(end: list[Event], why: str) -> None:
    lines = _entry_lines(*_red(A=_outcome(WHEN, THEN, last=0)), *end)

    assert "| A | Entonces, línea 6 | `cli` | sin observar | - | - |" in lines
    assert lines[-1] == f"*Lo que sigue sin observar: {why}.*"


def test_a_point_outside_is_told_from_one_in_process_of_the_same_step() -> None:
    both = ScenarioStep(0, "when", 7, "con la CLI en la web")
    web = ScenarioStep(0, "when", 8, "en la web")

    lines = _entry_lines(*_red(A=_outcome(both), B=_outcome(web), C=_outcome(web)))

    row = "| A | Cuando, línea 7 | `cli`, `web` | entra; `web` corre fuera del proceso | `cli` |"
    assert f"{row} en el rojo |" in lines
    outside = "corre fuera del proceso: no se observa"
    assert f"| B | Cuando, línea 8 | `web` | {outside} | `cli` | - |" in lines
    assert lines[2] == (
        "3 escenarios nombran un punto de entrada: 1 entra por él, 2 nombran solo puntos de "
        "fuera del proceso."
    )


def test_a_profile_that_cant_observe_is_unmeasured_and_promises_nothing() -> None:
    lines = _entry_lines(*_red(awaited=False, A=_outcome(WHEN, seen=False)))

    assert lines[0] == "1 escenario nombra un punto de entrada: 1 sin medir."
    assert lines[-1] == (
        "*Sin medir: el perfil `generic` no puede observar por dónde entra un test.*"
    )


def test_with_no_scenario_that_names_a_point_there_is_none_and_where_each_went_in() -> None:
    plain = ScenarioStep(0, "when", 9, "crea")
    report = _report(*_red(A=_outcome(plain), B=_outcome(plain, entered=())))
    told = [
        "- *Ninguno: ningún escenario que este run comprobó nombra un punto de entrada.*",
        "",
        "Los que no nombran ningún punto de entrada, y por dónde entró su test:",
        "",
        "- **A**: entró por `cli`",
        "- **B**: no entró por ningún punto de entrada declarado",
    ]
    where = (
        "Lo que el driver declaró al elegir por dónde entrar está en «Decisiones del agente donde "
        "la especificación calla»."
    )

    decision = (Decision("A entra por la función", ""),)
    assert report.entry_lines(CallDecisions()) == told
    assert report.entry_lines(CallDecisions(decision)) == [*told, "", where]
    assert report.entry_lines(CallDecisions(inherited=decision)) == [*told, "", where]


def test_a_test_nobody_observed_isnt_said_to_enter_nowhere() -> None:
    plain = ScenarioStep(0, "when", 9, "crea")
    lines = _entry_lines(*_red(awaited=False, A=_outcome(plain, seen=False)))

    assert lines[-1] == "- **A**: sin medir"


def test_those_that_name_none_go_after_the_table() -> None:
    plain = ScenarioStep(0, "when", 9, "crea")

    one = _entry_lines(*_red(A=_outcome(WHEN), B=_outcome(plain)))
    two = _entry_lines(*_red(A=_outcome(WHEN), B=_outcome(plain), C=_outcome(plain)))

    assert one[2].endswith("1 entra por él. Otro no nombra ninguno.")
    assert two[2].endswith("1 entra por él. Otros 2 no nombran ninguno.")
    assert one[-1] == "- **B**: entró por `cli`"


def test_without_a_seal_or_without_new_tests_it_is_unmeasured() -> None:
    started = _event("run.started", **STARTED)
    nothing = "- *Sin medir: este run no tenía tests nuevos que observar.*"

    assert _entry_lines(started) == [NO_SEAL]
    assert _entry_lines(*_red()) == [nothing]
    assert _report(*_red()).unproved_lines({"A"}) == [nothing]


def test_a_sealed_driver_only_checked_has_a_row_without_steps() -> None:
    checked = _event("driver.checked", unobserved=["A"], outside=["B"], entered={}, below=[])
    lines = _entry_lines(checked)

    assert "| A | - | - | sin medir | - | - |" in lines
    assert _report(checked).unproved_lines({"A", "B"}) == [
        "- **A**: sus pasos siguen sin observar: se observa al final del run, si el escenario "
        "está en verde, y no se ha llegado.",
        "- **B**: nombra un punto que corre fuera del proceso: su test no prueba ese paso.",
    ]


# Verdes que no prueban la interfaz que nombran.


def test_a_green_that_doesnt_prove_a_step_says_which_and_why() -> None:
    both = ScenarioStep(0, "when", 7, "con la CLI en la web")
    late = _outcome(WHEN, THEN, last=0)
    report = _report(
        *_red(A=_outcome(both), B=late, C=late, D=_outcome(WHEN), E=late),
        _end(B=_outcome(WHEN, THEN, entered=()), C=late),
    )

    assert report.unproved_lines({"A", "B", "C", "D"}) == [
        "- **A**: el paso de la línea 7 nombra `web`, que corre fuera del proceso: su test no lo "
        "prueba.",
        "- **B**: el paso de la línea 5 no entra por `cli`; el paso de la línea 6 no entra por "
        "`cli`.",
        "- **C**: el paso de la línea 6, que nombra `cli`, sigue sin observar: la observación del "
        "final tampoco lo alcanzó.",
    ]


def test_a_green_from_before_beneath_its_point_counts_until_this_run_observes_it() -> None:
    data = {**STARTED, "entry_points": {"below": ["A", "B"]}}
    start, (_, *rest) = _event("run.started", **data), _red(B=_outcome(WHEN))

    assert _report(start, *rest).unproved_lines({"A", "B"}) == [
        "- **A**: verde de antes de este run; al empezar, su test no entraba por el punto que "
        "nombra."
    ]


def test_what_the_profile_cant_observe_is_never_none() -> None:
    report = _report(*_red(awaited=False, A=_outcome(WHEN, seen=False)))

    assert report.unproved_lines({"A"}) == [
        "- *Sin medir: el perfil `generic` no puede observar por dónde entra un test. Sin "
        "saberse: A.*"
    ]


def test_an_asserted_green_is_left_to_the_section_of_the_assertions() -> None:
    web = _outcome(ScenarioStep(0, "when", 8, "en la web"))
    before = {"id": "B", "green": {"commit": "c", "asserted_by": "p"}}
    loaded = _event("spec.loaded", scenarios=[before, {"id": "C", "green": {"commit": "c"}}])
    events = [*_red(stubs=0, A=web, B=web), loaded, _event("scenario.asserted", "A")]
    none = "- *Ninguno: cada verde de este run que nombra un punto de entrada entró por él"

    assert _report(*events).unproved_lines({"A", "B"}) == [f"{none}, sin contar los afirmados.*"]
    unnamed = [*_red(A=_outcome(), C=_outcome(WHEN)), _event("scenario.asserted", "A")]
    assert _report(*unnamed).unproved_lines({"A", "C"}) == [f"{none}.*"]
    quarantined = [*_red(A=web, C=_outcome(WHEN)), _event("scenario.asserted", "A")]
    assert _report(*quarantined).unproved_lines({"C"}) == [f"{none}.*"]
    assert _report(*events).unmoved_lines({"A", "B"})[0].startswith("- *Ninguno")
    again = _report(*events, _event("scenario.green", "B")).unproved_lines({"A", "B"})
    assert [line[:7] for line in again] == ["- **B**"]


def test_with_no_seal_no_green_is_said_to_prove_its_interface() -> None:
    assert _report(_event("run.started", **STARTED)).unproved_lines({"A"}) == [NO_SEAL]


# Verdes que ninguna constante movió.


def _unmoved(same: object, stubs: int | None, **scenarios: object) -> EntryReport:
    return _report(
        _event("driver.measured", attempt=1, same_as_red=same),
        _event("driver.sealed", attempt=1, stub_impostors=stubs, scenarios=scenarios),
    )


def test_the_unmoved_greens_are_counted_and_each_listed_once() -> None:
    unchecked = {"verdict": "unchecked", "kind": "stub_unchecked"}

    same = _unmoved(["A", "B"], 2, A=ACCEPTED, B=unchecked, C=ACCEPTED).unmoved_lines({"A", "B"})
    alone = _unmoved(None, 0, A=ACCEPTED, B=ACCEPTED).unmoved_lines({"A"})

    assert same[2:] == [
        "- **Total**: 2",
        "- En «Tests aceptados sin comprobar»: 1 (B)",
        "- **A**: falla igual que en el rojo con cualquier valor",
    ]
    assert alone[2:] == ["- **Total**: 1", "- En «Tests que prueba un solo valor»: 1 (A)"]


def test_no_unmoved_green_is_said_only_when_a_constant_ran() -> None:
    none = "- *Ninguno: algún valor cambió cómo falla cada test nuevo que está en verde.*"
    unknown = "- *Sin medir: el rojo de este run no puso ningún valor en los stubs.*"

    assert _unmoved([], 1, A=ACCEPTED).unmoved_lines({"A"}) == [none]
    assert _unmoved(None, None, A=ACCEPTED).unmoved_lines({"A"}) == [unknown]
    assert _report().unmoved_lines({"A"}) == [NO_SEAL]


def test_a_listed_test_says_its_entry_point_only_in_a_project_with_them() -> None:
    plain, web = ScenarioStep(0, "when", 9, "crea"), ScenarioStep(0, "when", 8, "en la web")
    report = _report(
        *_red(
            A=_outcome(WHEN),
            B=_outcome(web, entered=()),
            C=_outcome(plain, entered=()),
        )
    )

    assert [report.entry_note(sid) for sid in "ABCD"] == [
        "; entra por `cli`",
        "; nombra `web`, y no se le vio entrar",
        "; no nombra ningún punto de entrada ni se le vio entrar por uno",
        "",
    ]


# Base de pruebas.


def test_the_base_tells_what_it_proved_of_each_piece() -> None:
    def piece(outcome: str, *cases: str, group: tuple[str, ...] = ()) -> dict[str, object]:
        return {"outcome": outcome, "cases": list(cases), "group": list(group)}

    pieces = {
        "mailpit": piece("demostrado", "a", "b", "c"),
        "uno": piece("no_dijo_nada", group=("uno", "dos")),
        "dos": piece("no_retirable"),
        "valkey": piece("aceptado"),
        "raro": piece("nuevo"),
    }
    uncovered = [{"piece": "valkey", "why": "fase\n5."}]

    assert base_lines(
        {"pieces": pieces, "uncovered": uncovered, "runs": 3, "duration_ms": 4000}
    ) == [
        "- **mailpit**: la base lo usa: sin él falla (a, b y 1 más).",
        "- **uno**: sin demostrar: sin él, la base no dejó un informe que leer; se quitaron "
        "juntos `uno` y `dos`.",
        "- **dos**: sin demostrar: no declara variables y no se le puede quitar a la base.",
        "- **valkey**: sin cubrir, y `lictor.json` lo acepta: fase 5.",
        "- **raro**: nuevo.",
        "- *Al empezar el run: 3 ejecuciones, 4 s.*",
    ]


def test_a_base_without_services_has_none_and_one_not_proved_is_unmeasured() -> None:
    assert base_lines({"pieces": {}, "uncovered": [], "runs": 0, "duration_ms": 0}) == [
        "- *La base no necesita ningún servicio: no hay ninguno que quitarle para demostrar que lo "
        "usa.*"
    ]
    assert base_lines(None) == [
        "- *Sin medir: el arranque de este run no probó ninguna base de pruebas; `lictor doctor` "
        "dice por qué.*"
    ]


@pytest.mark.parametrize(
    ("seen", "line"),
    [
        ({"cli": "base", "web": "ambos", "cola": "verdes"}, ["- La base entra por `cli` y `web`."]),
        ({"cli": "verdes"}, []),
        (None, []),
    ],
)
def test_the_base_tells_which_points_it_entered(seen: object, line: list[str]) -> None:
    base = {"pieces": {}}
    report = _report(_event("run.started", base=base, entry_points={"points": [], "seen": seen}))

    assert report.base_section() == [*line, *base_lines(base)]


@pytest.mark.parametrize(
    ("missing", "line"),
    [
        ("sin_declarar", "- *Sin base de pruebas: `lictor.json` no declara ninguna.*"),
        (
            "sin_comprobar",
            "- *Sin medir: la base de pruebas que declara `lictor.json` no se pudo probar al "
            "empezar el run; `lictor doctor` dice por qué.*",
        ),
        ("otra", base_lines(None)[0]),
    ],
)
def test_a_run_without_a_base_says_why(missing: str, line: str) -> None:
    report = _report(_event("run.started", base_missing=missing))

    assert report.sections((), CallDecisions()) == ["", "## Base de pruebas", line]


# Which sections a project has.


def _titles(report: EntryReport) -> list[str]:
    return [line for line in report.sections((), CallDecisions()) if line.startswith("## ")]


def test_a_project_has_only_the_sections_of_what_it_declares() -> None:
    base = "## Base de pruebas"
    entries = "## Por dónde entra cada escenario"
    unproved = "## Verdes que no prueban la interfaz que nombran"

    assert _titles(_report(_event("run.started", profile="p"))) == []
    assert _titles(_report(_event("run.started", base={"pieces": {}}))) == [base]
    assert _titles(_report(_event("run.started", **STARTED))) == [entries, unproved, base]
