"""How a batch of the impostors' runs is read so that its verdict is the serial one (0.38.2)."""

import pytest

from lictor.domain.errors import InternalLictorError
from lictor.domain.red_batches import (
    SOCKET_PATH_LIMIT,
    SUSPECT_ENDINGS,
    BatchRun,
    Endings,
    Ordered,
    PhaseBatch,
    batch_order,
    batch_record,
    control_held,
    cut_at_stop,
    ended_otherwise,
    interfered,
    parallel_detail,
    parallel_problem,
    stops_phase,
    suspects,
    tmpdir_warning,
    with_control,
    with_repeats,
    workers_for,
)
from lictor.domain.services import ExternalService, Service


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


# --- the control: first, and never a cut (C4) ----------------------------------------------------


def test_the_control_goes_first_in_its_batch() -> None:
    assert with_control("control", ["a", "b"]) == ("control", "a", "b")
    assert with_control("control", []) == ("control",)


@pytest.mark.parametrize(
    ("index", "stops", "cuts"),
    [
        pytest.param(0, True, False, id="a-control-never-cuts"),
        pytest.param(2, True, False, id="nor-a-second-control"),
        pytest.param(1, True, True, id="a-run-that-stops-cuts"),
        pytest.param(1, False, False, id="a-run-that-doesnt-stop"),
        pytest.param(0, False, False, id="a-control-that-doesnt-stop"),
    ],
)
def test_only_a_run_that_proves_stops_the_phase(index: int, stops: bool, cuts: bool) -> None:
    assert stops_phase(index, {0, 2}, stops) is cuts


def test_a_stop_before_the_control_would_leave_it_unread() -> None:
    """Why the control goes first: a batch reads only up to its first stop."""
    batch = with_control("control", ["stop-a", "b"])

    assert "control" in batch_order(enumerate(batch), _stops).read


# --- batch_record --------------------------------------------------------------------------------


def test_without_a_batch_nothing_is_recorded() -> None:
    assert batch_record([]) == {}


def test_a_batch_is_recorded_by_its_phase() -> None:
    batch = PhaseBatch("stubs", 4, control=1, repeated=2, discarded=1, wall_ms=900)

    assert batch_record([batch]) == {
        "stubs": {
            "workers": 4,
            "control": 1,
            "repeated": 2,
            "discarded": 1,
            "wall_ms": 900,
            "interfered": False,
        }
    }


def test_two_batches_of_a_phase_add_up() -> None:
    batches = [
        PhaseBatch("gherkin", 3, repeated=1, wall_ms=100),
        PhaseBatch("gherkin", 4, control=1, discarded=2, interfered=True, wall_ms=50),
        PhaseBatch("interface", 2, service_down="db"),
    ]

    record = batch_record(batches)

    assert record["gherkin"] == {
        "workers": 4,
        "control": 1,
        "repeated": 1,
        "discarded": 2,
        "wall_ms": 150,
        "interfered": True,
    }
    assert record["interface"]["service_down"] == "db"
    assert record["interface"]["interfered"] is False


def test_the_most_workers_of_a_phase_stay_whatever_their_order() -> None:
    batches = [PhaseBatch("stubs", 4), PhaseBatch("stubs", 3, service_down="db")]

    assert batch_record(batches)["stubs"]["workers"] == 4
    assert batch_record(batches)["stubs"]["service_down"] == "db"
    assert "service_down" not in batch_record(batches[:1])["stubs"]


def test_an_interference_once_stays_in_the_phase() -> None:
    batches = [PhaseBatch("stubs", 2, interfered=True), PhaseBatch("stubs", 2)]

    assert batch_record(batches)["stubs"]["interfered"] is True


# --- what doctor tells ---------------------------------------------------------------------------


def test_the_detail_says_the_claim_and_the_runs_at_once_bounded_by_the_cpus() -> None:
    assert parallel_detail(8, 3, 0, (35, 4)) == (
        "acceptance.parallel 8: afirmas que los tests de aceptación no comparten nada fuera de "
        "su clon y su TMPDIR; hasta 3 ejecuciones de los impostores a la vez (3 CPU para este "
        "proceso); el TMPDIR de cada una mide 35 caracteres (el de Lictor, 4)"
    )
    assert "hasta 2 ejecuciones" in parallel_detail(2, 8, 0, (1, 1))
    assert "hasta 1 ejecuciones" in parallel_detail(4, 0, 0, (1, 1))


def test_the_detail_counts_one_of_each_service_per_run_at_once() -> None:
    assert "(3 CPU para este proceso); hasta 6 servicios vivos a la vez; el TMPDIR" in (
        parallel_detail(4, 3, 2, (1, 1))
    )
    assert "servicios" not in parallel_detail(4, 3, 0, (1, 1))


@pytest.mark.parametrize(
    "own",
    [35, 39, 48, SOCKET_PATH_LIMIT // 2],
    ids=["linux-tmp", "linux-var-tmp", "linux-home", "half-the-limit"],
)
def test_an_own_tmpdir_that_leaves_half_a_sockets_path_has_no_warning(own: int) -> None:
    assert tmpdir_warning(own) is None


def test_an_own_tmpdir_past_half_a_sockets_path_is_told() -> None:
    """macOS without a usable `/tmp`: its temporary directory is 49 characters already."""
    assert tmpdir_warning(80) == (
        "El TMPDIR propio de cada ejecución de los impostores mide 80 caracteres: deja menos de "
        "la mitad de los 104 que admite la ruta de un socket a lo que un test construya en él. "
        "Apunta TMPDIR a un directorio más corto o deja acceptance.parallel en 1."
    )
    assert tmpdir_warning(SOCKET_PATH_LIMIT // 2 + 1) is not None


def test_a_service_from_outside_has_no_port_to_pick() -> None:
    outside, portless = ExternalService("app", "listo"), Service("db", "serve", "listo")

    assert parallel_problem(2, ["app"], [outside]) is None
    assert "db" in (parallel_problem(2, ["app", "db"], [outside, portless]) or "")
