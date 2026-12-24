"""CommitRefactor: the branch takes a verified refactor; no green is marked for it (ADR-0010)."""

import subprocess
from dataclasses import replace
from unittest.mock import MagicMock

import pytest

from lictor.application.ports import Clock, EventLog, Vcs
from lictor.application.usecases.commit_refactor import CommitRefactor, CommitRefactorRequest
from lictor.domain.errors import CandidateError
from lictor.domain.model import Candidate, Event
from lictor.domain.refactor import Added
from lictor.domain.rewritten import DRIVER_COMMIT_MESSAGE, LineOrigin

CANDIDATE = Candidate(sha="r0", tree="t1", parent="verde")


def _use_case(head: str = "verde", tree: str = "t1") -> tuple[CommitRefactor, MagicMock, MagicMock]:
    vcs = MagicMock(spec=Vcs)
    vcs.get_head_sha.return_value = head
    vcs.get_tree.return_value = tree
    vcs.parent_of.return_value = "propio"
    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-11-18T10:00:00Z"
    return CommitRefactor(vcs, event_log, clock), vcs, event_log


def _events(event_log: MagicMock) -> list[Event]:
    return [call.args[0] for call in event_log.append.call_args_list]


def _request(
    candidate: Candidate | None = CANDIDATE, collateral: tuple[str, ...] = ()
) -> CommitRefactorRequest:
    return CommitRefactorRequest(
        scenario_id="IVA-001", run_id="run", attempt=2, candidate=candidate, collateral=collateral
    )


def test_it_moves_the_branch_and_records_the_refactor_only() -> None:
    use_case, vcs, event_log = _use_case()

    result = use_case.execute(_request())

    vcs.advance_head.assert_called_once_with("r0", expected="verde")
    assert result.commit_sha == "r0"
    (event,) = _events(event_log)
    assert (event.type, event.scenarioid) == ("lictor.scenario.refactored.v1", "IVA-001")
    assert event.data == {
        "outcome": "applied",
        "attempt": 2,
        "commit": "r0",
        "failed_at": None,
        "collateral": [],
        # No green named, nothing to compare.
        "rewritten": {
            "base": "",
            "ref": None,
            "prior": {},
            "prior_driver": {},
            "driver": {},
            "work": {},
        },
        "added": {"names": [], "modules": []},
        "open": [],
        "declared": {},
    }
    vcs.line_origins.assert_not_called()


def test_the_collaterals_of_a_refactor_are_green_and_say_where_they_came_from() -> None:
    use_case, _, event_log = _use_case()

    result = use_case.execute(_request(collateral=("IVA-002",)))

    refactored, green = _events(event_log)
    assert result.commit_sha == "propio"  # the refactor's own commit, under the empty one
    assert refactored.data["commit"] == "propio"
    assert refactored.data["collateral"] == ["IVA-002"]
    assert green.type == "lictor.scenario.green.v1"
    assert green.scenarioid == "IVA-002"
    assert green.data["commit"] == "r0"
    assert green.data["collateral"] is True
    # The refactor's own commit turned it green, named with its scenario (0.36.0).
    assert green.data["origin"] == {"kind": "refactor", "commit": "propio", "scenario": "IVA-001"}
    assert "quarantined" not in green.data


def test_a_collateral_that_was_quarantined_says_why_it_was() -> None:
    """S70: a quarantine the refactor's tree makes pass leaves it, with its reason."""
    use_case, _, event_log = _use_case()

    use_case.execute(
        replace(_request(collateral=("IVA-002", "IVA-003")), released={"IVA-003": "spec_conflict"})
    )

    _, plain, released = _events(event_log)
    assert "quarantined" not in plain.data
    assert released.data["quarantined"] == "spec_conflict"
    assert released.data["origin"]["scenario"] == "IVA-001"


def test_the_record_says_what_it_rewrote_outside_its_scenario() -> None:
    """S63, S43, S88: the lines of its parent the refactor rewrote, by who wrote them and on
    which side of the run's base."""
    use_case, vcs, event_log = _use_case()
    vcs.line_origins.return_value = [
        LineOrigin("src/prestamos.py", 4, "g" * 40, "feat(IVA-001): verde"),
        LineOrigin("src/prestamos.py", 9, "e" * 40, "feat: anterior"),
        LineOrigin("src/prestamos.py", 15, "w" * 40, "feat(IVA-000): verde"),
        LineOrigin("src/tarifas.py", 2, "d" * 40, DRIVER_COMMIT_MESSAGE),
    ]
    vcs.commits_since.return_value = frozenset({"g" * 40, "w" * 40, "d" * 40})

    added = Added(("p.plazo",), ("src/p/ayudas.py",))
    request = replace(_request(), refactor_of="g" * 40, added=added, base="base", base_ref="main")
    use_case.execute(request)

    vcs.line_origins.assert_called_once_with("verde", "r0")
    vcs.commits_since.assert_called_once_with("base", "verde")
    (event,) = _events(event_log)
    assert event.data["rewritten"] == {
        "base": "base",
        "ref": "main",
        "prior": {"src/prestamos.py": [[9, 9]]},
        "prior_driver": {},
        "driver": {"src/tarifas.py": [[2, 2]]},
        "work": {"src/prestamos.py": [[15, 15]]},
    }
    # Nobody asked the scenarios of the commit before the base: it isn't said to have none.
    assert "unowned" not in event.data["rewritten"]
    assert event.data["added"] == {"names": ["p.plazo"], "modules": ["src/p/ayudas.py"]}


def test_a_refactor_whose_rewritten_code_cant_be_read_stays_applied_and_says_so() -> None:
    """The risk M3 of the code review of 0.32.0 found in `CommitGreen`, here since 0.28.0."""
    use_case, vcs, event_log = _use_case()
    vcs.commits_since.side_effect = subprocess.CalledProcessError(128, ["git", "rev-list"])

    use_case.execute(replace(_request(), refactor_of="g" * 40, base="base"))

    (event,) = _events(event_log)
    assert event.data["outcome"] == "applied"
    assert event.data["rewritten"]["unread"].startswith("CalledProcessError: ")


def test_without_a_base_nothing_is_compared() -> None:
    use_case, vcs, _ = _use_case()

    use_case.execute(replace(_request(), refactor_of="g" * 40))

    vcs.line_origins.assert_not_called()
    vcs.commits_since.assert_not_called()


def test_after_a_crash_the_branch_is_already_there() -> None:
    use_case, vcs, event_log = _use_case(head="r0")

    use_case.execute(_request())

    vcs.advance_head.assert_not_called()
    assert len(_events(event_log)) == 1


def test_without_a_candidate_or_with_another_tree_nothing_moves() -> None:
    use_case, vcs, _ = _use_case()
    with pytest.raises(CandidateError):
        use_case.execute(_request(candidate=None))
    use_case, vcs, _ = _use_case(tree="otro")
    with pytest.raises(CandidateError):
        use_case.execute(_request())
    vcs.advance_head.assert_not_called()


LONG = Candidate(sha="a" * 40, tree="t1", parent="verde")


def test_each_event_belongs_to_the_run_and_a_collateral_says_exactly_what_it_is() -> None:
    use_case, vcs, event_log = _use_case()

    use_case.execute(_request(candidate=LONG, collateral=("IVA-002",)))

    refactored, green = _events(event_log)
    assert (refactored.runid, green.runid) == ("run", "run")
    vcs.get_tree.assert_called_once_with(LONG.sha)
    vcs.parent_of.assert_called_once_with(LONG.sha)
    assert green.data == {
        "commit": LONG.sha,
        "tree": "t1",
        "attempt": 0,
        "collateral": True,
        "origin": {"kind": "refactor", "commit": "propio", "scenario": "IVA-001"},
    }


def test_the_refusals_say_what_to_do() -> None:
    use_case, _, _ = _use_case()
    with pytest.raises(CandidateError) as missing:
        use_case.execute(_request(candidate=None))
    assert str(missing.value) == (
        "No hay refactor verificado para IVA-001: lanza una ejecución nueva con --new."
    )

    use_case, _, _ = _use_case(tree="otro")
    with pytest.raises(CandidateError) as other:
        use_case.execute(_request(candidate=LONG))
    assert str(other.value) == f"El commit {'a' * 12} no es el árbol verificado."


# What the request says reaches the record (mutation margin, 0.38.2).


def test_the_record_keeps_what_was_left_open_as_the_request_says() -> None:
    use_case, _, event_log = _use_case()
    request = replace(
        _request(), open=None, declared={"F1": "lo dejo así"}, open_error="OSError: x"
    )

    use_case.execute(request)

    (event,) = _events(event_log)
    assert event.data["open"] is None
    assert event.data["declared"] == {"F1": "lo dejo así"}
    assert event.data["open_error"] == "OSError: x"


def test_an_unreadable_rewritten_keeps_its_base_and_its_ref() -> None:
    use_case, vcs, event_log = _use_case()
    vcs.commits_since.side_effect = subprocess.CalledProcessError(128, ["git", "rev-list"])

    use_case.execute(replace(_request(), refactor_of="g" * 40, base="base", base_ref="origin/main"))

    (event,) = _events(event_log)
    assert (event.data["rewritten"]["base"], event.data["rewritten"]["ref"]) == (
        "base",
        "origin/main",
    )
