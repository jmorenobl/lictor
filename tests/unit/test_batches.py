"""`run_batch`: in line with one worker, side by side with more, read as serial would (0.38.2)."""

import threading
from collections.abc import Callable

import pytest

from lictor.application import batches
from lictor.application.batches import Task, run_batch
from lictor.domain.errors import AbandonedError
from lictor.domain.red_batches import Ordered

_WAIT_S = 5.0


def _stops(result: str) -> bool:
    return result.startswith("stop")


def _value(value: str, ran: list[str] | None = None) -> Task[str]:
    def task(cancel: threading.Event | None) -> str:
        if ran is not None:
            ran.append(value)
        return value

    return task


def test_one_worker_runs_in_line_without_threads() -> None:
    threads: list[int] = []
    before = threading.active_count()

    def task(cancel: threading.Event | None) -> str:
        threads.append(threading.get_ident())
        assert cancel is None
        assert threading.active_count() == before
        return "a"

    assert run_batch([task, task, task], 1, _stops) == Ordered(("a", "a", "a"))
    assert threads == [threading.get_ident()] * 3


def test_one_worker_stops_after_the_first_that_stops() -> None:
    ran: list[str] = []

    result = run_batch([_value("a", ran), _value("stop-b", ran), _value("c", ran)], 1, _stops)

    assert result == Ordered(("a", "stop-b"))
    assert ran == ["a", "stop-b"]


def test_a_single_task_runs_in_line_whatever_the_workers() -> None:
    threads: list[int] = []

    def task(cancel: threading.Event | None) -> str:
        threads.append(threading.get_ident())
        return "a"

    assert run_batch([task], 4, _stops) == Ordered(("a",))
    assert threads == [threading.get_ident()]


def test_many_workers_run_beside_the_calling_thread() -> None:
    threads: set[int] = set()
    lock = threading.Lock()

    def task(cancel: threading.Event | None) -> str:
        assert cancel is not None
        with lock:
            threads.add(threading.get_ident())
        return "a"

    run_batch([task] * 4, 4, _stops)

    assert threads
    assert threading.get_ident() not in threads


def _in_reverse(count: int) -> list[Task[str]]:
    """Tasks that end last to first: each waits for the one after it."""
    done = [threading.Event() for _ in range(count)]

    def make(index: int) -> Task[str]:
        def task(cancel: threading.Event | None) -> str:
            if index + 1 < count:
                assert done[index + 1].wait(_WAIT_S)
            done[index].set()
            return f"r{index}"

        return task

    return [make(index) for index in range(count)]


def test_results_come_back_in_task_order_though_they_end_in_reverse() -> None:
    assert run_batch(_in_reverse(4), 4, _stops) == Ordered(("r0", "r1", "r2", "r3"))


def test_a_stop_cuts_the_batch_and_what_ran_past_it_is_discarded() -> None:
    started = threading.Event()

    def stop(cancel: threading.Event | None) -> str:
        assert started.wait(_WAIT_S)
        return "stop-0"

    def later(cancel: threading.Event | None) -> str:
        started.set()
        return "late"

    assert run_batch([stop, later], 2, _stops) == Ordered(("stop-0",), 1)


def test_after_a_stop_the_tasks_not_started_never_run(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []
    release = threading.Event()
    stop_after = batches._Gate.stop_after

    def cut(gate: batches._Gate, index: int) -> None:
        stop_after(gate, index)
        release.set()

    # The blocker lets its worker go only once the stop's cut is in.
    monkeypatch.setattr(batches._Gate, "stop_after", cut)

    def stop(cancel: threading.Event | None) -> str:
        return "stop-0"

    def blocker(cancel: threading.Event | None) -> str:
        assert release.wait(_WAIT_S)
        return "b"

    def waiting(value: str) -> Task[str]:
        def task(cancel: threading.Event | None) -> str:
            ran.append(value)
            return value

        return task

    # Two workers: the blocker and the stop take them; the rest wait in the queue.
    tasks: list[Task[str]] = [blocker, stop, waiting("c"), waiting("d")]

    result = run_batch(tasks, 2, _stops)

    assert result.read == ("b", "stop-0")
    assert ran == []


class _BoomError(Exception):
    pass


def test_an_exception_in_a_task_sets_cancel_for_those_running_and_comes_out() -> None:
    running = threading.Event()
    saw_cancel: list[bool] = []

    def long(cancel: threading.Event | None) -> str:
        running.set()
        assert cancel is not None
        saw_cancel.append(cancel.wait(_WAIT_S))
        return "abandoned"

    def boom(cancel: threading.Event | None) -> str:
        assert running.wait(_WAIT_S)
        raise _BoomError("una")

    with pytest.raises(_BoomError, match="una"):
        run_batch([long, boom], 2, _stops)

    assert saw_cancel == [True]


def test_the_first_exception_in_task_order_comes_out() -> None:
    second_raised = threading.Event()

    def first(cancel: threading.Event | None) -> str:
        assert second_raised.wait(_WAIT_S)
        raise _BoomError("primera")

    def second(cancel: threading.Event | None) -> str:
        second_raised.set()
        raise _BoomError("segunda")

    with pytest.raises(_BoomError, match="primera"):
        run_batch([first, second], 2, _stops)


def test_a_run_abandoned_for_another_failure_is_never_its_cause() -> None:
    """The first task, cut by the cancel the second's failure set, leaves by `AbandonedError`:
    what comes out is the failure that cancelled it, though it comes later in task order."""

    def cut(cancel: threading.Event | None) -> str:
        assert cancel is not None
        assert cancel.wait(_WAIT_S)
        raise AbandonedError("abandonada")

    def boom(cancel: threading.Event | None) -> str:
        raise _BoomError("la causa")

    with pytest.raises(_BoomError, match="la causa"):
        run_batch([cut, boom], 2, _stops)


def test_after_an_exception_the_tasks_not_started_never_run() -> None:
    ran: list[str] = []
    second_started = threading.Event()

    def boom(cancel: threading.Event | None) -> str:
        assert second_started.wait(_WAIT_S)
        raise _BoomError("una")

    def later(value: str) -> Task[str]:
        def task(cancel: threading.Event | None) -> str:
            second_started.set()
            assert cancel is not None
            assert cancel.wait(_WAIT_S)
            ran.append(value)
            return value

        return task

    with pytest.raises(_BoomError):
        run_batch([boom, *(later(f"l{i}") for i in range(1, 7))], 2, _stops)

    # The second worker took the first of the queue before the failure; the rest never start.
    assert ran == ["l1"]


def test_an_interrupt_in_the_calling_thread_cancels_and_is_raised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saw_cancel: list[bool] = []
    started = threading.Semaphore(0)

    def long(cancel: threading.Event | None) -> str:
        started.release()
        assert cancel is not None
        saw_cancel.append(cancel.wait(_WAIT_S))
        return "abandoned"

    def interrupted(*args: object, **kwargs: object) -> list[tuple[int, str]]:
        assert started.acquire(timeout=_WAIT_S)
        assert started.acquire(timeout=_WAIT_S)
        raise KeyboardInterrupt

    collect: Callable[..., object] = interrupted
    monkeypatch.setattr(batches, "_collect", collect)

    with pytest.raises(KeyboardInterrupt):
        run_batch([long, long], 2, _stops)

    assert saw_cancel == [True, True]
