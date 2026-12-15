"""Delete files inside the agent's copy, and nothing else (0.36.0, ADR-0010).

Lictor copies this file next to each implementer and refactor call and allows the agent to run
it with Lictor's interpreter. The root is the copy, which the backend's adapter passes in
`LICTOR_REMOVE_ROOT`; without it nothing is deleted. Every path is resolved against that root: a
path that leaves it, a directory, a link out of it, or anything under `.git` or `.lictor` refuses
the whole call, and nothing is deleted. It imports nothing of Lictor.

    python -I -B lictor_remove.py <ruta> [<ruta>...]
"""

import os
import sys
from pathlib import Path

ROOT_VARIABLE = "LICTOR_REMOVE_ROOT"
_GUARDED = frozenset({".git", ".lictor"})


def _within(root: Path, raw: str) -> Path | str:
    """Where `raw` points under `root`, its last part unresolved (a link is itself), or why not."""
    given = Path(raw)
    target = given if given.is_absolute() else root / given
    try:
        parent = target.parent.resolve(strict=True)
    except OSError:
        return f"{raw}: no existe"
    if parent != root and root not in parent.parents:
        return f"{raw}: está fuera de la copia"
    return parent / target.name


def judged(root: Path, raw: str) -> Path | str:
    """The file `raw` deletes under `root`, or why it can't."""
    final = _within(root, raw)
    if isinstance(final, str):
        return final
    relative = final.relative_to(root)
    if not relative.parts or relative.parts[0] in _GUARDED:
        return f"{raw}: no se puede borrar"
    if final.is_symlink():
        return final
    if not final.exists():
        return f"{raw}: no existe"
    return f"{raw}: es un directorio; borra sus ficheros uno a uno" if final.is_dir() else final


def root_of(text: str | None) -> Path | str:
    """The copy to delete under, from the variable the adapter sets, or why there is none: it
    must be an absolute directory that exists, never relative to wherever the process runs."""
    if not text:
        return f"Sin {ROOT_VARIABLE}: no se borra nada."
    given = Path(text)
    if not given.is_absolute():
        return f"{ROOT_VARIABLE} no es una ruta absoluta: no se borra nada."
    try:
        root = given.resolve(strict=True)
    except OSError:
        return f"{ROOT_VARIABLE} no existe: no se borra nada."
    return root if root.is_dir() else f"{ROOT_VARIABLE} no es un directorio: no se borra nada."


def main(argv: list[str]) -> int:
    root = root_of(os.environ.get(ROOT_VARIABLE))
    if isinstance(root, str):
        print(root, file=sys.stderr)
        return 2
    if not argv:
        print("Uso: lictor_remove.py <ruta> [<ruta>...]", file=sys.stderr)
        return 2
    found = [judged(root, raw) for raw in argv]
    refused = [why for why in found if isinstance(why, str)]
    if refused:
        print("No se borra nada:", *refused, sep="\n  ", file=sys.stderr)
        return 1
    # A path given twice is deleted once.
    for final in dict.fromkeys(path for path in found if isinstance(path, Path)):
        final.unlink()
        print(f"Borrado: {final.relative_to(root).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
