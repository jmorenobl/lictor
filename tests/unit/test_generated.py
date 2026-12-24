"""Paths a tool generates (ADR-0024): new files only, and out of the measures of the code."""

import pytest

from lictor.domain.generated import (
    Generated,
    changed_generated,
    generated_problem,
    generator_tools,
    is_generated,
    without_generated,
)
from lictor.domain.model import DELETED_MODE, TreeChange
from lictor.domain.reports import (
    Clone,
    CloneOccurrence,
    CodeFile,
    ComplexityReport,
    DeadModule,
    DuplicationReport,
    FunctionComplexity,
    StructureReport,
)

_MIGRATIONS = ("src/*/migrations",)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("src/prestamos/migrations/0001_initial.py", True),
        ("src/prestamos/migrations", True),
        ("src/prestamos/models.py", False),
        ("src/migrations/0001.py", False),  # `*` is one folder, never none
        ("src/a/b/migrations/0001.py", False),  # nor two
        ("otros/prestamos/migrations/0001.py", False),
    ],
)
def test_a_pattern_matches_folder_by_folder_and_what_lies_inside(path: str, expected: bool) -> None:
    assert is_generated(path, _MIGRATIONS) is expected


def test_a_plain_path_is_generated_with_what_it_holds() -> None:
    assert is_generated("src/esquema/v1.json", ("src/esquema/",))
    assert not is_generated("src/esquema.py", ("src/esquema",))
    assert not is_generated("src/x.py", ())


def _change(path: str, *, new: bool = False, deleted: bool = False) -> TreeChange:
    return TreeChange(
        path,
        DELETED_MODE if deleted else "100644",
        DELETED_MODE if new else "100644",
    )


def test_only_a_file_head_had_and_the_change_alters_or_deletes_counts() -> None:
    changes = [
        _change("src/prestamos/migrations/0002_multa.py", new=True),
        _change("src/prestamos/migrations/0001_initial.py"),
        _change("src/socios/migrations/0003_baja.py", deleted=True),
        _change("src/prestamos/models.py"),
    ]

    assert changed_generated(changes, _MIGRATIONS) == [
        "src/prestamos/migrations/0001_initial.py",
        "src/socios/migrations/0003_baja.py",
    ]
    assert changed_generated(changes, ()) == []


def test_the_complexity_of_a_generated_file_is_not_measured() -> None:
    kept = FunctionComplexity("src/prestamos/models.py", "Prestamo.multa", 3, 12, 9)
    report = ComplexityReport(
        (FunctionComplexity("src/prestamos/migrations/0001_initial.py", "f", 1, 20, 40), kept)
    )

    assert without_generated(report, _MIGRATIONS) == ComplexityReport((kept,))
    assert without_generated(report, ()) is report


def test_a_generated_dead_module_is_not_measured() -> None:
    """A migration with nothing but its docstring is the generator's, never a finding (0.36.0)."""
    kept = DeadModule("src/prestamos/vacio.py", "empty")
    report = StructureReport((DeadModule("src/prestamos/migrations/__main__.py", "empty"), kept))

    assert without_generated(report, _MIGRATIONS) == StructureReport((kept,))
    assert without_generated(report, ()) is report


def _at(file: str, start: int, end: int) -> CloneOccurrence:
    return CloneOccurrence(file, 1, 2, start, end)


def test_clones_are_measured_without_the_generated_files() -> None:
    """A family that only had two places because of a migration goes, and with it what it covered
    elsewhere; a family that keeps two places stays, without the migration's."""
    one, two = "src/prestamos/migrations/0001_initial.py", "src/prestamos/migrations/0002_multa.py"
    models, views = "src/prestamos/models.py", "src/prestamos/vistas.py"
    with_a_migration = Clone((_at(one, 0, 60), _at(models, 10, 70)))
    three_places = Clone((_at(two, 0, 50), _at(models, 100, 150), _at(views, 5, 55)))
    migrations_only = Clone((_at(one, 60, 120), _at(two, 60, 120)))
    report = DuplicationReport(
        40,
        (
            CodeFile(one, 200, ((0, 120),)),
            CodeFile(two, 200, ((0, 50), (60, 120))),
            CodeFile(models, 300, ((10, 70), (100, 150))),
            CodeFile(views, 80, ((5, 55),)),
        ),
        (with_a_migration, three_places, migrations_only),
    )

    measured = without_generated(report, _MIGRATIONS)

    assert measured == DuplicationReport(
        40,
        (CodeFile(models, 300, ((100, 150),)), CodeFile(views, 80, ((5, 55),))),
        (Clone((_at(models, 100, 150), _at(views, 5, 55))),),
    )
    assert measured.in_clones == 100
    assert without_generated(report, ()) is report


def test_the_rule_of_the_prompts_names_the_paths_and_the_generators() -> None:
    assert Generated().rule == ""
    rule = Generated(_MIGRATIONS, ("uv run python manage.py makemigrations",)).rule
    assert rule.startswith("- En src/*/migrations solo se añaden ficheros nuevos")
    assert "`uv run python manage.py makemigrations`" in rule
    assert rule.endswith("\n")
    assert "con su generador" not in Generated(_MIGRATIONS).rule


def test_a_generated_path_lies_inside_the_writable_ones() -> None:
    assert generated_problem(("src/*/migrations",), ("src/",)) is None
    assert generated_problem(("*/migrations",), ("",)) is None
    problem = generated_problem(("migraciones/*",), ("src/",))
    assert problem is not None
    assert "'migraciones/*'" in problem
    assert "paths.writable" in problem


def test_a_generator_is_granted_with_what_follows_it() -> None:
    tools = ("Read", "Bash(make test)")
    generator = "python manage.py makemigrations"

    granted = generator_tools(tools, (generator,))

    assert granted == ("Read", "Bash(make test)", f"Bash({generator}:*)")
    assert generator_tools(granted, (generator,)) == granted
    assert generator_tools(tools, ()) == tools


@pytest.mark.parametrize(
    ("path", "patterns", "expected"),
    [
        ("/gen/a.py", ("gen",), True),
        ("gen/fileX", ("gen/fileX",), True),
        ("genX/a.py", ("genX",), True),
    ],
)
def test_a_path_and_a_pattern_are_read_without_their_slashes(
    path: str, patterns: tuple[str, ...], expected: bool
) -> None:
    assert is_generated(path, patterns) is expected


def test_a_file_left_in_no_clone_keeps_no_runs() -> None:
    models, views, one = "src/models.py", "src/vistas.py", "src/app/migrations/0001.py"
    report = DuplicationReport(
        40,
        (CodeFile(models, 300, ((0, 60),)), CodeFile(views, 80, ()), CodeFile(one, 90, ((0, 60),))),
        (Clone((_at(models, 0, 60), _at(one, 0, 60))),),
    )

    measured = without_generated(report, _MIGRATIONS)

    assert measured.files == (CodeFile(models, 300, ()), CodeFile(views, 80, ()))


@pytest.mark.parametrize(
    ("patterns", "writable"),
    [
        (("gen",), ("gen",)),
        (("/out/*",), ("out",)),
        (("outX",), ("outX",)),
        (("a/b/*",), ("a/b",)),
    ],
)
def test_a_generated_path_is_judged_by_its_folders_before_the_first_wildcard(
    patterns: tuple[str, ...], writable: tuple[str, ...]
) -> None:
    assert generated_problem(patterns, writable) is None


def test_a_writable_path_with_a_wildcard_holds_no_generated_folder() -> None:
    assert generated_problem(("gen/*/x",), ("gen/*",)) == (
        "paths.generated incluye 'gen/*/x', que no está dentro de paths.writable: ningún agente "
        "podría añadir un fichero ahí."
    )
