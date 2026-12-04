"""Which tests each run of a value holds, and which runs share a second control."""

from lictor.domain.value_runs import ValueGroup, value_groups


def test_a_number_runs_only_the_tests_that_have_it() -> None:
    groups = value_groups({"A-1": (0, 1, 2, 3), "B-1": (0,), "C-1": (0, 1)})

    # 0 needs the three; 1, two of three: it joins. 2 and 3 need one of three: a group of their own.
    assert groups == (
        ValueGroup(("A-1", "B-1", "C-1"), (0, 1)),
        ValueGroup(("A-1",), (2, 3)),
    )


def test_every_number_is_in_one_group_that_holds_each_test_with_it() -> None:
    values = {"A-1": (0, 1, 2, 5, 9), "B-1": (1, 2), "C-1": (2, 7), "D-1": (0, 9)}

    groups = value_groups(values)

    numbers = [n for group in groups for n in group.numbers]
    assert sorted(numbers) == sorted({n for ns in values.values() for n in ns})
    for group in groups:
        for number in group.numbers:
            assert {sid for sid, ns in values.items() if number in ns} <= set(group.tests)


def test_a_number_that_needs_tests_outside_a_group_opens_its_own() -> None:
    groups = value_groups({"A-1": (0, 1), "B-1": (0,), "C-1": (1,)})

    assert groups == (ValueGroup(("A-1", "B-1"), (0,)), ValueGroup(("A-1", "C-1"), (1,)))


def test_a_group_holds_numbers_needing_half_its_tests_and_no_fewer() -> None:
    values = {"A-1": (0, 1, 2), "B-1": (0, 1), "C-1": (0,), "D-1": (0,)}

    # 1 needs two of four (half): it joins; 2 needs one of four: a group of its own.
    assert value_groups(values) == (
        ValueGroup(("A-1", "B-1", "C-1", "D-1"), (0, 1)),
        ValueGroup(("A-1",), (2,)),
    )


def test_the_tests_keep_their_order_and_nothing_to_change_makes_no_group() -> None:
    assert value_groups({"B-1": (0,), "A-1": (0,), "C-1": ()}) == (
        ValueGroup(("B-1", "A-1"), (0,)),
    )
    assert value_groups({}) == ()
