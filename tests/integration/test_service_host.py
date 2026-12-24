"""The contract of `SubprocessServiceHost` and its guard, with real processes and no run (0.38.1).

It runs in the gates of both systems: the guard's process model (D1 of the review) holds by POSIX
in Linux and in macOS, and only these cases show it. After every case nothing is left: neither the
service, nor what it started, nor the guard.
"""

import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

import lictor
from lictor.adapters.runner.capture import HEAD_BYTES, TAIL_BYTES
from lictor.adapters.runner.service_guard import DRAIN_GRACE_S
from lictor.adapters.runner.service_host import (
    GUARD_HELLO_S,
    SubprocessServiceHost,
    guard_command,
)
from lictor.application.ports import ServiceHandle, ServiceLaunch
from lictor.domain.errors import EnvironmentUnavailableError
from lictor.domain.services import NotStarted

GONE_S = 10.0
GRACE_S = 1.0

# A service: it starts a child in its group, writes both pids, the dispositions it was born with
# and its port, serves until it is told to stop, and notes the SIGTERM it gets.
SERVICE = textwrap.dedent(
    """
    import os, signal, socket, subprocess, sys, time
    here = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else ""
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
    born = {s: signal.getsignal(getattr(signal, s)) for s in ("SIGTERM", "SIGINT", "SIGHUP")}
    with open(os.path.join(here, "born.txt"), "w") as f:
        told = ("ignored" if v == signal.SIG_IGN else "not-ignored" for v in born.values())
        f.write(",".join(f"{k}={t}" for k, t in zip(born, told)))
    def on_term(signum, frame):
        stopped_first = os.path.exists(os.path.join(here, "stop.ran"))
        with open(os.path.join(here, "term.txt"), "w") as f:
            f.write("after-stop" if stopped_first else "before-stop")
        if mode == "loud-term":
            write_much("fin-term")
        while mode == "flood":
            sys.stdout.buffer.write(b"y" * 65535 + b"\\n")
        if mode != "stubborn":
            sys.exit(0)
    def write_much(last):
        # More than any pipe holds, in Linux and in macOS, and the line that says it got through.
        sys.stdout.buffer.write((b"z" * 1023 + b"\\n") * 1024)
        sys.stdout.write(last + "\\n")
        sys.stdout.flush()
    def on_usr1(signum, frame):
        write_much("fin-usr1")
        open(os.path.join(here, "written"), "w").write("1")
    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGUSR1, on_usr1)
    if mode == "kill0":
        signal.signal(signal.SIGTERM, lambda *a: None)
        os.killpg(0, signal.SIGTERM)
    if mode == "loud":
        chunk = b"x" * 65535 + b"\\n"
        for _ in range(300):
            sys.stdout.buffer.write(chunk)
        sys.stdout.write("fin\\n")
    sock = socket.socket()
    sock.bind(("127.0.0.1", int(os.environ.get("PORT", "0"))))
    sock.listen()
    with open(os.path.join(here, "pids.txt"), "w") as f:
        f.write(f"{os.getpid()} {child.pid}")
    print("arrancado", flush=True)
    if mode == "exit":
        sys.exit(3)
    while True:
        time.sleep(0.1)
    """
)
STOP = "import os, sys; open(os.path.join(sys.argv[1], 'stop.ran'), 'w').write('1')"
# A stop that takes its time, as one that waits for a container: it says when it began.
SLOW_STOP = textwrap.dedent(
    """
    import os, sys, time
    open(os.path.join(sys.argv[1], "stop.began"), "w").write("1")
    time.sleep(1.5)
    open(os.path.join(sys.argv[1], "stop.ran"), "w").write("1")
    """
)
# A stop that asks the service to write much and waits until it got it all through.
LOUD_STOP = textwrap.dedent(
    """
    import os, signal, sys, time
    here = sys.argv[1]
    service = int(open(os.path.join(here, "pids.txt")).read().split()[0])
    os.kill(service, signal.SIGUSR1)
    deadline = time.monotonic() + 60
    while not os.path.exists(os.path.join(here, "written")) and time.monotonic() < deadline:
        time.sleep(0.02)
    """
)
DETACHED = textwrap.dedent(
    """
    import os, subprocess, sys
    here = sys.argv[1]
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
    with open(os.path.join(here, "pids.txt"), "w") as f:
        f.write(f"{child.pid}")
    """
)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A zombie no one reaped yet is gone too: it runs nothing and holds no port.
    with contextlib.suppress(OSError, ValueError):
        status = Path(f"/proc/{pid}/status").read_text()
        return "zombie" not in status
    return True


def _gone(pids: list[int], within_s: float = GONE_S) -> bool:
    deadline = time.monotonic() + within_s
    while time.monotonic() < deadline:
        if not any(_alive(pid) for pid in pids):
            return True
        time.sleep(0.05)
    return not any(_alive(pid) for pid in pids)


def _wait_file(path: Path, within_s: float = GONE_S) -> str:
    deadline = time.monotonic() + within_s
    while time.monotonic() < deadline:
        if path.is_file() and path.read_text():
            return path.read_text()
        time.sleep(0.02)
    raise AssertionError(f"{path} no apareció")


class Place:
    def __init__(self, root: Path, name: str = "s") -> None:
        self.here = root / name
        self.here.mkdir()
        (self.here / "service.py").write_text(SERVICE)
        (self.here / "stop.py").write_text(STOP)
        (self.here / "slow_stop.py").write_text(SLOW_STOP)
        (self.here / "loud_stop.py").write_text(LOUD_STOP)
        (self.here / "detached.py").write_text(DETACHED)
        self.work = self.here / "work"
        self.work.mkdir()
        self.log = self.here / "logs" / f"{name}-1.log"

    def launch(
        self, mode: str = "", stop: str | None = "stop.py", stop_timeout_s: int = 30
    ) -> ServiceLaunch:
        script = "detached.py" if mode == "detached" else "service.py"
        return ServiceLaunch(
            start=(sys.executable, str(self.here / script), str(self.here), mode),
            stop=None if stop is None else (sys.executable, str(self.here / stop), str(self.here)),
            cwd=self.here,
            env={"PATH": os.environ.get("PATH", "")},
            log=self.log,
            workdir=self.work,
            detached=mode == "detached",
            stop_timeout_s=stop_timeout_s,
        )

    def pids(self) -> list[int]:
        return [int(p) for p in _wait_file(self.here / "pids.txt").split()]


@pytest.fixture
def host() -> SubprocessServiceHost:
    return SubprocessServiceHost(grace_s=GRACE_S)


def _start(host: SubprocessServiceHost, launch: ServiceLaunch) -> ServiceHandle:
    handle = host.start(launch)
    assert isinstance(handle, ServiceHandle), handle
    return handle


def test_a_service_starts_lives_and_stops_with_its_whole_group(
    host: SubprocessServiceHost, tmp_path: Path
) -> None:
    place = Place(tmp_path)
    began = time.monotonic()
    handle = _start(host, place.launch())
    assert time.monotonic() - began < GUARD_HELLO_S / 2
    pids = place.pids()

    assert host.alive(handle)
    report = host.stop(handle)

    assert report.stop == "ok"
    assert not report.forced
    assert not report.guard_lost
    assert _gone(pids)
    assert (place.here / "term.txt").read_text() == "after-stop"  # stop ran before SIGTERM
    assert "arrancado" in place.log.read_text()
    assert not host.alive(handle)


def test_the_service_is_born_with_the_default_dispositions(
    host: SubprocessServiceHost, tmp_path: Path
) -> None:
    place = Place(tmp_path)
    handle = _start(host, place.launch())
    place.pids()

    born = (place.here / "born.txt").read_text()
    host.stop(handle)

    # Python puts its own handler on SIGINT unless it was born ignoring it.
    assert born == "SIGTERM=not-ignored,SIGINT=not-ignored,SIGHUP=not-ignored"


@pytest.mark.parametrize(
    ("stop", "status"),
    [
        pytest.param("import sys; sys.exit(2)", "failed", id="falla"),
        pytest.param("import time; time.sleep(30)", "timeout", id="se pasa"),
    ],
)
def test_a_stop_that_fails_or_runs_out_says_so_and_the_group_still_dies(
    host: SubprocessServiceHost, tmp_path: Path, stop: str, status: str
) -> None:
    place = Place(tmp_path)
    (place.here / "bad_stop.py").write_text(stop)
    handle = _start(host, place.launch(stop="bad_stop.py", stop_timeout_s=1))
    pids = place.pids()

    report = host.stop(handle)

    assert report.stop == status
    assert _gone(pids)


def test_a_service_that_ignores_sigterm_is_killed_and_the_stop_is_forced(
    host: SubprocessServiceHost, tmp_path: Path
) -> None:
    place = Place(tmp_path)
    handle = _start(host, place.launch("stubborn"))
    pids = place.pids()

    report = host.stop(handle)

    assert report.forced
    assert _gone(pids)


# A leader that dies at SIGTERM and leaves a child that ignores it, with its outputs closed: only
# the last SIGKILL ends it. It writes its pid once it ignores the signal.
LEAVES_A_CHILD = textwrap.dedent(
    """
    import os, subprocess, sys, time
    here = sys.argv[1]
    code = (
        "import os, signal, sys, time\\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\\n"
        "open(sys.argv[1], 'w').write(f'{os.getppid()} {os.getpid()}')\\n"
        "time.sleep(300)\\n"
    )
    null = subprocess.DEVNULL
    pids = os.path.join(here, "pids.txt")
    subprocess.Popen([sys.executable, "-c", code, pids], stdin=null, stdout=null, stderr=null)
    print("arrancado", flush=True)
    time.sleep(300)
    """
)


def test_a_stop_tells_what_the_last_sigkill_found_alive(
    host: SubprocessServiceHost, tmp_path: Path
) -> None:
    """F2 (0.38.3): the leader ended in its grace, so nothing was forced, and yet its child was
    there to kill: the report counts it, the log names it, and nothing is left."""
    place = Place(tmp_path)
    (place.here / "service.py").write_text(LEAVES_A_CHILD)
    handle = _start(host, place.launch(stop=None))
    pids = place.pids()

    report = host.stop(handle)

    assert (report.survivors, report.forced, report.guard_lost) == (1, False, False)
    log = place.log.read_text()
    assert "--- grupo ---\nAl matar el grupo seguían vivos 1 procesos:\n" in log
    assert re.search(rf"^{pids[1]} \S", log, re.MULTILINE)
    assert _gone(pids)


def test_a_stop_that_left_nobody_counts_nobody_and_logs_as_before(
    host: SubprocessServiceHost, tmp_path: Path
) -> None:
    place = Place(tmp_path)
    (place.here / "service.py").write_text(
        "import os, sys, time\n"
        "print('arrancado', flush=True)\n"
        "open(os.path.join(sys.argv[1], 'pids.txt'), 'w').write(str(os.getpid()))\n"
        "time.sleep(300)\n"
    )
    handle = _start(host, place.launch(stop=None))
    pids = place.pids()

    report = host.stop(handle)

    assert report.survivors == 0
    assert place.log.read_text() == "arrancado\n"
    assert _gone(pids)


def test_a_start_that_ends_by_itself_is_no_longer_alive_and_tells_its_code(
    host: SubprocessServiceHost, tmp_path: Path
) -> None:
    place = Place(tmp_path)
    handle = _start(host, place.launch("exit"))
    pids = place.pids()
    deadline = time.monotonic() + GONE_S
    while host.alive(handle) and time.monotonic() < deadline:
        time.sleep(0.05)

    assert not host.alive(handle)
    report = host.stop(handle)
    assert report.exit_code == 3
    assert _gone(pids)  # the child it left in the group dies with it


def test_a_detached_start_lives_on_and_its_group_dies_at_the_stop(
    host: SubprocessServiceHost, tmp_path: Path
) -> None:
    place = Place(tmp_path)
    handle = _start(host, place.launch("detached"))
    pids = place.pids()
    time.sleep(0.5)  # `start` ended long before the stop

    assert host.alive(handle)
    assert all(_alive(pid) for pid in pids)
    report = host.stop(handle)

    assert report.exit_code == 0
    assert _gone(pids)


def test_a_program_that_does_not_exist_is_not_started(
    host: SubprocessServiceHost, tmp_path: Path
) -> None:
    place = Place(tmp_path)
    launch = ServiceLaunch(
        start=("no-such-program-lictor",),
        stop=None,
        cwd=place.here,
        env={"PATH": os.environ.get("PATH", "")},
        log=place.log,
        workdir=place.work,
        ports=host.free_ports(1),
    )

    started = host.start(launch)

    assert isinstance(started, NotStarted)
    assert "errno" in started.reason
    assert not host._handed & set(launch.ports)  # its port went back to the pool


def test_the_log_keeps_the_head_and_the_tail(host: SubprocessServiceHost, tmp_path: Path) -> None:
    place = Place(tmp_path)
    handle = _start(host, place.launch("loud"))
    place.pids()
    host.stop(handle)

    log = place.log.read_bytes()
    assert len(log) <= HEAD_BYTES + TAIL_BYTES + 4096
    assert b"fin\narrancado\n" in log
    assert b"bytes omitidos" in log


def test_a_service_that_writes_much_at_its_sigterm_stops_unforced_and_its_log_keeps_the_end(
    host: SubprocessServiceHost, tmp_path: Path
) -> None:
    """The guard reads the output during the grace (0.38.2): a full pipe would block the write and
    the service would never get to end."""
    place = Place(tmp_path)
    handle = _start(host, place.launch("loud-term"))
    pids = place.pids()

    report = host.stop(handle)

    assert (report.stop, report.forced) == ("ok", False)
    assert _gone(pids)
    log = place.log.read_text()
    assert "fin-term\n" in log
    assert "bytes omitidos" not in log


def test_a_service_that_writes_much_while_stop_runs_lets_stop_end(
    host: SubprocessServiceHost, tmp_path: Path
) -> None:
    """The guard reads the output while `stop` runs (0.38.2): a stop that waits for the service
    would otherwise run out."""
    place = Place(tmp_path)
    handle = _start(host, place.launch("", stop="loud_stop.py", stop_timeout_s=10))
    pids = place.pids()

    report = host.stop(handle)

    assert (report.stop, report.forced) == ("ok", False)
    assert _gone(pids)
    assert "fin-usr1\n" in place.log.read_text()


def test_a_service_that_never_stops_writing_is_forced_within_its_bounds(
    host: SubprocessServiceHost, tmp_path: Path
) -> None:
    """The guard's reading is bounded: a service that writes without end is cut at the grace."""
    place = Place(tmp_path)
    handle = _start(host, place.launch("flood"))
    pids = place.pids()

    began = time.monotonic()
    report = host.stop(handle)

    assert (report.stop, report.forced) == ("ok", True)
    assert time.monotonic() - began < GRACE_S + DRAIN_GRACE_S + GONE_S
    assert _gone(pids)
    assert "arrancado" in place.log.read_text()  # the guard wrote its log, and said `stopped`


def test_a_clean_stop_does_not_wait_out_the_grace(tmp_path: Path) -> None:
    """The grace is a bound, not a pause: a service that ends at its SIGTERM is stopped at once."""
    host = SubprocessServiceHost(grace_s=30.0)
    place = Place(tmp_path)
    handle = _start(host, place.launch())
    pids = place.pids()

    began = time.monotonic()
    report = host.stop(handle)

    assert (report.stop, report.forced) == ("ok", False)
    assert time.monotonic() - began < 10
    assert _gone(pids)


def test_a_guard_that_does_not_say_it_started_is_unavailable_and_leaves_no_empty_file(
    tmp_path: Path,
) -> None:
    """Its empty error file went with it: the message is still the one of exit 40."""
    host = SubprocessServiceHost(hello_s=0.0, grace_s=GRACE_S)
    place = Place(tmp_path)

    with pytest.raises(EnvironmentUnavailableError, match="no dijo que arrancara"):
        host.start(place.launch())

    assert list(place.log.parent.glob("*.guard.err")) == []


def test_a_guard_leaves_no_empty_error_file_but_keeps_one_with_text(
    host: SubprocessServiceHost, tmp_path: Path
) -> None:
    quiet, told = Place(tmp_path, "a"), Place(tmp_path, "b")
    handles = [_start(host, place.launch()) for place in (quiet, told)]
    err = told.log.with_name(f"{told.log.stem}.guard.err")
    with err.open("a") as file:
        file.write("algo\n")

    for handle in handles:
        host.stop(handle)

    assert sorted(path.name for path in quiet.log.parent.iterdir()) == ["a-1.log"]
    assert err.read_text() == "algo\n"


def test_a_kill_of_the_group_by_the_service_does_not_kill_its_guard(
    host: SubprocessServiceHost, tmp_path: Path
) -> None:
    place = Place(tmp_path)
    handle = _start(host, place.launch("kill0"))
    pids = place.pids()

    time.sleep(0.3)
    assert host.alive(handle)
    report = host.stop(handle)
    assert not report.guard_lost
    assert _gone(pids)


def test_a_guard_killed_leaves_lictor_to_run_stop_and_nothing_alive(
    host: SubprocessServiceHost, tmp_path: Path
) -> None:
    place = Place(tmp_path)
    handle = _start(host, place.launch("stubborn"))
    pids = place.pids()
    guard = _guard_of(handle, host)

    os.kill(guard, signal.SIGKILL)
    deadline = time.monotonic() + GONE_S
    while host.alive(handle) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not host.alive(handle)
    report = host.stop(handle)

    assert report.guard_lost
    assert report.stop == "ok"
    assert (place.here / "stop.ran").is_file()
    assert _gone([*pids, guard])


def _guard_of(handle: ServiceHandle, host: SubprocessServiceHost) -> int:
    return host._instances[handle.key].proc.pid


def test_free_ports_are_distinct_also_from_eight_threads(host: SubprocessServiceHost) -> None:
    found: list[tuple[int, ...]] = []
    lock = threading.Lock()

    def take() -> None:
        ports = host.free_ports(3)
        with lock:
            found.append(ports)

    threads = [threading.Thread(target=take) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    every = [port for ports in found for port in ports]
    assert len(every) == 24
    assert len(set(every)) == 24


def test_two_services_from_two_threads_stop_one_at_a_time(
    host: SubprocessServiceHost, tmp_path: Path
) -> None:
    places = [Place(tmp_path, "a"), Place(tmp_path, "b")]
    handles: dict[str, ServiceHandle] = {}

    def start(place: Place) -> None:
        handles[place.here.name] = _start(host, place.launch())

    threads = [threading.Thread(target=start, args=(place,)) for place in places]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    a, b = (place.pids() for place in places)

    host.stop(handles["a"])

    assert _gone(a)
    assert all(_alive(pid) for pid in b)
    assert host.alive(handles["b"])
    host.stop(handles["b"])
    assert _gone(b)


def test_a_guard_whose_input_ends_before_its_order_starts_nothing(tmp_path: Path) -> None:
    done = subprocess.run(
        guard_command(),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        cwd=tmp_path,
        env={},
        timeout=GONE_S,
        check=False,
    )
    assert done.returncode == 0
    assert done.stdout == b""


def test_a_guard_whose_order_is_not_one_starts_nothing(tmp_path: Path) -> None:
    done = subprocess.run(
        guard_command(),
        input=b"no es json\n",
        capture_output=True,
        cwd=tmp_path,
        env={},
        timeout=GONE_S,
        check=False,
    )
    assert done.returncode != 0
    assert done.stdout == b""


# The process that holds the guard's pipe, as Lictor does: it starts a service and waits.
HOLDER = textwrap.dedent(
    """
    import json, signal, sys, time
    from pathlib import Path
    from lictor.adapters.runner.service_host import SubprocessServiceHost
    from lictor.application.ports import ServiceLaunch
    signal.signal(signal.SIGINT, signal.default_int_handler)  # as born at a terminal
    here = Path(sys.argv[1]); mode = sys.argv[2]
    host = SubprocessServiceHost(grace_s=1.0)
    handles = []
    stop = "slow_stop.py" if mode == "slow-stop" else "stop.py"
    for name in sys.argv[3:]:
        place = here / name
        handles.append(host.start(ServiceLaunch(
            start=(sys.executable, str(place / "service.py"), str(place), mode),
            stop=(sys.executable, str(place / stop), str(place)),
            cwd=place, env={}, log=place / "logs" / "s-1.log", workdir=place / "work",
        )))
    guards = [host._instances[h.key].proc.pid for h in handles]
    (here / "holder.json").write_text(json.dumps({"guards": guards}))
    try:
        while True:
            time.sleep(0.1)
    except KeyboardInterrupt:
        (here / "closing").write_text("1")
        for handle in handles:
            host.stop(handle)
            time.sleep(5)
    """
)


def _holder(
    tmp_path: Path, mode: str, names: list[str]
) -> tuple[subprocess.Popen[bytes], list[int]]:
    script = tmp_path / "holder.py"
    # Lictor imported from where this test imports it, as the guard does.
    root = str(Path(lictor.__file__).resolve().parent.parent)
    script.write_text(f"import sys; sys.path.insert(0, {root!r})\n" + HOLDER)
    proc = subprocess.Popen(
        [sys.executable, str(script), str(tmp_path), mode, *names],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    guards = json.loads(_wait_file(tmp_path / "holder.json"))["guards"]
    return proc, guards


@pytest.mark.parametrize("mode", ["", "stubborn"], ids=["corriente", "ignora SIGTERM"])
def test_a_sigkill_to_lictor_leaves_no_process(tmp_path: Path, mode: str) -> None:
    place = Place(tmp_path, "s")
    proc, guards = _holder(tmp_path, mode, ["s"])
    pids = place.pids()

    proc.send_signal(signal.SIGKILL)
    proc.wait()

    assert _gone([*pids, *guards])
    assert (place.here / "stop.ran").is_file()  # each guard ran its stop


def test_a_second_ctrl_c_during_the_close_leaves_each_guard_to_stop_its_service(
    tmp_path: Path,
) -> None:
    places = [Place(tmp_path, "a"), Place(tmp_path, "b")]
    proc, guards = _holder(tmp_path, "", ["a", "b"])
    pids = [pid for place in places for pid in place.pids()]

    proc.send_signal(signal.SIGINT)
    _wait_file(tmp_path / "closing")
    time.sleep(0.5)  # it stopped the first one and waits before the second
    proc.send_signal(signal.SIGINT)
    proc.wait(timeout=GONE_S)

    assert _gone([*pids, *guards])
    assert all((place.here / "stop.ran").is_file() for place in places)


def test_a_ctrl_c_while_a_service_stops_does_not_cut_its_stop(tmp_path: Path) -> None:
    """The interrupt arrives while the host waits for the guard, with `stop` half way: the stop
    ends, and only then the interrupt goes on. Killing the group there would leave what a
    `detached` start left running."""
    places = [Place(tmp_path, "a"), Place(tmp_path, "b")]
    proc, guards = _holder(tmp_path, "slow-stop", ["a", "b"])
    pids = [pid for place in places for pid in place.pids()]

    proc.send_signal(signal.SIGINT)
    _wait_file(places[0].here / "stop.began")
    proc.send_signal(signal.SIGINT)
    proc.wait(timeout=GONE_S)

    assert _gone([*pids, *guards])
    assert all((place.here / "stop.ran").is_file() for place in places)


def test_the_guard_imports_lictor_from_where_its_host_does(tmp_path: Path) -> None:
    """A source tree run without installing it (Lictor verifying itself) has no `lictor` in the
    interpreter's site-packages: the guard finds it all the same, isolated."""
    command = guard_command()

    assert command[:3] == [sys.executable, "-I", "-B"]
    assert str(Path(lictor.__file__).resolve().parents[1]) in command[-1]
    done = subprocess.run(
        command, input=b"", capture_output=True, cwd=tmp_path, env={}, timeout=GONE_S, check=False
    )
    assert (done.returncode, done.stderr) == (0, b"")
