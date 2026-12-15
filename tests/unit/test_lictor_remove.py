"""Lictor's command to delete files, confined to the agent's copy (0.36.0, ADR-0010)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from lictor.application.run_files import lictor_tools_dir
from lictor.domain.removal import REMOVE_ROOT_VARIABLE, remove_text
from lictor.tools import lictor_remove


@pytest.fixture
def copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "copia"
    (root / "src" / "app").mkdir(parents=True)
    (root / "src" / "app" / "adapters.py").write_text('"""Se puede borrar."""\n', "utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_tmp_probe.py").write_text("", "utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref", "utf-8")
    (root / ".lictor").mkdir()
    (root / ".lictor" / "journal.jsonl").write_text("{}", "utf-8")
    (tmp_path / "fuera.py").write_text("", "utf-8")
    monkeypatch.setenv(REMOVE_ROOT_VARIABLE, str(root))
    return root


def test_it_deletes_the_files_it_is_given(copy: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = lictor_remove.main(["src/app/adapters.py", str(copy / "tests" / "test_tmp_probe.py")])

    assert code == 0
    assert not (copy / "src" / "app" / "adapters.py").exists()
    assert not (copy / "tests" / "test_tmp_probe.py").exists()
    assert capsys.readouterr().out.splitlines() == [
        "Borrado: src/app/adapters.py",
        "Borrado: tests/test_tmp_probe.py",
    ]


@pytest.mark.parametrize(
    ("path", "why"),
    [
        ("../fuera.py", "está fuera de la copia"),
        (".git/HEAD", "no se puede borrar"),
        (".lictor/journal.jsonl", "no se puede borrar"),
        (".", "está fuera de la copia"),
        ("src/app", "es un directorio"),
        ("src/nada.py", "no existe"),
        ("nada/x.py", "no existe"),
    ],
)
def test_one_path_it_refuses_deletes_nothing(
    copy: Path, path: str, why: str, capsys: pytest.CaptureFixture[str]
) -> None:
    code = lictor_remove.main(["src/app/adapters.py", path])

    assert code == 1
    assert (copy / "src" / "app" / "adapters.py").exists()
    assert why in capsys.readouterr().err
    assert (copy.parent / "fuera.py").exists()


def test_a_link_out_of_the_copy_is_deleted_as_a_link_never_its_target(copy: Path) -> None:
    (copy / "enlace.py").symlink_to(copy.parent / "fuera.py")

    assert lictor_remove.main(["enlace.py"]) == 0
    assert not (copy / "enlace.py").is_symlink()
    assert (copy.parent / "fuera.py").exists()


def test_without_its_root_it_deletes_nothing(copy: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(REMOVE_ROOT_VARIABLE)

    assert lictor_remove.main(["src/app/adapters.py"]) == 2
    assert (copy / "src" / "app" / "adapters.py").exists()
    monkeypatch.setenv(REMOVE_ROOT_VARIABLE, str(copy))
    assert lictor_remove.main([]) == 2


@pytest.mark.parametrize(
    ("root", "why"),
    [
        ("copia", "no es una ruta absoluta"),
        ("{tmp}/no-existe", "no existe"),
        ("{tmp}/fuera.py", "no es un directorio"),
    ],
)
def test_a_root_that_isnt_an_absolute_directory_deletes_nothing(
    copy: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    root: str,
    why: str,
) -> None:
    """A relative root would resolve against wherever the process runs, which the CLI decides."""
    monkeypatch.chdir(copy.parent)
    monkeypatch.setenv(REMOVE_ROOT_VARIABLE, root.format(tmp=copy.parent))

    assert lictor_remove.main(["src/app/adapters.py"]) == 2
    assert f"{REMOVE_ROOT_VARIABLE} {why}: no se borra nada." in capsys.readouterr().err
    assert (copy / "src" / "app" / "adapters.py").exists()


def test_the_call_gets_the_command_its_rule_allows_and_it_runs(copy: Path, tmp_path: Path) -> None:
    """The command runs with Lictor's interpreter, isolated, from a directory of its own."""
    project = tmp_path / "proyecto"
    project.mkdir()
    with lictor_tools_dir(project) as tools:
        assert tools.rule == f"Bash({tools.remove}:*)"
        assert tools.remove.startswith(f"{sys.executable} -I -B ")
        assert f"`{tools.remove} <ruta> [<ruta>…]`" in remove_text(tools.remove)
        env = {**os.environ, REMOVE_ROOT_VARIABLE: str(copy)}
        done = subprocess.run(
            [*tools.remove.split(), "src/app/adapters.py"],
            cwd=copy,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        directory = Path(tools.remove.split()[-1]).parent

    assert done.returncode == 0, done.stderr
    assert not (copy / "src" / "app" / "adapters.py").exists()
    assert not directory.exists()
    assert remove_text(None) == ""


def test_the_prompt_says_how_to_delete_and_to_move() -> None:
    assert remove_text("py rm.py") == (
        "- Para borrar un fichero, ejecuta `py rm.py <ruta> [<ruta>…]` (rutas relativas a la "
        "copia); para moverlo, créalo con Write en su sitio nuevo y borra el viejo así.\n"
    )


def test_a_path_given_twice_is_deleted_once(copy: Path) -> None:
    assert lictor_remove.main(["src/app/adapters.py", "./src/app/adapters.py"]) == 0
    assert not (copy / "src" / "app" / "adapters.py").exists()
