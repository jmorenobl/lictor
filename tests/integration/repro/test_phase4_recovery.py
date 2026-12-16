"""Phase 4 (M5, A3): a real SIGKILL at every node, before, during and after its work.

Lictor runs in a process of its own and dies by the signal, not by a simulated exception. What it
leaves is judged by relaunching it in another process and checking the commits with `false_greens`.
"""

import json
import os
import shlex
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import pytest

from lictor.application.run_files import _scratch_root
from lictor.application.run_index import read_run_index
from lictor.domain.consolidation import CONSOLIDATION_SUBJECT
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    DRIVER,
    DRIVER_PATH,
    GOOD_1,
    GOOD_3,
    MODULE_PATH,
    STUB,
    events_of,
    false_greens,
    git,
    green_ids,
    port_answers,
    process_alive,
    quarantined,
    require,
    run_worktree,
    service_instances,
    with_service,
    write,
)
from tests.integration.repro.mechanisms import KILL_PREFIX

REPO_ROOT = Path(__file__).resolve().parents[3]
RUNNER = Path(__file__).with_name("kill_runner.py")
REACH_TIMEOUT_S = 120
RESUME_TIMEOUT_S = 180
MAX_RELAUNCHES = 4
PAUSED = 50
SPEC_CONFLICT = 11
MATRIX_ENV = "LICTOR_KILL_MATRIX"

ALL_GREEN = ["IVA-001", "IVA-002", "IVA-003"]
MOMENTS = ("antes", "durante", "despues")
REFACTOR_NODES = ("refactor", "verify_refactor", "commit_refactor")
# The consolidation at the end of the run (0.36.0).
CONSOLIDATION_NODES = ("consolidate", "verify_consolidation", "commit_consolidation")
MODE_BY_NODE = {
    "quarantine": "cuarentena",
    "pause": "pausa",
    **dict.fromkeys(REFACTOR_NODES, "refactor"),
    **dict.fromkeys(CONSOLIDATION_NODES, "consolidate"),
    "verify_run": "run_stage",
}
# The configuration each mode's project changes: a case runs without the refactor (ADR-0010)
# and without the consolidation unless its point is in one.
CONFIG_BY_MODE: dict[str, dict[str, Any]] = {
    "refactor": {"refactor": {"enabled": True}},
    "consolidate": {"refactor": {"enabled": True, "consolidation": {"attempts": 1}}},
    # The profile's `unit` and `coverage` at the run's end (0.38.0): `verify_run` runs them once
    # over the last HEAD.
    "run_stage": {"controls": [{"id": "unit", "stage": "run"}, {"id": "coverage", "stage": "run"}]},
}
EXPECTED = {
    "verde": (0, ALL_GREEN, []),
    "refactor": (0, ALL_GREEN, []),
    "consolidate": (0, ALL_GREEN, []),
    "run_stage": (0, ALL_GREEN, []),
    "pausa": (0, ALL_GREEN, []),
    "cuarentena": (30, ALL_GREEN[:2], ["IVA-003"]),
    "conflicto": (0, ALL_GREEN, []),
    # Registered by hand before its specification changed, then asserted at the end (0.33.0).
    "afirmar": (0, [*ALL_GREEN, "IVA-001"], []),
    # The driver's first attempt rejected by L0, and its retry repairing it (0.33.0).
    "reparar": (0, ALL_GREEN, []),
    # HEAD's driver judged with no agent call first (attempt 0, 0.36.0): sealed, or rejected
    # for a test it lacks and repaired by the driver's one call.
    "head": (0, ALL_GREEN, []),
    "head_rejected": (0, ALL_GREEN, []),
    # A service a control and the acceptance need, killed with it up in a verification (0.38.1).
    "servicio": (0, ALL_GREEN, []),
}
# A run that pauses for its driver's conflict (0.32.0), by point: the decision of the launch that
# gets killed and of the relaunch, as `LICTOR_KILL_CONFLICT` gives them. Killed short of the
# pause's interrupt on its first launch (I2 of the code review); or on the launch that brings the
# decision, applied and not yet in the checkpoint, and just past it. The relaunch brings the same
# decision: a `hold` in another order is the same set of IDs, and the list outlives the kill (M11).
CONFLICT_POINTS: dict[str, tuple[str, str]] = {
    "pause:sellado": ("", "dismiss"),
    "pause:decision": ("dismiss", "dismiss"),
    "pick_next:decidida": ("hold:IVA-001,IVA-003", "hold:IVA-003,IVA-001"),
}
DECISION_POINTS = tuple(CONFLICT_POINTS)
# A run that pauses at its end for a person's assertion (0.33.0), by point: the assertion of the
# launch that gets killed and of the relaunch, as `LICTOR_KILL_ASSERT` gives them. Killed before
# the pause, the relaunch brings none (`--assert` there is 10: the run doesn't wait for it yet)
# and pauses with 11, and the person's launch asserts; killed on the launch that brings it, the
# relaunch brings the same one, which applies again or is a no-op. None leaves a commit twice.
ASSERT_POINTS: dict[str, tuple[str, str]] = {
    "red_check:sin_afirmar": ("", ""),
    "assert_scenarios:despues": ("", ""),
    "pause:afirmacion": ("IVA-001", "IVA-001"),
    "commit_assertions:despues": ("IVA-001", "IVA-001"),
    "assert_scenarios:segunda_pasada": ("", ""),
}
ASSERTED = "IVA-001"
# The points short of the probe's checkpoint: the resume repeats the probe, second run included.
REPROBED = frozenset(
    {"red_check:sin_afirmar", "assert_scenarios:despues", "assert_scenarios:segunda_pasada"}
)
# Inside the driver's retry, which works on a copy of the attempt L0 rejected (0.33.0).
REPAIR_POINTS = ("build_driver:reparando",)
# Attempt 0 (0.36.0), by point, with the mode whose HEAD holds the driver it judges: during it,
# after its seal, and after its rejection, none in the checkpoint yet.
HEAD_POINTS: dict[str, str] = {
    "red_check:head_durante": "head",
    "red_check:head_sellado": "head",
    "red_check:head_rejected": "head_rejected",
}
# The driver calls each of those modes makes, whatever the kill: none for HEAD's sealed driver,
# and the one repair of a rejected one; never the call a fresh worktree made before 0.36.0.
HEAD_DRIVER_CALLS = {"head": 0, "head_rejected": 1}
# Inside an attempt's verification with its service up (0.38.1): the SIGKILL leaves none of it.
SERVICE_POINT = "verify:servicio"
SERVICE_GONE_S = 10
# `pick_next` only reads the state, and returning from `pause` is the resume itself.
NOT_A_MOMENT = {"pick_next:durante", "pause:despues"}
NODES = (
    "preflight",
    "load_spec",
    "build_driver",
    "red_check",
    "pick_next",
    "implement",
    "verify",
    "commit",
    *REFACTOR_NODES,
    *CONSOLIDATION_NODES,
    "verify_run",
    "quarantine",
    "pause",
    "report",
)
POINTS = [
    "worktree:durante",
    *(
        point
        for node in NODES
        for moment in MOMENTS
        if (point := f"{node}:{moment}") not in NOT_A_MOMENT
    ),
    *DECISION_POINTS,
    *ASSERT_POINTS,
    *REPAIR_POINTS,
    *HEAD_POINTS,
    SERVICE_POINT,
]
# Each class is one recovery mechanism: what the kill leaves and what the resume has to do with it.
# The first point of each one runs in every PR; the rest only in the exhaustive matrix (nightly and
# on a tag), where every point still runs.
KILL_CLASSES: dict[str, tuple[str, ...]] = {
    # The index points to a worktree where nothing started: the resume takes it as pending.
    "índice sin ejecución": ("worktree:durante",),
    # The environment may be built and the anchor isn't recorded: preflight runs again.
    "preflight sin ancla": ("preflight:despues", "preflight:antes", "preflight:durante"),
    # Nothing outside the checkpoint changed since the last step: the node repeats.
    "repetir desde el checkpoint": (
        "commit:antes",
        "load_spec:antes",
        "load_spec:durante",
        "load_spec:despues",
        "build_driver:antes",
        "red_check:antes",
        "pick_next:antes",
        "pick_next:despues",
        "implement:antes",
        "verify:antes",
        "refactor:antes",
        "verify_refactor:antes",
        "commit_refactor:antes",
    ),
    # The driver is in the state and not sealed: the call repeats from HEAD.
    "driver sin sellar": ("build_driver:despues", "build_driver:durante"),
    # The retry works on a copy of the attempt it repairs: the call repeats from the same
    # `driver_base_tree`, which the red check's checkpoint keeps (0.33.0).
    "reparación a medias": ("build_driver:reparando",),
    # The agent worked in a copy outside the project: the copy goes and the call repeats.
    "llamada al agente": (
        "implement:durante",
        "implement:despues",
        "refactor:durante",
        "refactor:despues",
    ),
    # A command in the clean clone outlives Lictor: the clone goes and verification repeats.
    "verificación a medias": ("verify:durante", "red_check:durante", "verify_refactor:durante"),
    # Sealed, with the branch moved, and the checkpoint doesn't know.
    "sello sin registrar": ("red_check:despues",),
    # A verified candidate outside the branch that the checkpoint doesn't know.
    "candidato sin registrar": ("verify:despues", "verify_refactor:despues"),
    # The branch moved to the candidate and the checkpoint doesn't know.
    "rama movida sin registrar": (
        "commit:durante",
        "commit:despues",
        "commit_refactor:durante",
        "commit_refactor:despues",
    ),
    "cuarentena": ("quarantine:durante", "quarantine:antes", "quarantine:despues"),
    "pausa": ("pause:durante", "pause:antes"),
    # Sealed with the conflict and checkpointed, short of the interrupt: the relaunch runs up to
    # it, and answers it with the decision it brings or records the pause as the first launch.
    "pausa sin interrupción": ("pause:sellado",),
    # The decision's event is written and the checkpoint still waits for it: it is applied again.
    "decisión sin registrar": ("pause:decision",),
    # The checkpoint has the decision: the same one again is a no-op, and the run goes on.
    "decisión registrada": ("pick_next:decidida",),
    # Sealed without a test for a person, and the checkpoint doesn't know: the red check repeats
    # and leaves it to assert again, never registered (0.33.0).
    "sin afirmar sin registrar": ("red_check:sin_afirmar",),
    # The probe at the end ran and the checkpoint doesn't know: it runs again over HEAD.
    "prueba al final sin registrar": ("assert_scenarios:despues",),
    # The assertion's event is written and the checkpoint still waits for it: applied again.
    "afirmación sin registrar": ("pause:afirmacion",),
    # The branch moved to the assertion's commit and the checkpoint doesn't know: read from git.
    "afirmación commiteada sin registrar": ("commit_assertions:despues",),
    # The second run before asking about a test a person's test waits for (ADR-0026) outlives
    # Lictor in its clean clone: the clone goes, and the probe and its second run repeat.
    "segunda pasada a medias": ("assert_scenarios:segunda_pasada",),
    # Attempt 0 runs in a clean clone that outlives Lictor: the clone goes, and attempt 0
    # repeats with no agent call (0.36.0).
    "intento 0 a medias": ("red_check:head_durante",),
    # Attempt 0 sealed HEAD's driver with no commit, and the checkpoint doesn't know: it is
    # judged again, and sealed over HEAD again.
    "sello del intento 0 sin registrar": ("red_check:head_sellado",),
    # Attempt 0 rejected, and the checkpoint doesn't know: it is judged again, and its rejection
    # reaches the driver's one call.
    "rechazo del intento 0 sin registrar": ("red_check:head_rejected",),
    "informe": ("report:durante", "report:antes", "report:despues"),
    # A service up in a verification's clone when Lictor dies: its guard reads the end of its
    # input, runs `stop` and kills its group; the resume starts it again in a new clone (0.38.1).
    "servicios": (SERVICE_POINT,),
    # The consolidation at the end of the run (0.36.0): its call, verification and commit recover
    # as a refactor's, but over the whole work and with no scenario; its branch moved without the
    # checkpoint is read back from git (what it was asked and left), so that cell runs in a PR.
    "consolidación": (
        "commit_consolidation:durante",
        "consolidate:antes",
        "consolidate:durante",
        "consolidate:despues",
        "verify_consolidation:antes",
        "verify_consolidation:durante",
        "verify_consolidation:despues",
        "commit_consolidation:antes",
        "commit_consolidation:despues",
    ),
    # The check at the run's end (0.38.0) runs in a clean clone and its event is written before
    # the checkpoint: killed after it, the resume runs it again over the same HEAD, and the
    # report takes the last event; killed during it, the clone goes and it runs again.
    "final del run": ("verify_run:despues", "verify_run:antes", "verify_run:durante"),
}
REPRESENTATIVES = frozenset(points[0] for points in KILL_CLASSES.values())


@dataclass(frozen=True)
class Cell:
    """A row of the matrix: where it died and how it ended."""

    point: str
    mode: str
    relaunches: int
    exit_code: int
    greens: list[str]
    quarantined: list[str]


def _command(root: Path, tmp_path: Path, mode: str, *stall: str) -> list[str]:
    flags = tmp_path / "marcas"
    flags.mkdir(exist_ok=True)
    args = [str(root), str(tmp_path / "perfiles"), mode, str(flags), *stall]
    return [sys.executable, "-B", str(RUNNER), *args]


def _environment(
    *, in_place: bool = False, branch: str = "", decision: str = "", assertion: str = ""
) -> dict[str, str]:
    paths = [str(REPO_ROOT / "src"), str(REPO_ROOT)]
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(paths),
        "LICTOR_KILL_BRANCH": branch,
        "LICTOR_KILL_CONFLICT": decision,
        "LICTOR_KILL_ASSERT": assertion,
    }
    if in_place:
        env["LICTOR_KILL_IN_PLACE"] = "1"
    return env


def _stop_at(
    command: list[str], point: str, marker: Path, env: dict[str, str] | None = None
) -> subprocess.Popen[bytes]:
    """Launch a run and return once it stands still at `point`."""
    process = subprocess.Popen(
        command, env=env or _environment(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    )
    deadline = time.monotonic() + REACH_TIMEOUT_S
    while not marker.exists():
        if process.poll() is not None or time.monotonic() > deadline:
            output = process.stdout.read().decode() if process.stdout else ""
            process.kill()
            raise AssertionError(f"el proceso no llegó a {point}: {output}")
        time.sleep(0.02)
    return process


def _kill_at(root: Path, mode: str, point: str, marker: Path, **environment: Any) -> None:
    """Kill a run at `point`; the marker lives in the case's own directory, beside its flags.
    `environment` is `_environment`'s: in place, or with a decision or an assertion."""
    command = _command(root, marker.parent, mode, point, str(marker))
    process = _stop_at(command, point, marker, _environment(**environment))
    os.kill(process.pid, signal.SIGKILL)
    process.wait(timeout=30)
    require(
        process.returncode == -signal.SIGKILL, f"debía morir por la señal: {process.returncode}"
    )


def _relaunch(root: Path, tmp_path: Path, mode: str, **environment: Any) -> tuple[int, int]:
    """Run until it stops for good; a pause for quota is a stop like any other. `environment`
    is `_environment`'s: in place, or with a decision or an assertion."""
    for relaunches in range(1, MAX_RELAUNCHES + 1):
        finished = subprocess.run(
            _command(root, tmp_path, mode),
            env=_environment(**environment),
            capture_output=True,
            text=True,
            timeout=RESUME_TIMEOUT_S,
            check=False,
        )
        if finished.returncode != PAUSED:
            ended = (0, 30, SPEC_CONFLICT)
            assert finished.returncode in ended, finished.stdout + finished.stderr
            return finished.returncode, relaunches
    raise AssertionError("no terminó tras varias reanudaciones")


def _refactored(root: Path) -> list[str]:
    """The scenario of each refactor commit, oldest first (ADR-0010)."""
    subjects = git(root, "log", "--reverse", "--format=%s").splitlines()
    return [
        s.removeprefix("refactor(").split(")")[0] for s in subjects if s.startswith("refactor(")
    ]


def _consolidations(root: Path) -> int:
    """How many consolidation commits the branch has (0.36.0)."""
    subjects = git(root, "log", "--format=%s").splitlines()
    return subjects.count(CONSOLIDATION_SUBJECT)


def _record(cell: Cell) -> None:
    path = os.environ.get(MATRIX_ENV)
    if path:
        with Path(path).open("a", encoding="utf-8") as matrix:
            matrix.write(json.dumps(asdict(cell)) + "\n")


def _control_killed_midway(marker: Path) -> dict[str, str]:
    """A real command in progress: it outlives Lictor, as the kill leaves it orphaned."""
    script = (
        f"test -e {shlex.quote(str(marker))} || {{ touch {shlex.quote(str(marker))}; sleep 3; }}"
    )
    return {
        "id": "lento",
        "level": "L2",
        "run": f"sh -c {shlex.quote(script)}",
        "report": "exit-code",
    }


def _paused_for_its_conflict(root: Path, tmp_path: Path, mode: str = "conflicto") -> None:
    """The launch before the kill: it seals the driver with its conflict and pauses with 11, or,
    in the mode `afirmar`, pauses at its end for a person's assertion."""
    paused = subprocess.run(
        _command(root, tmp_path, mode),
        env=_environment(),
        capture_output=True,
        text=True,
        timeout=RESUME_TIMEOUT_S,
        check=False,
    )
    require(paused.returncode == SPEC_CONFLICT, paused.stdout + paused.stderr)


def _expected(mode: str, decision: str) -> tuple[int, list[str], list[str]]:
    """How a cell ends: a `hold` keeps its scenarios out of the run, which ends with 11."""
    if not decision.startswith("hold:"):
        return EXPECTED[mode]
    held = decision.removeprefix("hold:").split(",")
    return SPEC_CONFLICT, [sid for sid in ALL_GREEN if sid not in held], []


# A person's test of IVA-001 in a blocking control of its own (ADR-0026): it skips with its mark
# until IVA-001 is due, so the probe at the end runs it again before asking about IVA-001.
PERSON_TEST = "tests/personas/test_espera_iva.py"
PERSON_CONTROL = {
    "id": "personas",
    "level": "L2",
    "run": f"uv run pytest {PERSON_TEST} -q -p no:cacheprovider --junitxml {{out}}",
    "report": "junit",
}
PERSON_TEST_CODE = (
    '"""Lo que la persona espera del IVA general."""\n\n'
    "import os\n\nimport pytest\n\n\n"
    "def test_el_iva_general_llega() -> None:\n"
    '    if "IVA-001" not in os.environ.get("LICTOR_DUE", "").split():\n'
    '        pytest.skip("lictor: espera a IVA-001")\n'
)


def _waiting_for_iva_001(root: Path) -> None:
    write(root, PERSON_TEST, PERSON_TEST_CODE)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "test: lo que la persona espera de IVA-001")


def _second_passes(root: Path) -> frozenset[Path]:
    """The reports of every second run of the probe at the end the run has left so far."""
    runs = read_run_index(root)
    if not runs:
        return frozenset()
    found = (Path(runs[0].worktree) / ".lictor" / "runs").glob("*/assert*/waited/*/personas.xml")
    return frozenset(found)


def _second_run_proved_it(root: Path, point: str, left_by_the_kill: frozenset[Path]) -> None:
    """The person's test waited for IVA-001 before the run, and ran with it due at the end.

    Where the kill falls before the probe's checkpoint, only a pass after the kill counts: the
    killed process may have left one without a skip already (M2 of the review of 0.34.0 B), and
    a resume that lost `person_waits` would run none. After it, the probe isn't repeated.
    """
    if point == "assert_scenarios:segunda_pasada":
        assert left_by_the_kill, "the kill had to fall inside the second run"
    passes = _second_passes(root)
    if point in REPROBED:
        passes -= left_by_the_kill
        assert passes, "la reanudación debía repetir la segunda pasada"
    assert passes, "la segunda pasada debía dejar su informe"
    assert any("<skipped" not in path.read_text(encoding="utf-8") for path in passes)


def _reopened_by_hand(root: Path) -> None:
    """The code meets IVA-001, which a person asserted with `lictor register`; then its values
    change, and the code meets them too: a fresh driver's test passes, and only a person knows
    (0.33.0). The old registration carries `Lictor-Asserted-By`: it isn't this run's (I1)."""
    write(root, MODULE_PATH, GOOD_1)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "feat: IVA general, antes de Lictor")
    git(
        root,
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "registro",
        "--trailer",
        "Scenario: IVA-001",
        "--trailer",
        "Lictor-Asserted-By: Bea <bea@example.com>",
        "--trailer",
        "Lictor-Run: register-20261001-120000-0001",
    )
    feature = root / "features" / "iva.feature"
    old = "importe 100\n    Cuando calculo el IVA general\n    Entonces el total es 121"
    text = feature.read_text(encoding="utf-8")
    require(old in text, "el escenario IVA-001 debía tener sus valores de siempre")
    feature.write_text(
        text.replace(old, old.replace("100", "200").replace("121", "242")), encoding="utf-8"
    )
    git(root, "commit", "-qam", "spec: IVA general sobre 200")


def _matrix() -> list[Any]:
    """Each point as a cell of its class (`kill/<class>`), whose first point runs in a PR.

    A point no class names gets none, and `test_repro_layers.py` fails on it.
    """
    class_of = {point: name for name, points in KILL_CLASSES.items() for point in points}
    return [
        pytest.param(
            point,
            marks=[
                pytest.mark.mechanism(
                    f"{KILL_PREFIX}{class_of[point]}", pr=point in REPRESENTATIVES
                )
            ]
            if point in class_of
            else [],
        )
        for point in POINTS
    ]


def _run_end_verified(worktree: Path) -> None:
    """The check at the run's end ran over its last HEAD, and nothing blocked (0.38.0)."""
    verified = [e["data"] for e in events_of(worktree, "run.verified")]
    assert verified, "the check at the run's end ran over its last HEAD"
    assert all(data["blocked"] == [] for data in verified)


def _no_service_left(worktree: Path) -> None:
    """No instance the run started lives or answers once the run ended (0.38.1)."""
    instances = service_instances(worktree)
    assert [pid for pid, _ in instances if process_alive(pid)] == []
    assert [port for _, port in instances if port_answers(port)] == []


@pytest.mark.parametrize("point", _matrix())
def test_kill_9_at_every_node_loses_nothing_and_invents_nothing(
    make_project: ProjectFactory, tmp_path: Path, point: str
) -> None:
    node = point.split(":", maxsplit=1)[0]
    mode = "conflicto" if point in DECISION_POINTS else MODE_BY_NODE.get(node, "verde")
    mode = "afirmar" if point in ASSERT_POINTS else mode
    mode = "reparar" if point in REPAIR_POINTS else mode
    mode = HEAD_POINTS.get(point, mode)
    mode = "servicio" if point == SERVICE_POINT else mode
    marker = tmp_path / "alcanzado"
    in_a_command = point == "verify:durante"
    extra = [_control_killed_midway(marker)] if in_a_command else []
    extra += [PERSON_CONTROL] if mode == "afirmar" else []
    root = make_project(
        extra_controls=extra or None,
        config_changes=CONFIG_BY_MODE.get(mode),
    )

    if mode == "afirmar":
        _waiting_for_iva_001(root)
        _reopened_by_hand(root)
    if mode in HEAD_DRIVER_CALLS:
        _a_person_wrote_the_driver(root, complete=mode == "head")
    if mode == "servicio":
        with_service(root, tmp_path / "parados")
    head = git(root, "rev-parse", "HEAD")

    exit_code, relaunches, left_by_the_kill = _kill_and_relaunch(
        root, tmp_path, mode, point, marker
    )

    runs = read_run_index(root)
    assert len(runs) == 1, "la reanudación debía encontrar la ejecución, no empezar otra"
    worktree = Path(runs[0].worktree)
    expected_code, expected_greens, expected_quarantine = _expected(
        mode, CONFLICT_POINTS.get(point, ("", ""))[1]
    )
    assert exit_code == expected_code
    assert green_ids(worktree) == expected_greens, "ni commits dobles ni verdes perdidos"
    assert false_greens(worktree) == []
    assert sorted(set(quarantined(worktree))) == expected_quarantine
    expected_refactors = expected_greens if mode == "refactor" else []
    assert _refactored(worktree) == expected_refactors, "un refactor por verde, ni doble ni perdido"
    consolidated = 1 if mode == "consolidate" else 0
    assert _consolidations(worktree) == consolidated, "una consolidación, ni doble ni perdida"
    assert not git(worktree, "status", "--short"), "no debe quedar nada a medias en el árbol"
    assert (worktree / ".lictor" / "report.md").is_file()
    if mode == "run_stage":
        _run_end_verified(worktree)
    if mode == "reparar":
        _repaired_twice_from_one_tree(worktree)
    if mode in HEAD_DRIVER_CALLS:
        _heads_driver_judged_first(worktree, HEAD_DRIVER_CALLS[mode])
    if mode == "servicio":
        _no_service_left(worktree)
    if mode == "afirmar":
        _second_run_proved_it(root, point, left_by_the_kill)
        message = git(worktree, "log", "-1", "--format=%B")
        assert "Lictor-Asserted-By: " in message, "lo afirmó una persona, una vez"
        assert f"Lictor-Run: {runs[0].run_id}" in message
    assert git(root, "rev-parse", "HEAD") == head, "el checkout de la persona no se toca"
    assert not git(root, "status", "--short")
    _record(
        Cell(
            point,
            mode,
            relaunches,
            exit_code,
            green_ids(worktree),
            sorted(set(quarantined(worktree))),
        )
    )


# HEAD's driver without IVA-003's test, which it names only in a comment: the hint says it holds
# the driver, and attempt 0's mapping rejects it.
_WITHOUT_IVA_003 = DRIVER.replace(
    '@scenario(FEATURE, "Importe negativo")\ndef test_iva_003():\n    pass\n\n\n',
    "# test_iva_003: por escribir\n\n\n",
)


def _a_person_wrote_the_driver(root: Path, *, complete: bool) -> None:
    """Before the run, a person committed the interface and the driver of every scenario, or of
    all but IVA-003, which the driver only names (0.36.0)."""
    require(_WITHOUT_IVA_003 != DRIVER, "the driver had to lose IVA-003's test")
    write(root, MODULE_PATH, STUB)
    write(root, DRIVER_PATH, DRIVER if complete else _WITHOUT_IVA_003)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "test: el driver, escrito por una persona")


def _heads_driver_judged_first(worktree: Path, calls: int) -> None:
    """Attempt 0 judged HEAD's driver before any call, and no relaunch called the agent again
    nor made a driver commit for a driver HEAD holds."""
    planned = [e["data"]["head_first"] for e in events_of(worktree, "driver.planned")]
    assert planned == [True]
    started = [e["data"] for e in events_of(worktree, "agent.started")]
    assert len([d for d in started if d["role"] == "driver"]) == calls
    subjects = git(worktree, "log", "--format=%s").splitlines()
    assert subjects.count("chore(lictor): driver de aceptación") == calls
    sealed = events_of(worktree, "driver.sealed")
    assert sealed, "sealed once at least: a relaunch may seal it again"
    assert {e["data"]["attempt"] for e in sealed} == {calls}


def _service_gone(marker: Path, stopped: Path) -> None:
    """Within a few seconds of the SIGKILL to Lictor, the service, its guard and its port are
    gone, and its `stop` ran: the guard read the end of its input (D1)."""
    facts = json.loads(marker.read_text(encoding="utf-8"))
    deadline = time.monotonic() + SERVICE_GONE_S
    while time.monotonic() < deadline and (
        process_alive(facts["pid"]) or process_alive(facts["group"]) or port_answers(facts["port"])
    ):
        time.sleep(0.1)
    assert not process_alive(facts["pid"]), "the service outlived Lictor"
    assert not process_alive(facts["group"]), "the guard outlived Lictor"
    assert not port_answers(facts["port"]), "its port still answers"
    assert f"parado {facts['port']}" in stopped.read_text(encoding="utf-8").splitlines()


def _repaired_twice_from_one_tree(worktree: Path) -> None:
    """The killed retry and its resume started from the same attempt, never from HEAD, and the
    red check after the resume measured the repair against that tree (`driver_from` survives
    the kill)."""
    started = [e["data"] for e in events_of(worktree, "agent.started")]
    retries = [d for d in started if d["role"] == "driver" and d["attempt"] == 2]
    assert len(retries) == 2, "the killed call and the one the resume repeated"
    assert {d["from"] for d in retries} != {"HEAD"}
    assert len({d["from"] for d in retries}) == 1
    assert [d["repairs"] for d in retries] == [1, 1]
    measured = [e["data"] for e in events_of(worktree, "driver.measured")]
    # The first attempt, cut by L0, is measured as a whole one (P-A4 of the 0.33.0 pass).
    assert [m["repair"]["from_tree"] for m in measured] == [None, retries[0]["from"]]


def _kill_and_relaunch(
    root: Path, tmp_path: Path, mode: str, point: str, marker: Path
) -> tuple[int, int, frozenset[Path]]:
    """Kill the run at `point`, with the answer its point brings, and relaunch it to its end.

    A run killed before its assertion's pause pauses on the relaunch with 11; then the person's
    launch asserts, and the run ends. It also gives the second runs' reports the kill left.
    """
    in_a_command = point == "verify:durante"
    conflict = CONFLICT_POINTS.get(point, ("", ""))
    asserting = ASSERT_POINTS.get(point, ("", ""))
    if conflict[0]:
        _paused_for_its_conflict(root, tmp_path)
    if asserting[0]:
        _paused_for_its_conflict(root, tmp_path, mode)
    stall = "" if in_a_command else point
    _kill_at(root, mode, stall, marker, decision=conflict[0], assertion=asserting[0])
    if point == SERVICE_POINT:
        _service_gone(marker, tmp_path / "parados")
    left_by_the_kill = _second_passes(root)
    exit_code, relaunches = _relaunch(
        root, tmp_path, mode, decision=conflict[1], assertion=asserting[1]
    )
    if mode == "afirmar" and exit_code == SPEC_CONFLICT:
        exit_code, more = _relaunch(root, tmp_path, mode, assertion=ASSERTED)
        relaunches += more
    return exit_code, relaunches, left_by_the_kill


def _launch(root: Path, tmp_path: Path, decision: str = "") -> subprocess.CompletedProcess[str]:
    """One launch in mode `conflicto`, as a person relaunches it, with or without a decision."""
    return subprocess.run(
        _command(root, tmp_path, "conflicto"),
        env=_environment(decision=decision),
        capture_output=True,
        text=True,
        timeout=RESUME_TIMEOUT_S,
        check=False,
    )


@pytest.mark.mechanism("kill/pausa sin interrupción")
def test_kill_9_short_of_the_conflicts_interrupt_then_no_decision_pauses_as_the_first_launch(
    make_project: ProjectFactory, tmp_path: Path
) -> None:
    """I2 of the code review of 0.32.0: relaunched without a decision it exited 11 pointing to a
    `report.md` nobody built, with no `run.stopped` in the journal. It records the pause and
    rebuilds the report once, as the first launch would have; then it waits, writing nothing."""
    root = make_project()
    _kill_at(root, "conflicto", "pause:sellado", tmp_path / "alcanzado")
    worktree = Path(read_run_index(root)[0].worktree)
    require(not events_of(worktree, "run.stopped"), "debía morir antes de la pausa")

    paused = _launch(root, tmp_path)

    assert paused.returncode == SPEC_CONFLICT, paused.stdout + paused.stderr
    [stop] = events_of(worktree, "run.stopped")
    assert stop["data"]["pause"] == "sealed_conflict"
    assert stop["data"]["pending"] == ["IVA-001"]
    report = (worktree / ".lictor" / "report.md").read_text(encoding="utf-8")
    assert "Destino: sellado; pausa con 11 para que decida una persona." in report
    assert f"Detalle en {worktree / '.lictor' / 'report.md'}" in paused.stderr
    journal = (worktree / ".lictor" / "journal.jsonl").read_bytes()

    again = _launch(root, tmp_path)

    assert again.returncode == SPEC_CONFLICT
    assert (worktree / ".lictor" / "journal.jsonl").read_bytes() == journal, "it writes nothing"
    assert _launch(root, tmp_path, "dismiss").returncode == 0
    assert green_ids(worktree) == ALL_GREEN
    assert false_greens(worktree) == []


@pytest.mark.mechanism("kill/decisión sin registrar")
def test_kill_9_before_the_decisions_checkpoint_keeps_the_decision_the_journal_has(
    make_project: ProjectFactory, tmp_path: Path
) -> None:
    """M2 of the code review of 0.32.0: killed after `conflict.decided` and before its
    checkpoint, another decision was applied and the journal kept both. The journal's is the
    decision taken: another one is 10 writing nothing, and a relaunch without one applies it."""
    root = make_project()
    _paused_for_its_conflict(root, tmp_path)
    _kill_at(root, "conflicto", "pause:decision", tmp_path / "alcanzado", decision="hold:IVA-001")
    worktree = Path(read_run_index(root)[0].worktree)
    journal = (worktree / ".lictor" / "journal.jsonl").read_bytes()

    other = _launch(root, tmp_path, "dismiss")

    assert other.returncode == 10, other.stdout + other.stderr
    assert "(`--conflict hold --hold IVA-001`)" in other.stderr
    assert (worktree / ".lictor" / "journal.jsonl").read_bytes() == journal
    assert _launch(root, tmp_path).returncode == SPEC_CONFLICT
    assert green_ids(worktree) == ["IVA-002", "IVA-003"], "IVA-001 held, not even a collateral"
    assert {e["data"]["decision"] for e in events_of(worktree, "conflict.decided")} == {"hold"}
    assert false_greens(worktree) == []


@pytest.mark.mechanism("kill/rama movida sin registrar")
def test_kill_9_while_the_baseline_registers_a_collateral_green(
    make_project: ProjectFactory, tmp_path: Path
) -> None:
    """The branch moved inside the red check and the checkpoint never heard of it."""
    root = make_project()
    require(
        _relaunch(root, tmp_path, "cuarentena", in_place=True)[0] == 30,
        "IVA-003 debía quedar en cuarentena",
    )
    write(root, MODULE_PATH, GOOD_3)
    git(root, "commit", "-q", "-am", "feat: importe negativo a mano")
    point = "red_check:registro"

    _kill_at(root, "verde", point, tmp_path / "alcanzado", in_place=True)
    killed_head = git(root, "rev-parse", "HEAD").strip()
    require(
        "Lictor-Collateral" in git(root, "log", "-1", "--format=%B"),
        "debía morir con el registro ya en la rama",
    )
    exit_code, relaunches = _relaunch(root, tmp_path, "verde", in_place=True)

    assert exit_code == 0
    assert green_ids(root) == ALL_GREEN, "ni commits dobles ni verdes perdidos"
    assert git(root, "rev-parse", "HEAD").strip() == killed_head
    assert false_greens(root) == []
    assert not git(root, "status", "--short")
    assert not [e for e in events_of(root, "run.stopped") if e["data"]["exit_code"] == 10]
    _record(Cell(point, "linea-base", relaunches, exit_code, green_ids(root), []))


@pytest.mark.mechanism("kill/intento 0 a medias")
def test_kill_9_in_the_red_check_of_a_run_with_nothing_pending_calls_no_agent(
    make_project: ProjectFactory, tmp_path: Path
) -> None:
    """Fable's review of #116: a run with nothing pending, killed while HEAD's driver runs, is
    relaunched to 0 running the greens on HEAD again, and no agent is called on either launch."""
    root = make_project()
    require(_relaunch(root, tmp_path, "verde", in_place=True)[0] == 0, "todo debía quedar verde")
    calls = len(events_of(root, "agent.started"))
    head = git(root, "rev-parse", "HEAD")
    point = "red_check:durante"

    _kill_at(root, "verde", point, tmp_path / "alcanzado", in_place=True)
    exit_code, relaunches = _relaunch(root, tmp_path, "verde", in_place=True)

    assert exit_code == 0
    assert len(events_of(root, "agent.started")) == calls, "ningún agente en ningún lanzamiento"
    assert events_of(root, "run.finished")[-1]["data"]["reason"].startswith("Nada pendiente")
    assert git(root, "rev-parse", "HEAD") == head, "nada que escribir"
    assert green_ids(root) == ALL_GREEN
    assert false_greens(root) == []
    assert not git(root, "status", "--short")
    _record(Cell(point, "nada-pendiente", relaunches, exit_code, green_ids(root), []))


@pytest.mark.mechanism("lifecycle/git-lock-left", pr=True)
def test_a_lock_left_by_a_killed_git_stops_and_explains(
    make_project: ProjectFactory, tmp_path: Path
) -> None:
    """Killing the whole group can take git with it: its lock stays, and nothing else is lost."""
    root = make_project()
    marker = tmp_path / "alcanzado"
    _kill_at(root, "verde", "commit:antes", marker, in_place=True)
    lock = root / ".git" / "index.lock"
    write(root, ".git/index.lock", "")

    stopped = subprocess.run(
        _command(root, tmp_path, "verde"),
        env=_environment(in_place=True),
        capture_output=True,
        text=True,
        timeout=RESUME_TIMEOUT_S,
        check=False,
    )

    assert stopped.returncode == 10
    assert "index.lock" in events_of(root, "run.stopped")[-1]["data"]["reason"]
    lock.unlink()
    assert _relaunch(root, tmp_path, "verde", in_place=True)[0] == 0
    assert green_ids(root) == ALL_GREEN


@pytest.mark.mechanism("isolation/one-run-per-worktree", pr=True)
def test_a_second_run_is_refused_without_touching_the_first(
    make_project: ProjectFactory, tmp_path: Path
) -> None:
    """Without a lock the second one swept the copy and the clone the first one was using."""
    root = make_project()
    marker = tmp_path / "alcanzado"
    release = tmp_path / "suelta"
    point = "implement:durante"
    command = _command(root, tmp_path, "verde", point, str(marker), str(release))
    first = _stop_at(command, point, marker)
    worktree = run_worktree(root, read_run_index(root)[0].branch)
    try:
        journal = (worktree / ".lictor" / "journal.jsonl").read_bytes()
        second = subprocess.run(
            _command(root, tmp_path, "verde"),
            env=_environment(),
            capture_output=True,
            text=True,
            timeout=RESUME_TIMEOUT_S,
            check=False,
        )

        assert second.returncode == 10, second.stdout + second.stderr
        assert "otra ejecución" in second.stderr
        assert "--branch" in second.stderr, "desde el checkout, dice cómo lanzar otra en paralelo"
        assert list(_scratch_root(worktree).glob("work-*")), "la copia del agente debía seguir ahí"
        assert (worktree / ".lictor" / "journal.jsonl").read_bytes() == journal
    finally:
        release.touch()
    output, _ = first.communicate(timeout=RESUME_TIMEOUT_S)

    assert first.returncode == 0, output.decode()
    assert green_ids(worktree) == ALL_GREEN
    assert false_greens(worktree) == []
    assert not events_of(worktree, "state.tampered")
