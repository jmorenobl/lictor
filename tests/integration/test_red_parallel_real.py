"""The red's impostors side by side with real pieces (0.38.2, D9): git exports, processes and a
service started from each run's thread, with no run of Lictor.

The acceptance is a script committed in a real repository: it reports by the impostor's mode, as
the interface's impostor would make the driver's tests end, and notes its `TMPDIR`. With four at
once the red check gives what it gives one at a time, each run has its own `TMPDIR`, and nothing
is left once it ends: neither a directory, nor a process, nor a service.
"""

import json
import os
import subprocess
import sys
import textwrap
import threading
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from lictor.adapters.runner.service_host import SubprocessServiceHost
from lictor.adapters.runner.subprocess_runner import SubprocessRunner
from lictor.adapters.vcs.git_cli import GitCli
from lictor.application import clean_turns
from lictor.application.batches import RedBatches
from lictor.application.run_files import OWN_TMP_PREFIX, scratch_roots
from lictor.application.usecases.check_red import CheckRed, CheckRedRequest
from lictor.application.verification_env import ServiceHosting
from lictor.bootstrap import process_cpus
from lictor.domain.services import Service
from tests.unit.test_check_red import (
    _IFACE_CAUGHT,
    _IFACE_CONTROL,
    _IFACE_RED,
    _interface_check,
)

# The acceptance: the report of its mode, and its `TMPDIR` and pid noted where the test reads
# them. With `MARK` set, a run that finds another's mark steps on it and tells nothing.
SUITE = textwrap.dedent(
    """
    import json, os, socket, sys, time
    seen, reports, mark = json.loads(open("suite.json").read())
    raw = os.environ.get("LICTOR_IMPOSTOR")
    mode = json.loads(raw)["mode"] if raw else "red"
    port = os.environ.get("LICTOR_SERVICE_DB_PORT_P")
    if port:
        socket.create_connection(("127.0.0.1", int(port)), timeout=5).close()
    note = {"mode": mode, "tmpdir": os.environ.get("TMPDIR"), "pid": os.getpid()}
    note["cwd"] = os.getcwd()
    with open(os.path.join(seen, f"{mode}-{os.getpid()}.json"), "w") as f:
        json.dump(note, f)
    if mark and raw:
        if os.path.exists(mark):
            sys.exit(3)
        open(mark, "w").close()
        time.sleep(1.0)
        os.remove(mark)
    open(sys.argv[-1], "w").write(reports[mode])
    sys.exit(1)
    """
)
# The service: it notes its pid beside the runs' notes, and serves its port until stopped;
# `ready` connects to it, `reset` too.
SERVICE = textwrap.dedent(
    """
    import json, os, socket, sys
    seen = json.loads(open("suite.json").read())[0]
    with open(os.path.join(seen, f"servicio-{os.getpid()}.pid"), "w") as f:
        f.write(str(os.getpid()))
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", int(sys.argv[1])))
    sock.listen()
    while True:
        conn, _ = sock.accept()
        conn.close()
    """
)
KNOCK = "import socket, sys; socket.create_connection(('127.0.0.1', int(sys.argv[1])), 2).close()"
PY = sys.executable
DB = Service(
    "db",
    f"{PY} service.py {{port.p}}",
    f"{PY} knock.py {{port.p}}",
    reset=f"{PY} knock.py {{port.p}}",
    ports=("p",),
    ready_timeout_s=20,
)
REPORTS = {
    "red": _IFACE_RED,
    "control": _IFACE_CONTROL,
    "mas": _IFACE_CAUGHT,
    "menos": _IFACE_CAUGHT,
}


def _repository(root: Path, seen: Path, mark: str) -> GitCli:
    root.mkdir()
    (root / "suite.py").write_text(SUITE, encoding="utf-8")
    (root / "service.py").write_text(SERVICE, encoding="utf-8")
    (root / "knock.py").write_text(KNOCK, encoding="utf-8")
    config = json.dumps([str(seen), REPORTS, mark])
    (root / "suite.json").write_text(config, encoding="utf-8")
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "-A"],
        ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "suite"],
    ):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    return GitCli(root)


def _check(
    tmp_path: Path, parallel: int, *, served: bool = False, mark: bool = False
) -> tuple[CheckRed, CheckRedRequest, Path]:
    """A red check whose acceptance is the script, exported by real git and run by a real
    runner, with the service `db` up for it if `served`."""
    tmp_path.mkdir(exist_ok=True)
    seen = tmp_path / "vistos"
    seen.mkdir()
    git = _repository(tmp_path / "repo", seen, str(tmp_path / "marca") if mark else "")
    project = tmp_path / "proyecto"
    project.mkdir()
    overrides = {"acceptance_run": f"{PY} suite.py --junitxml {{out}}"}
    if served:
        overrides["acceptance_needs"] = ("db",)
    use_case, request, _, _, _, vcs = _interface_check(project, REPORTS, **overrides)
    vcs.export_tree.side_effect = lambda _rev, dest: git.export_tree("HEAD", dest)
    environment = use_case.environment
    environment.runner = SubprocessRunner()
    if served:
        hosting = ServiceHosting((DB,), SubprocessServiceHost(grace_s=1.0))
        environment.spec = replace(environment.spec, services=hosting)
    use_case.interface.batches = RedBatches(parallel, 4)
    return use_case, request, seen


def _notes(seen: Path) -> list[dict[str, object]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(seen.glob("*.json"))]


def _service_pids(seen: Path) -> list[int]:
    return [int(p.read_text(encoding="utf-8")) for p in sorted(seen.glob("servicio-*.pid"))]


def _alive(pid: int) -> bool:
    """Whether `pid` still exists: a service the host stopped was waited for, so it doesn't."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _ours_alive(root: Path) -> list[str]:
    """The processes still alive whose command names something under `root`."""
    listed = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True, check=True)
    return [line for line in listed.stdout.splitlines() if str(root) in line]


def _own_tmpdirs(project: Path) -> list[Path]:
    roots = [Path(r) for r in scratch_roots(project)]
    return [p for r in roots if r.is_dir() for p in r.glob(f"{OWN_TMP_PREFIX}*")]


@pytest.fixture
def cpus() -> None:
    if process_cpus() < 2:
        pytest.skip("hacen falta 2 CPU para ir a la vez")


def _proofs(use_case: CheckRed, request: CheckRedRequest) -> tuple[bool, dict[str, str]]:
    result = use_case.execute(request)
    return result.ok, result.scenario_status


def _turns_built(monkeypatch: pytest.MonkeyPatch) -> list[tuple[bool, Path]]:
    """Each `CleanTurns` made, with whether the main thread made it and over which clone."""
    built: list[tuple[bool, Path]] = []
    made = clean_turns.CleanTurns.__init__

    def spy(self: clean_turns.CleanTurns, vcs: GitCli, clone: clean_turns.ExportedClone) -> None:
        built.append((threading.current_thread() is threading.main_thread(), clone.tree))
        made(self, vcs, clone)

    monkeypatch.setattr(clean_turns.CleanTurns, "__init__", spy)
    return built


def _told_starts(use_case: CheckRed) -> int:
    """The starts of `db` in every event of the red check: each use is told once (0.38.3)."""
    log = use_case.event_log
    assert isinstance(log, MagicMock)
    events = [call.args[0] for call in log.append.call_args_list]
    return sum(event.data.get("services", {}).get("db", {}).get("starts", 0) for event in events)


@pytest.mark.parametrize("served", [False, True], ids=["sin-servicio", "con-servicio"])
def test_four_at_once_prove_what_one_at_a_time_proves(
    tmp_path: Path, cpus: None, served: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    built = _turns_built(monkeypatch)
    serial, request, seen_serial = _check(tmp_path / "uno", 1, served=served)
    side, side_request, seen = _check(tmp_path / "cuatro", 4, served=served)

    assert (
        _proofs(side, side_request)
        == _proofs(serial, request)
        == (
            True,
            {"IVA-001": "pending", "IVA-002": "green"},
        )
    )

    [batch] = side.interface.batch_facts
    assert (batch.phase, batch.interfered) == ("interface", False)
    assert batch.workers == 3
    impostors = [n for n in _notes(seen) if n["mode"] != "red"]
    tmpdirs = {str(n["tmpdir"]) for n in impostors}
    assert len(impostors) == 3
    assert len(tmpdirs) == 3, "a TMPDIR of its own for each run"
    assert all(Path(t).name.startswith(OWN_TMP_PREFIX) for t in tmpdirs)
    clones = {str(n["cwd"]) for n in impostors}
    assert len(clones) == 3, "a clone of its own for each run"
    assert not [Path(c) for c in clones if Path(c).exists()]
    # An impostor's run is one command in a fresh clone: it restores nothing between commands,
    # so no `CleanTurns` goes to a worker, let alone one that two runs share (P7-C with D10).
    assert [tree for main, tree in built if not main] == []
    assert all(n["tmpdir"] is None for n in _notes(seen_serial)), "serial: none of its own"
    assert _own_tmpdirs(tmp_path / "cuatro" / "proyecto") == []
    assert not [Path(t) for t in tmpdirs if Path(t).exists()]
    assert _ours_alive(tmp_path) == []
    if served:
        # One start per run, serial or side by side, each stopped once the run ended (R1).
        for use_case, notes in ((serial, seen_serial), (side, seen)):
            pids = _service_pids(notes)
            assert len(pids) == len(_notes(notes)) == 4, "the red's, then one per impostor"
            assert _told_starts(use_case) == 4
            assert [pid for pid in pids if _alive(pid)] == []


def test_runs_that_step_on_each_other_fall_back_to_serial(tmp_path: Path, cpus: None) -> None:
    """Each run of the batch marks a fixed file; one that finds another's tells nothing, alone
    it tells what it tells: an interference, and the phase runs again one at a time (D2)."""
    use_case, request, seen = _check(tmp_path, 4, mark=True)

    assert _proofs(use_case, request) == (True, {"IVA-001": "pending", "IVA-002": "green"})

    [batch] = use_case.interface.batch_facts
    assert batch.interfered is True
    assert use_case.interface.batches.interfered is True
    assert len(_notes(seen)) > 4, "the batch, then the phase again in serial"
    assert not (tmp_path / "marca").exists()
    assert _ours_alive(tmp_path) == []
