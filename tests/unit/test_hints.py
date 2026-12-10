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


def test_the_cap_is_ten_thousand_and_the_messages_say_how_to_split() -> None:
    assert MAX_HINTS_CHARS == 10000
    common = hints_too_long_message(52183)
    assert common.startswith("hints tiene 52183 caracteres y el máximo es 10000")
    assert "scoped_hints" in common
    assert 'roles: ["driver"]' in common
    scoped = scoped_too_long_message(10001)
    assert scoped.startswith("Un texto de scoped_hints tiene 10001 caracteres")
    assert "varias entradas" in scoped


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
