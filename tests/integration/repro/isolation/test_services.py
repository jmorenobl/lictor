"""0.38.1: services that some verification commands need, started by Lictor in each clone.

The project declares an HTTP service `api`, a control `servicio` that asks it, and an acceptance
that asks it before its tests. Lictor starts it in each verification's clone, with ports of its
own, resets it between the two commands when it can, and nothing of it outlives the run.
"""

import json
import subprocess
from pathlib import Path

import pytest

from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    Agent,
    Outcome,
    events_of,
    false_greens,
    green_ids,
    port_answers,
    process_alive,
    run_lictor,
    run_worktree,
    service_instances,
    with_service,
)
from tests.integration.repro.isolation.test_phase4_recovery import (
    RESUME_TIMEOUT_S,
    SERVICE_POINT,
    _command,
    _environment,
    _stop_at,
)

ALL_GREEN = ["IVA-001", "IVA-002", "IVA-003"]


def _nothing_left(root: Path, stopped: Path) -> list[tuple[int, int]]:
    """Every instance the logs name is gone, its port free, and its `stop` ran."""
    instances = service_instances(root)
    assert instances, "the run had to start the service"
    assert [pid for pid, _ in instances if process_alive(pid)] == []
    assert [port for _, port in instances if port_answers(port)] == []
    assert len(stopped.read_text(encoding="utf-8").splitlines()) == len(instances)
    return instances


@pytest.mark.mechanism("isolation/services", pr=True)
def test_a_shared_service_starts_once_per_verification(
    make_project: ProjectFactory, tmp_path: Path
) -> None:
    root = make_project()
    stopped = tmp_path / "parados"
    with_service(root, stopped)

    assert run_lictor(root, Agent()) == Outcome(0)

    assert green_ids(root) == ALL_GREEN
    finished = [e["data"] for e in events_of(root, "verify.finished")]
    assert finished
    assert [d["services"] for d in finished] == [{"api": _once_reset(d)} for d in finished]
    measured = events_of(root, "driver.measured")
    assert measured[-1]["data"]["services"]["api"]["starts"] >= 1
    instances = _nothing_left(root, stopped)
    assert len({port for _, port in instances}) > 1, "each instance gets a port of its own"
    assert false_greens(root) == []


def _once_reset(data: dict[str, object]) -> dict[str, object]:
    """What one verification's `api` did: one start, one reset, the times it took."""
    services = data["services"]
    assert isinstance(services, dict)
    used = services["api"]
    assert isinstance(used, dict)
    assert (used["starts"], used["resets"]) == (1, 1)
    return used


@pytest.mark.mechanism("isolation/services")
def test_an_unshareable_service_starts_per_command(
    make_project: ProjectFactory, tmp_path: Path
) -> None:
    root = make_project()
    stopped = tmp_path / "parados"
    with_service(root, stopped, reset=False)

    assert run_lictor(root, Agent()) == Outcome(0)

    finished = [e["data"]["services"]["api"] for e in events_of(root, "verify.finished")]
    assert finished
    assert [used["starts"] for used in finished] == [2] * len(finished)
    assert all("resets" not in used for used in finished)
    _nothing_left(root, stopped)
    assert false_greens(root) == []


@pytest.mark.mechanism("isolation/services")
def test_a_service_that_never_answers_stops_the_run_before_any_call(
    make_project: ProjectFactory, tmp_path: Path
) -> None:
    """D6: HEAD's controls start it and it never answers: the run stops with 10, the agent
    never called, and nothing of the service left."""
    root = make_project()
    stopped = tmp_path / "parados"
    with_service(root, stopped, ready="scripts/nunca.py", ready_timeout_s=2)
    agent = Agent()

    outcome = run_lictor(root, agent)

    assert outcome == Outcome(10)
    assert agent.calls == []
    [stop] = events_of(root, "run.stopped") or events_of(root, "run.finished")
    assert "El servicio 'api' no estuvo listo" in str(stop["data"])
    _nothing_left(root, stopped)


@pytest.mark.mechanism("isolation/services")
def test_two_runs_at_once_do_not_share_a_port(make_project: ProjectFactory, tmp_path: Path) -> None:
    """Both stand still with their service up in a verification: each has a port of its own,
    and both end green with nothing of their services left."""
    root = make_project()
    stopped = tmp_path / "parados"
    with_service(root, stopped)
    release = tmp_path / "suelta"
    runs: dict[str, subprocess.Popen[bytes]] = {}
    facts: dict[str, dict[str, int]] = {}
    try:
        for name in ("a", "b"):
            marker = tmp_path / f"alcanzado-{name}"
            flags = tmp_path / name
            flags.mkdir()
            command = _command(root, tmp_path, "servicio", SERVICE_POINT, str(marker), str(release))
            command[command.index(str(tmp_path / "marcas"))] = str(flags)
            runs[name] = _stop_at(command, SERVICE_POINT, marker, _environment(branch=name))
            facts[name] = json.loads(marker.read_text(encoding="utf-8"))
        assert facts["a"]["port"] != facts["b"]["port"]
        assert all(port_answers(found["port"]) for found in facts.values())
    finally:
        release.touch()
    outputs = {
        name: process.communicate(timeout=RESUME_TIMEOUT_S)[0] for name, process in runs.items()
    }

    for name, process in runs.items():
        assert process.returncode == 0, outputs[name].decode()
        worktree = run_worktree(root, f"lictor/{name}")
        assert green_ids(worktree) == ALL_GREEN
        assert false_greens(worktree) == []
        instances = service_instances(worktree)
        assert [pid for pid, _ in instances if process_alive(pid)] == []
        assert [port for _, port in instances if port_answers(port)] == []
