"""The rules of the prompts that name a list, said with and without it (0.23.1)."""

import pytest

from lictor.domain.entry_points import EntryPoint, EntryTarget
from lictor.domain.person_tests import WaitingTest
from lictor.domain.prompt_lists import (
    COST_TOLD_MS,
    PERSON_TESTS_SHOWN,
    PendingScenario,
    Role,
    driver_greens_rule,
    driver_pending_list,
    driver_person_tests_rule,
    entry_points_block,
    forbidden_rule,
    greens_rule,
    guarded_rule,
    loop_rule,
    person_tests_rule,
    protected_rule,
    suppressions_rule,
    told_seconds,
    whole_rule,
)

ROLES: list[Role] = ["driver", "implement", "refactor"]


def test_suppressions_with_a_list_name_it_and_what_each_role_hears() -> None:
    assert suppressions_rule(["# noqa", "//nolint"], "driver", gated=True) == (
        "- No añadas supresiones: # noqa, //nolint. El driver queda sellado: si las lleva, se "
        "rechaza.\n"
    )
    assert suppressions_rule(["# noqa"], "implement") == (
        "- No añadas supresiones: # noqa. Mover o juntar las que ya hay no cuenta, aunque sea a "
        "otro fichero; cambiar su texto, sí.\n"
    )
    assert suppressions_rule(["# noqa"], "refactor") == suppressions_rule(["# noqa"], "implement")


def test_a_driver_judged_by_patterns_alone_still_hears_it_is_sealed() -> None:
    assert suppressions_rule([], "driver", gated=True) == (
        "- No añadas supresiones: ningún comentario ni llamada que calle un aviso o salte un "
        "test. El driver queda sellado: si las lleva, se rechaza.\n"
    )
    assert suppressions_rule(["# noqa"], "driver") == "- No añadas supresiones: # noqa.\n"
    assert suppressions_rule(["# noqa"], "implement", gated=True) == suppressions_rule(
        ["# noqa"], "implement"
    )


@pytest.mark.parametrize("role", ROLES)
def test_without_suppressions_the_rule_says_what_one_is(role: Role) -> None:
    assert suppressions_rule([], role) == (
        "- No añadas supresiones: ningún comentario ni llamada que calle un aviso o salte un "
        "test.\n"
    )


def test_the_forbidden_paths_of_each_role() -> None:
    assert forbidden_rule(["a", "b"], "driver") == (
        "- No crees ni modifiques, en ninguna carpeta: a, b. Se descartan: lo que hay ahí\n"
        "  lo cambia solo una persona.\n"
    )
    assert forbidden_rule(["a"], "driver", ["conftest.py"], ["tests/acceptance/", "x/"]) == (
        "- No crees ni modifiques, en ninguna carpeta: a, salvo conftest.py dentro de "
        "tests/acceptance/, x/. Se descartan: lo que hay ahí\n  lo cambia solo una persona.\n"
    )
    assert forbidden_rule(["a", "b"], "implement") == (
        "- Tampoco crees ni modifiques, en ninguna carpeta: a, b.\n"
        "  Lo que hay ahí lo cambia solo una persona.\n"
    )
    assert forbidden_rule(["a"], "refactor") == (
        "- Tampoco crees ni modifiques, en ninguna carpeta: a.\n"
    )


@pytest.mark.parametrize("role", ROLES)
def test_without_forbidden_paths_there_is_no_rule(role: Role) -> None:
    assert forbidden_rule([], role, ["conftest.py"], ["tests/"]) == ""


def test_the_implementer_and_the_refactor_hear_the_greens_counted() -> None:
    assert greens_rule(2, "implement") == (
        "- Los 2 escenarios en verde deben seguir funcionando: Lictor lo comprueba con la "
        "aceptación entera.\n"
    )
    assert greens_rule(1, "implement") == (
        "- El escenario en verde debe seguir funcionando: Lictor lo comprueba con la aceptación "
        "entera.\n"
    )
    assert greens_rule(1240, "refactor") == (
        "- No cambies el comportamiento: los 1240 escenarios en verde deben seguir funcionando, "
        "y Lictor lo comprueba con la aceptación entera.\n"
    )


def test_without_greens_only_the_refactor_keeps_a_rule() -> None:
    assert greens_rule(0, "implement") == ""
    assert greens_rule(0, "refactor") == "- No cambies el comportamiento.\n"
    assert driver_greens_rule([], 0) == ""


def test_the_driver_names_the_greens_of_the_files_it_reads_whole() -> None:
    """A file with a pending scenario comes whole: only the names say which have a test."""
    assert driver_greens_rule(["A-1", "A-2"], 0) == (
        "- Los escenarios A-1, A-2 ya funcionan y sus tests deben pasar.\n"
    )
    assert driver_greens_rule(["A-1"], 1240) == (
        "- Los escenarios A-1 ya funcionan y sus tests deben pasar, como los 1240 de los "
        "ficheros integrados.\n"
    )
    assert driver_greens_rule(["A-1"], 1) == (
        "- Los escenarios A-1 ya funcionan y sus tests deben pasar, como el de un fichero "
        "integrado.\n"
    )


def test_the_greens_of_integrated_files_alone_are_counted() -> None:
    assert driver_greens_rule([], 30) == (
        "- Los 30 escenarios de los ficheros integrados ya funcionan y sus tests deben pasar.\n"
    )
    assert driver_greens_rule([], 1) == (
        "- El escenario de un fichero integrado ya funciona y su test debe pasar.\n"
    )


def test_the_driver_touches_nothing_protected_besides_its_paths() -> None:
    assert protected_rule(["features/", "lictor.json"]) == (
        "- No implementes la funcionalidad. No toques features/, lictor.json.\n"
    )
    assert protected_rule([]) == "- No implementes la funcionalidad.\n"


def test_the_loop_checks_the_scenario_and_after_an_acceptance_failure_the_one_it_broke() -> None:
    command = "uv run x -k test_iva_001"

    assert loop_rule(command, after_acceptance=False) == (
        f"- Mientras trabajas, comprueba el escenario con `{command}`; si no selecciona ningún "
        "test, usa la aceptación entera.\n"
    )
    assert loop_rule(command, after_acceptance=True).endswith(
        "Si el intento anterior falló en otro escenario, compruébalo también.\n"
    )
    assert loop_rule(None, after_acceptance=True) == ""


_CHECK = "uv run x -k test_iva_001"
_LOOP = (
    f"- Mientras trabajas, comprueba el escenario con `{_CHECK}`; si no selecciona ningún "
    "test, usa la aceptación entera.\n"
)
_TOLD = (
    "- La aceptación entera tarda ahora unos 67 s, y Lictor la ejecuta cuando termines. "
    "Ejecútala una sola vez, al final"
)
_AGAIN = " Si el intento anterior falló en otro escenario, compruébalo también."
_WAY_OUT = " Solo si esa orden no selecciona ningún test, usa la aceptación entera, una vez."


@pytest.mark.parametrize(
    ("cost", "told"),
    [
        (None, None),
        (0, None),
        (COST_TOLD_MS - 1, None),
        (COST_TOLD_MS, 10),
        (66_499, 66),
        (66_500, 67),
    ],
)
def test_the_cost_is_told_from_ten_seconds_rounded(cost: int | None, told: int | None) -> None:
    """0.38.0: below `COST_TOLD_MS` there is nothing to save, and the prompt stays as it was."""
    assert told_seconds(cost) == told


@pytest.mark.parametrize(
    ("check", "after", "cost", "expected"),
    [
        # No cost to tell: the line of 0.37.0, byte for byte.
        (_CHECK, False, None, _LOOP),
        (_CHECK, False, COST_TOLD_MS - 1, _LOOP),
        (None, False, 9_000, ""),
        (None, True, None, ""),
        # From ten seconds: once, at the end; with the scenario's order while it works.
        (
            _CHECK,
            False,
            67_000,
            f"{_TOLD}; mientras trabajas, comprueba el escenario con `{_CHECK}`; si no "
            "selecciona ningún test, usa la aceptación entera.\n",
        ),
        (
            _CHECK,
            True,
            67_000,
            f"{_TOLD}; mientras trabajas, comprueba el escenario con `{_CHECK}`; si no "
            f"selecciona ningún test, usa la aceptación entera.{_AGAIN}\n",
        ),
        (None, False, 67_000, f"{_TOLD}.\n"),
        (None, True, 67_000, f"{_TOLD}.\n"),
    ],
)
def test_the_loop_tells_what_the_whole_acceptance_costs(
    check: str | None, after: bool, cost: int | None, expected: str
) -> None:
    assert loop_rule(check, after, cost) == expected


@pytest.mark.parametrize(
    ("cost", "whole", "check", "after", "expected"),
    [
        (67_000, True, _CHECK, False, ""),
        # Without an order for its scenario the agent keeps the whole one: nothing changes.
        (67_000, False, None, False, ""),
        (
            67_000,
            False,
            _CHECK,
            False,
            f"- Mientras trabajas y antes de terminar, comprueba el escenario con `{_CHECK}`. "
            "No ejecutes la aceptación entera: tarda unos 67 s y Lictor la ejecuta cuando "
            f"termines. Si rompes otro escenario, lo sabrás en el siguiente intento.{_WAY_OUT}\n",
        ),
        (
            None,
            False,
            _CHECK,
            True,
            f"- Mientras trabajas y antes de terminar, comprueba el escenario con `{_CHECK}`. "
            "No ejecutes la aceptación entera: Lictor la ejecuta cuando termines. Si rompes "
            f"otro escenario, lo sabrás en el siguiente intento.{_WAY_OUT}{_AGAIN}\n",
        ),
        (
            5_000,
            False,
            _CHECK,
            False,
            f"- Mientras trabajas y antes de terminar, comprueba el escenario con `{_CHECK}`. "
            "No ejecutes la aceptación entera: Lictor la ejecuta cuando termines. Si rompes "
            f"otro escenario, lo sabrás en el siguiente intento.{_WAY_OUT}\n",
        ),
    ],
)
def test_the_whole_acceptance_turned_off_replaces_the_loop_only_with_an_order(
    cost: int | None, whole: bool, check: str | None, after: bool, expected: str
) -> None:
    assert whole_rule(cost, whole, check, after) == expected


def test_the_guarded_tests_are_told_apart_from_the_greens() -> None:
    """A1 (0.33.0, M6): the prompts count greens; a guarded test isn't one, and is told."""
    assert guarded_rule([]) == ""
    assert guarded_rule(["IVA-003"]) == (
        "- El código ya cumple IVA-003, que espera que una persona lo afirme: no rompas su test; "
        "la verificación lo comprueba como un verde.\n"
    )
    assert guarded_rule(["A", "B"]) == (
        "- El código ya cumple A, B, que esperan que una persona los afirme: no rompas sus "
        "tests; la verificación los comprueba como verdes.\n"
    )


def test_the_implementer_hears_the_tests_that_wait_for_its_scenario_by_control() -> None:
    waits = [
        WaitingTest("MAX-002", "unit", "tests.a", "t1"),
        WaitingTest("MAX-002", "unit", "tests.a", "t2"),
        WaitingTest("MAX-002", "unit", "", "tests.b"),
        WaitingTest("MAX-002", "arch", "tests.c", "t"),
    ]

    assert person_tests_rule(waits) == (
        "- Estos tests de la persona esperan a este escenario y ahora tienen que pasar; no "
        "puedes cambiarlos, y un salto de ellos es un fallo:\n"
        "  - control arch: tests.c (1 caso).\n"
        "  - control unit: tests.a (2 casos), tests.b (1 caso).\n"
    )
    assert person_tests_rule([]) == ""


def test_the_driver_hears_the_class_names_that_wait_bounded() -> None:
    modules = [f"tests.m{i:02d}" for i in range(PERSON_TESTS_SHOWN + 3)]

    told = driver_person_tests_rule(modules)

    assert told.startswith("- Tests de la persona esperan a escenarios que escribes: tests.m00")
    assert f"tests.m{PERSON_TESTS_SHOWN - 1:02d} y 3 más." in told
    assert f"tests.m{PERSON_TESTS_SHOWN:02d}" not in told
    assert driver_person_tests_rule([]) == ""


def test_the_driver_hears_every_pending_scenario_grouped_by_its_file() -> None:
    """aip §7.1 (0.36.0): the driver sees from the start every scenario it must cover."""
    pending = [
        PendingScenario("features/iva.feature", "IVA-002", "Importe negativo"),
        PendingScenario("features/nif.feature", "NIF-001", "NIF válido"),
        PendingScenario("features/iva.feature", "IVA-003", ""),
    ]
    assert driver_pending_list(pending) == (
        "Escenarios pendientes, cada uno necesita su test (3 en 2 ficheros):\n"
        "features/iva.feature\n- IVA-002: Importe negativo\n- IVA-003\n"
        "features/nif.feature\n- NIF-001: NIF válido\n\n"
    )
    assert driver_pending_list(pending[:1]) == (
        "Escenario pendiente, que necesita su test:\n"
        "features/iva.feature\n- IVA-002: Importe negativo\n\n"
    )
    assert driver_pending_list([pending[0], pending[2]]).startswith(
        "Escenarios pendientes, cada uno necesita su test (2 en 1 fichero):"
    )
    assert driver_pending_list([]) == ""


_CLI = EntryPoint(
    "cli",
    "cli",
    EntryTarget("encina_cli.main", "main"),
    (),
    ("con la CLI", '"encina '),
    "Llama a run_cli(argv)\n  y guarda la salida.",
)
_API = EntryPoint("api", "http", EntryTarget("encina_cli.api", "request"), (), ("GET ",), "")
_REMOTE = EntryPoint("instalacion", "http", None, ("instancia",), ("en la instalación",), "")
_WORKER = EntryPoint("cola", "worker", None, ("redis", "worker"), ("en la cola",), "")


def test_the_driver_hears_the_rule_of_the_entry_points_and_how_each_is_entered() -> None:
    assert entry_points_block([_CLI, _REMOTE, _WORKER], "driver") == (
        "Puntos de entrada del proyecto. Un paso Cuando que nombra uno entra por él en ese paso; "
        "un Entonces que lo nombra entra por él o comprueba lo que devolvió un paso anterior que "
        "entró. Lictor lo comprueba. Si el escenario no nombra por dónde se entra y lo eliges tú, "
        "decláralo siempre con `LICTOR: DECIDED`.\n"
        "- `cli` (cli), en proceso, por `encina_cli.main:main`. Lo nombran: «con la CLI», "
        '«"encina ». Llama a run_cli(argv) y guarda la salida.\n'
        "- `instalacion` (http), fuera del proceso, por el servicio `instancia`. Lo nombran: «en "
        "la instalación».\n"
        "- `cola` (worker), fuera del proceso, por los servicios `redis` y `worker`. Lo nombran: "
        "«en la cola».\n\n"
    )


def test_the_driver_isn_t_told_that_lictor_checks_what_its_profile_can_t_observe() -> None:
    told = entry_points_block([_CLI], "driver", observed=False)

    assert "Lictor lo comprueba" not in told
    assert "que entró. Si el escenario" in told


@pytest.mark.parametrize("role", ["implement", "refactor"])
def test_the_others_hear_a_line_that_names_each_point(role: Role) -> None:
    assert entry_points_block([_CLI, _API, _REMOTE], role) == (
        "Puntos de entrada: `cli` (`encina_cli.main:main`), `api` (`encina_cli.api:request`); "
        "`instalacion` corre fuera del proceso.\n"
    )
    assert entry_points_block([_CLI], role) == (
        "Puntos de entrada: `cli` (`encina_cli.main:main`).\n"
    )
    assert entry_points_block([_REMOTE, _WORKER], role) == (
        "Puntos de entrada: `instalacion` y `cola` corren fuera del proceso.\n"
    )


@pytest.mark.parametrize("role", ROLES)
def test_without_entry_points_no_prompt_says_anything_of_them(role: Role) -> None:
    assert entry_points_block([], role) == ""
