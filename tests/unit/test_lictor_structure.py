"""The profile's module that finds dead modules (0.36.0, ADR-0010), case by case."""

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

from lictor.adapters.config.profiles.python_uv import lictor_structure


def _tree(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


@pytest.mark.parametrize(
    ("text", "empty"),
    [
        ("", True),
        ('"""Solo el docstring."""\n', True),
        ('"""Doc."""\n# un comentario\npass\n...\n', True),
        ("x = 1\n", False),
        ('"""Doc."""\nimport os\n', False),
        ('"""Doc."""\n"""Otra cadena."""\n', False),
    ],
)
def test_a_module_is_empty_with_nothing_after_its_docstring(text: str, empty: bool) -> None:
    assert lictor_structure.is_empty(ast.parse(text)) is empty


def test_it_finds_the_empty_and_the_shadowed_but_not_the_files_that_act_by_being_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tree(
        tmp_path,
        {
            "src/app/__init__.py": "",
            "src/app/conftest.py": "",
            "src/app/__main__.py": '"""Vacío."""\n',
            "src/app/adapters.py": "x = 1\n",
            "src/app/adapters/__init__.py": "",
            "src/app/espacio.py": "y = 2\n",
            "src/app/espacio/mod.py": "z = 3\n",  # a directory without __init__.py loses
            "src/app/real.py": "def f():\n    return 1\n",
        },
    )
    monkeypatch.chdir(tmp_path)

    assert lictor_structure.measure(["src"]) == [
        {"file": "src/app/__main__.py", "kind": "empty"},
        {"file": "src/app/adapters.py", "kind": "shadowed", "by": "src/app/adapters/__init__.py"},
    ]


def test_it_writes_its_report_and_a_file_that_doesnt_parse_fails(tmp_path: Path) -> None:
    root = _tree(tmp_path / "p", {"src/vacio.py": "", "src/bien.py": "x = 1\n"})
    out = tmp_path / "informe.json"
    module = Path(lictor_structure.__file__)

    done = subprocess.run(
        [sys.executable, "-I", "-B", str(module), "src", "--out", str(out)],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )

    assert done.returncode == 0, done.stderr
    assert "1 módulos muertos" in done.stdout
    assert json.loads(out.read_text(encoding="utf-8")) == {
        "modules": [{"file": "src/vacio.py", "kind": "empty"}]
    }
    (root / "src" / "roto.py").write_text("def (:\n", encoding="utf-8")
    assert lictor_structure.main([str(root / "src" / "roto.py")]) == 2


def test_without_paths_or_a_report_path_it_says_how_to_use_it() -> None:
    assert lictor_structure.main([]) == 2
    assert lictor_structure.main(["src", "--out"]) == 2
