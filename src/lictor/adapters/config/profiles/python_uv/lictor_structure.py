"""The modules no import reaches with code: empty ones, and those a package shadows (0.36.0).

Lictor copies this file into the verification environment, where it runs as the `structure`
control, and next to each refactor call, where the agent measures with it. It imports nothing of
Lictor, reads the code without importing or running it, reads no configuration and honours no
comment.

A module is dead when:

- it is `empty`: after its docstring there is nothing but `pass` or `...` (comments don't
  count). `__init__.py` and `conftest.py` are never empty: an empty one acts by being there;
- it is `shadowed`: `x.py` sits beside a package `x/` with an `__init__.py`, which the import
  finds first. A directory without `__init__.py` loses to the module, and is not reported.

    python -I -B -m lictor_structure src [--out report.json]

It prints every dead module; with `--out` it also writes them as JSON, which is the report the
control reads. A file that can't be parsed fails the command and leaves no report.
"""

from __future__ import annotations

import ast
import json
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

DEFINITION = (
    "Módulo muerto: uno sin más código que su docstring (salvo __init__.py y conftest.py), o uno "
    "tapado por un paquete con su mismo nombre (x.py junto a x/__init__.py)."
)
# Files that act by being there, empty or not.
NEVER_EMPTY = frozenset({"__init__.py", "conftest.py"})


def _is_nothing(statement: ast.stmt) -> bool:
    if isinstance(statement, ast.Pass):
        return True
    value = getattr(statement, "value", None)
    return (
        isinstance(statement, ast.Expr)
        and isinstance(value, ast.Constant)
        and (value.value is Ellipsis)
    )


def is_empty(tree: ast.Module) -> bool:
    """Whether a module has nothing after its docstring but `pass` or `...`."""
    body = list(tree.body)
    if body and ast.get_docstring(tree) is not None:
        body = body[1:]
    return all(_is_nothing(statement) for statement in body)


def _shadowing(path: Path) -> Path | None:
    package = path.with_suffix("") / "__init__.py"
    return package if package.is_file() else None


def _python_files(roots: Sequence[str]) -> Iterator[Path]:
    for root in map(Path, roots):
        yield from [root] if root.is_file() else sorted(root.rglob("*.py"))


def dead(path: Path) -> dict[str, str] | None:
    """What makes one module dead, or None; a file that doesn't parse raises."""
    tree = ast.parse(path.read_bytes(), filename=str(path))
    package = _shadowing(path)
    if package is not None:
        return {"file": path.as_posix(), "kind": "shadowed", "by": package.as_posix()}
    if path.name in NEVER_EMPTY or not is_empty(tree):
        return None
    return {"file": path.as_posix(), "kind": "empty"}


def measure(roots: Sequence[str]) -> list[dict[str, str]]:
    """Every dead module under the roots, by file; a file that doesn't parse raises."""
    found = [module for module in map(dead, _python_files(roots)) if module is not None]
    return sorted(found, key=lambda module: module["file"])


def _split_out(argv: Sequence[str]) -> tuple[list[str], str | None] | None:
    """The roots and the report's path, or None when the call is malformed."""
    roots, out, rest = [], None, iter(argv)
    for arg in rest:
        if arg != "--out":
            roots.append(arg)
        elif (out := next(rest, None)) is None:
            return None
    return (roots, out) if roots else None


def main(argv: Sequence[str]) -> int:
    parsed = _split_out(argv)
    if parsed is None:
        sys.stderr.write("Uso: lictor_structure <rutas> [--out informe.json]\n")
        return 2
    roots, out = parsed
    try:
        found = measure(roots)
    except (SyntaxError, ValueError, OSError) as exc:
        sys.stderr.write(f"No se pudo analizar: {exc}\n")
        return 2
    lines = [DEFINITION, f"{len(found)} módulos muertos"]
    lines += [f"  {m['kind']:<8}  {m['file']}  {m.get('by', '')}".rstrip() for m in found]
    sys.stdout.write("\n".join(lines) + "\n")
    if out is not None:
        with open(out, "w", encoding="utf-8") as report:
            json.dump({"modules": found}, report, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
