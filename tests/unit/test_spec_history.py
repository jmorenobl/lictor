"""Unit tests for SpecHistory: greens come from git, with the spec of their own commit."""

from unittest.mock import MagicMock

from lictor.application.ports import SpecSource, Vcs
from lictor.application.spec_history import (
    GreenRecord,
    SpecHistory,
    by_register,
    history_waits,
)
from lictor.domain.model import Scenario, ScenarioId
from lictor.domain.person_tests import WaitRules

FILES = {
    ("c2", "features/iva.feature"): "v2",
    ("c1", "features/iva.feature"): "v1",
    ("c1", "features/otro.feature"): "o1",
}
HASHES = {"v1": {"A-1": "h1", "A-2": "h2"}, "v2": {"A-1": "h1b"}, "o1": {"B-1": "hb", "A-1": "x"}}


def _history(
    commits: list[tuple[str, list[str]]],
    others: dict[str, list[tuple[str, list[str]]]] | None = None,
) -> tuple[SpecHistory, MagicMock, MagicMock]:
    vcs = MagicMock(spec=Vcs)
    # Lictor writes Lictor-Run on every green it commits; a case says otherwise in `others`.
    trailers = {"Scenario": commits, "Lictor-Run": [(sha, ["r"]) for sha, _ in commits]}
    trailers.update(others or {})
    vcs.trailer_commits.side_effect = lambda key: trailers.get(key, [])
    vcs.list_files.side_effect = lambda sha, directory: (
        [path for (commit, path) in FILES if commit == sha] + [f"{directory}/README.md"]
    )
    vcs.read_file.side_effect = lambda sha, path: FILES[(sha, path)]
    spec_source = MagicMock(spec=SpecSource)
    spec_source.spec_hashes.side_effect = lambda text: HASHES[text]
    return SpecHistory(vcs, spec_source), vcs, spec_source


def test_each_scenario_takes_its_most_recent_green_commit() -> None:
    history, vcs, _ = _history([("c2", ["A-1"]), ("c1", ["A-1", "A-2", "B-1"])])

    records = history.records()

    assert records == {
        "A-1": GreenRecord("c2", "h1b", "r"),
        "A-2": GreenRecord("c1", "h2", "r"),
        "B-1": GreenRecord("c1", "hb", "r"),
    }
    vcs.trailer_commits.assert_any_call("Scenario")
    assert {call.args[1] for call in vcs.list_files.call_args_list} == {"features"}


def test_a_scenario_its_green_commit_does_not_describe_has_no_hash() -> None:
    history, _, _ = _history([("c2", ["A-2"])])
    assert history.records() == {"A-2": GreenRecord("c2", None, "r")}


def test_the_first_feature_file_to_name_an_id_wins() -> None:
    history, _, _ = _history([("c1", ["A-1"])])
    assert history.records()["A-1"].spec_hash == "h1"


def test_classify_compares_with_the_current_hashes() -> None:
    history, _, _ = _history([("c2", ["A-1"]), ("c1", ["A-2"])])

    classes = history.classify({"A-1": "h1b", "A-2": "otro", "A-3": "h3"})

    assert classes == {"A-1": "green", "A-2": "reopened", "A-3": "new"}


def test_files_are_hashed_once_per_commit() -> None:
    history, vcs, spec_source = _history([("c1", ["A-1", "A-2"])])

    history.records()
    history.records()

    assert spec_source.spec_hashes.call_count == 2
    assert vcs.read_file.call_count == 2
    assert all(not call.args[1].endswith("README.md") for call in vcs.read_file.call_args_list)


def test_a_green_lictor_didnt_commit_is_marked_with_who_asserted_it() -> None:
    history, _, _ = _history(
        [("c2", ["A-1"]), ("c1", ["A-2", "B-1"])],
        {
            "Lictor-Run": [("c1", ["r1"])],
            "Lictor-Asserted-By": [("c2", ["Ana <ana@example.com>"])],
        },
    )

    records = history.records()

    assert records["A-1"] == GreenRecord("c2", "h1b", None, "Ana <ana@example.com>")
    assert records["A-2"] == GreenRecord("c1", "h2", "r1", None)
    assert not records["A-1"].by_lictor
    assert records["A-2"].by_lictor


def test_an_asserted_green_says_how_the_answer_arrived_from_0_38_1() -> None:
    """`Lictor-Asserted-Via` is read as `Lictor-Asserted-By`; a green without it, asserted
    before 0.38.1, says nothing of how."""
    history, _, _ = _history(
        [("c2", ["A-1"]), ("c1", ["A-2"])],
        {
            "Lictor-Asserted-By": [("c2", ["Ana <a@x>"]), ("c1", ["Ana <a@x>"])],
            "Lictor-Asserted-Via": [("c2", ["terminal"])],
        },
    )

    records = history.records()

    assert records["A-1"] == GreenRecord("c2", "h1b", "r", "Ana <a@x>", "terminal")
    assert records["A-2"].asserted_via is None


def test_a_green_without_either_trailer_was_registered_by_hand_by_someone() -> None:
    history, _, _ = _history(
        [("c1", ["A-2"])], {"Lictor-Run": [], "Lictor-Asserted-By": [("c1", [])]}
    )

    assert history.records()["A-2"] == GreenRecord("c1", "h2", None, None)


def test_a_green_keeps_the_run_that_committed_it_or_register() -> None:
    """0.33.0: the value of `Lictor-Run` tells a run's commit from one of `lictor register`."""
    history, _, _ = _history(
        [("c2", ["A-1"]), ("c1", ["A-2"])],
        {"Lictor-Run": [("c2", ["register-20261208-1"]), ("c1", ["20261208-2"])]},
    )

    records = history.records()

    assert records["A-1"].run == "register-20261208-1"
    assert by_register(records["A-1"].run)
    assert records["A-2"].run == "20261208-2"
    assert not by_register(records["A-2"].run)
    assert not by_register(None)


def test_a_green_the_specification_no_longer_has_is_retired_until_a_driver_says_so() -> None:
    """S23: removing an integrated scenario retires it; the driver that drops its tests records
    it in `Lictor-Retired`, and from a commit after its green on, it is no longer pending."""
    history, vcs, _ = _history(
        [("c2", ["A-1"]), ("c1", ["A-1", "A-2", "B-1"])],
        {"Lictor-Retired": [("d1", ["A-2"]), ("d0", ["B-1"])]},
    )
    # d1 comes after A-2's green (c1); d0 came before B-1's green, which it doesn't descend from.
    vcs.merge_base.side_effect = lambda a, b: a if (a, b) == ("c1", "d1") else "x"

    assert history.retired({"A-1"}) == ("B-1",)
    assert history.retired({"A-1", "A-2", "B-1"}) == ()
    # Fable's I1 of the PR: once retired it has no green, so coming back it is a new one.
    assert set(history.records()) == {"A-1", "B-1"}
    assert history.classify({"A-2": "h2"}) == {"A-2": "new"}


def test_a_history_of_another_revision_reads_its_trailers() -> None:
    """`lictor check --rev` asks git for the history of the commit it verifies (ADR-0026)."""
    vcs = MagicMock(spec=Vcs)
    vcs.trailer_commits.return_value = []

    assert SpecHistory(vcs, MagicMock(spec=SpecSource), rev="abc").records() == {}
    assert {call.kwargs["rev"] for call in vcs.trailer_commits.call_args_list} == {"abc"}


def _scenario(sid: str, spec_hash: str) -> Scenario:
    return Scenario(ScenarioId(sid), sid, "features/iva.feature", 1, spec_hash)


def test_what_is_due_are_the_greens_of_this_specification() -> None:
    history, _, _ = _history([("c2", ["A-1"]), ("c1", ["A-2", "B-1"])])
    current = [_scenario("A-1", "h1b"), _scenario("A-2", "otro"), _scenario("C-1", "hc")]

    waits = history_waits(history, current)

    # A-2 was green for another specification: reopened, not due. B-1 is retired.
    assert waits == WaitRules.of(["A-1"], ["A-1", "A-2", "C-1"], ["B-1"])


def test_a_shallow_clone_says_nothing_is_due() -> None:
    history, _, _ = _history([("c2", ["A-1"])])

    waits = history_waits(history, [_scenario("A-1", "h1b")], shallow=True)

    assert waits.due is None
    assert waits.scenarios == frozenset({"A-1"})
