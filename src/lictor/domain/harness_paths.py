"""What of the agent's harness only a person changes, beyond its roots (0.37.0, P3).

An attempt that passed its gates must not reconfigure the calls after its commit: the backend
declares the roots of its harness (`Executor.harness_roots`), and what the files there name is
the harness too: the files its instructions import, whether HEAD holds them or not, the files of
HEAD its hooks and servers run, and the folders it loads plugins from (`HarnessNames`). Those
named paths are exact, not patterns: `path_within` decides, as for `paths.protected`, and a named
path inside what the agent writes is carved out of it (S59).

The person's local files of the harness (`.claude/settings.local.json` for Claude Code), which
git ignores, reach every call's copy and never a candidate. The backend declares which ones in
a closed list (`Executor.harness_local`); here is what of them is brought: never a link, never a
file over its limit nor one HEAD holds, and never more than the cap all together, past which a
whole folder stays out rather than half of it (revision C1).
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from lictor.domain.rules import FEATURES_ROOT, forbidden_paths, path_within

HARNESS_PATHS_CHECK: Final = "Rutas del arnés"
# What one local file of the harness may weigh, and what all of them may together (C1).
LOCAL_FILE_BYTES: Final = 256 * 1024
LOCAL_TOTAL_FILES: Final = 200
LOCAL_TOTAL_BYTES: Final = 4 * 1024 * 1024
LINK = "es un enlace, y no se sigue"
TOO_BIG = "pasa de 256 KiB"
IN_HEAD = "HEAD tiene esa ruta, y gana lo confirmado"
ON_ITS_WAY = "HEAD tiene un archivo o un enlace donde va su carpeta, y gana lo confirmado"
OVER_CAP = (
    f"con su carpeta, los ficheros locales pasarían de {LOCAL_TOTAL_FILES} o de 4 MiB, y traer "
    "una parte sería peor que no traerla"
)
PERSON_ONLY = "solo una persona las cambia"


@dataclass(frozen=True)
class HarnessNames:
    """The repository's paths the harness's files name, read by the backend's adapter.

    `imports` are what its instructions import, whether they exist or not: an attempt that wrote
    one would add instructions. `commands` are what its hooks and servers run: a path a word
    names, whether HEAD holds it or not, and a bare word only as a file of HEAD; never a folder
    (of HEAD, or a word ending in `/`). `plugins` are the folders it loads plugins from, whole.
    """

    imports: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    plugins: tuple[str, ...] = ()

    def named(self, roots: Sequence[str]) -> tuple[str, ...]:
        """Every path named, sorted, once each, but those under a root, already the harness's."""
        found = {*self.imports, *self.commands, *self.plugins}
        return tuple(sorted(path for path in found if not forbidden_paths([path], roots)))


@dataclass(frozen=True)
class LocalCandidate:
    """A file git ignores and doesn't index in a checkout, as the local harness may bring it."""

    path: str
    size: int
    link: bool = False


@dataclass(frozen=True)
class LocalChoice:
    """What of the local candidates reaches the copy, and what stays out with its reason."""

    brought: tuple[str, ...] = ()
    omitted: tuple[tuple[str, str], ...] = ()


def local_unit(path: str, patterns: Sequence[str], roots: Sequence[str]) -> str | None:
    """What a local file belongs to, or None when it is no file of the local harness.

    A pattern is a path matched in any folder: `CLAUDE.local.md`, or `.claude/agents/` (ending
    in `/`) for what is under that folder. The unit is the file itself, or the entry right under
    the pattern's folder (a skill's folder, a subagent's file), which the cap brings or leaves out
    whole. A match inside a root of the harness doesn't count: what lies under `.claude/worktrees/`
    is a copy of the project, not the person's harness.
    """
    parts = path.split("/")
    for pattern in patterns:
        folder = pattern.endswith("/")
        wanted = pattern.rstrip("/").split("/")
        for start in range(len(parts) - len(wanted) + 1):
            end = start + len(wanted)
            if parts[start:end] != wanted or folder != (end < len(parts)):
                continue
            if forbidden_paths(["/".join(parts[:start])], roots):
                continue
            return "/".join(parts[: end + 1]) if folder else path
    return None


def choose_local(
    candidates: Iterable[LocalCandidate],
    patterns: Sequence[str],
    roots: Sequence[str],
    head: Collection[str],
) -> LocalChoice:
    """What of the candidates the copy gets: regular files of the local harness, none over its
    limit nor in `head`, and whole units while the cap holds (C1)."""
    units: dict[str, list[LocalCandidate]] = {}
    omitted: list[tuple[str, str]] = []
    for candidate in sorted(candidates, key=lambda found: found.path):
        unit = local_unit(candidate.path, patterns, roots)
        if unit is None:
            continue
        reason = _left_out(candidate, head)
        if reason is not None:
            omitted.append((candidate.path, reason))
        else:
            units.setdefault(unit, []).append(candidate)
    brought: list[str] = []
    files = size = 0
    for members in units.values():
        weight = sum(member.size for member in members)
        if files + len(members) > LOCAL_TOTAL_FILES or size + weight > LOCAL_TOTAL_BYTES:
            omitted.extend((member.path, OVER_CAP) for member in members)
            continue
        files, size = files + len(members), size + weight
        brought.extend(member.path for member in members)
    return LocalChoice(tuple(brought), tuple(sorted(omitted)))


def _left_out(candidate: LocalCandidate, head: Collection[str]) -> str | None:
    if candidate.link:
        return LINK
    if candidate.size > LOCAL_FILE_BYTES:
        return TOO_BIG
    if candidate.path in head:
        return IN_HEAD
    if any(folder in head for folder in _folders(candidate.path)):
        return ON_ITS_WAY
    return None


def _folders(path: str) -> list[str]:
    """The folders `path` lies in, outermost first: `a/b/c.md` lies in `a` and `a/b`."""
    parts = path.split("/")
    return ["/".join(parts[:end]) for end in range(1, len(parts))]


@dataclass(frozen=True)
class HarnessPaths:
    """The harness's paths at a run's start: its roots, what they name, and the local files.

    `files` are the files of HEAD under a root or named, with their sha256; `local` the local
    files the copy gets, with theirs, and `omitted` those that stay out, with the reason.
    """

    roots: tuple[str, ...] = ()
    named: tuple[str, ...] = ()
    files: tuple[tuple[str, str], ...] = ()
    local: tuple[tuple[str, str], ...] = ()
    omitted: tuple[tuple[str, str], ...] = ()

    @property
    def roots_held(self) -> tuple[str, ...]:
        """The roots some file of HEAD lies under, in their order."""
        held = [path for path, _ in self.files]
        return tuple(root for root in self.roots if forbidden_paths(held, [root]))

    def record(self) -> dict[str, object]:
        """`run.started.harness_paths`."""
        return {"roots": list(self.roots), "named": list(self.named), "files": dict(self.files)}

    def local_record(self) -> dict[str, object]:
        """`run.started.local_harness`."""
        return {"files": dict(self.local), "omitted": dict(self.omitted)}


def harness_paths_from_record(
    paths: Mapping[str, object] | None, local: Mapping[str, object] | None
) -> HarnessPaths | None:
    """Read `run.started`'s records back; None for a start that has neither."""
    if not isinstance(paths, Mapping) and not isinstance(local, Mapping):
        return None
    paths = paths if isinstance(paths, Mapping) else {}
    local = local if isinstance(local, Mapping) else {}
    return HarnessPaths(
        roots=_texts(paths.get("roots")),
        named=_texts(paths.get("named")),
        files=_pairs(paths.get("files")),
        local=_pairs(local.get("files")),
        omitted=_pairs(local.get("omitted")),
    )


def _texts(raw: object) -> tuple[str, ...]:
    return tuple(str(item) for item in raw) if isinstance(raw, list) else ()


def _pairs(raw: object) -> tuple[tuple[str, str], ...]:
    if not isinstance(raw, Mapping):
        return ()
    return tuple((str(key), str(value)) for key, value in raw.items())


def named_in_reach(
    named: Sequence[str], writable: Sequence[str], paths_driver: Sequence[str]
) -> tuple[str, ...]:
    """The named paths among what an agent writes, or in the oracle: `L0-rutas` protects them
    there, and `doctor` says so (§3.3)."""
    reach = [*writable, FEATURES_ROOT, *paths_driver]
    return tuple(path for path in named if path_within(path, reach))


def in_reach_warning(path: str) -> str:
    """What `doctor` says of a named path the agent could otherwise write."""
    return (
        f"El arnés del agente ejecuta o importa `{path}`, que está en lo que escribe el agente: "
        "Lictor no le deja cambiarlo. Si es código del proyecto, quita la referencia de las "
        "instrucciones o los ajustes del agente."
    )


def exempt_named_message(exempt: Sequence[str], named: Sequence[str]) -> str | None:
    """Why a run can't start when the driver's exemption would reach a path the harness names.

    The driver is sealed and committed: a `conftest.py` the instructions import would configure
    every call after the seal (0.37.0, P3). `driver_exempt_paths` can't exempt it, so the driver
    would lose it in silence at every attempt; the run stops before spending one.
    """
    reached = forbidden_paths(named, exempt)
    if not reached:
        return None
    return (
        f"El arnés del agente nombra {', '.join(reached)}, que `driver_exempt_paths` deja "
        "escribir al driver: las instrucciones y la configuración del agente las cambia solo una "
        "persona, también en los tests del driver. Quita esa referencia de las instrucciones o "
        "los ajustes del agente, y confírmalo."
    )


def uncommitted_warning(paths: Sequence[str]) -> str:
    """What `doctor` says of harness files in the checkout that neither HEAD nor git ignores."""
    return (
        f"{', '.join(paths)} configura al agente, y no está confirmado ni ignorado: se queda "
        "fuera del run. Confírmalo o ignóralo."
    )


def harness_paths_detail(paths: HarnessPaths) -> str:
    """The ✓ of «Rutas del arnés»: the roots HEAD holds, what they name and the local files."""
    roots = ", ".join(paths.roots_held) or "ninguna en HEAD"
    local = ", ".join(path for path, _ in paths.local) or "ninguno"
    omitted = "".join(f"; omitido {path}: {reason}" for path, reason in paths.omitted)
    return (
        f"{PERSON_ONLY}: raíces {roots}; {_count(len(paths.named))} que nombran; ficheros "
        f"locales que llegan a la copia: {local}{omitted}"
    )


def harness_paths_lines(paths: HarnessPaths) -> list[str]:
    """What `report.md` says of the harness's paths in «Arnés del agente»."""
    held = ", ".join(f"`{path}`" for path, _ in paths.files) or "ninguna"
    named = ", ".join(f"`{path}`" for path in paths.named) or "ninguna"
    local = ", ".join(f"`{path}` ({sha[:12]})" for path, sha in paths.local) or "ninguno"
    lines = [
        f"- Rutas del arnés ({PERSON_ONLY}): en HEAD {held}; nombradas {named}",
        f"- Ficheros locales traídos a cada copia: {local}",
    ]
    lines.extend(f"- Fichero local omitido `{path}`: {reason}" for path, reason in paths.omitted)
    return lines


def _count(count: int) -> str:
    return f"{count} ruta" if count == 1 else f"{count} rutas"
