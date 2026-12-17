"""How a batch of the impostors' runs is read so that its verdict is the serial one (0.38.2)."""

import pytest

from lictor.domain.errors import InternalLictorError
from lictor.domain.red_batches import (
    SUSPECT_ENDINGS,
    BatchRun,
    Endings,
    Ordered,
    batch_order,
    control_held,
    cut_at_stop,
    ended_otherwise,
    interfered,
    parallel_problem,
    suspects,
    with_repeats,
    workers_for,
)
from lictor.domain.services import Service


def _stops(result: str) -> bool:
    return result.startswith("stop")


# --- batch_order ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("arrived", "expected"),
    [
        pytest.param([(0, "a"), (1, "b"), (2, "c")], Ordered(("a", "b", "c")), id="in-order"),
        pytest.param([(2, "c"), (0, "a"), (1, "b")], Ordered(("a", "b", "c")), id="reversed"),
        pytest.param(
            [(2, "c"), (1, "stop-b"), (0, "a")], Ordered(("a", "stop-b"), 1), id="cut-after-stop"
        ),
        pytest.param(
            # The later stop arrived first: the earlier one cuts, whatever arrived first.
            [(3, "stop-d"), (1, "stop-b"), (0, "a"), (2, "c")],
            Ordered(("a", "stop-b"), 2),
            id="earliest-stop-wins",
        ),
        pytest.param([(0, "stop-a"), (1, "b")], Ordered(("stop-a",), 1), id="stop-first"),
        pytest.param(
            # The task after the stop never ran: only those past a cut may be missing.
            [(0, "a"), (1, "stop-b"), (3, "d")],
            Ordered(("a", "stop-b"), 1),
            id="cancelled-past-the-cut",
        ),
        pytest.param([(0, "stop-a"), (2, "c")], Ordered(("stop-a",), 1), id="stop-first-and-a-gap"),
        pytest.param([], Ordered(()), id="empty"),
    ],
)
def test_a_batch_is_read_in_task_order_up_to_its_first_stop(
    arrived: list[tuple[int, str]], expected: Ordered[str]
) -> None:
    assert batch_order(arrived, _stops) == expected


@pytest.mark.parametrize(
    "arrived",
    [
        pytest.param([(0, "a"), (2, "c")], id="gap-before-any-stop"),
        pytest.param([(1, "b")], id="first-missing"),
        pytest.param([(0, "a"), (2, "stop-c")], id="gap-before-the-stop"),
    ],
)
def test_a_task_missing_before_the_cut_is_a_fault(arrived: list[tuple[int, str]]) -> None:
    with pytest.raises(InternalLictorError, match=r"falta la tarea [01] "):
        batch_order(arrived, _stops)


def test_the_cut_keeps_the_stop_and_nothing_after() -> None:
    assert cut_at_stop(["a", "stop-b", "stop-c"], _stops) == ("a", "stop-b")
    assert cut_at_stop(["a", "b"], _stops) == ("a", "b")


# --- with_repeats --------------------------------------------------------------------------------


def test_a_repeated_run_replaces_its_result_in_the_batch() -> None:
    assert with_repeats(["a", "silent", "c"], {1: "b"}, _stops) == ("a", "b", "c")


def test_a_repeated_run_that_stops_alone_cuts_earlier() -> None:
    assert with_repeats(["a", "silent", "c", "stop-d"], {1: "stop-b"}, _stops) == ("a", "stop-b")


def test_without_repeats_the_batch_is_as_read() -> None:
    assert with_repeats(["a", "b"], {}, _stops) == ("a", "b")


# --- workers_for ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("parallel", "cpus", "proving", "control", "workers"),
    [
        pytest.param(4, 8, 5, True, 4, id="the-person-caps"),
        pytest.param(8, 3, 5, True, 3, id="the-cpus-cap"),
        pytest.param(8, 8, 2, True, 3, id="the-runs-cap-control-included"),
        pytest.param(4, 8, 5, False, 1, id="no-control-no-batch"),
        pytest.param(4, 8, 1, True, 1, id="one-proving-run-goes-alone"),
        pytest.param(4, 8, 0, True, 1, id="nothing-to-prove"),
        pytest.param(1, 8, 5, True, 1, id="parallel-one"),
        pytest.param(4, 1, 5, True, 1, id="one-cpu"),
        pytest.param(4, 0, 5, True, 1, id="no-cpu-told"),
    ],
)
def test_the_workers_of_a_batch(
    parallel: int, cpus: int, proving: int, control: bool, workers: int
) -> None:
    assert workers_for(parallel, cpus, proving, control=control) == workers


# --- ended_otherwise and control_held ------------------------------------------------------------


@pytest.mark.parametrize(
    ("one", "other", "otherwise"),
    [
        pytest.param({"A": "entonces"}, {"A": "entonces"}, False, id="alike"),
        pytest.param({"A": "entonces"}, {"A": "no_aserta"}, True, id="another-class"),
        pytest.param({"A": "pasa"}, {"A": "pasa", "B": "pasa"}, True, id="one-reported-more"),
        pytest.param({"A": "pasa", "B": "sin_resultado"}, {"A": "pasa"}, False, id="no-result"),
        pytest.param(
            {"A": "sin_resultado"}, {"A": "sin_resultado"}, False, id="no-result-on-both-sides"
        ),
        pytest.param(None, None, False, id="both-told-nothing"),
        pytest.param(None, {"A": "pasa"}, True, id="only-the-second-told"),
        pytest.param({"A": "pasa"}, None, True, id="only-the-first-told"),
        pytest.param({}, {}, False, id="both-empty"),
    ],
)
def test_two_runs_end_otherwise(
    one: Endings | None, other: Endings | None, otherwise: bool
) -> None:
    assert ended_otherwise(one, other) is otherwise


@pytest.mark.parametrize(
    ("got", "held"),
    [
        pytest.param({"A": "pasa", "B": "pasa"}, True, id="as-expected"),
        pytest.param({"A": "pasa", "B": "entonces"}, False, id="one-caught"),
        pytest.param({"A": "pasa"}, False, id="one-missing"),
        pytest.param(None, False, id="told-nothing"),
    ],
)
def test_a_control_holds_when_each_test_ends_as_expected(got: Endings | None, held: bool) -> None:
    assert control_held({"A": "pasa", "B": "pasa"}, got) is held


# --- suspects ------------------------------------------------------------------------------------


def test_the_suspect_endings() -> None:
    assert frozenset({"no_aserta", "otro_paso", "sin_resultado"}) == SUSPECT_ENDINGS


@pytest.mark.parametrize(
    ("run", "suspect"),
    [
        pytest.param(BatchRun({"A": "entonces", "B": "pasa"}), False, id="caught-and-passed"),
        pytest.param(BatchRun(None), True, id="told-nothing"),
        pytest.param(BatchRun({"A": "entonces", "B": "no_aserta"}), True, id="no-assertion"),
        pytest.param(BatchRun({"A": "otro_paso"}), True, id="another-step"),
        pytest.param(BatchRun({"A": "sin_resultado"}), True, id="no-result"),
        pytest.param(BatchRun({"A": "sin_implementar"}), False, id="stub-kept-is-no-suspect"),
        pytest.param(BatchRun({"A": "sin_definir"}), False, id="undefined-is-no-suspect"),
        pytest.param(BatchRun({"A": "pasa"}, expected={"A": "pasa"}), False, id="control-held"),
        pytest.param(
            BatchRun({"A": "entonces"}, expected={"A": "pasa"}), True, id="control-not-held"
        ),
        pytest.param(
            BatchRun({"A": "entonces"}, expected={"A": "pasa"}, alone=True),
            False,
            id="control-with-a-reference-alone",
        ),
        pytest.param(BatchRun(None, alone=True), False, id="alone-never-repeats"),
    ],
)
def test_which_runs_of_a_batch_are_suspect(run: BatchRun, suspect: bool) -> None:
    assert suspects([BatchRun({"Z": "pasa"}), run]) == ((1,) if suspect else ())


def test_suspects_keep_their_order() -> None:
    runs = [BatchRun(None), BatchRun({"A": "pasa"}), BatchRun({"A": "no_aserta"})]

    assert suspects(runs) == (0, 2)


# --- interfered ----------------------------------------------------------------------------------


def test_a_suspect_that_ends_alike_alone_is_no_interference() -> None:
    runs = [BatchRun({"A": "pasa"}), BatchRun({"A": "no_aserta"})]

    assert not interfered(runs, {1: {"A": "no_aserta"}})


def test_a_suspect_that_ends_otherwise_alone_is_interference() -> None:
    runs = [BatchRun({"A": "pasa"}), BatchRun({"A": "no_aserta"})]

    assert interfered(runs, {1: {"A": "entonces"}})


def test_a_run_that_told_nothing_and_tells_alone_is_interference() -> None:
    runs = [BatchRun({"A": "pasa"}), BatchRun(None)]

    assert interfered(runs, {1: {"A": "pasa"}})


def test_a_run_that_tells_nothing_alone_either_is_no_interference() -> None:
    runs = [BatchRun({"A": "pasa"}), BatchRun(None)]

    assert not interfered(runs, {1: None})


def test_a_control_whose_reference_ran_alone_is_compared_with_it() -> None:
    held = [BatchRun({"A": "entonces"}, expected={"A": "entonces"}, alone=True)]
    broke = [BatchRun({"A": "no_aserta"}, expected={"A": "entonces"}, alone=True)]

    assert not interfered(held, {})
    assert interfered(broke, {})


def test_an_expectation_not_alone_is_judged_by_its_repetition() -> None:
    # The interface's control isn't held, but alone it ends the same: the test's, not the batch's.
    runs = [BatchRun({"A": "entonces"}, expected={"A": "pasa"})]

    assert not interfered(runs, {0: {"A": "entonces"}})


def test_nothing_repeated_and_no_reference_is_no_interference() -> None:
    assert not interfered([BatchRun({"A": "no_aserta"}), BatchRun(None)], {})


# --- parallel_problem ----------------------------------------------------------------------------

_DB = Service("db", "start-db", "ready-db", ports=("db",))
_CACHE = Service("cache", "start-cache", "ready-cache")


@pytest.mark.parametrize(
    ("parallel", "needs", "problem"),
    [
        pytest.param(1, ("cache",), False, id="serial-shares-nothing"),
        pytest.param(4, (), False, id="no-needs"),
        pytest.param(4, ("db",), False, id="with-ports"),
        pytest.param(4, ("cache",), True, id="without-ports"),
        pytest.param(2, ("db", "cache"), True, id="one-without-ports"),
        pytest.param(4, ("unknown",), False, id="undeclared-is-another-problem"),
    ],
)
def test_a_service_without_ports_refuses_parallel(
    parallel: int, needs: tuple[str, ...], problem: bool
) -> None:
    found = parallel_problem(parallel, needs, [_DB, _CACHE])

    assert (found is not None) is problem


def test_the_problem_names_the_services_and_the_number() -> None:
    found = parallel_problem(3, ("db", "cache"), [_DB, _CACHE])

    assert found == (
        "acceptance.parallel es 3 y la aceptación necesita cache, sin `ports`: dos ejecuciones a "
        "la vez usarían el mismo puerto. Declara sus puertos o deja acceptance.parallel en 1."
    )


def test_the_problem_names_every_service_without_ports() -> None:
    queue = Service("queue", "start-queue", "ready-queue")

    found = parallel_problem(2, ("cache", "db", "queue"), [_DB, _CACHE, queue])

    assert found is not None
    assert "necesita cache, queue, sin `ports`" in found
