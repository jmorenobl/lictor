"""lizard's CSV as a complexity report, and `generic`'s recipe (0.36.0, ADR-0010 point 5)."""

import json
import re
from pathlib import Path

import pytest

from lictor.adapters.config.loader import load_config
from lictor.adapters.config.models import domain_controls
from lictor.adapters.readers.lizard import LizardReader
from lictor.application.control_reports import measuring_without, read_and_judge
from lictor.domain.complexity import OverLimit, over_limit
from lictor.domain.controls import CommandControl, code_controls
from lictor.domain.errors import ConfigError
from lictor.domain.line_span import LineSpan
from lictor.domain.model import CommandOutput
from lictor.domain.refactor import Measure
from lictor.domain.refactor_scope import CodePaths, refactor_need, refactor_scope
from lictor.domain.reports import (
    ComplexityReport,
    FunctionComplexity,
    InvalidReport,
    MissingReport,
    lizard_report,
)
from lictor.domain.results import Judged
from lictor.domain.rules import banned_matches
from lictor.domain.verdicts import Failed, Passed
from tests.readers import all_readers

# What lizard 1.25.0 writes with `--csv` (the toolchain case pins it against the real tool).
CSV = (
    '4,3,20,3,4,"m@2-5@./pkg/b.py","./pkg/b.py","m","m( self , a , b = \',\' )",2,5\n'
    '9,12,60,1,9,"f@7-15@./pkg/b.py","./pkg/b.py","f","f( x )",7,15\n'
    '1,2,15,1,1,"A::m@2-2@pkg/c.java","pkg/c.java","A::m","A::m( int a)",2,2\n'
)
SKILL = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "lictor"
    / "adapters"
    / "config"
    / "profiles"
    / "generic.skill.md"
)


def test_lizards_rows_are_functions_with_paths_as_git_names_them_and_qualified_methods() -> None:
    assert lizard_report(CSV) == ComplexityReport(
        (
            FunctionComplexity("pkg/b.py", "m", 2, 3, 5),
            FunctionComplexity("pkg/b.py", "f", 7, 12, 15),
            FunctionComplexity("pkg/c.java", "A::m", 2, 2, 2),
        )
    )


def test_a_tree_with_no_function_is_an_empty_report() -> None:
    assert lizard_report("") == ComplexityReport(())


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        ("1,2,3", "no tiene las 11 columnas de lizard"),
        ('1,x,1,1,1,"l","a.py","f","f()",1,1', "la complejidad de la función 1 no es válida"),
        ('1,0,1,1,1,"l","a.py","f","f()",1,1', "la complejidad de la función 1 no es válida"),
        ('1,2,1,1,1,"l","/a.py","f","f()",1,1', "fuera del árbol medido"),
        ('1,2,1,1,1,"l","../a.py","f","f()",1,1', "fuera del árbol medido"),
        ('1,2,1,1,1,"l","a.py","f","f()",0,1', "la línea de la función 1 no es válida"),
        ('1,2,1,1,1,"l","a.py","f","f()",5,4', "el final de la función 1 no es válido"),
        ('1,²,1,1,1,"l","a.py","f","f()",1,1', "la complejidad de la función 1 no es válida"),
        ('1,2,1,1,1,"l","a.py","f","f()",1,1234567890', "el final de la función 1 no es válido"),
    ],
)
def test_a_row_that_cant_be_what_lizard_measured_is_invalid(row: str, reason: str) -> None:
    found = lizard_report(row)

    assert isinstance(found, InvalidReport)
    assert reason in found.reason


def test_the_reader_reads_the_file_lizard_left(tmp_path: Path) -> None:
    report = tmp_path / "lizard.csv"
    reader = LizardReader()

    assert reader.read(report) == MissingReport()
    report.write_bytes(b"\xff\xfe")
    assert reader.read(report) == InvalidReport("no es UTF-8")
    report.write_text(CSV, encoding="utf-8")
    assert reader.read(report) == lizard_report(CSV)


def _lizard(limit: int | None = 10) -> CommandControl:
    return CommandControl("complexity", "L1", "lizard --csv -o {out} pkg/", "lizard", limit=limit)


def test_a_lizard_control_is_judged_as_a_complexity_control(tmp_path: Path) -> None:
    report = tmp_path / "lizard.csv"
    report.write_text(CSV, encoding="utf-8")
    executed = CommandOutput(returncode=0, stdout="", stderr="", duration_ms=1)

    judged = read_and_judge(all_readers(), _lizard().verdict_rule, report, executed)

    assert isinstance(judged, Judged)
    assert isinstance(judged.verdict, Failed)
    assert "pkg/b.py:7 `f`: 12" in judged.verdict.reason
    passed = read_and_judge(all_readers(), _lizard(12).verdict_rule, report, executed)
    assert isinstance(passed, Judged)
    assert passed.verdict == Passed()


def test_a_lizard_control_measures_without_the_generated_files(tmp_path: Path) -> None:
    report = tmp_path / "lizard.csv"
    report.write_text(
        CSV + '30,9,90,1,30,"g@1-40@gen/g.go","gen/g.go","g","g( )",1,40\n', encoding="utf-8"
    )
    executed = CommandOutput(returncode=0, stdout="", stderr="", duration_ms=1)
    readers = measuring_without(all_readers(), ["gen/*"])

    judged = read_and_judge(readers, _lizard(12).verdict_rule, report, executed)

    assert isinstance(judged, Judged)
    assert judged.verdict == Passed()
    assert readers.lizard.read(report) == lizard_report(CSV)


def test_a_lizard_control_needs_its_limit() -> None:
    with pytest.raises(ConfigError, match="report='lizard' necesita limit"):
        _lizard(None)
    with pytest.raises(ConfigError, match="solo vale con report='complexity' o 'lizard'"):
        CommandControl("clones", "L1", "medir {out}", "duplication", limit=10)


def _recipe_project(tmp_path: Path) -> Path:
    """The Go example of the skill, with the lizard recipe as the skill writes it."""
    text = SKILL.read_text(encoding="utf-8")
    example = re.search(r"de ejemplo \(Go\):\*\*\n\n```json\n(.*?)\n```", text, re.S)
    recipe = re.search(r'`(\{"id": "complexity".*?"report": "lizard".*?\})`', text)
    rule = re.search(r'`agent_tools`: `"(Bash\(lizard:\*\))"`', text)
    banned = re.search(
        r'`banned_patterns`: `"(#[^"]*lizard[^"]*)"` y\s+`"([^"]*GENERATED[^"]*)"`', text
    )
    assert example
    assert recipe
    assert rule
    assert banned
    config = json.loads(example.group(1))
    config["backend"] = {"model": {"driver": "claude-opus-5-5"}}
    config["controls"].append(json.loads(recipe.group(1)))
    config["agent_tools"].append(rule.group(1))
    config["banned_patterns"] += [json.loads(f'"{pattern}"') for pattern in banned.groups()]
    path = tmp_path / "lictor.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def test_the_skills_recipe_loads_and_asks_the_refactor_for_a_function_above_its_limit(
    tmp_path: Path,
) -> None:
    config = load_config(_recipe_project(tmp_path))
    [control] = code_controls(domain_controls(config))
    assert (control.report, control.limit, control.mode) == ("lizard", 10, "measure")
    forgive, generated = config.banned_patterns[-2:]
    assert banned_matches(["x = 1  # lizard forgive"], [forgive])
    assert banned_matches(["// #lizard forgives"], [forgive])
    # lizard stops reading a file at a comment holding it, in capitals; Go's header doesn't.
    assert banned_matches(["# GENERATED CODE"], [generated])
    assert not banned_matches(["// Code generated by protoc. DO NOT EDIT."], [generated])
    assert not banned_matches(["# reads generated code"], [generated])

    found = lizard_report(CSV.replace("pkg/b.py", "iva/b.go"))
    assert isinstance(found, ComplexityReport)
    over = over_limit(found, 10)
    scope = refactor_scope({"iva/b.go": (LineSpan(8, 8),)}, CodePaths(("iva/",)), [over])

    assert isinstance(over, OverLimit)
    assert refactor_need(scope, {"complexity": Measure(findings=over)}, [control]) == "asked"
