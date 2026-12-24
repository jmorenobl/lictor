import subprocess
from collections.abc import Sequence
from dataclasses import replace
from typing import Any
from unittest.mock import MagicMock

import pytest

from lictor.application.ports import Clock, EventLog, Vcs
from lictor.application.usecases.commit_green import CommitGreen, CommitGreenRequest
from lictor.domain.declared_conflict import conflict_record, judge_declaration, read_declaration
from lictor.domain.errors import CandidateError
from lictor.domain.model import Candidate, Event, ScenarioId
from lictor.domain.rewritten import DRIVER_COMMIT_MESSAGE, LineOrigin

CANDIDATE = Candidate(sha="c0ffee", tree="t1", parent="p0")


def _use_case(head: str = "p0", tree: str = "t1") -> tuple[CommitGreen, MagicMock, MagicMock]:
    vcs = MagicMock(spec=Vcs)
    vcs.get_head_sha.return_value = head
    vcs.get_tree.return_value = tree
    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-10-30T14:00:00Z"
    return CommitGreen(vcs=vcs, event_log=event_log, clock=clock), vcs, event_log


def _request() -> CommitGreenRequest:
    return CommitGreenRequest(
        scenario_id="IVA-001", run_id="20261030-140000-abcd", attempt=2, candidate=CANDIDATE
    )


def test_commit_green_advances_to_the_candidate_and_emits_event() -> None:
    use_case, vcs, event_log = _use_case()

    result = use_case.execute(_request())

    assert result.commit_sha == "c0ffee"
    vcs.advance_head.assert_called_once_with("c0ffee", expected="p0")
    event = event_log.append.call_args[0][0]
    assert isinstance(event, Event)
    assert event.type == "lictor.scenario.green.v1"
    assert event.scenarioid == "IVA-001"
    assert event.data["commit"] == "c0ffee"
    assert event.data["tree"] == "t1"
    assert event.data["attempt"] == 2
    assert event.data["attempts"] == 2
    vcs.parent_of.assert_not_called()


def test_commit_green_is_idempotent_after_a_crash() -> None:
    use_case, vcs, event_log = _use_case(head="c0ffee")

    result = use_case.execute(_request())

    assert result.commit_sha == "c0ffee"
    vcs.advance_head.assert_not_called()
    event_log.append.assert_called_once()


def test_commit_green_needs_a_candidate() -> None:
    use_case, vcs, _ = _use_case()
    request = CommitGreenRequest(scenario_id="IVA-001", run_id="r", attempt=1, candidate=None)

    with pytest.raises(CandidateError):
        use_case.execute(request)

    vcs.advance_head.assert_not_called()


def test_commit_green_refuses_a_tree_other_than_the_verified_one() -> None:
    use_case, vcs, _ = _use_case(tree="otro")

    with pytest.raises(CandidateError):
        use_case.execute(_request())

    vcs.advance_head.assert_not_called()


def test_commit_green_expects_the_parent_it_verified_not_the_current_head() -> None:
    use_case, vcs, _ = _use_case(head="otro")

    use_case.execute(_request())

    vcs.advance_head.assert_called_once_with("c0ffee", expected="p0")


def test_commit_green_names_for_each_green_the_commit_whose_trailer_names_it() -> None:
    """The scenario's own commit sits under the collateral one the branch moves to."""
    use_case, vcs, event_log = _use_case()
    vcs.parent_of.return_value = "5ce4a10"

    use_case.execute(
        CommitGreenRequest(
            scenario_id="IVA-001",
            run_id="r",
            attempt=2,
            candidate=CANDIDATE,
            collateral=["IVA-002"],
        )
    )

    vcs.advance_head.assert_called_once_with("c0ffee", expected="p0")
    events = [call.args[0] for call in event_log.append.call_args_list]
    vcs.parent_of.assert_called_once_with("c0ffee")
    assert [(e.scenarioid, e.data["commit"], e.data["tree"]) for e in events] == [
        ("IVA-001", "5ce4a10", "t1"),
        ("IVA-002", "c0ffee", "t1"),
    ]
    assert events[1].data["collateral"] is True
    assert events[1].data["attempt"] == 0
    # The scenario's own commit turned it green, not the empty one that registers it (0.36.0).
    assert events[1].data["origin"] == {
        "kind": "implementation",
        "commit": "5ce4a10",
        "scenario": "IVA-001",
    }
    assert "collateral" not in events[0].data
    assert "quarantined" not in events[1].data
    assert "fixed" not in events[0].data


def test_commit_green_says_which_collateral_left_its_quarantine_and_with_whom() -> None:
    """S70: one event, one fact: the collateral's green carries why it was in quarantine, and
    0.36.0 the commit that made it pass, with its scenario."""
    use_case, vcs, event_log = _use_case()
    vcs.parent_of.return_value = "5ce4a10"

    use_case.execute(
        CommitGreenRequest(
            scenario_id="IVA-001",
            run_id="r",
            attempt=1,
            candidate=CANDIDATE,
            collateral=["IVA-002", "IVA-003"],
            released={"IVA-003": "intentos agotados"},
        )
    )

    _, plain, released = [call.args[0] for call in event_log.append.call_args_list]
    assert "quarantined" not in plain.data
    assert released.data == {
        "commit": "c0ffee",
        "tree": "t1",
        "attempt": 0,
        "collateral": True,
        "quarantined": "intentos agotados",
        "origin": {"kind": "implementation", "commit": "5ce4a10", "scenario": "IVA-001"},
    }


def test_commit_green_says_the_green_lictor_fixed() -> None:
    """S71 (M11): the report marks greens from `scenario.green`, which carries the fix."""
    use_case, _, event_log = _use_case()

    use_case.execute(
        CommitGreenRequest(
            scenario_id="IVA-001", run_id="r", attempt=1, candidate=CANDIDATE, fixed=("format",)
        )
    )

    (event,) = [call.args[0] for call in event_log.append.call_args_list]
    assert event.data["fixed"] == ["format"]


def test_commit_green_reads_the_tree_of_the_candidate_and_names_it() -> None:
    use_case, vcs, _ = _use_case(tree="otro")
    candidate = Candidate(sha="0123456789abcdef", tree="t1", parent="p0")
    request = CommitGreenRequest(scenario_id="IVA-001", run_id="r", attempt=1, candidate=candidate)

    with pytest.raises(CandidateError) as exc_info:
        use_case.execute(request)

    vcs.get_tree.assert_called_once_with("0123456789abcdef")
    assert str(exc_info.value) == "El commit 0123456789ab no es el árbol verificado."


def test_commit_green_without_a_candidate_says_how_to_go_on() -> None:
    use_case, _, _ = _use_case()
    request = CommitGreenRequest(
        scenario_id=ScenarioId("IVA-001"), run_id="r", attempt=1, candidate=None
    )

    with pytest.raises(CandidateError) as exc_info:
        use_case.execute(request)

    assert str(exc_info.value) == (
        "No hay commit verificado para IVA-001: lanza una ejecución nueva con --new."
    )


def test_commit_green_event_belongs_to_the_run() -> None:
    use_case, _, event_log = _use_case()
    request = CommitGreenRequest(
        scenario_id=ScenarioId("IVA-001"), run_id="R9", attempt=1, candidate=CANDIDATE
    )

    use_case.execute(request)

    event = event_log.append.call_args[0][0]
    assert (event.runid, event.scenarioid) == ("R9", "IVA-001")


_EARLIER = "e" * 40
_REFACTOR = "r" * 40
_GREEN_016 = "6" * 40
_WORK = "w" * 40


def _trailers(key: str, commit: str | None = None) -> list[str]:
    found = {
        ("Scenario", _EARLIER): ["CON-006"],
        ("Lictor-Refactor-Of", _REFACTOR): [_GREEN_016],
        ("Scenario", _GREEN_016): ["INT-016"],
    }
    return found.get((key, commit or ""), [])


def _rewriting(collateral: Sequence[str] = ()) -> tuple[CommitGreen, MagicMock, MagicMock]:
    use_case, vcs, event_log = _use_case()
    vcs.parent_of.return_value = "own"
    vcs.line_origins.return_value = [
        LineOrigin("services.py", 840, _EARLIER, "feat(CON-006): x"),
        LineOrigin("selectors.py", 1758, _REFACTOR, "refactor(INT-016): y"),
        LineOrigin("uv.lock", 3, _EARLIER, "feat(CON-006): x"),
        LineOrigin("src/a.py", 1, _WORK, "feat(RIT-001): z"),
    ]
    vcs.commits_since.return_value = frozenset({_WORK})
    vcs.get_trailers.side_effect = _trailers
    return use_case, vcs, event_log


def _rewriting_request(**changes: object) -> CommitGreenRequest:
    sealed = conflict_record(
        judge_declaration(
            read_declaration('{"scenarios": ["IVA-001", "CON-006"]}'),
            role="driver",
            pending={"IVA-001"},
            driver_roots=(),
        )
    )
    fields: dict[str, Any] = {
        "scenario_id": "IVA-001",
        "run_id": "r",
        "attempt": 1,
        "candidate": CANDIDATE,
        "base": "b" * 40,
        "generated": ("uv.lock",),
        "sealed_conflict": sealed,
        **changes,
    }
    return CommitGreenRequest(**fields)


def test_a_green_says_what_it_rewrote_before_the_base_and_whose_it_was() -> None:
    """0.32.0: by the green's own commit against its parent, generated files left out."""
    use_case, vcs, event_log = _rewriting()

    use_case.execute(_rewriting_request())

    vcs.line_origins.assert_called_once_with("p0", "c0ffee")
    vcs.commits_since.assert_called_once_with("b" * 40, "p0")
    data = event_log.append.call_args[0][0].data
    assert data["rewritten"]["prior"] == {
        "selectors.py": [[1758, 1758]],
        "services.py": [[840, 840]],
    }
    assert data["rewritten"]["owners"] == ["CON-006", "INT-016"]
    assert data["rewritten"]["work"] == {"src/a.py": [[1, 1]]}
    assert data["conflict_owners"] == ["CON-006"]


def test_only_the_scenarios_own_green_says_it() -> None:
    use_case, vcs, event_log = _rewriting()

    use_case.execute(_rewriting_request(collateral=["IVA-002"]))

    vcs.line_origins.assert_called_once_with("p0", "own")
    own, collateral = (call[0][0].data for call in event_log.append.call_args_list)
    assert "rewritten" in own
    assert "rewritten" not in collateral


def test_without_a_base_or_anything_rewritten_it_says_nothing() -> None:
    use_case, vcs, event_log = _rewriting()

    use_case.execute(_rewriting_request(base=None))
    vcs.line_origins.assert_not_called()
    assert "rewritten" not in event_log.append.call_args[0][0].data

    vcs.line_origins.return_value = []
    use_case.execute(_rewriting_request())
    assert "rewritten" not in event_log.append.call_args[0][0].data


def test_owners_outside_the_conflict_arent_marked() -> None:
    use_case, _, event_log = _rewriting()

    use_case.execute(_rewriting_request(sealed_conflict=None))

    data = event_log.append.call_args[0][0].data
    assert data["rewritten"]["owners"] == ["CON-006", "INT-016"]
    assert "conflict_owners" not in data


def test_a_green_whose_rewritten_code_cant_be_read_stays_green_and_says_so() -> None:
    """M3 of the code review of 0.32.0: it ran after the branch moved and only tells; git
    failing there left the branch advanced with no event, and the resume failed again."""
    use_case, vcs, event_log = _rewriting()
    vcs.line_origins.side_effect = subprocess.CalledProcessError(128, ["git", "blame"])

    result = use_case.execute(_rewriting_request())

    assert result.commit_sha == "c0ffee"
    data = event_log.append.call_args[0][0].data
    assert data["rewritten"]["unread"].startswith("CalledProcessError: ")
    assert "conflict_owners" not in data


def test_a_consolidation_commit_rewritten_is_prior_code_with_no_owner() -> None:
    """0.36.0: a consolidation's commit has neither `Scenario:` nor `Lictor-Refactor-Of`; its
    lines are told as code before the base, and name no scenario rather than a wrong one."""
    use_case, vcs, event_log = _rewriting()
    consolidated = "k" * 40
    vcs.line_origins.return_value = [
        LineOrigin("src/b.py", 5, consolidated, "refactor: consolidar el diseño del trabajo"),
    ]

    use_case.execute(_rewriting_request())

    data = event_log.append.call_args[0][0].data
    assert data["rewritten"]["prior"] == {"src/b.py": [[5, 5]]}
    assert data["rewritten"].get("owners", []) == []


# What the green names, and the base it tells by (mutation margin, 0.38.2).


def test_the_result_names_the_scenarios_own_commit() -> None:
    use_case, vcs, _ = _use_case()
    vcs.parent_of.return_value = "own"

    alone = use_case.execute(_request())
    with_collateral = use_case.execute(_rewriting_request(collateral=["IVA-002"], base=None))

    assert alone.scenario_commit == "c0ffee"
    assert with_collateral.scenario_commit == "own"


def test_the_rewritten_code_is_told_by_the_base_its_ref_and_the_drivers_commits() -> None:
    use_case, vcs, event_log = _rewriting()
    vcs.line_origins.return_value = [LineOrigin("tests/a.py", 4, _EARLIER, DRIVER_COMMIT_MESSAGE)]

    use_case.execute(_rewriting_request(base_ref="origin/main"))

    record = event_log.append.call_args[0][0].data["rewritten"]
    assert (record["base"], record["ref"]) == ("b" * 40, "origin/main")
    assert record["prior_driver"] == {"tests/a.py": [[4, 4]]}
    assert record["prior"] == {}


def test_an_unreadable_rewritten_keeps_its_base_and_its_ref() -> None:
    use_case, vcs, event_log = _rewriting()
    vcs.line_origins.side_effect = subprocess.CalledProcessError(128, ["git", "blame"])

    use_case.execute(_rewriting_request(base_ref="origin/main"))

    record = event_log.append.call_args[0][0].data["rewritten"]
    assert (record["base"], record["ref"]) == ("b" * 40, "origin/main")


def test_the_event_names_the_services_from_outside_it_was_verified_with() -> None:
    """0.39.0 (ADR-0031): what a green can be trusted for; nothing without one."""
    told = []
    for external in ((), ("app",)):
        use_case, _, event_log = _use_case()
        use_case.execute(replace(_request(), external=external))
        told.append(event_log.append.call_args_list[0].args[0].data.get("external"))

    assert told == [None, ["app"]]
