"""Run the impostors' runs of a batch side by side, and give them back as serial would (0.38.2).

`run_batch` runs tasks that each do only their own run (clone, prepare, run, read its report) and
give their result back: none touches the use case's state, the journal or the run's snapshot,
which only the main thread writes once the batch is read (invariant 7). With one worker it runs
them in line, one after the other, in the calling thread and without creating any, stopping
after the first that stops the phase: the code of the red check before `acceptance.parallel`.

With more, the tasks go to a pool. Once a task stops the phase, no task after it starts; those
already running finish, since what they did to the run's state must be seen whole. Any exception,
in a task or in the calling thread (Ctrl-C), keeps every task not started from starting and sets
the event every task was given, so that the commands under way are abandoned and their process
groups killed (D7); it is raised once every task has ended, the first in task order when a task
raised it. A task that was only abandoned (`AbandonedError`) is never that cause.

`RedBatches` is the only source of how many runs go at once: one per invocation, shared by the red
check and the probe at the end. An interference it is told of turns the batches off for the rest
of the invocation, and nothing turns them on again (D2, C1).
"""

import threading
from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_EXCEPTION, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field

from lictor.domain.errors import AbandonedError
from lictor.domain.red_batches import Ordered, batch_order, cut_at_stop, workers_for


class RedBatches:
    """What the person wrote in `acceptance.parallel`, the CPUs the process may use, and whether
    an interference was seen in this invocation: only the main thread tells it one."""

    def __init__(self, parallel: int = 1, cpus: int = 1) -> None:
        self.parallel = parallel
        self.cpus = cpus
        self._interfered = False

    @property
    def interfered(self) -> bool:
        return self._interfered

    @property
    def own_tmp(self) -> bool:
        """Whether each run of the red's impostors gets a `TMPDIR` of its own: with `parallel`
        above 1 as written, alone or in a batch, after an interference too (D4)."""
        return self.parallel > 1

    def workers(self, proving: int, *, control: bool) -> int:
        """How many runs of a batch go at once: one after an interference (D1, D3, D2)."""
        if self._interfered:
            return 1
        return workers_for(self.parallel, self.cpus, proving, control=control)

    def interference(self) -> None:
        """The runs stepped on each other: the rest of the invocation runs in serial."""
        self._interfered = True


# A task of a batch: given the event that abandons its commands (None in line, where nothing
# runs beside it), it gives back its result.
type Task[R] = Callable[[threading.Event | None], R]


def run_batch[R](tasks: Sequence[Task[R]], workers: int, stops: Callable[[R], bool]) -> Ordered[R]:
    """Run `tasks` with up to `workers` at once, and read their results in task order, cut
    after the first that `stops`."""
    if workers <= 1 or len(tasks) <= 1:
        return _in_line(tasks, stops)
    return _side_by_side(tasks, workers, stops)


def _in_line[R](tasks: Sequence[Task[R]], stops: Callable[[R], bool]) -> Ordered[R]:
    results: list[R] = []
    for task in tasks:
        result = task(None)
        results.append(result)
        if stops(result):
            break
    return Ordered(cut_at_stop(results, stops))


@dataclass
class _Gate:
    """The first task a stop or a failure leaves out: no task from it on starts."""

    tasks: int
    cancel: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)
    first_out: int = 0

    def __post_init__(self) -> None:
        self.first_out = self.tasks

    def opens(self, index: int) -> bool:
        with self.lock:
            return index < self.first_out

    def stop_after(self, index: int) -> None:
        with self.lock:
            self.first_out = min(self.first_out, index + 1)

    def close(self) -> None:
        with self.lock:
            self.first_out = 0
        self.cancel.set()


@dataclass(frozen=True)
class _Skipped:
    """A task the gate kept from starting."""


_SKIPPED = _Skipped()


def _guarded[R](
    gate: _Gate, index: int, task: Task[R], stops: Callable[[R], bool]
) -> Callable[[], R | _Skipped]:
    def run() -> R | _Skipped:
        if not gate.opens(index):
            return _SKIPPED
        try:
            result = task(gate.cancel)
        except BaseException:
            gate.close()
            raise
        if stops(result):
            gate.stop_after(index)
        return result

    return run


def _side_by_side[R](
    tasks: Sequence[Task[R]], workers: int, stops: Callable[[R], bool]
) -> Ordered[R]:
    gate = _Gate(len(tasks))
    pool = ThreadPoolExecutor(max_workers=min(workers, len(tasks)), thread_name_prefix="lote")
    futures: dict[Future[R | _Skipped], int] = {}
    try:
        for index, task in enumerate(tasks):
            guarded = _guarded(gate, index, task, stops)
            futures[pool.submit(guarded)] = index
        arrived = _collect(futures)
    except BaseException as exc:
        gate.close()
        wait(futures)
        failed = _first_failure(futures)
        if failed is None or failed is exc or not isinstance(exc, Exception):
            raise
        raise failed from exc
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    return batch_order(arrived, stops)


def _collect[R](futures: dict[Future[R | _Skipped], int]) -> list[tuple[int, R]]:
    """Each task's result that ran; a task's exception is raised as soon as it is known."""
    arrived: list[tuple[int, R]] = []
    pending = set(futures)
    while pending:
        done, pending = wait(pending, return_when=FIRST_EXCEPTION)
        for future in sorted(done, key=futures.__getitem__):
            result = future.result()
            if not isinstance(result, _Skipped):
                arrived.append((futures[future], result))
    return arrived


def _first_failure[R](futures: dict[Future[R | _Skipped], int]) -> BaseException | None:
    """The exception of the first task, in task order, that raised one."""
    for future in sorted(futures, key=futures.__getitem__):
        failure = None if future.cancelled() else future.exception()
        if failure is not None and not isinstance(failure, AbandonedError):
            return failure
    return None
