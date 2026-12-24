"""The impostors' runs side by side, read as if they had run one after another (0.38.2).

With `acceptance.parallel`, the person's word that the acceptance's runs share nothing outside
their clone, the red check may run some of its impostors' runs at once, in a batch. Nothing here
decides a proof: the proofs are built from the same results as in serial. What is decided here is
how a batch is read so that its verdict is the serial one, and when a batch can't be trusted:

- `batch_order` reads the results in the order the tasks would have run in serial, whatever order
  they arrived in, and cuts after the first that stops the phase (a stub kept by a constant): what
  ran after it is discarded, as serial would never have run it.
- A phase only goes in a batch with a run inside whose end is known beforehand: its control
  (`workers_for`, D1). A batch with fewer than two runs that prove gains nothing, and runs alone.
  The control goes first and never stops the phase (`with_control`, `stops_phase`, C4).
- `suspects` are the runs worth running again alone: those that told nothing, those with a judged
  test that ended neither passing nor by an assertion of the driver in a Then, and a control that
  didn't end as expected. `interfered` says whether one of them ended otherwise alone: then the
  runs step on each other, the whole batch is worth nothing, and the rest of the invocation runs
  in serial (D2).
- `parallel_problem` refuses a declaration where two runs would share a port (D11).

Each run is told here by its endings: the class of `caught` of each test it judged, or None for a
run that told nothing.
"""

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from lictor.domain.errors import InternalLictorError
from lictor.domain.services import Declared, started
from lictor.domain.stub_proof import Caught

# How each test a run judged ended, by its ID; None for a run that told nothing.
Endings = Mapping[str, Caught]

# The endings that say nothing of a constant: a step that failed without the driver's assertion,
# the driver's assertion outside a Then, or no result. Stepping on another run looks like this.
SUSPECT_ENDINGS: Final[frozenset[Caught]] = frozenset({"no_aserta", "otro_paso", "sin_resultado"})
_NO_RESULT: Final[Caught] = "sin_resultado"
# A batch with fewer runs that prove than this gains nothing: they go alone, in serial.
MIN_PROVING: Final = 2


@dataclass(frozen=True)
class PhaseBatch:
    """What one batch of a phase of the red check did, besides the runs serial would have made:
    how many went at once, the control it added, the runs repeated alone, those that ran past its
    cut, whether the runs stepped on each other, and how long it took on the clock."""

    phase: str
    workers: int
    control: int = 0
    repeated: int = 0
    discarded: int = 0
    interfered: bool = False
    wall_ms: int = 0
    # The service that didn't start in a run that told nothing, if any (P1): told apart from the
    # person's tests stepping on each other.
    service_down: str | None = None


def batch_record(batches: Sequence[PhaseBatch]) -> dict[str, dict[str, object]]:
    """The batches of a red check by phase, as `driver.measured` keeps them beside each phase's
    runs: the most workers, the sums, and whether any interfered. Nothing without a batch."""
    phases = dict.fromkeys(batch.phase for batch in batches)
    return {phase: _phase_entry([b for b in batches if b.phase == phase]) for phase in phases}


def _phase_entry(mine: Sequence[PhaseBatch]) -> dict[str, object]:
    """The batches of one phase as one: the most workers, the sums, any interference, and the
    last service that didn't start."""
    entry: dict[str, object] = {"workers": max(batch.workers for batch in mine)}
    for name in _SUMMED:
        entry[name] = sum(getattr(batch, name) for batch in mine)
    entry["interfered"] = any(batch.interfered for batch in mine)
    down = [batch.service_down for batch in mine if batch.service_down is not None]
    if down:
        entry["service_down"] = down[-1]
    return entry


_SUMMED = ("control", "repeated", "discarded", "wall_ms")


@dataclass(frozen=True)
class Ordered[T]:
    """A batch's results as serial would have read them, and how many ran past its cut."""

    read: tuple[T, ...]
    discarded: int = 0


def cut_at_stop[T](results: Sequence[T], stops: Callable[[T], bool]) -> tuple[T, ...]:
    """The results up to and including the first that stops the phase: what serial reads."""
    read: list[T] = []
    for result in results:
        read.append(result)
        if stops(result):
            break
    return tuple(read)


def batch_order[T](arrived: Iterable[tuple[int, T]], stops: Callable[[T], bool]) -> Ordered[T]:
    """The results of a batch, given as `(task index, result)` in the order they arrived, in task
    order and cut after the first that stops.

    Every task up to the cut must have a result: only those after a stop may be left unrun.
    """
    by_index = dict(arrived)
    ordered: list[T] = []
    while len(ordered) in by_index:
        ordered.append(by_index[len(ordered)])
    read = cut_at_stop(ordered, stops)
    stopped = bool(read) and stops(read[-1])
    if not stopped and len(read) < len(by_index):
        raise InternalLictorError(f"Al lote le falta la tarea {len(read)} antes de su corte")
    return Ordered(read, len(by_index) - len(read))


def with_control[T](control: T, runs: Sequence[T]) -> tuple[T, ...]:
    """A batch with its control first (C4): no stop of a run before it can leave it unrun, so a
    batch is never read without its control."""
    return (control, *runs)


def stops_phase(index: int, controls: Collection[int], stops: bool) -> bool:
    """Whether the run at `index` stops its phase: never a control, which is only compared. A
    control that doesn't end as expected is an interference, not a cut (C4)."""
    return stops and index not in controls


def with_repeats[T](
    read: Sequence[T], alone: Mapping[int, T], stops: Callable[[T], bool]
) -> tuple[T, ...]:
    """The results of a batch with each repeated run's own in its place, cut again: a run that
    told nothing in the batch may stop the phase alone, earlier than the batch's cut."""
    return cut_at_stop([alone.get(index, result) for index, result in enumerate(read)], stops)


def workers_for(parallel: int, cpus: int, proving: int, *, control: bool) -> int:
    """How many runs of a batch go at once: one (serial) without a control in it or with fewer
    than two runs that prove; otherwise no more than the person allows, the CPUs the process may
    use, or the runs there are, its control among them (D1, D3)."""
    if not control or proving < MIN_PROVING:
        return 1
    return max(1, min(parallel, cpus, proving + 1))


def _ending(endings: Endings, sid: str) -> Caught:
    return endings.get(sid, _NO_RESULT)


def ended_otherwise(one: Endings | None, other: Endings | None) -> bool:
    """Whether two runs of the same tests ended otherwise: one told something and the other
    didn't, or some test ended with another class (a test only one reported has no result in the
    other). Two runs that told nothing, or a test without result in both, end alike."""
    if one is None or other is None:
        return (one is None) != (other is None)
    return any(_ending(one, sid) != _ending(other, sid) for sid in {*one, *other})


def control_held(expected: Endings, got: Endings | None) -> bool:
    """Whether a batch's control ended as it was known to end: each test as `expected` says."""
    return got is not None and not ended_otherwise(expected, got)


@dataclass(frozen=True)
class BatchRun:
    """One run of a batch, by its endings: what is expected of it if it is the control, and
    whether that expectation is itself a run alone (the constants' control: nothing to repeat)."""

    endings: Endings | None
    expected: Endings | None = None
    alone: bool = False


def _suspect(run: BatchRun) -> bool:
    if run.endings is None:
        return True
    if run.expected is not None and not control_held(run.expected, run.endings):
        return True
    return any(ending in SUSPECT_ENDINGS for ending in run.endings.values())


def suspects(runs: Sequence[BatchRun]) -> tuple[int, ...]:
    """The indices of the runs to run again alone, in serial: a control whose reference already
    ran alone is compared with it instead (`interfered`)."""
    return tuple(index for index, run in enumerate(runs) if not run.alone and _suspect(run))


def interfered(runs: Sequence[BatchRun], alone: Mapping[int, Endings | None]) -> bool:
    """Whether the batch's runs stepped on each other: a suspect ended otherwise alone than in the
    batch, or a control with a reference alone didn't end as it did."""
    references = [run for run in runs if run.alone and run.expected is not None]
    if any(ended_otherwise(run.endings, run.expected) for run in references):
        return True
    return any(ended_otherwise(runs[index].endings, again) for index, again in alone.items())


# The shortest limit of a Unix socket's path, macOS's (Linux's is 108): the path a test builds
# most often under its `TMPDIR`, and the one D5 keeps the own `TMPDIR` short for.
SOCKET_PATH_LIMIT = 104


def parallel_detail(parallel: int, cpus: int, services: int, tmpdir: tuple[int, int]) -> str:
    """What `doctor` tells of `acceptance.parallel`: what the person states by it, how many runs
    go at once at most (no more than the CPUs the process may use), the services the acceptance
    needs alive at once, one of each per run, and how long a run's own `TMPDIR` is beside the
    temporary directory Lictor sees."""
    at_once = max(1, min(parallel, cpus))
    own, serial = tmpdir
    text = (
        f"acceptance.parallel {parallel}: afirmas que los tests de aceptación no comparten nada "
        f"fuera de su clon y su TMPDIR; hasta {at_once} ejecuciones de los impostores a la vez "
        f"({cpus} CPU para este proceso)"
    )
    if services:
        text += f"; hasta {services * at_once} servicios vivos a la vez"
    return text + f"; el TMPDIR de cada una mide {own} caracteres (el de Lictor, {serial})"


def tmpdir_warning(own: int) -> str | None:
    """Why a run's own `TMPDIR` may change what a test does: it leaves less than half of a
    socket's path limit for what a test adds to it. Shortening `TMPDIR` shortens it."""
    if own <= SOCKET_PATH_LIMIT // 2:
        return None
    return (
        f"El TMPDIR propio de cada ejecución de los impostores mide {own} caracteres: deja menos "
        f"de la mitad de los {SOCKET_PATH_LIMIT} que admite la ruta de un socket a lo que un test "
        "construya en él. Apunta TMPDIR a un directorio más corto o deja acceptance.parallel en 1."
    )


def parallel_problem(
    parallel: int, needs: Sequence[str], services: Sequence[Declared]
) -> str | None:
    """Why `acceptance.parallel` can't be what it is: the acceptance needs a service without
    `ports`, whose script picks its own port, and two runs at once would share it. One Lictor
    doesn't start has no port to pick: the runs share it, and `doctor` says so."""
    if parallel <= 1:
        return None
    by_id = {service.id: service for service in started(services)}
    portless = [name for name in needs if name in by_id and not by_id[name].ports]
    if not portless:
        return None
    names = ", ".join(portless)
    return (
        f"acceptance.parallel es {parallel} y la aceptación necesita {names}, sin `ports`: dos "
        "ejecuciones a la vez usarían el mismo puerto. Declara sus puertos o deja "
        "acceptance.parallel en 1."
    )
