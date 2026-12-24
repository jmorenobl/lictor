"""Lictor's skills for Claude Code: the stub a project keeps and what the installed Lictor prints.

The project keeps only a stub of each, whose one instruction is to print the installed version's
content (`lictor skill --show`). Upgrading Lictor upgrades the skill with it, and the stub itself
hardly ever changes, so `doctor` tells when it isn't this version's. No stub is a decision, and
nothing is said about it.
"""

import importlib.resources
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from lictor.application.ports import ProfileCatalog
from lictor.domain.errors import ConfigError

# Lictor's skills by name, which every agent call keeps out: they are for the person, and would
# tell the agent how to drive Lictor itself (0.37.0). A list of names, not of what is packaged:
# keeping out a skill that isn't there does nothing.
LICTOR_SKILLS: tuple[str, ...] = ("lictor", "lictor-bootstrap")
NAME_PREFIX = "lictor-"
# Where the body takes the essentials of the profile, and where a profile's text splits in two.
# Claude Code keeps only the start of a skill when it compacts a conversation (about 5000
# tokens), so what must survive goes first, and the rest after the body.
PROFILE_SLOT = "<!-- lictor: perfil -->"
DETAIL_MARK = "<!-- lictor: detalle -->"
END_LINE = "Fin de la skill de Lictor."


@dataclass(frozen=True)
class SkillSpec:
    """A skill whose text comes in the package, as files of `lictor/skill/`."""

    name: str
    stub: str
    body: str
    # References printed apart with `--part`: `<part>` is `<stem of the body>.<part>.md`.
    parts: tuple[str, ...] = ()
    # A profile's part of this skill is `<profile>.<suffix>.md`; None if it has none.
    profile_suffix: str | None = None
    title: str = "Skill de Lictor"

    @property
    def show_command(self) -> str:
        """The order that prints this skill whole."""
        if self == SKILLS[0]:
            return "lictor skill --show"
        return f"lictor skill --show --name {self.name.removeprefix(NAME_PREFIX)}"


# Only the skills whose text is packaged: `init` and `skill` write the stub of each. The first is
# the one `lictor skill --show` prints without `--name`.
SKILLS: Final[tuple[SkillSpec, ...]] = (
    SkillSpec("lictor", "stub.md", "body.md", (), profile_suffix="skill"),
    SkillSpec(
        "lictor-bootstrap",
        "bootstrap.stub.md",
        "bootstrap.md",
        ("entradas", "stack", "piezas", "base", "controles", "cierre"),
        profile_suffix="bootstrap",
        title="Skill de Lictor para los cimientos de un proyecto",
    ),
)


def skill_spec(name: str) -> SkillSpec:
    """The packaged skill of that name, given with or without the `lictor-` prefix."""
    for spec in SKILLS:
        if spec.name in (name, f"{NAME_PREFIX}{name}"):
            return spec
    msg = f"No hay ninguna skill '{name}'. Las hay: {', '.join(spec.name for spec in SKILLS)}"
    raise ConfigError(msg)


def skill_file(spec: SkillSpec) -> Path:
    """Where the project keeps the stub, from its root."""
    return Path(".claude/skills") / spec.name / "SKILL.md"


SKILL_FILE = skill_file(SKILLS[0])


def _packaged(name: str) -> str:
    return importlib.resources.files("lictor.skill").joinpath(name).read_text(encoding="utf-8")


def skill_stub(spec: SkillSpec) -> str:
    """What `lictor init` and `lictor skill` write in the project."""
    return _packaged(spec.stub)


def skill_body(spec: SkillSpec) -> str:
    """The text common to every profile, with the slot for the profile's part if it has one."""
    return _packaged(spec.body)


def skill_part(spec: SkillSpec, part: str) -> str:
    """One of the skill's references, by its name, closed as the whole skill is.

    An agent asks for it with a command, whose output may be cut: it ends with `END_LINE` too, and
    `test_skill_bootstrap.py` keeps each part under the size that is shown whole.
    """
    if part not in spec.parts:
        there_are = ", ".join(spec.parts) or "ninguna"
        msg = f"La skill '{spec.name}' no tiene la parte '{part}'. Tiene: {there_are}"
        raise ConfigError(msg)
    text = _packaged(f"{Path(spec.body).stem}.{part}.md").strip()
    return f"{text}\n\n{END_LINE}\n"


@dataclass(frozen=True)
class ProfileSkill:
    """What a profile adds to the skill: the essentials, which go up, and the detail."""

    name: str
    essentials: str
    detail: str


def parse_profile_skill(name: str, text: str) -> ProfileSkill:
    """Split a profile's `<name>.skill.md` at its one detail mark."""
    essentials, mark, detail = text.partition(DETAIL_MARK)
    if not mark or DETAIL_MARK in detail or not essentials.strip() or not detail.strip():
        msg = (
            f"La skill del perfil '{name}' necesita lo esencial, una línea {DETAIL_MARK} "
            "y el detalle"
        )
        raise ConfigError(msg)
    return ProfileSkill(name=name, essentials=essentials.strip(), detail=detail.strip())


def profile_summary(text: str | None) -> str:
    """The first line of a profile's skill, which says what projects it is for."""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return lines[0] if lines else "sin descripción en la skill"


@dataclass(frozen=True)
class ProjectProfile:
    """What the project says of its profile, read from the project's root."""

    root: Path
    # Where the skill was asked from: the root is above it when the session is in a subdirectory.
    cwd: Path
    declared: str | None = None
    # Why `lictor.json` is there and doesn't say its profile.
    unreadable: str | None = None


@dataclass(frozen=True)
class ProfilePart:
    """What goes where the body takes the profile, and the detail at the end, if any."""

    essentials: str
    detail: str | None = None


def _root_note(project: ProjectProfile) -> str | None:
    if project.root == project.cwd:
        return None
    return f"El proyecto es `{project.root}`: ejecuta las órdenes de `lictor` desde ese directorio."


def _chosen(
    name: str, suffix: str, catalog: ProfileCatalog, notes: Sequence[str | None]
) -> ProfilePart:
    lead = "".join(f"{note}\n\n" for note in notes if note)
    text = catalog.profile_text(name, suffix)
    if text is None:
        return ProfilePart(
            essentials=(
                f"## Perfil {name}\n\n{lead}El perfil {name} no trae una parte propia en esta "
                "skill: sigue solo lo común."
            )
        )
    skill = parse_profile_skill(name, text)
    return ProfilePart(
        essentials=(
            f"## Perfil {name}: lo esencial\n\n{lead}{skill.essentials}\n\n"
            "El detalle de este perfil va al final de la skill."
        ),
        detail=f"## Perfil {name}: el detalle\n\n{skill.detail}",
    )


def _profiles_to_choose(
    spec: SkillSpec, suffix: str, catalog: ProfileCatalog, where: str | None, why: str
) -> ProfilePart:
    """The list of this version's profiles, for the person to say which one."""
    listed = "\n".join(
        f"- `{name}`: {profile_summary(catalog.profile_text(name, suffix))}"
        for name in catalog.names()
    )
    lead = f"{where}\n\n" if where else ""
    return ProfilePart(
        essentials=(
            f"## Perfil del proyecto\n\n{lead}"
            f"{why}, y ningún perfil encaja con lo que hay en el directorio. Los de esta "
            f"versión:\n\n{listed}\n\n"
            "Pregunta a la persona con cuál va a trabajar y lee su parte con "
            f"`{spec.show_command} --profile <nombre>` antes de preparar el proyecto."
        )
    )


def profile_part(
    project: ProjectProfile,
    catalog: ProfileCatalog,
    spec: SkillSpec,
    requested: str | None = None,
) -> ProfilePart | None:
    """The profile the skill speaks of: the one asked for, the project's, or a list to ask from.

    Only one profile goes in, so it stays within what a compacted conversation keeps, and only
    its file is read whole. The one `lictor.json` names wins even if the file doesn't load,
    because that is when the skill helps most; without it, the one `lictor init` would detect;
    and with neither, nothing is guessed: the person chooses from the list. None when the skill
    has no part by profile.
    """
    suffix = spec.profile_suffix
    if suffix is None:
        return None
    where = _root_note(project)
    if requested is not None:
        if not requested.strip():
            msg = f"--profile necesita el nombre de un perfil: {', '.join(catalog.names())}"
            raise ConfigError(msg)
        return _chosen(catalog.requested(requested), suffix, catalog, [where])
    if project.declared is not None and project.declared in catalog.names():
        return _chosen(project.declared, suffix, catalog, [where])
    if project.declared is not None:
        why = f"`lictor.json` pide el perfil «{project.declared}», que esta versión no tiene"
    elif project.unreadable is not None:
        why = f"{project.unreadable} (`lictor doctor` lo detalla)"
    else:
        why = "Aún no hay `lictor.json`"
    detected = catalog.detected(project.root)
    if detected is not None:
        found = f"{why}: este es el perfil que `lictor init` detecta aquí."
        return _chosen(detected, suffix, catalog, [where, found])
    return _profiles_to_choose(spec, suffix, catalog, where, why)


def render_skill(version: str, spec: SkillSpec, body: str, profile: ProfilePart | None) -> str:
    """The whole content: the body with the profile's essentials early, its detail at the end.

    It ends with `END_LINE`, which the header names: a skill cut by a compacted conversation
    lacks it, and the model knows to print it again.
    """
    if profile is not None:
        if body.count(PROFILE_SLOT) != 1:
            msg = f"El cuerpo de la skill necesita una línea {PROFILE_SLOT}"
            raise ConfigError(msg)
        body = body.replace(PROFILE_SLOT, profile.essentials)
    same = ", con el mismo `--profile` si lo llevaba," if spec.profile_suffix else ""
    parts = [
        f"# {spec.title} (Lictor {version})",
        (
            f"Lo que imprime Lictor termina con la línea «{END_LINE}». Si no la ves, está "
            "recortado (pasa al compactar la conversación): vuelve a ejecutar "
            f"`{spec.show_command}`{same} y sigue lo que imprima."
        ),
        body.strip(),
        *([profile.detail] if profile and profile.detail else []),
        END_LINE,
    ]
    return "\n\n".join(parts) + "\n"


def install_skill_stubs(project_root: Path) -> tuple[Path, ...]:
    """Write each skill's stub over whatever is there: the files are Lictor's, not the project's."""
    paths = []
    for spec in SKILLS:
        path = project_root / skill_file(spec)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(skill_stub(spec), encoding="utf-8")
        paths.append(path)
    return tuple(paths)


def _stub_warning(project_root: Path, spec: SkillSpec) -> str | None:
    path = project_root / skill_file(spec)
    try:
        found = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError):
        found = None
    if found == skill_stub(spec):
        return None
    return (
        f"{skill_file(spec).as_posix()} no es el esbozo de esta versión de Lictor: "
        "ejecuta `lictor skill`."
    )


def skill_stub_warnings(project_root: Path) -> tuple[str, ...]:
    """Why each of the project's stubs that is there and isn't this version's is worth telling."""
    found = (_stub_warning(project_root, spec) for spec in SKILLS)
    return tuple(warning for warning in found if warning is not None)
