"""CommitConsolidation: the branch takes a verified attempt of the consolidation (0.36.0)."""

import subprocess
from dataclasses import replace
from typing import Any
from unittest.mock import MagicMock

import pytest

from lictor.application.ports import Clock, EventLog, Vcs
from lictor.application.usecases.commit_consolidation import (
    CommitConsolidation,
    CommitConsolidationRequest,
)
from lictor.domain.errors import CandidateError
from lictor.domain.model import Candidate, Event
from lictor.domain.open_findings import OpenFinding
from lictor.domain.refactor import Added
from lictor.domain.rewritten import DRIVER_COMMIT_MESSAGE, LineOrigin

CANDIDATE = Candidate(sha="c1", tree="t1", parent="head")
_F = OpenFinding("complexity", "complexity", "src/a.py", "`f`", "src/a.py::f", 1, 20, "12")
_G = OpenFinding("complexity", "complexity", "src/a.py", "`g`", "src/a.py::g", 30, 50, "14")


def _use_case(head: str = "head") -> tuple[CommitConsolidation, MagicMock, MagicMock]:
    vcs = MagicMock(spec=Vcs)
    vcs.get_head_sha.return_value = head
    vcs.get_tree.return_value = "t1"
    vcs.parent_of.return_value = "propio"
    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-12-15T10:00:00Z"
    return CommitConsolidation(vcs, event_log, clock), vcs, event_log


def _events(event_log: MagicMock) -> list[Event]:
    return [call.args[0] for call in event_log.append.call_args_list]


def _request(**changes: Any) -> CommitConsolidationRequest:
    request = CommitConsolidationRequest(
        run_id="run", attempt=1, candidate=CANDIDATE, asked=(_F, _G), open=(_G,)
    )
    return replace(request, **changes)


def test_it_moves_the_branch_and_records_the_attempt_with_no_scenario() -> None:
    use_case, vcs, event_log = _use_case()

    result = use_case.execute(_request(declared={"C2": "motivo"}))

    vcs.advance_head.assert_called_once_with("c1", expected="head")
    assert (result.commit_sha, result.stopped) == ("c1", None)
    (event,) = _events(event_log)
    assert (event.type, event.scenarioid) == ("lictor.run.consolidated.v1", None)
    assert event.data["outcome"] == "applied"
    assert event.data["stopped"] is None
    assert event.data["commit"] == "c1"
    assert event.data["asked"] == [_F.record(), _G.record()]
    assert event.data["open"] == [_G.record()]
    assert event.data["declared"] == {"C2": "motivo"}
    vcs.line_origins.assert_not_called()  # no base, nothing to compare


def test_an_attempt_that_closed_nothing_says_it_is_the_last() -> None:
    use_case, _, event_log = _use_case()

    result = use_case.execute(_request(open=(_F, _G)))

    assert result.stopped == "closed_none"
    (event,) = _events(event_log)
    assert event.data["stopped"] == "closed_none"


def test_what_couldnt_be_read_is_told_unmeasured_with_its_cause_and_it_is_the_last() -> None:
    """M3: reading git failed before the branch moved; the attempt is still committed, told as
    unmeasured with why, and is the last without claiming it closed nothing."""
    use_case, vcs, event_log = _use_case()

    result = use_case.execute(_request(asked=(), open=None, open_error="CalledProcessError: git"))

    vcs.advance_head.assert_called_once()
    assert result.stopped == "closed_unmeasured"
    (event,) = _events(event_log)
    assert (event.data["open"], event.data["open_error"]) == (None, "CalledProcessError: git")
    assert event.data["stopped"] == "closed_unmeasured"


def test_the_public_names_it_adds_are_told() -> None:
    use_case, _, event_log = _use_case()

    use_case.execute(_request(added=Added(names=("src/a.py::nuevo",))))

    (event,) = _events(event_log)
    assert event.data["added"] == {"names": ["src/a.py::nuevo"], "modules": []}


def test_its_collaterals_are_green_and_say_they_came_after_the_consolidation() -> None:
    use_case, _, event_log = _use_case()

    result = use_case.execute(
        _request(collateral=("IVA-002", "IVA-003"), released={"IVA-003": "spec_conflict"})
    )

    consolidated, plain, released = _events(event_log)
    assert result.commit_sha == "propio"
    assert consolidated.data["collateral"] == ["IVA-002", "IVA-003"]
    assert plain.scenarioid == "IVA-002"
    assert plain.data["origin"] == {"kind": "consolidation", "commit": "propio"}
    assert plain.data["collateral"] is True
    assert "quarantined" not in plain.data
    assert released.data["quarantined"] == "spec_conflict"


def test_every_line_it_rewrote_is_told_by_the_base_alone() -> None:
    """It has no green of its own: a line of a green of the run is the work's."""
    use_case, vcs, event_log = _use_case()
    vcs.line_origins.return_value = [
        LineOrigin("src/a.py", 4, "g" * 40, "feat(IVA-001): verde"),
        LineOrigin("src/a.py", 9, "e" * 40, "feat: anterior"),
    ]
    vcs.commits_since.return_value = frozenset({"g" * 40})

    use_case.execute(_request(base="base", base_ref="main"))

    vcs.line_origins.assert_called_once_with("head", "c1")
    (event,) = _events(event_log)
    assert event.data["rewritten"]["work"] == {"src/a.py": [[4, 4]]}
    assert event.data["rewritten"]["prior"] == {"src/a.py": [[9, 9]]}
    # Nobody asked the scenarios of the commit before the base: it isn't said to have none.
    assert "unowned" not in event.data["rewritten"]


def test_what_it_rewrote_that_cant_be_read_is_told_and_the_attempt_stays() -> None:
    use_case, vcs, event_log = _use_case()
    vcs.commits_since.side_effect = subprocess.CalledProcessError(128, ["git", "rev-list"])

    use_case.execute(_request(base="base"))

    (event,) = _events(event_log)
    assert event.data["outcome"] == "applied"
    assert event.data["rewritten"]["unread"].startswith("CalledProcessError: ")


def test_after_a_crash_the_branch_is_already_there() -> None:
    use_case, vcs, _ = _use_case(head="c1")

    use_case.execute(_request())

    vcs.advance_head.assert_not_called()


def test_without_a_verified_candidate_or_with_another_tree_it_refuses() -> None:
    use_case, vcs, _ = _use_case()

    with pytest.raises(CandidateError):
        use_case.execute(_request(candidate=None))
    vcs.get_tree.return_value = "otro"
    with pytest.raises(CandidateError):
        use_case.execute(_request())
    vcs.advance_head.assert_not_called()


def test_without_a_verified_candidate_it_says_how_to_go_on() -> None:
    use_case, _, _ = _use_case()

    with pytest.raises(CandidateError) as refused:
        use_case.execute(_request(candidate=None))

    assert str(refused.value) == (
        "No hay consolidación verificada: lanza una ejecución nueva con --new."
    )


def test_the_attempt_is_recorded_with_its_run_and_its_number() -> None:
    use_case, _, event_log = _use_case()

    use_case.execute(_request(run_id="r-7", attempt=3))

    (event,) = _events(event_log)
    assert (event.runid, event.data["attempt"]) == ("r-7", 3)


def test_what_it_rewrote_is_told_from_the_base_with_the_drivers_lines_apart() -> None:
    use_case, vcs, event_log = _use_case()
    vcs.line_origins.return_value = [
        LineOrigin("src/a.py", 4, "g" * 40, "feat(IVA-001): verde"),
        LineOrigin("tests/x.py", 2, "d" * 40, DRIVER_COMMIT_MESSAGE),
    ]
    vcs.commits_since.return_value = frozenset({"g" * 40, "d" * 40})

    use_case.execute(_request(base="base", base_ref="main"))

    vcs.commits_since.assert_called_once_with("base", "head")
    (event,) = _events(event_log)
    told = event.data["rewritten"]
    assert (told["base"], told["ref"]) == ("base", "main")
    assert told["work"] == {"src/a.py": [[4, 4]]}
    assert told["driver"] == {"tests/x.py": [[2, 2]]}


def test_what_it_rewrote_that_cant_be_read_still_names_its_base() -> None:
    use_case, vcs, event_log = _use_case()
    vcs.commits_since.side_effect = subprocess.CalledProcessError(128, ["git", "rev-list"])

    use_case.execute(_request(base="base", base_ref="main"))

    (event,) = _events(event_log)
    assert (event.data["rewritten"]["base"], event.data["rewritten"]["ref"]) == ("base", "main")
