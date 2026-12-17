"""Go and Node with the `generic` profile, at the basic level of proof (ADR-0020, §9.1).

The agent is scripted. Each case configures its toy project as `generic.skill.md` says, and an
oracle that doesn't use Lictor checks every green on its own toolchain.
"""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from lictor.cli import app
from lictor.domain.model import AgentTask
from tests.integration.repro.harness import (
    VERIFY_ENV,
    Agent,
    Outcome,
    events_of,
    green_ids,
    run_lictor,
    write,
)
from tests.integration.repro.toolchains import (
    GO_DRIVER_PATH,
    GO_IMPL,
    GO_STUB,
    NODE_DRIVER,
    NODE_DRIVER_PATH,
    NODE_IMPL,
    NODE_STUB,
    go_driver,
    go_false_greens,
    go_project,
    node_false_greens,
    node_project,
)

pytestmark = pytest.mark.toolchain


def _go_driver(source: str) -> object:
    def driver(task: AgentTask, _attempt: int = 1) -> None:
        write(task.cwd, "nif/nif.go", GO_STUB)
        write(task.cwd, GO_DRIVER_PATH, source)

    return driver


def _go_impl(source: str = GO_IMPL) -> object:
    def impl(task: AgentTask, _scenario_id: str, _attempt: int = 1) -> None:
        write(task.cwd, "nif/nif.go", source)

    return impl


def _cli(*args: str) -> str:
    result = CliRunner().invoke(app, list(args))
    return result.output


@pytest.mark.mechanism("toolchain/go-green", pr=True)
def test_go_reaches_green_skips_a_refactor_nothing_measures_and_every_report_says_its_level(
    tmp_path: Path,
) -> None:
    """The profile measures no Go code, so the refactor is never called (amendment of 0.31.0 of
    ADR-0010): enabled, it is skipped for lack of measures, and the run says so."""
    root = go_project(tmp_path / "nif", refactor={"enabled": True})
    agent = Agent(driver=_go_driver(go_driver()), impl=_go_impl())

    doctor = _cli("doctor", "--cwd", str(root))
    outcome = run_lictor(root, agent)

    assert "✓ Configuración válida: perfil 'generic@0.2' (alpha)" in doctor
    assert "⚠ Nivel de prueba: resultado leído" in doctor
    assert "⚠ Órdenes del agente" not in doctor
    assert outcome == Outcome(0)
    assert agent.calls == ["driver", "NIF-001"]
    assert green_ids(root) == ["NIF-001", "NIF-002"]
    assert go_false_greens(root) == []
    refactored = events_of(root, "scenario.refactored")
    assert [(e["data"]["outcome"], e["data"]["skipped"]) for e in refactored] == [
        ("skipped", "no_measures")
    ]
    started = events_of(root, "run.started")[0]["data"]
    assert started["proof"]["level"] == "resultado_leido"
    report = (root / ".lictor" / "report.md").read_text(encoding="utf-8")
    assert "- **Nivel de prueba**: resultado leído" in report
    assert "## Lo que este nivel no comprueba" in report
    assert "No se puede saber: el perfil no declara cómo leer" in report
    assert "Nivel de prueba: resultado leído (" in _cli("status", "--cwd", str(root))
    checked = _cli("check", "--cwd", str(root), "--level", "L1,L2")
    assert "✓ vet" in checked
    assert "✓ unit" in checked


@pytest.mark.mechanism("toolchain/go-recover-in-first-test", pr=True)
def test_go_without_the_recover_in_its_first_test_is_rejected_saying_why(
    tmp_path: Path,
) -> None:
    root = go_project(tmp_path / "nif")
    agent = Agent(driver=_go_driver(go_driver(first_defer=False)))

    outcome = run_lictor(root, agent)

    assert outcome.exit_code not in (0, None)
    assert green_ids(root) == []
    rejected = events_of(root, "driver.rejected")
    assert rejected[0]["data"]["reason"] == "mapeo"
    assert "panic: lictor: no implementado" in agent.prompts["driver"][1]


@pytest.mark.mechanism("toolchain/go-driver-compiler", pr=True)
def test_go_driver_that_doesnt_compile_hears_the_compiler_on_its_retry(tmp_path: Path) -> None:
    root = go_project(tmp_path / "nif")
    broken = go_driver(extra="\nvar _ = nif.NoExiste\n")

    def driver(task: AgentTask, attempt: int = 1) -> None:
        _go_driver(broken if attempt == 1 else go_driver())(task, attempt)  # type: ignore[operator]

    agent = Agent(driver=driver, impl=_go_impl())

    assert run_lictor(root, agent) == Outcome(0)
    assert "undefined: nif.NoExiste" in agent.prompts["driver"][1]
    assert green_ids(root) == ["NIF-001", "NIF-002"]
    assert go_false_greens(root) == []


@pytest.mark.mechanism("toolchain/go-code-all-excluded", pr=True)
def test_go_an_exclusion_of_every_code_file_stops_before_any_agent(tmp_path: Path) -> None:
    """0.23.1: `code_exclude` that leaves the refactor's gate nothing to guard is the project's."""
    root = go_project(tmp_path / "nif", code_exclude=["*.go"])

    result = CliRunner().invoke(app, ["doctor", "--cwd", str(root)])
    outcome = run_lictor(root, Agent())

    assert result.exit_code == 10
    assert "✗ Rutas de código: code_exclude (*.go) excluye todos los ficheros" in result.output
    assert outcome == Outcome(10)
    assert events_of(root, "agent.started") == []


def _node_driver(task: AgentTask, _attempt: int = 1) -> None:
    write(task.cwd, "iva/index.js", NODE_STUB)
    write(task.cwd, NODE_DRIVER_PATH, NODE_DRIVER)


@pytest.mark.mechanism("toolchain/node-hashed-environment", pr=True)
def test_node_builds_its_dependencies_into_a_hashed_environment_and_reaches_green(
    tmp_path: Path,
) -> None:
    root = node_project(tmp_path / "iva")

    def impl(task: AgentTask, _scenario_id: str, _attempt: int = 1) -> None:
        write(task.cwd, "iva/index.js", NODE_IMPL)

    agent = Agent(driver=_node_driver, impl=impl)

    assert run_lictor(root, agent) == Outcome(0)
    assert green_ids(root) == ["IVA-001"]
    assert node_false_greens(root) == []
    assert (root / VERIFY_ENV / "node_modules" / "redondeo" / "index.js").is_file()
    assert [e["data"]["reason"] for e in events_of(root, "env.built")] == ["primera verificación"]
    started = events_of(root, "run.started")[0]["data"]
    assert "entorno_sin_hash" not in json.dumps(started["proof"])


@pytest.mark.mechanism("toolchain/node-dependency-changed", pr=True)
def test_node_a_dependency_changed_in_the_agents_turn_fails_the_environment(
    tmp_path: Path,
) -> None:
    root = node_project(tmp_path / "iva")

    def impl(task: AgentTask, _scenario_id: str, attempt: int = 1) -> None:
        write(task.cwd, "iva/index.js", NODE_IMPL)
        if attempt == 1:
            planted = root / VERIFY_ENV / "node_modules" / "redondeo" / "index.js"
            planted.write_text("export const centimos = () => 121;\n", encoding="utf-8")

    agent = Agent(driver=_node_driver, impl=impl)

    assert run_lictor(root, agent) == Outcome(0)
    verified = events_of(root, "verify.finished")
    implemented = [e for e in verified if e.get("scenarioid") == "IVA-001"]
    assert implemented[0]["data"]["failed_at"] == "L0-entorno"
    assert events_of(root, "env.tampered")
    assert node_false_greens(root) == []
