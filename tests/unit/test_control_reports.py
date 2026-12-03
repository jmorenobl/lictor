"""How a control's report is read: the measures of the code leave the generated paths out."""

import json
from pathlib import Path

from lictor.application.control_reports import measuring_without, read_and_judge
from lictor.domain.model import CommandOutput
from lictor.domain.reports import ComplexityReport, DuplicationReport
from lictor.domain.results import Failed, Passed
from lictor.domain.verdicts import VerdictRule
from tests.unit.characterization_reports import READERS

_MEASURING = measuring_without(READERS, ("src/*/migrations",))

_MIGRATION = "src/prestamos/migrations/0001_initial.py"
_OUTPUT = CommandOutput(returncode=0, stdout="", stderr="", duration_ms=0)


def _complexity(tmp_path: Path) -> Path:
    report = tmp_path / "complejidad.json"
    functions = [
        {"file": _MIGRATION, "function": "f", "line": 1, "end_line": 30, "complexity": 14},
        {
            "file": "src/prestamos/models.py",
            "function": "g",
            "line": 1,
            "end_line": 5,
            "complexity": 2,
        },
    ]
    report.write_text(json.dumps({"functions": functions}), encoding="utf-8")
    return report


def test_a_generated_function_over_the_limit_is_not_the_projects(tmp_path: Path) -> None:
    report, rule = _complexity(tmp_path), VerdictRule("complexity", 60, (), 10)

    judged = read_and_judge(_MEASURING, rule, report, _OUTPUT)

    assert isinstance(judged.verdict, Passed)
    assert isinstance(judged.report, ComplexityReport)
    assert [f.file for f in judged.report.functions] == ["src/prestamos/models.py"]
    assert isinstance(read_and_judge(READERS, rule, report, _OUTPUT).verdict, Failed)
    assert measuring_without(READERS, ()) is READERS


def test_a_clone_between_migrations_is_not_measured(tmp_path: Path) -> None:
    report = tmp_path / "duplicacion.json"
    other = "src/prestamos/migrations/0002_multa.py"
    report.write_text(
        json.dumps(
            {
                "min_tokens": 40,
                "files": [
                    {"file": _MIGRATION, "tokens": 100, "covered": [[0, 60]]},
                    {"file": other, "tokens": 100, "covered": [[0, 60]]},
                ],
                "families": [
                    {
                        "occurrences": [
                            {"file": f, "first_line": 1, "last_line": 9, "start": 0, "end": 60}
                            for f in (_MIGRATION, other)
                        ]
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    judged = read_and_judge(_MEASURING, VerdictRule("duplication", 60), report, _OUTPUT)

    assert judged.report == DuplicationReport(40)
