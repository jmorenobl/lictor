"""The project's hints scoped to feature files (0.34.0): who hears what, and what `doctor` says."""

import pytest

from lictor.domain.conventions import PromptRole
from lictor.domain.hints import (
    HINT_ROLES,
    MAX_HINTS_CHARS,
    Guidance,
    ScopedHint,
    guidance_placeholders,
    guidance_texts,
    hints_detail,
    hints_for,
    hints_too_long_message,
    scoped_hints_block,
    scoped_path_problem,
    scoped_too_long_message,
    unmatched_paths,
)
from lictor.domain.prompt_lists import filled

PHASE_2 = ScopedHint(("features/fase2",), "Fase 2.")
PHASES_2_AND_7 = ScopedHint(("features/fase2", "features/fase7"), "Fase 7, que cita la 2.")
TEMPLATE = ScopedHint(("features/plantilla.feature",), "Plantilla.")
DRIVER_NOTES = ScopedHint(("features/fase2",), "Notas del driver.", ("driver",))
SCOPED = (PHASE_2, PHASES_2_AND_7, TEMPLATE, DRIVER_NOTES)


def test_without_roles_an_entry_reaches_every_role() -> None:
    assert ScopedHint(("features",), "x").roles == HINT_ROLES == ("driver", "implement", "refactor")


@pytest.mark.parametrize("role", ["implement", "refactor"])
def test_a_scenario_hears_the_entries_that_hold_its_file_in_written_order(
    role: PromptRole,
) -> None:
    heard = hints_for(("features/fase2/alta.feature",), role, SCOPED)

    assert heard == ("Fase 2.", "Fase 7, que cita la 2.")


def test_an_entry_for_the_driver_alone_reaches_only_the_driver() -> None:
    feature = ("features/fase2/alta.feature",)

    assert "Notas del driver." in hints_for(feature, "driver", SCOPED)
    assert "Notas del driver." not in hints_for(feature, "implement", SCOPED)
    assert "Notas del driver." not in hints_for(feature, "refactor", SCOPED)


def test_a_file_is_named_alone_without_its_neighbours() -> None:
    assert hints_for(("features/plantilla.feature",), "implement", SCOPED) == ("Plantilla.",)
    assert hints_for(("features/otra.feature",), "implement", SCOPED) == ()


def test_a_path_is_a_prefix_of_whole_names() -> None:
    assert hints_for(("features/fase20/alta.feature",), "implement", SCOPED) == ()


def test_the_driver_hears_each_entry_once_for_all_its_files() -> None:
    files = ("features/fase2/alta.feature", "features/fase7/baja.feature")

    heard = hints_for(files, "driver", SCOPED)

    assert heard == ("Fase 2.", "Fase 7, que cita la 2.", "Notas del driver.")


def test_without_files_nothing_scoped_is_heard() -> None:
    assert hints_for((), "driver", SCOPED) == ()


def test_the_block_names_the_scenarios_context_or_is_empty() -> None:
    assert scoped_hints_block(()) == ""
    assert scoped_hints_block(("  ", "")) == ""
    assert scoped_hints_block((" Uno. ", "Dos.")) == "Contexto de estos escenarios:\nUno.\n\nDos.\n"


@pytest.mark.parametrize(
    "path", ["features", "features/fase2", "features/fase2/", "features/a.feature"]
)
def test_a_path_in_features_is_valid(path: str) -> None:
    assert scoped_path_problem(path) is None


@pytest.mark.parametrize("path", ["src", "featuresx/a", "/features/a", "features/../src", ""])
def test_a_path_outside_features_is_refused(path: str) -> None:
    problem = scoped_path_problem(path)

    assert problem is not None
    assert f"'{path}'" in problem
    assert "features/" in problem


@pytest.mark.parametrize("path", ["features/*.feature", "features/fase?", "features/[ab]"])
def test_a_glob_is_refused_as_paths_are_prefixes(path: str) -> None:
    problem = scoped_path_problem(path)

    assert problem is not None
    assert "comodín" in problem


def test_doctor_warns_of_each_path_that_holds_no_feature() -> None:
    scoped = (ScopedHint(("features/fase2", "features/fase9"), "x"), TEMPLATE)
    files = ("features/fase2/alta.feature", "features/otra.feature")

    warnings = unmatched_paths(scoped, files)

    assert len(warnings) == 2
    assert warnings[0].startswith("scoped_hints[0] nombra 'features/fase9'")
    assert warnings[1].startswith("scoped_hints[1] nombra 'features/plantilla.feature'")
    assert unmatched_paths(scoped, (*files, "features/fase9/x.feature", TEMPLATE.paths[0])) == []


def test_doctor_tells_the_size_of_each_text_against_its_cap() -> None:
    detail = hints_detail("abc", (PHASES_2_AND_7,))

    assert detail == (
        f"caracteres de cada texto (máximo {MAX_HINTS_CHARS}): hints, 3; "
        f"scoped_hints[0] (features/fase2, features/fase7), {len(PHASES_2_AND_7.text)}"
    )


def test_the_cap_is_ten_thousand() -> None:
    assert MAX_HINTS_CHARS == 10000


def test_the_guidance_names_each_entry_by_its_index() -> None:
    texts = guidance_texts("común", "reglas", (PHASE_2, TEMPLATE))

    assert texts == {
        "hints": "común",
        "conventions.text": "reglas",
        "scoped_hints[0]": "Fase 2.",
        "scoped_hints[1]": "Plantilla.",
    }


def test_the_placeholders_carry_the_rules_the_common_hints_and_the_scoped_ones_of_the_role() -> (
    None
):
    guidance = Guidance("Inglés.", "Común.", SCOPED)

    filled = guidance_placeholders(guidance, ("features/fase2/alta.feature",), "refactor")

    assert filled["{hints}"] == "Común."
    assert filled["{conventions}"].startswith("Reglas del proyecto:\nInglés.\n")
    assert "los objetivos de calidad" in filled["{conventions}"]
    assert filled["{contexto_con_alcance}"] == (
        "Contexto de estos escenarios:\nFase 2.\n\nFase 7, que cita la 2.\n"
    )
    bare = guidance_placeholders(Guidance("", "", ()), (), "driver")
    assert bare == {"{hints}": "", "{conventions}": "", "{contexto_con_alcance}": ""}


@pytest.mark.parametrize("placeholder", ["{conventions}", "{contexto_con_alcance}", "{bucle}"])
def test_a_persons_text_that_names_a_placeholder_gets_nothing_injected(placeholder: str) -> None:
    """Review A of 0.34.0: `{hints}` was filled before the other two, which then filled it."""
    template = "{bucle}\n{hints}\n{conventions}{contexto_con_alcance}"
    guidance = Guidance("Inglés.", f"Escribe {placeholder} tal cual.", SCOPED)
    replacements = {
        "{bucle}": "Bucle.",
        **guidance_placeholders(guidance, ("features/fase2/alta.feature",), "implement"),
    }

    prompt = filled(template, replacements)

    assert f"Escribe {placeholder} tal cual." in prompt
    assert prompt.count("Contexto de estos escenarios:") == 1
    assert prompt.count("Reglas del proyecto:") == 1
    assert prompt.count("Bucle.") == 1


def test_a_common_text_too_long_is_refused_with_the_way_to_split_it() -> None:
    assert hints_too_long_message(52183) == (
        "hints tiene 52183 caracteres y el máximo es 10000: llega entero a cada prompt. "
        "Repártelo en scoped_hints: cada entrada con su texto, las carpetas o los ficheros de "
        'features/ a los que vale (paths) y, si es solo para el driver, roles: ["driver"]. '
        "En hints queda solo lo que vale para todos los escenarios."
    )


def test_a_scoped_text_too_long_is_refused_with_the_way_to_split_it() -> None:
    assert scoped_too_long_message(10001) == (
        "Un texto de scoped_hints tiene 10001 caracteres y el máximo es 10000: llega entero a "
        "cada prompt que lo oye. Divídelo en varias entradas, cada una con las carpetas o los "
        "ficheros de features/ a los que vale; lo que comparten varias fases puede ir en una "
        "entrada con todas sus rutas."
    )


def test_a_glob_is_refused_naming_what_to_write_instead() -> None:
    assert scoped_path_problem("features/*.feature") == (
        "scoped_hints tiene la ruta 'features/*.feature', con un comodín: las rutas son "
        "prefijos, sin comodines. Nombra la carpeta, o cada fichero .feature en la lista de paths."
    )


def test_a_path_outside_features_is_refused_with_an_example_of_one_inside() -> None:
    assert scoped_path_problem("/features/a") == (
        "scoped_hints tiene la ruta '/features/a', que no está en features/: cada ruta es una "
        "carpeta o un fichero .feature de features/, relativa a la raíz del proyecto "
        "(features/pedidos, features/alta.feature), sin comodines."
    )


@pytest.mark.parametrize("path", ["features/FaseX", "features/XX/a.feature"])
def test_only_glob_characters_make_a_glob(path: str) -> None:
    assert scoped_path_problem(path) is None


def test_a_path_that_holds_no_feature_says_its_text_reaches_nobody() -> None:
    warnings = unmatched_paths((ScopedHint(("features/fase9",), "x"),), ())

    assert warnings == [
        "scoped_hints[0] nombra 'features/fase9', que no contiene ningún .feature: su texto no "
        "llega a ningún agente por esa ruta. Corrige el nombre o quítala."
    ]
