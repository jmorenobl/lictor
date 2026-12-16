from dataclasses import replace

import pytest

from lictor.domain.spec_rules import (
    FeatureFile,
    ScenarioSeen,
    SpecProblem,
    StepSeen,
    TagSeen,
    blocking,
    describe_spec_problems,
    pending_order,
    spec_problems,
)


def _scenario(
    name: str = "Uno", line: int = 4, tags: tuple[str, ...] = ("@ROM-001",), outline: bool = False
) -> ScenarioSeen:
    return ScenarioSeen(
        name=name,
        line=line,
        tags=tuple(TagSeen(tag, line - 1) for tag in tags),
        outline=outline,
    )


def _file(*scenarios: ScenarioSeen, file: str = "features/a.feature") -> FeatureFile:
    return FeatureFile(file=file, feature_name="A", feature_line=2, scenarios=scenarios)


def test_valid_features_have_no_problems() -> None:
    files = [
        _file(_scenario()),
        _file(_scenario("Dos", tags=("@ROM-002",)), file="features/b.feature"),
    ]

    assert spec_problems(files) == []


def test_no_feature_file_at_all_is_a_problem() -> None:
    (problem,) = spec_problems([])

    assert problem.blocking
    assert problem.file == "features/"
    assert problem.line is None
    assert "no hay ningún escenario" in problem.message
    assert ".feature" in problem.fix


def test_a_file_that_cant_be_parsed_says_where() -> None:
    files = [FeatureFile(file="features/a.feature", error="esperaba un paso", error_line=7)]

    (problem,) = spec_problems(files)

    assert (problem.file, problem.line) == ("features/a.feature", 7)
    assert "esperaba un paso" in problem.message


def test_a_file_without_a_feature_is_only_a_warning() -> None:
    files = [FeatureFile(file="features/a.feature"), _file(_scenario(), file="features/b.feature")]

    (problem,) = spec_problems(files)

    assert problem.file == "features/a.feature"
    assert problem.line is None
    assert not problem.blocking
    assert "vacío" in problem.message
    assert "bórralo" in problem.fix


def test_a_feature_without_scenarios_is_only_a_warning() -> None:
    files = [_file(), _file(_scenario(), file="features/b.feature")]

    (problem,) = spec_problems(files)

    assert problem.line == 2
    assert not problem.blocking
    assert "«A»" in problem.message
    assert "no tiene escenarios" in problem.message


def test_only_empty_files_means_there_is_no_scenario() -> None:
    problems = spec_problems([FeatureFile(file="features/a.feature"), _file()])

    assert [(p.file, p.blocking) for p in problems] == [
        ("features/a.feature", False),
        ("features/a.feature", False),
        ("features/", True),
    ]
    assert "no hay ningún escenario" in problems[-1].message


def test_every_other_problem_blocks() -> None:
    files = [
        _file(_scenario(tags=()), _scenario("Dos", line=8, outline=True)),
        FeatureFile(file="features/b.feature", error="mal", error_line=1),
    ]

    assert all(problem.blocking for problem in spec_problems(files))


def test_an_outline_is_refused_and_says_what_to_write_instead() -> None:
    (problem,) = spec_problems([_file(_scenario(outline=True))])

    assert problem.line == 4
    assert "Esquema del escenario" in problem.message
    assert "un escenario por cada fila" in problem.fix


def test_a_first_step_that_follows_nothing_is_refused_in_a_scenario_and_a_background() -> None:
    """S6: `Y`/`Pero` first follow no step; pytest-bdd refuses the file at collection."""
    scenario = ScenarioSeen("Uno", 4, (TagSeen("@ROM-001", 3),), leading_conjunction=5)
    feature = replace(_file(scenario), leading_background_conjunctions=(2,))

    problems = spec_problems([feature])

    assert {p.file for p in problems} == {"features/a.feature"}
    assert [(p.line, p.message, p.fix, p.blocking) for p in problems] == [
        (
            2,
            "el primer paso de unos antecedentes empieza por «Y», «Pero» o «*», que no dicen si "
            "es un Dado, un Cuando o un Entonces",
            "Empiézalo por Dado, Cuando o Entonces.",
            True,
        ),
        (
            5,
            "el primer paso del escenario «Uno» empieza por «Y», «Pero» o «*», que no dicen si "
            "es un Dado, un Cuando o un Entonces",
            "Empiézalo por Dado, Cuando o Entonces.",
            True,
        ),
    ]


def test_a_scenario_without_tags_has_no_id() -> None:
    (problem,) = spec_problems([_file(_scenario(tags=()))])

    assert "no tiene ID" in problem.message
    assert "@PREFIJO-NNN" in problem.fix


def test_a_scenario_with_more_than_its_id_names_every_tag() -> None:
    (problem,) = spec_problems([_file(_scenario(tags=("@ROM-001", "@lento")))])

    assert "@ROM-001, @lento" in problem.message
    assert "Deja solo su ID" in problem.fix


def test_a_tag_that_isnt_an_id() -> None:
    (problem,) = spec_problems([_file(_scenario(tags=("@rom-1",)))])

    assert "«@rom-1»" in problem.message
    assert "@ROM-001" in problem.fix


def test_a_duplicate_id_names_where_it_was_first() -> None:
    files = [
        _file(_scenario()),
        _file(_scenario("Otro", line=9), file="features/b.feature"),
    ]

    (problem,) = spec_problems(files)

    assert (problem.file, problem.line) == ("features/b.feature", 9)
    assert "@ROM-001" in problem.message
    assert "features/a.feature:4" in problem.message


def test_an_id_on_the_feature_or_a_rule_belongs_on_a_scenario() -> None:
    files = [
        FeatureFile(
            file="features/a.feature",
            feature_name="A",
            feature_line=2,
            level_tags=(("Feature", TagSeen("@ROM-009", 1)), ("Rule", TagSeen("@ROM-010", 5))),
            scenarios=(_scenario(line=8),),
        )
    ]

    problems = spec_problems(files)

    assert [(p.line, "característica" in p.message) for p in problems] == [(1, True), (5, False)]
    assert "regla" in problems[1].message
    assert all("Muévela" in p.fix for p in problems)


def test_tags_on_the_feature_that_arent_ids_are_fine() -> None:
    files = [
        FeatureFile(
            file="features/a.feature",
            feature_name="A",
            feature_line=2,
            level_tags=(("Feature", TagSeen("@lento", 1)),),
            scenarios=(_scenario(),),
        )
    ]

    assert spec_problems(files) == []


def test_every_problem_is_listed_not_only_the_first() -> None:
    files = [
        _file(_scenario(tags=()), _scenario("Dos", line=8, outline=True)),
        FeatureFile(file="features/b.feature"),
    ]

    assert len(spec_problems(files)) == 3  # an invalid scenario still is one: no «ningún escenario»


def test_a_problem_reads_as_place_message_and_fix() -> None:
    problem = SpecProblem("features/a.feature", 4, "el escenario no tiene ID", "Ponle uno.")

    assert str(problem) == "features/a.feature:4: el escenario no tiene ID. Ponle uno."
    assert str(SpecProblem("features/", None, "vacío", "Escribe.")) == "features/: vacío. Escribe."
    assert problem.blocking


def test_each_problem_reads_exactly() -> None:
    files = [
        FeatureFile(
            file="features/a.feature",
            feature_name="A",
            feature_line=2,
            level_tags=(("Feature", TagSeen("@ROM-009", 1)), ("Rule", TagSeen("@ROM-010", 5))),
            scenarios=(
                _scenario("Esquema", line=8, outline=True),
                _scenario("Sin ID", line=12, tags=()),
                _scenario("Varias", line=16, tags=("@ROM-001", "@lento")),
                _scenario("Mala", line=20, tags=("@rom-1",)),
                _scenario("Uno", line=24),
                _scenario("Repetido", line=28),
            ),
        ),
        FeatureFile(file="features/b.feature", error="esperaba un paso", error_line=3),
        FeatureFile(file="features/c.feature"),
        FeatureFile(file="features/d.feature", feature_name="D", feature_line=1),
    ]

    assert [(str(p), p.blocking) for p in spec_problems(files)] == [
        (
            "features/a.feature:1: la etiqueta @ROM-009 está en la característica, y los IDs van "
            "en cada escenario. Muévela al escenario que identifica.",
            True,
        ),
        (
            "features/a.feature:5: la etiqueta @ROM-010 está en una regla, y los IDs van en cada "
            "escenario. Muévela al escenario que identifica.",
            True,
        ),
        (
            "features/a.feature:8: el escenario «Esquema» es un Esquema del escenario (Scenario "
            "Outline), que Lictor no admite. Escribe un escenario por cada fila de Examples, cada "
            "uno con su ID.",
            True,
        ),
        (
            "features/a.feature:12: el escenario «Sin ID» no tiene ID. Ponle encima una etiqueta "
            "única con la forma @PREFIJO-NNN, por ejemplo @ROM-001.",
            True,
        ),
        (
            "features/a.feature:16: el escenario «Varias» tiene varias etiquetas: "
            "@ROM-001, @lento. Deja solo su ID, @PREFIJO-NNN: Lictor no admite otras etiquetas "
            "en un escenario.",
            True,
        ),
        (
            "features/a.feature:20: el escenario «Mala» tiene la etiqueta «@rom-1», que no es un "
            "ID. Usa la forma @PREFIJO-NNN: mayúsculas, un guion y un número, por ejemplo "
            "@ROM-001.",
            True,
        ),
        (
            "features/a.feature:28: el escenario «Repetido» usa el ID @ROM-001, que ya tiene "
            "features/a.feature:24. Cambia uno de los dos: cada ID es único en features/.",
            True,
        ),
        (
            "features/b.feature:3: no se puede leer: esperaba un paso. Corrige la sintaxis "
            "Gherkin.",
            True,
        ),
        (
            "features/c.feature: está vacío: no tiene ninguna característica. Escribe en él una "
            "característica con sus escenarios, o bórralo.",
            False,
        ),
        (
            "features/d.feature:1: la característica «D» no tiene escenarios. Añade al menos uno, "
            "o borra el fichero.",
            False,
        ),
    ]


def test_no_scenario_at_all_reads_exactly() -> None:
    (problem,) = spec_problems([])

    assert str(problem) == (
        "features/: no hay ningún escenario. Escribe al menos un fichero .feature con un escenario."
    )


def test_a_file_that_cant_be_read_is_no_empty_features_dir() -> None:
    files = [FeatureFile(file="features/a.feature", error="mal", error_line=1)]

    assert len(spec_problems(files)) == 1


def test_an_unknown_level_is_named_as_it_comes() -> None:
    files = [
        FeatureFile(
            file="features/a.feature",
            feature_name="A",
            feature_line=2,
            level_tags=(("Otro", TagSeen("@ROM-009", 1)),),
            scenarios=(_scenario(),),
        )
    ]

    (problem,) = spec_problems(files)

    assert problem.message.startswith("la etiqueta @ROM-009 está en Otro,")


def test_the_blocking_ones_and_how_they_are_listed() -> None:
    files = [FeatureFile(file="features/a.feature"), _file(_scenario(tags=()))]

    problems = spec_problems(files)

    assert blocking(problems) == [problems[1]]
    assert describe_spec_problems(problems[:2]) == f"- {problems[0]}\n- {problems[1]}"


# S9: with the values in quotes as holes, the pattern of the shorter step also matches the longer.
_SHORT = StepSeen("given", 'el préstamo del socio dura "-8" días', 7)
_LONG = StepSeen("given", 'el préstamo del socio dura "41" días y su prórroga "69" días', 5)


def test_a_step_whose_text_begins_another_of_its_kind_is_a_warning() -> None:
    files = [
        replace(_file(_scenario()), steps=(_LONG,)),
        replace(
            _file(_scenario("Dos", tags=("@ROM-002",)), file="features/b.feature"), steps=(_SHORT,)
        ),
    ]

    (problem,) = spec_problems(files)

    assert (problem.file, problem.line, problem.blocking) == ("features/a.feature", 5, False)
    assert problem.message == (
        'el Dado «el préstamo del socio dura "41" días y su prórroga "69" días» empieza '
        "como otro, de features/b.feature:7: con los valores entre comillas como huecos, el patrón "
        "de ese también casa con este"
    )
    assert problem.fix == (
        "Un valor por paso, o textos que no empiecen por el entero de otro del mismo tipo."
    )


@pytest.mark.parametrize(
    "other",
    [
        StepSeen("when", 'el préstamo del socio dura "1" días', 9),
        StepSeen("given", 'el préstamo del socio dura "1" días y su prórroga "2" días', 9),
        StepSeen("given", "el préstamo del socio", 9),
    ],
    ids=["otro tipo", "mismo texto", "sin hueco"],
)
def test_steps_of_another_kind_or_equal_or_cut_mid_word_are_no_warning(other: StepSeen) -> None:
    feature = replace(_file(_scenario()), steps=(_LONG, other))

    assert spec_problems([feature]) == []


@pytest.mark.parametrize(
    ("short", "long", "warned"),
    [
        ('dura "8" días', 'dura "41" días y su prórroga "69" días', True),
        ('el total es "5" euros', 'el total es "5" euros y "2" euros', True),
        # aip-runner: the long text doesn't end as the short pattern does.
        ('the value at "started_at" is 0', 'the value at "runs.0.started_at" is 0.0', False),
        ('the value at "tokens" is 22', 'the value at "runs.0.input_tokens" is 220', False),
        ('the value at "repeat" is 2', 'the value at "runs.0.seconds" is 2.0', False),
        # Matched whole, but it doesn't begin as the short one does.
        ('a "1" b', 'a "x" c "y" b', False),
        # What isn't a hole is literal: a regex's own characters match only themselves.
        ('cuesta "5" (aprox.)', 'cuesta "5" (aprox.) y "2" (aprox.)', True),
        ('pesa "5" kg.', 'pesa "5" kg. y "2" kgs', False),
        ('vale "5" [eur', 'vale "5" [eur y "2" [eur', True),
        # A parameter of an outline without quotes is no hole: it is read as written.
        ('el total es "5" <moneda>', 'el total es "5" <moneda> y "2"', False),
    ],
    ids=[
        "S9",
        "hueco final",
        "0 y 0.0",
        "22 y 220",
        "2 y 2.0",
        "casa sin empezar igual",
        "paréntesis y punto literales",
        "el punto no es un comodín",
        "corchete sin cerrar",
        "parámetro sin comillas",
    ],
)
def test_a_step_is_warned_only_if_the_shorter_pattern_matches_its_whole_text(
    short: str, long: str, warned: bool
) -> None:
    """The message says the shorter's pattern matches this one: a prefix alone isn't that."""
    feature = replace(
        _file(_scenario()), steps=(StepSeen("then", short, 7), StepSeen("then", long, 9))
    )

    assert [p.line for p in spec_problems([feature])] == ([9] if warned else [])


def test_doctor_says_in_which_order_a_run_takes_the_files_with_pending_scenarios() -> None:
    """S47: the first call of each file costs by what the files before it built."""
    files = [f"features/{n:02}.feature" for n in range(1, 11)]

    assert pending_order(files[:2]) == (
        "un run los implementa por ruta, y dentro de cada fichero en su orden: "
        "features/01.feature, features/02.feature"
    )
    assert pending_order(files).endswith("features/08.feature y 2 más")
    assert pending_order([]) is None


def test_a_step_with_a_character_nobody_sees_is_a_warning_that_shows_it() -> None:
    """S67: a zero-width space reads as nothing in a review, and an editor may drop it."""
    step = StepSeen("when", 'registro el nombre "Ana\u200b\u200bLuz\u0007"', 6)
    feature = replace(_file(_scenario()), steps=(step,))

    (problem,) = spec_problems([feature])

    assert (problem.file, problem.line, problem.blocking) == ("features/a.feature", 6, False)
    assert problem.message == (
        'el paso «registro el nombre "Ana\\u200b\\u200bLuz\\u0007"» tiene un carácter que no se '
        "ve (U+200B, U+0007)"
    )
    assert problem.fix == (
        "Si el escenario lo quiere, escríbelo como escape (\\u200b) y di en hints que el driver "
        "convierte los escapes antes de llamar a la interfaz; si no, quítalo."
    )


def test_a_step_with_an_accent_apart_from_its_letter_is_a_warning() -> None:
    """S67: «e» and a combining acute look like «é», and a tool may compose them on save."""
    step = StepSeen("given", 'el socio se llama "Jose\u0301"', 5)
    feature = replace(_file(_scenario()), steps=(step,))

    (problem,) = spec_problems([feature])

    assert problem.message == (
        'el paso «el socio se llama "Jose\\u0301"» tiene una letra con su acento aparte (no está '
        "en NFC)"
    )
    assert "escape (\\u0301)" in problem.fix
    assert not problem.blocking


def test_composed_letters_and_plain_text_are_no_warning() -> None:
    steps = (StepSeen("given", 'el socio se llama "José Ñúñez"', 5), _LONG)
    feature = replace(_file(_scenario()), steps=steps)

    assert spec_problems([feature]) == []


def test_a_hidden_character_beyond_the_basic_plane_is_escaped_with_eight_digits() -> None:
    step = StepSeen("then", 'el texto es "a\U000e0001b"', 7)
    feature = replace(_file(_scenario()), steps=(step,))

    (problem,) = spec_problems([feature])

    assert problem.message == (
        'el paso «el texto es "a\\U000e0001b"» tiene un carácter que no se ve (U+E0001)'
    )
    assert "escape (\\U000e0001)" in problem.fix
