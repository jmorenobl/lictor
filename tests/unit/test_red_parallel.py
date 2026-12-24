"""The impostors' runs side by side (0.38.2, `acceptance.parallel`): the red check gives what serial
gives, whatever ran beside each run. The cases are those of `test_check_red`, run once with one
run at a time and once with four, and compared whole but for the clock."""

import dataclasses
import json
import re
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, override
from unittest.mock import MagicMock

import pytest

from lictor.adapters.runner.fake import FakeRunner, FakeServiceHost
from lictor.application.batches import RedBatches
from lictor.application.ports import CommandRunner
from lictor.application.usecases.check_red import CheckRed, CheckRedRequest, CheckRedResult
from lictor.application.verification_env import ServiceHosting
from lictor.domain.errors import AbandonedError
from lictor.domain.model import CommandOutput
from lictor.domain.rules import Impostors, StubConstant
from lictor.domain.services import Service
from tests.unit.test_check_red import (
    _IFACE_CAUGHT,
    _IFACE_RED,
    _NONE,
    _PATTERN,
    _RED,
    _TRUE,
    _case_xml,
    _gherkin_check,
    _gherkin_xml,
    _given_check,
    _given_reports,
    _given_xml,
    _iface_xml,
    _impostor_check,
    _interface_check,
    _proved_reports,
    _suite,
)

# Four constants: after the first, which runs alone with its witness, three prove in one batch.
_FALSE = StubConstant(r"\1return False", "False")
_ZERO = StubConstant(r"\1return 0", "0")
_FOUR = Impostors(_PATTERN, (_NONE, _TRUE, _FALSE, _ZERO))
_IVA_2 = "test_iva_002"
_MISSES = _suite(_case_xml("test_iva_001"), _case_xml("test_iva_002"))
# What a measure of the clock says, and what only a batch says: the rest must be equal. The
# evidence's hash covers logs that name the project's path; `_evidence` compares them without it.
_CLOCK = frozenset(
    {"duration_ms", "wall_ms", "red_ms", "workers", "control", "repeated", "discarded"}
    | {"interfered", "service_down", "hash"}
)
_PORTED = Service("db", "serve {port.p}", "listo {port.p}", ports=("p",))


class _SideBySide(FakeRunner):
    """The runner of a case, one call at a time, telling which thread ran each call, with which
    `TMPDIR` and which cancel; `swap` may change what a call of a worker thread reports."""

    def __init__(self, inner: CommandRunner) -> None:
        super().__init__()
        self.inner = inner
        self.lock = threading.Lock()
        self.threads: list[str] = []
        self.tmpdirs: list[str | None] = []
        self.envs: list[dict[str, str]] = []
        self.readies: list[dict[str, str]] = []
        self.cwds: list[Path] = []
        # The cancel each worker thread's call got: the acceptance's, and each `ready`'s.
        self.cancels: list[threading.Event | None] = []
        self.ready_cancels: list[threading.Event | None] = []
        self.swap: Callable[[dict[str, str]], CommandOutput | None] | None = None

    @override
    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: Any = None,
        stdin: str | None = None,
        *,
        cancel: threading.Event | None = None,
    ) -> CommandOutput:
        worker = threading.current_thread() is not _MAIN
        if cmd[0] == "listo":  # the service's `ready`
            with self.lock:
                self.readies.append(dict(env or {}))
                if worker:
                    self.ready_cancels.append(cancel)
            return CommandOutput(0, "", "")
        told = dict(env or {})
        with self.lock:
            if worker:
                self.cancels.append(cancel)
            self.threads.append(threading.current_thread().name)
            self.tmpdirs.append(told.get("TMPDIR"))
            self.envs.append(told)
            self.cwds.append(cwd)
        if self.swap is not None and worker:
            swapped = self.swap({**told, "out": cmd[-1], "cwd": str(cwd)})
            if swapped is not None:
                return swapped
        with self.lock:
            return self.inner.run(cmd, cwd, timeout_s, env)


_MAIN = threading.main_thread()


def _plain(value: object) -> object:
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items() if k not in _CLOCK}
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return value


def _outcome(result: CheckRedResult, event_log: MagicMock, root: Path) -> str:
    """The result and every event, but for the clock and the project's own path."""
    events = [call.args[0] for call in event_log.append.call_args_list]
    told = {
        "result": _plain(dataclasses.asdict(result)),
        "events": [(e.type, e.scenarioid, _plain(e.data)) for e in events],
    }
    text = json.dumps(told, default=str, sort_keys=True).replace(str(root), "<root>")
    return re.sub(r"id='\d+'", "id", text)  # a mock's repr names its instance


def _evidence(root: Path) -> dict[str, str]:
    """Every file the red check left, by its path, without the project's own path: but for the
    runs a batch adds or sets aside (`-lote`), kept for whoever reads why, which serial lacks."""
    runs = root / ".lictor" / "runs"
    return {
        str(path.relative_to(runs)): path.read_text(encoding="utf-8").replace(str(root), "<root>")
        for path in sorted(runs.rglob("*"))
        if path.is_file() and not any("-lote" in part for part in path.parts)
    }


Build = Callable[[Path], tuple[CheckRed, CheckRedRequest, MagicMock]]


def _interface(reports: dict[str, tuple[str, int]], **overrides: Any) -> Build:
    def build(root: Path) -> tuple[CheckRed, CheckRedRequest, MagicMock]:
        use_case, request, event_log, _, _, _ = _interface_check(root, reports, **overrides)
        return use_case, request, event_log

    return build


def _constants(reports: dict[str, tuple[str, int]], **overrides: Any) -> Build:
    def build(root: Path) -> tuple[CheckRed, CheckRedRequest, MagicMock]:
        use_case, request, event_log, _, _ = _impostor_check(
            root, reports, impostors=_FOUR, **overrides
        )
        return use_case, request, event_log

    return build


def _four(**overrides: tuple[str, int]) -> dict[str, tuple[str, int]]:
    reports = {
        "raise NotImplementedError": (_suite(_RED), 1),
        "return None": (
            _suite(_case_xml("test_iva_001", "assertion"), _case_xml("test_iva_002")),
            1,
        ),
        "return True": (_MISSES, 0),
        "return False": (
            _suite(_case_xml("test_iva_001"), _case_xml("test_iva_002", "assertion")),
            1,
        ),
        "return 0": (_MISSES, 0),
    }
    return {**reports, **overrides}


def _run(
    build: Build, root: Path, parallel: int
) -> tuple[CheckRedResult, str, CheckRed, _SideBySide]:
    root.mkdir()
    use_case, request, event_log = build(root)
    runner = _SideBySide(use_case.environment.runner)
    use_case.environment.runner = runner
    use_case.interface.batches = RedBatches(parallel, 4)
    result = use_case.execute(request)
    return result, _outcome(result, event_log, root), use_case, runner


def _gherkin_values(**overrides: tuple[str, int]) -> Build:
    """The Gherkin's values: a second control (`bis`) and two changes in one batch."""

    def build(root: Path) -> tuple[CheckRed, CheckRedRequest, MagicMock]:
        control = _suite(_iface_xml("test_iva_001", "assertion"), _gherkin_xml(_IVA_2))
        caught = _suite(_gherkin_xml(_IVA_2, "assertion", altered="1"))
        reports = {
            "red": (_IFACE_RED, 1),
            "first": (control, 1),
            "mas": (_IFACE_RED, 1),
            "menos": (_IFACE_RED, 1),
            "bis": (_suite(_gherkin_xml(_IVA_2)), 0),
            "gherkin-mas-0": (caught, 1),
            "gherkin-menos-0": (caught, 1),
            **overrides,
        }
        use_case, request, event_log, _ = _gherkin_check(root, reports)
        return use_case, request, event_log

    return build


def _given_values(root: Path) -> tuple[CheckRed, CheckRedRequest, MagicMock]:
    """The Givens' values, in two groups: each with its second control and its change."""
    reports = {
        **_given_reports(),
        "dado-control": (
            _suite(
                _given_xml("test_iva_001", "1:aa:x1", alterable="0"),
                _given_xml(_IVA_2, "1:bb:y1", alterable="1"),
            ),
            1,
        ),
        "dado-mas-0": (_suite(_given_xml("test_iva_001", "1:aa:x1", "1", alterable="0")), 1),
        "dado-mas-1": (_suite(_given_xml(_IVA_2, "1:bb:y2", "1", alterable="1")), 1),
    }
    use_case, request, event_log, _ = _given_check(root, reports)
    return use_case, request, event_log


_CRASHED = ("", 3)
_CASES: dict[str, Build] = {
    "interface caught": _interface(_proved_reports()),
    "interface not caught": _interface({**_proved_reports(), "menos": (_IFACE_RED, 1)}),
    "interface crashed": _interface({**_proved_reports(), "mas": _CRASHED}),
    "interface no map": _interface(
        {**_proved_reports(), "menos": (_suite(_case_xml("test_otro")), 1)}
    ),
    "constants caught": _constants(_four()),
    "constants not caught": _constants(_four(**{"return False": (_MISSES, 0)})),
    "constants crashed": _constants(_four(**{"return True": _CRASHED})),
    "constants kept a stub": _constants(
        _four(**{"return True": (_suite(_RED), 1), "return 0": (_suite(_RED), 1)})
    ),
    "gherkin values": _gherkin_values(),
    "given values": _given_values,
}


@pytest.mark.parametrize("case", list(_CASES))
def test_four_at_once_give_what_one_at_a_time_gives(tmp_path: Path, case: str) -> None:
    serial, serial_told, _, serial_runner = _run(_CASES[case], tmp_path / "uno", 1)
    side, side_told, use_case, runner = _run(_CASES[case], tmp_path / "cuatro", 4)
    assert any(name != _MAIN.name for name in runner.threads), "some batch ran side by side"

    assert side_told == serial_told
    assert _evidence(tmp_path / "cuatro") == _evidence(tmp_path / "uno")
    assert set(serial_runner.threads) == {_MAIN.name}, "without parallel, no threads"
    assert set(serial_runner.tmpdirs) == {None}, "nor a TMPDIR of its own"
    assert side.ok == serial.ok
    assert use_case.interface.batches.interfered is False


def test_with_four_a_batch_runs_on_threads_each_with_its_own_tmpdir(tmp_path: Path) -> None:
    _, _, use_case, runner = _run(_CASES["interface caught"], tmp_path / "p", 4)

    worker = [i for i, name in enumerate(runner.threads) if name != _MAIN.name]
    assert len(worker) == 3, "the control and both modes, in one batch"
    tmpdirs = [runner.tmpdirs[i] for i in worker]
    assert None not in tmpdirs
    assert len(set(tmpdirs)) == 3
    [fact] = use_case.interface.batch_facts
    assert (fact.workers, fact.control, fact.repeated, fact.interfered) == (3, 0, 0, False)


def test_a_run_that_told_nothing_in_the_batch_runs_again_alone(tmp_path: Path) -> None:
    _, _, use_case, runner = _run(_CASES["interface crashed"], tmp_path / "p", 4)

    [fact] = use_case.interface.batch_facts
    assert fact.repeated == 1
    assert fact.interfered is False
    assert runner.threads[-1] == _MAIN.name, "the repetition runs alone, in the main thread"


def _control_told_otherwise(told: dict[str, str]) -> CommandOutput | None:
    """In a batch, the control reports what the modes do: alone it reports the red."""
    raw = told.get("LICTOR_IMPOSTOR")
    if not raw or json.loads(raw)["mode"] != "control":
        return None
    Path(told["out"]).write_text(_IFACE_CAUGHT, encoding="utf-8")
    return CommandOutput(returncode=1, stdout="", stderr="")


def test_an_interference_falls_back_to_serial_for_the_rest_of_the_invocation(
    tmp_path: Path,
) -> None:
    _, serial_told, _, _ = _run(_CASES["interface caught"], tmp_path / "uno", 1)
    root = tmp_path / "cuatro"
    root.mkdir()
    use_case, request, event_log = _CASES["interface caught"](root)
    runner = _SideBySide(use_case.environment.runner)
    runner.swap = _control_told_otherwise
    use_case.environment.runner = runner
    use_case.interface.batches = RedBatches(4, 4)

    result = use_case.execute(request)

    assert _outcome(result, event_log, root) == serial_told
    assert use_case.interface.batches.interfered is True
    [fact] = use_case.interface.batch_facts
    assert fact.interfered is True
    step = next(root.rglob("interfaz-control")).parent
    assert {p.name for p in step.iterdir()} >= {"interfaz-control-lote", "interfaz-control"}
    # The same invocation goes on in serial: the probe, and any later red check.
    assert use_case.interface.batches.workers(3, control=True) == 1


def test_only_the_main_thread_tells_a_run_and_its_services(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    use_case, request, _ = _CASES["interface caught"](root)
    host = FakeServiceHost()
    environment = use_case.environment
    environment.spec = dataclasses.replace(
        environment.spec, services=ServiceHosting((_PORTED,), host)
    )
    runner = _SideBySide(environment.runner)
    environment.runner = runner
    use_case.interface.batches = RedBatches(4, 4)
    told: list[str] = []
    on_run = use_case.interface._on_run
    assert on_run is not None

    def watched(*args: Any) -> None:
        told.append(threading.current_thread().name)
        on_run(*args)

    use_case.interface._on_run = watched

    assert use_case.execute(dataclasses.replace(request, acceptance_needs=("db",))).ok is True

    assert set(told) == {_MAIN.name}
    assert len(told) == 4, "the red, then the control and both modes, as in serial"
    # P2: no impostor's variable reaches a service, and each service has its run's TMPDIR.
    assert all("LICTOR_IMPOSTOR" not in launch.env for launch in host.launches)
    served = {launch.cwd: launch.env.get("TMPDIR") for launch in host.launches}
    ran = dict(zip(runner.cwds, runner.tmpdirs, strict=True))
    batch = {cwd: tmp for cwd, tmp in served.items() if tmp is not None}
    assert len(batch) == 3, "the control and both modes, each with its service"
    assert len(set(batch.values())) == 3
    assert all(ran[cwd] == tmp for cwd, tmp in batch.items())
    assert _told_starts(use_case) == 4, "the red's, the control's and both modes'"
    assert host.running == 0


def test_an_abandoned_run_never_reaches_a_result(tmp_path: Path) -> None:
    """A run whose command came back abandoned leaves its batch by `AbandonedError`: its output,
    killed, is never read as the acceptance's (C2)."""
    root = tmp_path / "p"
    root.mkdir()
    use_case, request, _ = _CASES["interface caught"](root)
    runner = _SideBySide(use_case.environment.runner)

    def abandoned(told: dict[str, str]) -> CommandOutput | None:
        raw = told.get("LICTOR_IMPOSTOR")
        if not raw or json.loads(raw)["mode"] != "mas":
            return None
        return CommandOutput(returncode=-9, stdout="", stderr="", abandoned=True)

    runner.swap = abandoned
    use_case.environment.runner = runner
    use_case.interface.batches = RedBatches(4, 4)

    with pytest.raises(AbandonedError):
        use_case.execute(request)


def test_the_constants_batch_starts_with_its_control(tmp_path: Path) -> None:
    """The control is the batch's first task (C4): the first constant again, set apart."""
    _, _, use_case, runner = _run(_CASES["constants caught"], tmp_path / "p", 4)

    [fact] = use_case.interface.batch_facts
    assert (fact.phase, fact.control, fact.interfered) == ("stubs", 1, False)
    batch = [
        env for env, name in zip(runner.envs, runner.threads, strict=True) if name != "MainThread"
    ]
    assert len(batch) == 4
    assert next((tmp_path / "p").rglob("impostor-1-lote")).is_dir()


def test_a_tampering_by_a_run_past_the_cut_still_breaks_the_check(tmp_path: Path) -> None:
    """`return True` keeps a stub and cuts the batch; `return 0`, past the cut, is discarded, but
    what it tampered with breaks the red check all the same (C5)."""
    root = tmp_path / "p"
    root.mkdir()
    state = root / ".lictor" / "checkpoints.sqlite"
    state.parent.mkdir()
    state.write_text("estado", encoding="utf-8")
    use_case, request, _ = _CASES["constants kept a stub"](root)
    runner = _SideBySide(use_case.environment.runner)

    past_the_cut = threading.Event()

    def tamper(told: dict[str, str]) -> CommandOutput | None:
        source = (Path(told["cwd"]) / "src" / "iva.py").read_text(encoding="utf-8")
        if "return 0" in source:
            state.write_text("cambiado", encoding="utf-8")
            past_the_cut.set()
        elif "return True" in source:
            assert past_the_cut.wait(5.0), "the run past the cut started before the cut"
        return None

    runner.swap = tamper
    use_case.environment.runner = runner
    use_case.interface.batches = RedBatches(4, 4)

    result = use_case.execute(request)

    assert result.ok is False
    assert "L0-estado" in (result.last_error or "")
    assert state.read_text(encoding="utf-8") == "estado"


@pytest.mark.parametrize("case", ["gherkin values", "given values"])
def test_the_values_run_in_a_batch_of_their_own(tmp_path: Path, case: str) -> None:
    """Each second control is its batch's control: without what it should end as, the values
    would go one at a time and the table above wouldn't notice (A3.3)."""
    _, _, use_case, _ = _run(_CASES[case], tmp_path / "p", 4)

    [values] = [f for f in use_case.interface.batch_facts if f.phase == "gherkin"]
    assert values.workers >= 2
    assert values.interfered is False


def _bis_told_otherwise(told: dict[str, str]) -> CommandOutput | None:
    """In a batch, the second control fails as the changes do: alone it passes."""
    raw = told.get("LICTOR_GHERKIN")
    if not raw or json.loads(raw)["mode"] != "control" or not told.get("LICTOR_TARGETS"):
        return None
    caught = _suite(_gherkin_xml(_IVA_2, "assertion", altered="1"))
    Path(told["out"]).write_text(caught, encoding="utf-8")
    return CommandOutput(returncode=1, stdout="", stderr="")


def _interfering_run(
    build: Build, root: Path, swap: Callable[[dict[str, str]], CommandOutput | None]
) -> tuple[CheckRedResult, str, CheckRed, _SideBySide]:
    root.mkdir()
    use_case, request, event_log = build(root)
    runner = _SideBySide(use_case.environment.runner)
    runner.swap = swap
    use_case.environment.runner = runner
    use_case.interface.batches = RedBatches(4, 4)
    result = use_case.execute(request)
    return result, _outcome(result, event_log, root), use_case, runner


def test_a_second_control_that_doesnt_hold_is_an_interference(tmp_path: Path) -> None:
    _, serial_told, _, _ = _run(_CASES["gherkin values"], tmp_path / "uno", 1)

    _, told, use_case, _ = _interfering_run(
        _CASES["gherkin values"], tmp_path / "cuatro", _bis_told_otherwise
    )

    assert told == serial_told
    assert use_case.interface.batches.interfered is True
    [values] = [f for f in use_case.interface.batch_facts if f.phase == "gherkin"]
    assert values.interfered is True


def _constants_control_told_otherwise(told: dict[str, str]) -> CommandOutput | None:
    """The constants' control (the first constant again) passes everything in its batch."""
    if "return None" not in (Path(told["cwd"]) / "src" / "iva.py").read_text(encoding="utf-8"):
        return None
    Path(told["out"]).write_text(_MISSES, encoding="utf-8")
    return CommandOutput(returncode=0, stdout="", stderr="")


def test_a_constants_control_that_doesnt_hold_is_an_interference(tmp_path: Path) -> None:
    """The added control is compared with what ran alone, not repeated (A3.6)."""
    _, serial_told, _, _ = _run(_CASES["constants caught"], tmp_path / "uno", 1)

    _, told, use_case, runner = _interfering_run(
        _CASES["constants caught"], tmp_path / "cuatro", _constants_control_told_otherwise
    )

    assert told == serial_told
    [fact] = use_case.interface.batch_facts
    assert (fact.phase, fact.interfered, fact.repeated) == ("stubs", True, 0)
    # D4 after an interference too: every run of the impostors keeps a TMPDIR of its own.
    impostors = [t for t, cwd in zip(runner.tmpdirs, runner.cwds, strict=True) if cwd.name]
    assert impostors[1:]
    assert None not in impostors[1:], "after the red, every run has its own TMPDIR"


def _true_tells_nothing_side_by_side(told: dict[str, str]) -> CommandOutput | None:
    if "return True" in (Path(told["cwd"]) / "src" / "iva.py").read_text(encoding="utf-8"):
        return CommandOutput(returncode=3, stdout="", stderr="caída")
    return None


def test_a_run_mute_in_the_batch_that_keeps_a_stub_alone_falls_back_to_serial(
    tmp_path: Path,
) -> None:
    """`return True` tells nothing in the batch and keeps a stub alone: it ended otherwise, so
    the batch interfered, and the phase stops where serial stops it, nothing behind it told."""
    kept = _constants(_four(**{"return True": (_suite(_RED), 1)}))
    _, serial_told, _, _ = _run(kept, tmp_path / "uno", 1)

    _, told, use_case, _ = _interfering_run(
        kept, tmp_path / "cuatro", _true_tells_nothing_side_by_side
    )

    assert told == serial_told
    [fact] = use_case.interface.batch_facts
    assert (fact.repeated, fact.interfered) == (1, True)


def test_every_run_of_a_batch_and_its_service_get_the_batchs_cancel(tmp_path: Path) -> None:
    """The batch's one event reaches each run's command and its service's `ready` (C2)."""
    root = tmp_path / "p"
    root.mkdir()
    use_case, request, _ = _CASES["interface caught"](root)
    environment = use_case.environment
    environment.spec = dataclasses.replace(
        environment.spec, services=ServiceHosting((_PORTED,), FakeServiceHost())
    )
    runner = _SideBySide(environment.runner)
    environment.runner = runner
    use_case.interface.batches = RedBatches(4, 4)

    assert use_case.execute(dataclasses.replace(request, acceptance_needs=("db",))).ok is True

    events = {id(c) for c in [*runner.cancels, *runner.ready_cancels]}
    assert len(runner.cancels) == 3
    assert len(runner.ready_cancels) == 3
    assert None not in [*runner.cancels, *runner.ready_cancels]
    assert len(events) == 1


@pytest.mark.parametrize("parallel", [1, 4])
def test_the_control_s_cases_keep_the_ports_their_own_run_gave(
    tmp_path: Path, parallel: int
) -> None:
    """Each run has a service, and ports, of its own: what a test connected to is named by
    those of the run that saw it (0.39.0, ADR-0031)."""
    root = tmp_path / "p"
    root.mkdir()
    use_case, request, _ = _CASES["interface caught"](root)
    host = FakeServiceHost()
    environment = use_case.environment
    environment.spec = dataclasses.replace(
        environment.spec, services=ServiceHosting((_PORTED,), host)
    )
    environment.runner = _SideBySide(environment.runner)
    use_case.interface.batches = RedBatches(parallel, 4)
    proved = MagicMock(wraps=use_case.interface.prove)
    seen: list[Any] = []

    def prove(*args: Any) -> Any:
        seen.append(proved(*args))
        return seen[-1]

    use_case.interface.prove = prove

    assert use_case.execute(dataclasses.replace(request, acceptance_needs=("db",))).ok is True

    [ran] = seen
    given = {
        launch.cwd: {int(v): "db" for k, v in launch.env.items() if "_PORT_" in k}
        for launch in host.launches
    }
    assert {tuple(case.services.items()) for case in ran.control.values()} <= {
        tuple(ports.items()) for ports in given.values()
    }
    assert all(case.services for case in ran.control.values())


class _BoomError(Exception):
    pass


def test_a_failing_run_sets_the_cancel_the_others_hold(tmp_path: Path) -> None:
    """`mas` raises once the control and `menos` hold the batch's event: it comes out, and the
    event they hold is set, which kills their commands (C2)."""
    root = tmp_path / "p"
    root.mkdir()
    use_case, request, _ = _CASES["interface caught"](root)
    runner = _SideBySide(use_case.environment.runner)
    others = threading.Barrier(3, timeout=5.0)

    def boom(told: dict[str, str]) -> CommandOutput | None:
        others.wait()  # every run of the batch has its cancel
        raw = told.get("LICTOR_IMPOSTOR")
        if raw and json.loads(raw)["mode"] == "mas":
            raise _BoomError("una")
        return None

    runner.swap = boom
    use_case.environment.runner = runner
    use_case.interface.batches = RedBatches(4, 4)

    with pytest.raises(_BoomError):
        use_case.execute(request)

    assert len(runner.cancels) == 3
    assert all(c is not None and c.is_set() for c in runner.cancels)


def test_a_batch_that_changed_the_environment_breaks_the_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The environment is checked once the batch ended, as after a run alone (invariant 5)."""
    root = tmp_path / "p"
    root.mkdir()
    use_case, request, _ = _CASES["interface caught"](root)
    runner = _SideBySide(use_case.environment.runner)
    changed = threading.Event()

    def change(_told: dict[str, str]) -> CommandOutput | None:
        changed.set()
        return None

    runner.swap = change
    use_case.environment.runner = runner
    monkeypatch.setattr(
        use_case.environment, "ensure", lambda _run_id: "cambió" if changed.is_set() else None
    )
    use_case.interface.batches = RedBatches(4, 4)

    result = use_case.execute(request)

    assert (result.ok, result.failed_at) == (False, "L0-entorno")
    assert "cambió" in (result.last_error or "")


def _starts(case: str, root: Path, parallel: int, swap: Any = None) -> int:
    """The starts of `db` the red check tells, its acceptance needing it."""
    root.mkdir()
    use_case, request, _ = _CASES[case](root)
    environment = use_case.environment
    environment.spec = dataclasses.replace(
        environment.spec, services=ServiceHosting((_PORTED,), FakeServiceHost())
    )
    runner = _SideBySide(environment.runner)
    runner.swap = swap
    environment.runner = runner
    use_case.interface.batches = RedBatches(parallel, 4)
    use_case.execute(dataclasses.replace(request, acceptance_needs=("db",)))
    return _told_starts(use_case)


def _told_starts(use_case: Any) -> int:
    """The starts of `db` in every event of the red check."""
    events = [call.args[0] for call in use_case.event_log.append.call_args_list]
    return sum(event.data.get("services", {}).get("db", {}).get("starts", 0) for event in events)


@pytest.mark.parametrize(
    ("case", "swap"),
    [("interface crashed", None), ("interface caught", _control_told_otherwise)],
    ids=["a-repeat", "an-interference"],
)
def test_the_services_uses_are_those_of_the_runs_that_count(
    tmp_path: Path, case: str, swap: Any
) -> None:
    """R2: a run set aside and repeated alone, or a batch read again in serial, uses its
    services once in what is told, as serial does."""
    serial = _starts(case, tmp_path / "uno", 1)

    assert _starts(case, tmp_path / "cuatro", 4, swap) == serial > 0
