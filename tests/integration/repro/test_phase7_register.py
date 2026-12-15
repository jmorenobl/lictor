"""Phase 7: adopting Lictor in a project whose code already meets some scenarios."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from lictor.cli import app
from lictor.domain.model import AgentStatus, AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    DRIVER,
    DRIVER_PATH,
    GOOD_1,
    MODULE_PATH,
    UNIT_TEST,
    Agent,
    events_of,
    false_greens,
    git,
    good_impl,
    require,
    run_lictor,
    write,
)
from tests.integration.repro.mechanisms import cells


def _register(root: Path, *args: str) -> tuple[int, str]:
    result = CliRunner().invoke(app, ["register", "--cwd", str(root), *args])
    return result.exit_code, result.output


def _with_iva_001_done(make_project: ProjectFactory) -> Path:
    """demo-iva whose code already meets IVA-001: the others are still stubs."""
    root = make_project()
    write(root, MODULE_PATH, GOOD_1)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "feat: IVA general, antes de Lictor")
    return root


def _driver_over_existing_code(task: AgentTask, _attempt: int = 1) -> None:
    """A driver for a project with code: tests and nothing else, the code stays as it is."""
    write(task.cwd, DRIVER_PATH, DRIVER)
    write(task.cwd, "tests/unit/test_smoke.py", UNIT_TEST)


def _with_iva_001_and_its_test(make_project: ProjectFactory) -> Path:
    """demo-iva whose code meets IVA-001, with the test a person wrote for it (0.33.0)."""
    root = _with_iva_001_done(make_project)
    write(root, DRIVER_PATH, DRIVER)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "test: aceptación escrita a mano")
    return root


def _reopened(make_project: ProjectFactory) -> Path:
    """IVA-001 registered, then its values changed: the code and its test meet them too."""
    root = _with_iva_001_and_its_test(make_project)
    require(_register(root, "IVA-001")[0] == 0, "IVA-001 debía quedar probado")
    feature = root / "features" / "iva.feature"
    old = "importe 100\n    Cuando calculo el IVA general\n    Entonces el total es 121"
    text = feature.read_text(encoding="utf-8")
    require(old in text, "el escenario IVA-001 debía tener sus valores de siempre")
    feature.write_text(
        text.replace(old, old.replace("100", "200").replace("121", "242")), encoding="utf-8"
    )
    git(root, "commit", "-qam", "spec: IVA general sobre 200")
    return root


@pytest.mark.mechanism("register/proof", pr=True)
def test_what_the_interface_proves_is_registered_without_asking(
    make_project: ProjectFactory,
) -> None:
    """0.33.0: the test a person wrote goes through the impostor of the interface, as a fresh
    driver's would; proved, nobody has to assert it, not even without a terminal."""
    root = _with_iva_001_and_its_test(make_project)
    head = git(root, "rev-parse", "HEAD")

    code, output = _register(root, "IVA-001")

    assert code == 0, output
    assert "probados por la interfaz: IVA-001. No hace falta que los afirmes." in output
    assert "Afirmas" not in output
    assert git(root, "rev-parse", "HEAD^") == head
    message = git(root, "log", "-1", "--format=%B")
    assert "Scenario: IVA-001" in message
    assert "Lictor-Proof: interfaz" in message
    assert "Lictor-Run: register-" in message
    assert "Lictor-Asserted-By" not in message
    assert "Test escrito por una persona: no juzgado frente al rojo." in message
    assert false_greens(root) == []


@pytest.mark.mechanism("register/proof")
def test_a_reopened_test_is_a_persons_to_assert(make_project: ProjectFactory) -> None:
    """Only a person knows the change was only of wording: the interface never judges it."""
    root = _reopened(make_project)

    code, output = _register(root, "IVA-001", "--yes")

    assert code == 0, output
    assert (
        "- Afirmas que solo cambió la redacción de IVA-001; su test `test_iva_001` sigue "
        "pasando; el test lo escribió una persona: Lictor no lo ha juzgado frente al rojo."
    ) in output
    message = git(root, "log", "-1", "--format=%B")
    assert "Lictor-Asserted-By: Test User <test@example.com>" in message
    assert "Lictor-Run: register-" in message
    assert "momento: lictor register." in message
    assert false_greens(root) == []


@pytest.mark.mechanism("register/proof")
def test_a_scenario_without_a_test_is_sent_to_the_run(make_project: ProjectFactory) -> None:
    root = _with_iva_001_done(make_project)
    without = DRIVER.replace(
        '@scenario(FEATURE, "IVA general")\ndef test_iva_001():\n    pass\n', ""
    )
    write(root, DRIVER_PATH, without)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "test: aceptación de IVA-002 y IVA-003")
    head = git(root, "rev-parse", "HEAD")

    code, output = _register(root, "IVA-001", "--yes")

    assert code == 10
    assert (
        "IVA-001 no tiene test en HEAD. Si el código ya lo cumple, lanza `lictor run`: su driver "
        "escribirá el test y, si Lictor no puede probarlo, el run te preguntará al final"
    ) in " ".join(output.split())
    assert git(root, "rev-parse", "HEAD") == head


@pytest.mark.mechanism("register/proof")
def test_without_registering_lictor_proves_what_the_code_already_meets(
    make_project: ProjectFactory,
) -> None:
    """ADR-0011: the impostor of the interface proves IVA-001's test reads the result (F58)."""
    root = _with_iva_001_done(make_project)
    agent = Agent(driver=_driver_over_existing_code)

    outcome = run_lictor(root, agent)

    assert outcome.exit_code == 0
    assert agent.calls == ["driver", "IVA-002", "IVA-003"]
    [proved] = [e for e in events_of(root, "scenario.green") if e["data"].get("proof")]
    assert (proved["scenarioid"], proved["data"]["proof"]) == ("IVA-001", "interface")
    assert events_of(root, "driver.rejected") == []
    assert false_greens(root) == []


@pytest.mark.parametrize(
    ("ids", "expected"),
    cells(
        "register/preconditions",
        [
            (["IVA-404"], "No existe el escenario IVA-404"),
            (["IVA-001", "IVA-404"], "No existe el escenario IVA-404"),
        ],
        pr=0,
    ),
)
def test_registering_is_all_or_nothing(
    make_project: ProjectFactory, ids: list[str], expected: str
) -> None:
    root = make_project()
    head = git(root, "rev-parse", "HEAD")

    code, output = _register(root, *ids, "--yes")

    assert code == 10
    assert expected in output
    assert git(root, "rev-parse", "HEAD") == head


@pytest.mark.mechanism("register/proof")
def test_a_green_scenario_isnt_registered_again(make_project: ProjectFactory) -> None:
    root = _with_iva_001_and_its_test(make_project)
    assert _register(root, "IVA-001", "--yes")[0] == 0

    code, output = _register(root, "IVA-001", "--yes")

    assert code == 10
    assert "IVA-001 ya está en verde" in output


@pytest.mark.mechanism("register/preconditions")
def test_without_a_terminal_nothing_is_asserted_on_anyones_behalf(
    make_project: ProjectFactory,
) -> None:
    root = _reopened(make_project)
    head = git(root, "rev-parse", "HEAD")

    code, output = _register(root, "IVA-001")

    assert code == 10
    assert "--yes" in output
    assert git(root, "rev-parse", "HEAD") == head


@pytest.mark.mechanism("register/preconditions")
def test_registering_needs_a_clean_tree_and_an_identity(
    make_project: ProjectFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_project()
    write(root, "src/iva/nuevo.py", "x = 1\n")

    assert _register(root, "IVA-001", "--yes")[0] == 10

    (root / "src" / "iva" / "nuevo.py").unlink()
    monkeypatch.setenv("GIT_COMMITTER_NAME", "")

    code, output = _register(root, "IVA-001", "--yes")

    assert code == 40
    assert "git no tiene identidad para los commits que hace Lictor: fatal: " in output


@pytest.mark.mechanism("register/preconditions")
def test_a_run_halfway_keeps_its_branch(make_project: ProjectFactory) -> None:
    root = make_project()
    limited = [True]

    def impl(task: AgentTask, scenario_id: str, attempt: int) -> AgentStatus | None:
        if limited.pop() if limited else False:
            return "rate_limited"
        return good_impl(task, scenario_id, attempt)

    assert run_lictor(root, Agent(impl=impl)).exit_code == 50
    head = git(root, "rev-parse", "HEAD")

    code, output = _register(root, "IVA-002", "--yes")

    assert code == 10
    assert "ejecución a medias" in output
    assert git(root, "rev-parse", "HEAD") == head
