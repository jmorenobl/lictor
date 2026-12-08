"""Each asked scenario's test, found by its ID (0.33.0): its own, none, or one of several."""

from lictor.domain.model import FEATURE_PROPERTY, SCENARIO_PROPERTY, TestCaseResult
from lictor.domain.scenario_tests import AMBIGUOUS, NO_TEST, map_scenario_tests

IDS = ["IVA-001", "IVA-002", "IVA-003"]
FILES = {"IVA-001": "features/iva.feature", "IVA-002": "features/iva.feature"}


def _linked(name: str, tags: str, feature: str = "features/iva.feature") -> TestCaseResult:
    return TestCaseResult(name, properties={SCENARIO_PROPERTY: tags, FEATURE_PROPERTY: feature})


def test_by_name_each_asked_scenario_gets_its_own_test() -> None:
    one, two = TestCaseResult("test_iva_001"), TestCaseResult("test_iva_002", "Clase")

    found = map_scenario_tests([one, two], ["IVA-002", "IVA-001"], IDS)

    assert found == {"IVA-002": two, "IVA-001": one}


def test_a_scenario_with_no_test_says_so_and_the_others_keep_theirs() -> None:
    """The red check would stop on the first one missing; asked by ID, only that one has none."""
    one = TestCaseResult("test_iva_001")

    assert map_scenario_tests([one], ["IVA-001", "IVA-003"], IDS) == {
        "IVA-001": one,
        "IVA-003": NO_TEST,
    }


def test_a_test_of_two_scenarios_is_no_ones_alone() -> None:
    both = TestCaseResult("test_iva_001_iva_002")

    found = map_scenario_tests([both], ["IVA-001"], IDS)

    assert found == {"IVA-001": AMBIGUOUS}, "asserting it would assert IVA-002's too"


def test_a_scenario_claimed_by_two_tests_is_ambiguous() -> None:
    found = map_scenario_tests(
        [TestCaseResult("test_iva_001"), TestCaseResult("test_iva_001_bis")], ["IVA-001"], IDS
    )

    assert found == {"IVA-001": AMBIGUOUS}


def test_an_id_only_inside_another_word_isnt_claimed() -> None:
    assert map_scenario_tests([TestCaseResult("test_xiva_001")], ["IVA-001"], IDS) == {
        "IVA-001": NO_TEST
    }


def test_an_asked_id_outside_the_specification_still_counts_as_known() -> None:
    """A test of IVA-009 that also names IVA-001 isn't IVA-001's alone."""
    found = map_scenario_tests([TestCaseResult("test_iva_001_iva_009")], ["IVA-009"], IDS)

    assert found == {"IVA-009": AMBIGUOUS}


def test_by_scenario_the_test_must_execute_it_from_its_own_file() -> None:
    own = _linked("test_a", "IVA-001")
    elsewhere = _linked("test_b", "IVA-002", "features/otra.feature")

    found = map_scenario_tests([own, elsewhere], ["IVA-001", "IVA-002"], IDS, "scenario", FILES)

    assert found == {"IVA-001": own, "IVA-002": AMBIGUOUS}


def test_by_scenario_a_test_tagged_with_two_ids_is_ambiguous() -> None:
    both = _linked("test_a", "IVA-001 IVA-002")

    found = map_scenario_tests([both], ["IVA-001"], IDS, "scenario", FILES)

    assert found == {"IVA-001": AMBIGUOUS}


def test_by_scenario_a_name_that_names_another_id_is_ambiguous_too() -> None:
    named = _linked("test_iva_002", "IVA-001")

    assert map_scenario_tests([named], ["IVA-001"], IDS, "scenario", FILES) == {
        "IVA-001": AMBIGUOUS
    }


def test_by_scenario_without_its_file_it_cant_be_told() -> None:
    linked = _linked("test_a", "IVA-003")

    assert map_scenario_tests([linked], ["IVA-003"], IDS, "scenario", FILES) == {
        "IVA-003": AMBIGUOUS
    }
    assert map_scenario_tests([linked], ["IVA-003"], IDS, "scenario") == {"IVA-003": AMBIGUOUS}


def test_by_scenario_an_untagged_test_is_no_ones() -> None:
    assert map_scenario_tests(
        [TestCaseResult("test_iva_001")], ["IVA-001"], IDS, "scenario", FILES
    ) == {"IVA-001": NO_TEST}
