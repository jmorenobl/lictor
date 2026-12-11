"""The test folders that share a module name: the survey's fact, and what `doctor` says of it
(F11 of the 0.34.0's review)."""

from typing import Any

import pytest

from lictor.domain.reports import InvalidReport
from lictor.domain.survey import SurveyReport, module_names_warning, survey_report

BASE: dict[str, Any] = {
    "code": {"dirs": ["src"], "modules": ["pkg"]},
    "commands": [],
    "tests": [],
    "loaded": [],
    "code_users": [],
    "skipped": {"projects": [], "unreadable": []},
}
ADVICE = "con la raíz, {grupos} chocan; cambia la configuración."


def _report(*groups: tuple[str, ...]) -> SurveyReport:
    return SurveyReport(code_dirs=("src",), modules=(), commands=(), module_names=groups)


def test_a_survey_without_the_fact_has_no_groups() -> None:
    report = survey_report(BASE)

    assert isinstance(report, SurveyReport)
    assert report.module_names == ()


def test_the_groups_are_read_as_the_survey_wrote_them() -> None:
    data = {**BASE, "module_names": [["tests/acceptance", "tests/unit"], ["a/t", "b/t", "c/t"]]}

    report = survey_report(data)

    assert isinstance(report, SurveyReport)
    assert report.module_names == (("tests/acceptance", "tests/unit"), ("a/t", "b/t", "c/t"))


@pytest.mark.parametrize(
    ("groups", "reason"),
    [
        ({}, "module_names no es una lista"),
        (["tests"], "module_names 0 no es una lista"),
        ([["tests/unit"]], "module_names 0 no es un grupo de carpetas"),
        ([["tests/unit", "tests/unit"]], "module_names 0 no es un grupo de carpetas"),
        ([["tests/unit", "/abs"]], "module_names 0 sale del árbol: '/abs'"),
        ([["tests/unit", ""]], "module_names 0 no es un texto"),
    ],
)
def test_groups_that_cant_be_one_make_the_report_invalid(groups: object, reason: str) -> None:
    assert survey_report({**BASE, "module_names": groups}) == InvalidReport(reason)


def test_without_groups_there_is_nothing_to_tell() -> None:
    assert module_names_warning(_report(), ADVICE) is None


def test_the_advice_names_every_group_in_place_of_its_placeholder() -> None:
    report = _report(("tests/acceptance", "tests/unit"), ("a/tests", "b/tests", "c/tests"))

    assert module_names_warning(report, ADVICE) == (
        "con la raíz, `tests/acceptance` y `tests/unit`; `a/tests`, `b/tests` y `c/tests` "
        "chocan; cambia la configuración."
    )
