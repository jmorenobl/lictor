"""What a run's journal says of its entry points, folded event by event (ADR-0029)."""

import pytest

from lictor.domain.entry_journal import EntryJournal, ScenarioTold, StepTold
from lictor.domain.model import Event

IN_THE_RED = {"entered": {}, "below": [], "outside": []}


def _event(name: str, **data: object) -> Event:
    return Event(
        id=name, type=f"lictor.{name}.v1", source="t", time="2026-12-24T10:00:00Z", data=data
    )


def _step(index: int, finding: str, **more: object) -> dict[str, object]:
    base = {"index": index, "kind": "when", "line": index + 10, "entries": ["cli"]}
    return {**base, "finding": finding, "entered": [], "read_from": None, "outside": [], **more}


def _record(*steps: dict[str, object], entered: tuple[str, ...] = ()) -> dict[str, object]:
    return {"outcome": "-", "entered": list(entered), "steps": list(steps)}


def _measured(attempt: int, **entry: object) -> Event:
    return _event("driver.measured", attempt=attempt, entry=entry)


def _sealed(attempt: int, *unobserved: str, **more: object) -> Event:
    data = {**IN_THE_RED, "attempt": attempt, "unobserved": list(unobserved), **more}
    return _event("driver.sealed", **data)


def _journal(*events: Event) -> EntryJournal:
    journal = EntryJournal()
    for event in events:
        journal.observe(event)
    return journal


def _findings(journal: EntryJournal, sid: str) -> list[tuple[str, str]]:
    return [(step.finding, step.observed) for step in journal.scenarios()[sid].steps]


def test_a_journal_without_entry_points_folds_into_nothing() -> None:
    journal = _journal(
        _event("run.started", profile="p"),
        _event("driver.measured", attempt=1, red={}),
        _event("driver.sealed", attempt=1),
    )

    assert (journal.declared, journal.sealed) == (False, False)
    assert journal.outcomes() is None
    assert journal.scenarios() == {}


def test_the_start_declares_the_points_and_the_greens_beneath_them() -> None:
    journal = _journal(_event("run.started", entry_points={"points": [], "below": ["A"]}))

    assert (journal.declared, journal.sealed) == (True, False)
    assert journal.below_at_start == ["A"]
    assert journal.outcomes() == {}


def test_a_step_keeps_all_its_record_said() -> None:
    raw = _step(1, "entra_antes", kind="then", entries=["cli", "web"], read_from=10)
    raw |= {"outside": ["web"], "entered": ["api"]}
    journal = _journal(_measured(1, A=_record(raw, entered=("cli", "api"))), _sealed(1))

    told = StepTold(1, "then", 11, ("cli", "web"), "entra_antes", ("api",), 10, ("web",), "red")
    assert journal.scenarios() == {"A": ScenarioTold((told,), ("cli", "api"))}
    assert told.inside == ("cli",)


def test_only_the_attempt_the_seal_closes_counts() -> None:
    rejected = _measured(1, A=_record(_step(0, "por_debajo")))
    journal = _journal(rejected, _measured(2, A=_record(_step(0, "entra"))), _sealed(2))

    assert _journal(rejected).scenarios() == {}
    assert _journal(rejected, _sealed(2)).scenarios() == {}
    assert _findings(journal, "A") == [("entra", "red")]


def test_the_end_tells_what_the_red_didnt_reach_and_keeps_what_the_red_saw_first() -> None:
    red = _record(_step(0, "entra"), _step(1, "sin_observar"), entered=("cli",))
    end = _record(_step(0, "entra"), _step(1, "entra"), entered=("cli", "api"))
    before = [_measured(1, A=red), _sealed(1, "A")]
    journal = _journal(*before, _event("run.entries", scenarios={"A": end}, problem=None))

    assert _findings(_journal(*before), "A") == [("entra", "red"), ("sin_observar", "never")]
    assert _findings(journal, "A") == [("entra", "red"), ("entra", "end")]
    assert journal.scenarios()["A"].entered == ("cli", "api")
    assert (journal.ended("A"), journal.ended("B")) == (True, False)
    assert journal.outcomes() == {"A": "entra"}


def test_what_head_showed_stands_over_the_red_but_not_what_it_couldnt_tell() -> None:
    red = _record(_step(0, "entra"), _step(1, "entra"))
    end = _record(_step(0, "por_debajo"), _step(1, "sin_medir"))
    journal = _journal(_measured(1, A=red), _sealed(1), _event("run.entries", scenarios={"A": end}))

    assert _findings(journal, "A") == [("por_debajo", "end"), ("entra", "red")]
    assert journal.outcomes() == {"A": "por_debajo"}


def test_an_end_that_told_nothing_keeps_its_problem_and_the_red() -> None:
    red = _record(_step(0, "sin_observar"))
    end = _event("run.entries", scenarios={}, problem="el servicio no arrancó")
    journal = _journal(_measured(1, A=red), _sealed(1, "A"), end)

    assert (journal.end_ran, journal.problem) == (True, "el servicio no arrancó")
    assert _findings(journal, "A") == [("sin_observar", "never")]


def test_a_test_unmeasured_that_nothing_waits_for_is_what_the_profile_cant_see() -> None:
    unmeasured = _record(_step(0, "sin_medir"))
    outside = _record(_step(0, "fuera", outside=["cli"]))
    journal = _journal(_measured(1, A=unmeasured, B=unmeasured, C=outside), _sealed(1, "B"))

    assert journal.blind == {"A"}
    assert _findings(journal, "C") == [("fuera", "never")]


def test_a_sealed_driver_only_checked_leaves_the_lists_and_the_end_completes_them() -> None:
    checked = {**IN_THE_RED, "unobserved": ["A"], "outside": ["A", "B"]}
    journal = _journal(_event("driver.checked", attempt=1, **checked))
    end = _event("run.entries", scenarios={"A": _record(_step(0, "entra"))})

    assert journal.outcomes() == {"A": "sin_medir", "B": "fuera"}
    journal.observe(end)
    assert _findings(journal, "A") == [("entra", "end")]


def test_a_record_that_isnt_one_tells_no_step() -> None:
    journal = _journal(
        _event("run.entries", scenarios={"A": "x", "B": {"steps": [{"finding": "entra"}]}})
    )

    assert journal.outcomes() == {"A": "sin_nombrar", "B": "entra"}
    assert journal.scenarios()["B"].steps[0] == StepTold(0, "None", 0, (), "entra", observed="end")
    assert _journal(_event("run.entries", scenarios=None)).outcomes() == {}


def test_a_second_seal_adds_to_what_the_first_left() -> None:
    first = _record(_step(0, "sin_medir"))
    journal = _journal(
        _measured(1, A=first),
        _sealed(1, outside=["C"], phases={"entry": {"runs": 1}}),
        _measured(2, B=first),
        _sealed(2, outside=["D"], phases={}),
    )

    assert journal.blind == {"A", "B"}
    assert journal.outcomes() == {"A": "sin_medir", "B": "sin_medir", "C": "fuera", "D": "fuera"}
    assert journal.watched is True


@pytest.mark.parametrize("phases", [None, {}, {"red": {}}])
def test_a_red_without_its_phase_didnt_observe_the_entries(phases: object) -> None:
    assert _journal(_measured(1), _sealed(1, phases=phases)).watched is False


def test_an_end_without_a_problem_has_none() -> None:
    for end in (_event("run.entries", problem=None), _event("run.entries")):
        journal = _journal(end)
        assert (journal.declared, journal.end_ran, journal.problem) == (True, True, "")


def test_a_step_of_the_end_the_red_didnt_have_is_the_end_s() -> None:
    red, end = _record(_step(0, "entra")), _record(_step(0, "entra"), _step(1, "entra"))
    journal = _journal(_measured(1, A=red), _sealed(1), _event("run.entries", scenarios={"A": end}))

    assert _findings(journal, "A") == [("entra", "red"), ("entra", "end")]


def test_a_measure_or_a_line_that_isnt_one_is_left_out() -> None:
    step = _record(_step(1, "entra_antes", read_from="10"))
    journal = _journal(_event("driver.measured", attempt=1, entry=["A"]), _sealed(1))

    assert journal.scenarios() == {}
    read = _journal(_measured(1, A=step), _sealed(1)).scenarios()["A"].steps[0]
    assert read.read_from is None
