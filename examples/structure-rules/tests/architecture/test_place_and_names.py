"""Regla: las excepciones viven en pipeline/errors.py y su nombre acaba en Error."""

import ast
from pathlib import Path

SOURCE = Path(__file__).parents[2] / "src" / "pipeline"


def _exceptions() -> list[str]:
    """Every class whose base is named like an exception, as `file:Class`."""
    return [
        f"{path.name}:{node.name}"
        for path in sorted(SOURCE.rglob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.ClassDef)
        and any(ast.unparse(base).endswith(("Error", "Exception")) for base in node.bases)
    ]


def test_exceptions_live_in_errors_and_end_in_error() -> None:
    wrong = [
        found
        for found in _exceptions()
        if not found.startswith("errors.py:") or not found.endswith("Error")
    ]
    assert not wrong, (
        "Regla: las excepciones viven en pipeline/errors.py y su nombre acaba en Error; "
        f"muévelas o renómbralas: {', '.join(wrong)}"
    )
