"""Phase 7: adopting Lictor in a project whose code already meets some scenarios."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from lictor.cli import app
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    DRIVER,
    DRIVER_PATH,
    GOOD_1,
    MODULE_PATH,
    false_greens,
    git,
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


def _with_iva_001_and_its_test(make_project: ProjectFactory) -> Path:
    """demo-iva whose code meets IVA-001, with the test a person wrote for it (0.33.0)."""
    root = _with_iva_001_done(make_project)
    write(root, DRIVER_PATH, DRIVER)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "test: aceptación escrita a mano")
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
