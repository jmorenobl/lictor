"""What the start of a run says of the entry points (ADR-0030)."""

import pytest

from lictor.domain.entry_points import (
    Entered,
    EntryFacts,
    EntryPoint,
    EntryTarget,
    ScenarioStep,
    entry_outcome,
    told_entries,
)
from lictor.domain.entry_start import (
    EntryStart,
    Seen,
    below_ids,
    below_warnings,
    entered_points,
    entry_start_problems,
    only_asserts,
    point_record,
    rest_note,
    seen_by_base,
    seen_entering,
)
from lictor.domain.services import Declared, ExternalService, Service

CLI = EntryPoint("cli", "cli", EntryTarget("app.main", "App.run"), (), ("con la CLI",), "")
API = EntryPoint("api", "http", EntryTarget("web", "Client.get"), (), ("la API",), "")
REMOTE = EntryPoint("instalacion", "http", None, ("instancia",), ("en la instalación",), "")
POINTS = (REMOTE, CLI, API)
INSTANCE = ExternalService("instancia", "listo", ("URL",))


def _step(index: int, kind: str, line: int, text: str) -> ScenarioStep:
    return ScenarioStep(index, kind, line, text)


STEPS = {
    "A": (_step(0, "when", 4, "entra con la CLI"), _step(1, "then", 5, "con la CLI se ve")),
    "B": (_step(0, "when", 8, "entra con la CLI y la API"),),
    "C": (_step(0, "when", 12, "entra en la instalación"),),
    "D": (_step(0, "given", 14, "entra con la CLI"), _step(1, "when", 15, "nada")),
}


def test_what_entered_counts_from_any_step_and_from_none() -> None:
    facts = [
        EntryFacts((Entered(-1, "", "cli"), Entered(0, "given", "api")), 0),
        EntryFacts((Entered(1, "then", "cli"),), 1),
        EntryFacts((), 1),
    ]

    assert entered_points(facts) == {"cli", "api"}


@pytest.mark.parametrize(
    ("greens", "base", "by"),
    [({"cli"}, set(), "verdes"), (set(), {"cli"}, "base"), ({"cli"}, {"cli"}, "ambos")],
)
def test_each_point_says_who_saw_it(greens: set[str], base: set[str], by: str) -> None:
    seen = seen_entering({"cli": "envuelta", "api": "fija"}, greens, base, POINTS)

    assert seen == Seen({"cli": by}, {"api": "fija"})


def test_a_point_no_test_was_observed_for_has_no_state() -> None:
    assert seen_entering({}, set(), set(), POINTS) == Seen({}, {"cli": "", "api": ""})


@pytest.mark.parametrize(
    ("state", "told"),
    [
        ("sin_nombre", "`cli`: `app.main` se cargó y no tiene `App.run`"),
        ("sin_cargar", "`cli`: ningún test importa `app.main`"),
        (
            "fija",
            "`cli`: `app.main:App.run` no se puede observar: no es una función ni un método "
            "escrito en esa clase. Si es un objeto que se llama o el método de una instancia, "
            "declara el método de su clase; si la clase lo hereda, el de la clase que lo escribe; "
            "si no, la función que lo llama",
        ),
        (
            "envuelta",
            "`cli`: ningún test de HEAD entra por él: o `enters` no es lo que llaman los tests, o "
            "falta un test de base que lo recorra",
        ),
        ("", "ningún test de HEAD entra por `cli`: falta un test de base que lo recorra"),
    ],
)
def test_a_point_nobody_entered_says_why_by_its_state(state: str, told: str) -> None:
    assert entry_start_problems(Seen({"api": "base"}, {"cli": state}), POINTS) == (told,)


@pytest.mark.parametrize(
    ("needs", "services", "expected"),
    [
        (("instancia",), [INSTANCE], True),
        (("instancia", "web"), [INSTANCE, Service("web", "s", "l")], False),
        (("web",), [Service("web", "s", "l")], False),
        ((), [INSTANCE], False),
    ],
)
def test_a_point_only_outside_services_carry_can_only_be_asserted(
    needs: tuple[str, ...], services: list[Declared], expected: bool
) -> None:
    point = EntryPoint("p", "http", None, needs, ("abc",), "")

    assert only_asserts(point, services) is expected
    inside = EntryPoint("p", "http", CLI.enters, needs, ("abc",), "")
    assert not only_asserts(inside, services)


def test_the_detail_counts_the_scenarios_of_each_point() -> None:
    assert EntryStart(POINTS, STEPS, {"B", "C"}).detail() == (
        "`instalacion` (fuera del proceso): 1 escenario lo nombra (1 pendiente); `cli`: 2 "
        "escenarios lo nombran (1 pendiente); `api`: 1 escenario lo nombra (1 pendiente); 1 no "
        "nombra ninguno. Entonces que casan con un literal: 1."
    )
    assert EntryStart((CLI,), STEPS, {"A", "B"}).detail() == (
        "`cli`: 2 escenarios lo nombran (2 pendientes); 2 no nombran ninguno. Entonces que casan "
        "con un literal: 1."
    )
    assert "`cli`: 2 escenarios lo nombran; " in EntryStart((CLI,), STEPS, ()).detail()


def test_what_names_nothing_and_what_no_commit_can_turn_green_is_warned_of() -> None:
    spaced = EntryPoint("otro", "cli", CLI.enters, (), (" con la CLI",), "")
    absent = EntryPoint("falta", "cli", CLI.enters, (), ("por fax",), "")
    line = (
        "`instalacion` lo lleva `instancia`, que Lictor no arranca: sus escenarios solo se pueden "
        "afirmar sobre lo desplegado."
    )

    start = EntryStart((spaced, absent, REMOTE), STEPS, ())

    assert start.warnings([INSTANCE], ()) == (
        "El literal 'por fax' de `falta` no nombra ningún paso",
        "El literal ' con la CLI' de `otro` empieza por un espacio: no casa con el principio de un "
        "paso",
        f"{line} Para un verde nuevo, lo que ejecuta el commit tiene que arrancarlo Lictor: un "
        "servicio con `start` que lo despliegue desde el clon.",
    )
    assert start.warnings([INSTANCE], ("instancia",))[-1] == line, "«Servicios» says the rest"
    assert EntryStart((CLI,), STEPS, ()).warnings([INSTANCE], ()) == ()


def test_a_point_several_services_carry_names_them_all() -> None:
    point = EntryPoint("p", "http", None, ("x", "y"), ("la API",), "")
    services = [ExternalService("x", "l"), ExternalService("y", "l")]

    [line] = EntryStart((point,), STEPS, ()).warnings(services, ("x",))

    assert line.startswith("`p` lo llevan `x` y `y`, que Lictor no arranca")
    assert "Para un verde nuevo" in line, "«Servicios» only spoke of one of them"


def test_the_greens_that_name_nothing_say_why_they_were_observed() -> None:
    assert rest_note(30, ["api"]) == (
        " (los 30 verdes que no nombran ninguno, porque nadie que nombre `api` entra por él)"
    )
    assert rest_note(1, ["api", "cli"]) == (
        " (el verde que no nombra ninguno, porque nadie que nombre `api` ni `cli` entra por ellos)"
    )
    assert rest_note(0, ["api"]) == ""


def test_the_greens_beneath_a_point_are_told_once_each_by_their_first_step() -> None:
    nothing = EntryFacts((), 9)
    outcomes = {sid: entry_outcome(steps, nothing, POINTS) for sid, steps in STEPS.items()}
    outcomes["E"] = entry_outcome(STEPS["A"], EntryFacts((Entered(0, "when", "cli"),), 9), POINTS)

    assert below_ids(outcomes) == ["A", "B"]
    assert below_warnings(outcomes, POINTS) == (
        "2 verdes nombran `cli` y no entran por él: A (línea 4), B (línea 8). Un driver nuevo que "
        "comparta ese paso tendrá que reescribirlo.",
        "1 verde nombra `api` y no entra por él: B (línea 8). Un driver nuevo que comparta ese "
        "paso tendrá que reescribirlo.",
    )
    assert below_warnings({}, POINTS) == ()


def test_a_step_that_also_names_a_point_outside_blames_only_the_one_in_process() -> None:
    steps = (_step(0, "when", 3, "entra con la CLI en la instalación"),)
    outcomes = {"A": entry_outcome(steps, EntryFacts((), 0), POINTS)}

    [line] = below_warnings(outcomes, POINTS)

    assert "`cli`" in line


def test_a_point_is_recorded_and_told_by_the_call_that_enters_it() -> None:
    assert point_record(CLI) == {
        "id": "cli",
        "form": "cli",
        "in_process": True,
        "enters": "app.main:App.run",
        "needs": [],
    }
    assert point_record(REMOTE)["enters"] is None
    assert point_record(REMOTE)["needs"] == ["instancia"]
    assert told_entries((CLI, REMOTE)) == [{"id": "cli", "module": "app.main", "name": "App.run"}]


def test_the_points_of_the_base_are_those_it_entered_alone_or_beside_a_green() -> None:
    by = {"cli": "base", "cola": "verdes", "web": "ambos", "raro": "otro"}

    assert seen_by_base(by) == ("cli", "web")
