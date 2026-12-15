"""What turned a collateral green (0.36.0): named, kept in the journal and read back."""

import pytest

from lictor.domain.green_origin import (
    GreenOrigin,
    implemented_by,
    met_before_run,
    refactored_by,
)

SHA = "db4787d0123456789abcdef0123456789abcdef0"


def test_a_collateral_of_an_implementation_names_its_commit_and_scenario() -> None:
    origin = implemented_by(SHA, "RUN-018")

    assert origin.record() == {"kind": "implementation", "commit": SHA, "scenario": "RUN-018"}
    assert origin.text() == "en verde por db4787d, de RUN-018"
    assert origin.by() == "db4787d, de RUN-018"
    assert not origin.before_run


def test_a_collateral_of_a_refactor_says_it_was_the_refactor() -> None:
    origin = refactored_by(SHA, "RUN-018")

    assert origin.record() == {"kind": "refactor", "commit": SHA, "scenario": "RUN-018"}
    assert origin.text() == "en verde por db4787d, del refactor de RUN-018"
    assert not origin.before_run


def test_a_scenario_the_code_already_met_is_no_siblings_work() -> None:
    origin = met_before_run(SHA)

    assert origin.record() == {"kind": "before_run", "commit": SHA}
    assert origin.text() == "ya lo cumplía antes del run (en db4787d)"
    assert origin.by() == "db4787d, el código con que empezó el run"
    assert origin.before_run


@pytest.mark.parametrize(
    "origin", [implemented_by(SHA, "A-1"), refactored_by(SHA, "A-1"), met_before_run(SHA)]
)
def test_what_the_journal_keeps_reads_back_the_same(origin: GreenOrigin) -> None:
    assert GreenOrigin.of(origin.record()) == origin


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "implementation",
        {},
        {"kind": "otro", "commit": SHA, "scenario": "A-1"},
        {"kind": "implementation", "scenario": "A-1"},
        {"kind": "implementation", "commit": 7, "scenario": "A-1"},
        {"kind": "implementation", "commit": SHA, "scenario": 7},
        {"kind": "implementation", "commit": SHA},  # whose work, then?
        {"kind": "refactor", "commit": SHA, "scenario": ""},
        {"kind": "before_run", "commit": SHA, "scenario": "A-1"},  # no scenario did it
    ],
)
def test_an_origin_this_version_cant_read_is_none(raw: object) -> None:
    assert GreenOrigin.of(raw) is None
