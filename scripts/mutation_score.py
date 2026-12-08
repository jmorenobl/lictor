"""Run the mutation pass, or one shard of it, and leave its counts where the `mutation` reader
looks.

`mutmut run` only prints its score. This script runs it and then counts each outcome from what
`mutmut results --all true` lists, the status of every mutant, into the JSON the reader reads
(the keys of `mutmut export-cicd-stats`). The report of an earlier pass is deleted first: if the
listing fails or lists nothing, no report is left and the script exits non-zero, so an old score
can't pass for this one. Beside the report it leaves `mutation-survivors.txt`, the mutants that
weren't killed: the score alone doesn't say which mutants differ between two passes or two
platforms.

With `--shard K/N` it runs and counts only the K-th of N shards: the mutated modules of
`[tool.mutmut]` split by `shards`, each module whole in one shard, balanced by the nodes of its
functions (mutmut mutates only inside functions, and their nodes follow its mutants closely). Each
shard is its own `mutation-K` control in `lictor.json`, with the same `min_score` over its own
mutants: a score of N shards that each reach it reaches it as a whole, so the threshold means what
it meant unsplit. The split only depends on the sources, so every shard of one commit agrees on it,
and a mutant of a module no shard names fails the shard instead of being left out. Without
`--shard` it runs every mutant, as one control would.

The pass is bounded in memory, whatever the machine: at most `MAX_CHILDREN` mutants run at once,
and each process of the pass may hold at most `WORKER_MEMORY` of data. A mutant that grows past it
gets a `MemoryError`, so its tests fail and it counts as killed instead of filling the machine:
one that made `hash_tree` list the working directory under every directory walked forever and
reached 13,8 GB (2026-11-16). The tests of the pass use about 80 MB. Only Linux gets the memory
limit, because only Linux enforces `RLIMIT_DATA`; on macOS the worker limit still holds.

Usage: uv run python scripts/mutation_score.py <report.json> [--shard K/N]
"""

import ast
import json
import os
import re
import resource
import subprocess
import sys
import tomllib
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SURVIVORS = "mutation-survivors.txt"
MUTMUT = (sys.executable, "-m", "mutmut")
MAX_CHILDREN = 4
WORKER_MEMORY = 1024**3  # bytes of data per process of the pass: over ten times what tests use
USAGE = "Uso: mutation_score.py <informe.json> [--shard K/N]"
# Each status `mutmut results` lists, by the key `mutmut export-cicd-stats` gives its count.
# "not checked" and "caught by type check" have none: they count in `total` alone, as there.
COUNTED = {
    "killed": "killed",
    "survived": "survived",
    "no tests": "no_tests",
    "skipped": "skipped",
    "suspicious": "suspicious",
    "timeout": "timeout",
    "check was interrupted by user": "check_was_interrupted_by_user",
    "segfault": "segfault",
}
# A line of `mutmut results`: four spaces, the mutant's name, and its status.
RESULT = re.compile(r"^\s+(\S+): (.+?)\s*$")
# What starts the name of a mutated function inside its module's mutant names.
MANGLED = ("x_", "xǁ")


def limit_memory() -> None:
    """Cap the data of this process and of every process it starts, which inherit the limit.

    Only on Linux, which enforces it. macOS doesn't, and refuses to lower it below what a process
    has already mapped, so there it would only break the pass.
    """
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_DATA, (WORKER_MEMORY, WORKER_MEMORY))


def parse_shard(text: str) -> tuple[int, int] | None:
    """`K/N` as the K-th of N shards, counted from 1; None if it isn't one."""
    found = re.fullmatch(r"(\d+)/(\d+)", text)
    if found is None:
        return None
    index, count = int(found[1]), int(found[2])
    return (index, count) if 1 <= index <= count else None


def mutated_modules(root: Path) -> dict[str, int]:
    """Each module `[tool.mutmut]` mutates, with the nodes of its functions; one without
    functions, an empty `__init__.py`, has no mutants and is left out."""
    config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    weights: dict[str, int] = {}
    for source in config["tool"]["mutmut"]["source_paths"]:
        path = root / source
        files = sorted(path.rglob("*.py")) if path.is_dir() else [path]
        for file in files:
            if nodes := _function_nodes(file):
                weights[module_name(file.relative_to(root / "src"))] = nodes
    return weights


def module_name(relative: Path) -> str:
    """`lictor/domain/rules.py` as `lictor.domain.rules`; a package's `__init__` as the package."""
    parts = relative.with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _function_nodes(file: Path) -> int:
    return _nodes_in_functions(ast.parse(file.read_text(encoding="utf-8")))


def _nodes_in_functions(node: ast.AST) -> int:
    """The nodes of each outermost function under `node`, methods included, each counted once."""
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        return sum(1 for _ in ast.walk(node))
    return sum(_nodes_in_functions(child) for child in ast.iter_child_nodes(node))


def shards(weights: Mapping[str, int], count: int) -> list[list[str]]:
    """Split the modules in `count` shards of about the same weight, each module whole.

    The heaviest goes first to the lightest shard (ties to the first): the same sources always
    give the same split.
    """
    split: list[list[str]] = [[] for _ in range(count)]
    loads = [0] * count
    for module in sorted(weights, key=lambda m: (-weights[m], m)):
        lightest = loads.index(min(loads))
        split[lightest].append(module)
        loads[lightest] += weights[module]
    return [sorted(shard) for shard in split]


def mutant_patterns(modules: Iterable[str]) -> list[str]:
    """The names `mutmut run` takes for every mutant of these modules, and only theirs."""
    return [f"{module}.{prefix}*" for module in sorted(modules) for prefix in MANGLED]


def module_of(mutant: str) -> str:
    """The module a mutant's name belongs to: everything before its mangled function."""
    return mutant.rsplit(".", 1)[0]


def parse_results(listing: str) -> dict[str, str]:
    """Each mutant's status, from what `mutmut results --all true` printed."""
    return {found[1]: found[2] for line in listing.splitlines() if (found := RESULT.match(line))}


def counts_of(statuses: Iterable[str]) -> dict[str, int]:
    """The counts `mutmut export-cicd-stats` would give of these statuses."""
    by_status = Counter(statuses)
    counts = {key: by_status.get(status, 0) for status, key in COUNTED.items()}
    counts["total"] = sum(by_status.values())
    return counts


def arguments(argv: Sequence[str]) -> tuple[Path, tuple[int, int]] | str:
    """The report's path and the shard (`(1, 1)`: the whole pass), or why they aren't."""
    match list(argv):
        case [report]:
            return Path(report), (1, 1)
        case [report, "--shard", text]:
            shard = parse_shard(text)
            return (Path(report), shard) if shard else f"{USAGE}: K y N enteros, 1 ≤ K ≤ N"
        case _:
            return USAGE


def main(argv: Sequence[str], mutmut: Sequence[str] = MUTMUT, root: Path = REPO_ROOT) -> int:
    parsed = arguments(argv)
    if isinstance(parsed, str):
        print(parsed, file=sys.stderr)
        return 2
    report, (index, count) = parsed
    report.unlink(missing_ok=True)
    report.with_name(SURVIVORS).unlink(missing_ok=True)
    modules = mutated_modules(root) if count > 1 else {}
    mine = set(shards(modules, count)[index - 1]) if count > 1 else None
    names = mutant_patterns(mine) if mine is not None else []
    passed = subprocess.run(
        [*mutmut, "run", "--max-children", str(MAX_CHILDREN), *names],
        cwd=root,
        check=False,
        preexec_fn=limit_memory,
    ).returncode
    listed = subprocess.run(
        [*mutmut, "results", "--all", "true"],
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    statuses = parse_results(listed.stdout) if listed.returncode == 0 else {}
    if not statuses:
        print(f"No se pudo listar los mutantes (código {listed.returncode})", file=sys.stderr)
        return passed or listed.returncode or 1
    if mine is not None:
        unknown = sorted({module_of(m) for m in statuses} - set(modules))
        if unknown:
            print(f"Mutantes de módulos sin parte: {', '.join(unknown)}", file=sys.stderr)
            return passed or 1
        statuses = {m: s for m, s in statuses.items() if module_of(m) in mine}
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(counts_of(statuses.values()), indent=4), encoding="utf-8")
    survivors = [f"    {m}: {s}\n" for m, s in statuses.items() if s != "killed"]
    report.with_name(SURVIVORS).write_text("".join(survivors), encoding="utf-8")
    return passed


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
