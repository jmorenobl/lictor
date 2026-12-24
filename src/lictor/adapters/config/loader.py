import hashlib
import json
import tomllib
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import Any, Final

from pydantic import ValidationError

from lictor.adapters.config.models import (
    DEFAULT_MODEL,
    PERSON_ONLY_ACCEPTANCE,
    AcceptanceConfig,
    AssertionConfig,
    BaseConfig,
    CommandControlConfig,
    ControlChange,
    LictorConfig,
    LictorFile,
    PathsChange,
    PathsConfig,
    Profile,
    ProfileAcceptance,
    ProfileOracle,
    ProfileVerification,
    ProjectVerification,
    ReaderControlConfig,
    SourcesConfig,
    agent_commands_message,
    agent_run_problems,
    allow_empty_message,
    code_exclude_message,
    conventions_message,
    driver_hints_message,
    granted_check,
    needs_plugins_message,
    plugin_without_list_message,
    prepare_message,
    profile_only_message,
    refactor_hints_message,
    stale_agent_command_message,
    survey_message,
    two_shapes_message,
)
from lictor.adapters.config.sources import read_sources
from lictor.application.ports import ConfigInitializer, ProfileInitConfig
from lictor.application.skill import skill_body, skill_part, skill_spec
from lictor.application.verification_env import VerificationEnvSpec
from lictor.domain.base_proof import Base
from lictor.domain.controls import complexity_limit_message
from lictor.domain.entry_points import EntryPoint
from lictor.domain.errors import ConfigError
from lictor.domain.generated import generator_tools
from lictor.domain.interface_proof import InterfaceImpostor
from lictor.domain.model import AGENT_ROLES
from lictor.domain.refactor_scope import code_paths_problem
from lictor.domain.rules import (
    CONFIG_PATH,
    DRIVER_VARIABLE,
    Impostors,
    MapLink,
    StubConstant,
    config_exempt_message,
    config_paths_message,
    driver_value,
    forbidden_paths,
    path_within,
)
from lictor.domain.sources import (
    PROJECT_OWNER,
    SOURCE_PLACEHOLDER,
    SOURCES_VARIABLE,
    Sources,
    expand_command,
    expand_paths,
    expand_text,
    placeholder_message,
    sources_value,
)

CONFIG_FILENAME = CONFIG_PATH
DEFAULT_PROFILES_DIR = Path(__file__).resolve().parent / "profiles"

_PROFILE_FALLBACK_KEYS = (
    "paths",
    "agent_tools",
    "hints",
    "gitignore",
)


@dataclass(frozen=True)
class Defences:
    """What the profile guarantees, read from it on every load and so never out of date."""

    verification: VerificationEnvSpec
    suppressions: Sequence[str]
    banned_patterns: Sequence[str]
    forbidden_paths: Sequence[str]
    driver_exempt_paths: Sequence[str] = ()
    driver_hints: str = ""
    refactor_hints: str = ""
    code_paths: Sequence[str] = ()
    code_exclude: Sequence[str] = ()
    map_link: MapLink = "name"
    red_kinds: Sequence[str] = ()
    impostors: Impostors | None = None
    declared_impostors: bool = False
    interface_impostor: InterfaceImpostor | None = None
    targets_variable: str | None = None  # tells the plugins the scenarios a red check run judges
    # What a project needs before a run, and how to read what its controls see (ADR-0015).
    needs_plugins: dict[str, str] = field(default_factory=dict)
    plugins_noted: dict[str, str] = field(default_factory=dict)
    survey_run: str | None = None
    ci_hooks: dict[str, str] = field(default_factory=dict)
    # What `doctor` says of test folders that share a module name, with `{grupos}` (F11).
    module_names_advice: str | None = None
    detect: Sequence[str] = ()


def _resolve_profiles_dir(profiles_dir: Path | None) -> Path:
    return profiles_dir if profiles_dir is not None else DEFAULT_PROFILES_DIR


def _read_profile_file(profile_path: Path) -> Profile:
    try:
        raw = profile_path.read_text(encoding="utf-8")
        return Profile.model_validate_json(raw)
    except (OSError, ValidationError) as exc:
        msg = f"Perfil inválido en '{profile_path}': {exc}"
        raise ConfigError(msg) from exc


def list_profiles(profiles_dir: Path | None = None) -> list[Profile]:
    """Lista todos los perfiles disponibles ordenados por nombre."""
    directory = _resolve_profiles_dir(profiles_dir)
    if not directory.is_dir():
        msg = f"No existe el directorio de perfiles: '{directory}'"
        raise ConfigError(msg)
    profiles = [_read_profile_file(path) for path in sorted(directory.glob("*.json"))]
    if not profiles:
        msg = f"No se encontraron perfiles en '{directory}'"
        raise ConfigError(msg)
    return profiles


def project_root_of(start: Path) -> Path:
    """The project a command in `start` belongs to, as the skill reads it.

    The nearest directory with `lictor.json`, from `start` up to the root of its repository; with
    none, that root (where `lictor init` would detect the profile); outside a repository, `start`.
    A session opened in `src/` still speaks of its project.
    """
    start = start.resolve()
    for directory in (start, *start.parents):
        if (directory / CONFIG_FILENAME).is_file():
            return directory
        if (directory / ".git").exists():
            return directory
    return start


def declared_profile(project_root: Path) -> str | None:
    """The profile `lictor.json` names, without its version, or None if there is no file.

    It reads that one key and nothing else, so a file that doesn't load still says its profile
    (the skill helps a person most when the configuration is broken). A file whose profile can't
    be read raises `ConfigError`, saying why.
    """
    path = project_root / CONFIG_FILENAME
    try:
        parsed: object = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        msg = f"`{CONFIG_FILENAME}` no se pudo leer ({exc})"
        raise ConfigError(msg) from exc
    name = parsed.get("profile") if isinstance(parsed, dict) else None
    if not isinstance(name, str) or not name.partition("@")[0]:
        msg = f"`{CONFIG_FILENAME}` no dice su perfil en «profile»"
        raise ConfigError(msg)
    return name.partition("@")[0]


class PackagedProfiles:
    """The skills and profiles that come with Lictor, read once and only as far as a skill asks.

    A profile's part of a skill (`<name>.skill.md`), beside its definition, stays out of
    `config_fingerprint`: it tells a person how to prepare a project, and verification never reads
    it.
    """

    def __init__(self, profiles_dir: Path | None = None) -> None:
        self._directory = _resolve_profiles_dir(profiles_dir)
        self._profiles: list[Profile] | None = None

    def _all(self) -> list[Profile]:
        if self._profiles is None:
            self._profiles = list_profiles(self._directory)
        return self._profiles

    def names(self) -> list[str]:
        return [profile.name for profile in self._all()]

    def skill_text(self, name: str, part: str | None = None) -> str:
        spec = skill_spec(name)
        return skill_body(spec) if part is None else skill_part(spec, part)

    def profile_text(self, name: str, suffix: str) -> str | None:
        path = self._directory / f"{name}.{suffix}.md"
        return path.read_text(encoding="utf-8") if path.is_file() else None

    def requested(self, name: str) -> str:
        base_name = name.partition("@")[0]
        if base_name not in self.names():
            msg = f"Perfil desconocido: '{name}'. Los de esta versión: {', '.join(self.names())}"
            raise ConfigError(msg)
        return load_profile(name, self._directory).name

    def detected(self, project_root: Path) -> str | None:
        for profile in self._all():
            if _detects(profile, project_root):
                return profile.name
        return None


def load_profile(name: str, profiles_dir: Path | None = None) -> Profile:
    """Carga un perfil por su nombre o por '<nombre>@<versión>'."""
    base_name, _, requested_version = name.partition("@")
    for profile in list_profiles(profiles_dir):
        if profile.name == base_name:
            if requested_version in profile.retired_versions:
                current = f"{profile.name}@{profile.version}"
                why = profile.retired_versions[requested_version]
                msg = f"El perfil {name} ya no existe: usa {current}, que {why} (ver el CHANGELOG)"
                raise ConfigError(msg)
            if requested_version and profile.version != requested_version:
                msg = (
                    f"La versión solicitada para el perfil '{base_name}' "
                    f"('{requested_version}') no coincide con '{profile.version}'"
                )
                raise ConfigError(msg)
            return profile
    msg = f"Perfil desconocido: '{name}'"
    raise ConfigError(msg)


def _detects(profile: Profile, project_root: Path) -> bool:
    """A profile without markers is never detected: `all` of nothing would match any project."""
    return bool(profile.detect) and all((project_root / m).exists() for m in profile.detect)


def detect_profile(project_dir: Path, profiles_dir: Path | None = None) -> Profile:
    """Detecta el perfil del proyecto comprobando sus archivos de detección."""
    for profile in list_profiles(profiles_dir):
        if _detects(profile, project_dir):
            return profile
    msg = f"No se pudo detectar ningún perfil en '{project_dir}'"
    raise ConfigError(msg)


def _project_value(project_root: Path, file: str, key: str) -> str | None:
    """Read a dotted key of a project's TOML file, or None if it isn't a string there."""
    try:
        node: object = tomllib.loads((project_root / file).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None
    for part in key.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node.strip() if isinstance(node, str) and node.strip() else None


def render_hints(profile: Profile, project_root: Path | None) -> str:
    """The profile's `hints` with each `{name}` taken from the project, or its default."""
    hints = profile.hints
    for name, source in profile.hint_values.items():
        found = _project_value(project_root, source.file, source.key) if project_root else None
        hints = hints.replace(f"{{{name}}}", found or source.default)
    return hints


def _shown_hints(profile: Profile, project_root: Path, hints: str) -> str:
    """What `init` tells of the hints it wrote: `{source}` stays in the file, so a member added
    later is followed, and the person reads it as the roots it is now (ADR-0027, point 7)."""
    if profile.sources is None:
        return hints
    try:
        roots = read_sources(profile.sources, project_root).paths
    except ConfigError:
        return hints  # Loading the configuration says why; `init` only shows what it wrote.
    return expand_text(hints, roots)


def _init_payload(profile_ref: str, model: str, hints: str) -> str:
    """What `init` writes: what the person decides. The rest comes from the profile on each load,
    so a fix to the profile reaches the project without editing its `lictor.json`. The model is
    each role's, the same for all: the person changes the role it wants."""
    written = {
        "version": "0.1",
        "profile": profile_ref,
        "backend": {"model": dict.fromkeys(AGENT_ROLES, model)},
        "hints": hints,
    }
    return json.dumps(written, indent=2, ensure_ascii=False) + "\n"


def init_config_file(
    project_dir: Path,
    *,
    profile_name: str | None = None,
    model: str | None = None,
    force: bool = False,
    profiles_dir: Path | None = None,
) -> ProfileInitConfig:
    """Genera y escribe lictor.json sin sobrescribir uno existente salvo force=True."""
    target = project_dir / CONFIG_FILENAME
    if target.exists() and not force:
        msg = f"El archivo '{target}' ya existe (usa --force para sobrescribir)"
        raise ConfigError(msg)
    init = ProfileConfigInitializer(profiles_dir).generate_config(project_dir, profile_name, model)
    try:
        target.write_text(init.config_json, encoding="utf-8")
    except OSError as exc:
        msg = f"No se pudo escribir '{target}': {exc}"
        raise ConfigError(msg) from exc
    return init


class ProfileConfigInitializer(ConfigInitializer):
    """Adapter implementing ConfigInitializer using package profiles."""

    def __init__(self, profiles_dir: Path | None = None) -> None:
        self.profiles_dir = profiles_dir

    def generate_config(
        self,
        project_root: Path,
        profile_name: str | None = None,
        model: str | None = None,
    ) -> ProfileInitConfig:
        profile = (
            load_profile(profile_name, self.profiles_dir)
            if profile_name is not None
            else detect_profile(project_root, self.profiles_dir)
        )
        chosen = model if model is not None else DEFAULT_MODEL
        hints = render_hints(profile, project_root)
        reference = f"{profile.name}@{profile.version}"
        return ProfileInitConfig(
            profile_name=reference,
            gitignore_entries=list(profile.gitignore),
            config_json=_init_payload(reference, chosen, hints),
            model=chosen,
            hints=_shown_hints(profile, project_root, hints),
            to_write=tuple(_missing_of(profile, {})),
            status=profile.status,
        )


# What a project writes when its profile doesn't (ADR-0020), in the order a person is told.
_PROJECT_FIELDS: Final = ("paths", "acceptance", "code_paths")


def _missing_of(profile: Profile, written: Mapping[str, object]) -> list[str]:
    """The fields neither the profile nor `lictor.json` declares that a configuration needs."""
    declared = {
        "paths": profile.paths is not None,
        "acceptance": profile.acceptance is not None,
        "code_paths": bool(profile.code_paths),
    }
    return [name for name in _PROJECT_FIELDS if not declared[name] and not written.get(name)]


def missing_project_fields_message(profile: Profile, missing: Sequence[str]) -> str:
    """Tell the person everything their profile leaves to them and `lictor.json` lacks, at once."""
    what = {
        "paths": "`paths` (qué puede escribir el agente, dónde va el driver y qué está protegido)",
        "acceptance": "`acceptance` (la orden que ejecuta la aceptación y deja un JUnit en {out})",
        "code_paths": (
            "`code_paths` (las rutas de código, dentro de paths.writable; lo usa la puerta del "
            "refactor, L0-alcance)"
        ),
    }
    listed = [what[name] for name in missing]
    joined = listed[0] if len(listed) == 1 else ", ".join(listed[:-1]) + " y " + listed[-1]
    return (
        f"El perfil {profile.name} no sabe cómo es tu proyecto: escribe en lictor.json {joined}. "
        "La skill de Lictor te ayuda: /lictor en Claude Code."
    )


def _merge_profile_defaults(
    raw_data: dict[str, object],
    written: LictorFile,
    profiles_dir: Path | None,
    project_root: Path,
) -> dict[str, object]:
    profile = load_profile(written.profile, profiles_dir)
    missing = _missing_of(profile, raw_data)
    if missing:
        raise ConfigError(missing_project_fields_message(profile, missing))
    profile_dump = profile.model_dump(mode="json")
    profile_dump["hints"] = render_hints(profile, project_root)
    merged = dict(raw_data)
    for key in _PROFILE_FALLBACK_KEYS:
        if key not in merged and profile_dump[key] is not None:
            merged[key] = profile_dump[key]
    merged["acceptance"] = _resolve_acceptance(raw_data.get("acceptance"), profile)
    if written.paths is not None:
        merged["paths"] = _resolve_paths(written.paths, profile.paths, profile.name)
    _protect(merged, [CONFIG_PATH])
    merged["controls"] = _resolve_controls(profile_dump["controls"], written.controls)
    # Only what the profile wrote: a default isn't something a service says (0.39.0).
    declared = [s.model_dump(mode="json", exclude_unset=True) for s in profile.services]
    merged["services"] = _resolve_services(declared, merged.get("services"), profile)
    _grant_generators(merged, written.generators)
    _apply_sources(merged, profile, project_root)
    merged["driver_written"] = [c.id for c in written.controls if "driver" in c.model_fields_set]
    _check_executes_survey(written, profile)
    return merged


def _check_executes_survey(written: LictorFile, profile: Profile) -> None:
    """`executes` completes the profile's survey: without one it would do nothing (0.38.2)."""
    declared = [c.id for c in written.controls if "executes" in c.model_fields_set]
    if declared and profile.survey is None:
        names = ", ".join(f"'{cid}'" for cid in declared)
        msg = (
            f"executes en {names} no serviría: el perfil {profile.name} no analiza qué ejecuta "
            "cada comando. Quítalo."
        )
        raise ConfigError(msg)


def _resolve_services(
    profile_services: list[dict[str, object]], written: object, profile: Profile
) -> list[object]:
    """The profile's services, in their order, and then the project's (0.38.1).

    A project adds services and never changes one of the profile's: an id the profile already
    declares is refused, so nobody believes they changed it.
    """
    added = written if isinstance(written, list) else []
    declared = {str(service["id"]) for service in profile_services}
    for service in added:
        name = service.get("id") if isinstance(service, dict) else None
        if name in declared:
            msg = f"El servicio '{name}' ya lo declara el perfil {profile.name}: cámbiale el id."
            raise ConfigError(msg)
    return [*profile_services, *added]


def _resolve_acceptance(written: object, profile: Profile) -> object:
    """The acceptance field by field (0.38.0): each one the project doesn't write is the
    profile's, `run` and `timeout_s` included, so writing `agent_whole` copies nothing.

    The selector narrows whatever `run` is current, so it stays valid when `run` changes. What
    only the profile declares stays out (`resolve_defences` reads the driver's instructions), and
    so does what only the person writes, which a profile never declares. Without a `run` written
    or given by the profile, the load says so; a `run` written as `null`, which the schema
    admits, is a `run` not written.
    """
    inherited: dict[str, object] = {}
    if profile.acceptance is not None:
        inherited = profile.acceptance.model_dump(
            mode="json",
            exclude={"driver_hints", *_PROFILE_ONLY_ACCEPTANCE, *PERSON_ONLY_ACCEPTANCE},
        )
    if written is None:
        return inherited
    if not isinstance(written, dict):
        return written
    given = {key: value for key, value in written.items() if (key, value) != ("run", None)}
    merged = {**inherited, **given}
    if "run" not in merged:
        raise ConfigError(missing_acceptance_run_message(profile.name))
    return merged


def missing_acceptance_run_message(profile: str) -> str:
    """Why an acceptance without `run` doesn't load: its profile gives none to inherit."""
    return (
        f"Falta acceptance.run: el perfil {profile} no declara aceptación. Escribe en lictor.json "
        "la orden que la ejecuta y deja un JUnit en {out}; lo demás de acceptance se queda."
    )


# Where `{source}` is expanded, and how (ADR-0027, point 2); anywhere else it is refused.
_COMMAND_KEYS: Final = ("run", "adds", "agent_run", "agent_fix")
_PATH_KEYS: Final = ("writable", "protected", "generated")


def _apply_sources(merged: dict[str, object], profile: Profile, project_root: Path) -> None:
    """Resolve the roots, protect each member's file and write every `{source}` (ADR-0027).

    The roots are read from the project at hand, the run's worktree included; a profile that
    resolves none leaves `{source}` refused wherever it was written.
    """
    if profile.sources is None:
        _refuse_placeholder(merged, "", allowed=False)
        return
    sources = read_sources(profile.sources, project_root)
    merged["sources"] = SourcesConfig.of(sources).model_dump(mode="json")
    _protect_members(merged, sources)
    _expand_commands(merged, sources.paths)
    _expand_paths_and_texts(merged, sources.paths)
    _refuse_placeholder(merged, "", allowed=True)


def _expand_commands(merged: dict[str, object], roots: Sequence[str]) -> None:
    """The commands of each control and of the acceptance, each word once per root."""
    for control in _dicts(merged.get("controls")):
        for key in _COMMAND_KEYS:
            if isinstance(control.get(key), str):
                control[key] = expand_command(str(control[key]), roots)
    acceptance = merged.get("acceptance")
    if isinstance(acceptance, dict) and isinstance(acceptance.get("run"), str):
        merged["acceptance"] = {**acceptance, "run": expand_command(acceptance["run"], roots)}


def _expand_paths_and_texts(merged: dict[str, object], roots: Sequence[str]) -> None:
    """The paths, one entry per root, and the texts, the roots listed."""
    paths = merged.get("paths")
    if isinstance(paths, dict):
        merged["paths"] = {
            key: expand_paths(value, roots) if key in _PATH_KEYS else value
            for key, value in paths.items()
        }
    code_paths = merged.get("code_paths")
    if isinstance(code_paths, list):
        merged["code_paths"] = expand_paths(code_paths, roots)
    hints = merged.get("hints")
    if isinstance(hints, str):
        merged["hints"] = expand_text(hints, roots)
    merged["scoped_hints"] = [
        {**hint, "text": expand_text(hint["text"], roots)}
        if isinstance(hint.get("text"), str)
        else hint
        for hint in _dicts(merged.get("scoped_hints"))
    ]


def _dicts(value: object) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _refuse_placeholder(value: object, where: str, *, allowed: bool) -> None:
    if isinstance(value, str) and SOURCE_PLACEHOLDER in value:
        raise ConfigError(placeholder_message(where, allowed))
    if isinstance(value, dict):
        for key, item in value.items():
            _refuse_placeholder(item, f"{where}.{key}" if where else str(key), allowed=allowed)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _refuse_placeholder(item, f"{where}[{index}]", allowed=allowed)


def _protect_members(merged: dict[str, object], sources: Sources) -> None:
    """Each member's project file joins the protected paths: it decides what `prepare` installs."""
    if sources.workspace is None:
        return
    owners = sorted({r.owner for r in sources.roots} | set(sources.without_root))
    files = [f"{owner}/{sources.workspace}" for owner in owners if owner != PROJECT_OWNER]
    _protect(merged, files)


def _protect(merged: dict[str, object], files: Sequence[str]) -> None:
    """Join files to the resolved `paths.protected`, each one it doesn't name yet.

    `lictor.json` joins it in every profile (0.39.0): the rule is `always_a_persons`; here it is
    for the prompts and `doctor` to say it.
    """
    paths = merged.get("paths")
    if not isinstance(paths, dict):
        return
    protected = list(paths.get("protected", []))
    named = {PurePosixPath(path) for path in protected}
    added = [file for file in files if PurePosixPath(file) not in named]
    merged["paths"] = {**paths, "protected": [*protected, *added]}


def _grant_generators(merged: dict[str, object], generators: Sequence[str]) -> None:
    """The generators the person declared are the agent's to run, whatever it was given (S4)."""
    tools = merged.get("agent_tools")
    if generators and isinstance(tools, list):
        merged["agent_tools"] = list(generator_tools(tools, generators))


def _resolve_paths(
    written: PathsChange, profile: PathsConfig | None, profile_name: str
) -> dict[str, list[str]]:
    """The project's `paths` over the profile's (S27): `writable` and `driver` replace, and
    `protected` joins the profile's, in that order and without repeating, since it only protects
    more. `generated` is the project's alone: a profile doesn't know its framework (ADR-0024).
    Without the profile's, every key is the project's to write. No profile lets either name
    `lictor.json` (0.39.0)."""
    _refuse_naming_config(written)
    if profile is None:
        missing = [
            f"paths.{key}"
            for key in ("writable", "driver", "protected")
            if getattr(written, key) is None
        ]
        if missing:
            raise ConfigError(
                f"El perfil {profile_name} no declara paths: escribe en lictor.json "
                f"{' y '.join(missing)}."
            )
        return written.model_dump()
    _refuse_unprotecting(written.writable or [], profile, profile_name)
    protected = list(profile.protected)
    protected += [path for path in written.protected or [] if path not in protected]
    return {
        "writable": written.writable or list(profile.writable),
        "driver": written.driver or list(profile.driver),
        "protected": protected,
        "generated": written.generated,
    }


def _refuse_naming_config(written: PathsChange) -> None:
    """`lictor.json` among the agent's or the driver's paths, in any profile (0.39.0)."""
    for key, value in (("writable", written.writable), ("driver", written.driver)):
        problem = config_paths_message(key, value or [])
        if problem is not None:
            raise ConfigError(problem)


def _refuse_unprotecting(writable: list[str], profile: PathsConfig, profile_name: str) -> None:
    """A writable path the project writes at or under one the profile protects: `protected` only
    joins the profile's, so leaving it out there doesn't open it, and the overlap would read as
    the same path twice."""
    for path in writable:
        for guarded in profile.protected:
            if path_within(path, (guarded,)):
                raise ConfigError(
                    f"paths.writable incluye '{path}', pero '{guarded}' lo protege el perfil "
                    f"{profile_name}: paths.protected solo añade rutas a las del perfil, no las "
                    "quita. Saca la ruta de paths.writable."
                )


# The fields of a run of its own, which a reader doesn't have (ADR-0008, point 2).
# Fields of a run: a reader has none, so turning a control into one drops them (F83: agent_fix).
RUN_FIELDS = (
    "executes",
    "empty_exit_codes",
    "timeout_s",
    "when_exists",
    "limit",
    "agent_fix",
    "agent",
    "max_skipped",
    "needs",
    "budget_s",
)


def _resolve_controls(
    profile_controls: list[dict[str, object]], changes: Sequence[ControlChange]
) -> list[dict[str, object]]:
    """Apply the project's changes by `id` over the profile's controls.

    A control of the profile keeps its place. One the project adds goes after the control it
    writes before it, or at the end if it is the first: so a copy of the profile, with or without
    controls of its own in between, resolves in the order it was written. `enabled: false` drops
    a control and merges nothing.
    """
    resolved: list[dict[str, object] | None] = [dict(control) for control in profile_controls]
    ids = [str(control["id"]) for control in profile_controls]
    known = ", ".join(ids)
    previous: int | None = None
    for change in changes:
        place = ids.index(change.id) if change.id in ids else None
        if not change.enabled:
            _check_drop(change, place, known)
            if place is not None:
                resolved[place] = None
            previous = place if place is not None else previous
            continue
        base = resolved[place] if place is not None else None
        control = resolve_shape(base, change, known)
        if place is None:
            place = len(resolved) if previous is None else previous + 1
            resolved.insert(place, control)
            ids.insert(place, change.id)
        else:
            resolved[place] = control
        previous = place
    return [control for control in resolved if control is not None]


def _check_drop(change: ControlChange, place: int | None, known: str) -> None:
    if place is None:
        msg = (
            f"El control '{change.id}' que quitas con enabled: false no está en el perfil, "
            f"que tiene {known}"
        )
        raise ConfigError(msg)
    extra = sorted(change.model_fields_set - {"id", "enabled"})
    if extra:
        msg = (
            f"El control '{change.id}' se quita con enabled: false, así que {_names(extra)} "
            "no se aplicaría: quítalo."
        )
        raise ConfigError(msg)


def _names(fields: Sequence[str]) -> str:
    return " y ".join(", ".join(fields).rsplit(", ", 1)) if fields else ""


def resolve_shape(
    base: dict[str, object] | None, change: ControlChange, known: str = ""
) -> dict[str, object]:
    """What a control is once a change of `lictor.json` applies over its base (ADR-0008).

    The base is the profile's control, or None for a new `id`. Written is what the change has
    in `model_fields_set`, a null included; what the shape decides is resolved here, before
    pydantic, so each mistake gets its own message and never the error of a union's branches.
    """
    written = change.model_dump(mode="json", include=change.model_fields_set - {"enabled"})
    has_run = "run" in written
    reads = [name for name in ("reads", "adds") if name in written]
    run_fields = [name for name in RUN_FIELDS if name in written]
    if has_run and reads:
        raise ConfigError(two_shapes_message(change.id))
    if base is None:
        return _new_control(change.id, written, reads, run_fields, known)
    if "reads" not in base:
        if has_run or not reads:
            return {**base, **written}
        return {**_without(base, ("run", *RUN_FIELDS)), **_as_reader(change.id, base, written)}
    if has_run:
        return {**_without(base, ("reads", "adds")), **written}
    _check_reader_report(change.id, written)
    if run_fields:
        raise ConfigError(_run_fields_message(change.id, run_fields, str(base["reads"])))
    return {**base, **written}


def _as_reader(
    control_id: str, base: dict[str, object], written: dict[str, object]
) -> dict[str, object]:
    """A control of the profile that runs, turned into a reader by what was written."""
    missing = [name for name in ("reads", "adds") if name not in written]
    if missing:
        msg = (
            f"El control '{control_id}' del perfil ejecuta un comando: para que lea la "
            f"ejecución de otro hacen falta reads y adds, y falta {missing[0]}."
        )
        raise ConfigError(msg)
    _check_reader_report(control_id, {"report": base["report"], **written})
    run_fields = [name for name in RUN_FIELDS if name in written]
    if run_fields:
        raise ConfigError(_run_fields_message(control_id, run_fields, str(written["reads"])))
    return written


def _new_control(
    control_id: str,
    written: dict[str, object],
    reads: Sequence[str],
    run_fields: Sequence[str],
    known: str,
) -> dict[str, object]:
    adds = f"El control '{control_id}' no está en el perfil ({known}), así que lo añade"
    if "run" in written:
        missing = [name for name in ("level", "report") if name not in written]
        if missing:
            raise ConfigError(f"{adds}: escribe también {_names(missing)}")
        return written
    if not reads:
        msg = (
            f"{adds}, pero no dice qué ejecuta. Un control que ejecuta necesita level, report y "
            'run, y uno que lee la ejecución de otro, level, report: "coverage", reads y adds.'
        )
        raise ConfigError(msg)
    missing = [name for name in ("level", "report", "reads", "adds") if name not in written]
    if missing:
        msg = (
            f"{adds}, y lee la ejecución de otro: escribe también {_names(missing)} "
            '(report: "coverage")'
        )
        raise ConfigError(msg)
    _check_reader_report(control_id, written)
    if run_fields:
        raise ConfigError(_run_fields_message(control_id, run_fields, str(written["reads"])))
    return written


def _check_reader_report(control_id: str, written: dict[str, object]) -> None:
    report = written.get("report")
    if report is not None and report != "coverage":
        msg = (
            f"El control '{control_id}' lee la ejecución de otro, y un lector solo puede ser de "
            f'cobertura: su report es "coverage", no "{report}".'
        )
        raise ConfigError(msg)


def _run_fields_message(control_id: str, run_fields: Sequence[str], reads: str) -> str:
    if "limit" in run_fields:
        # A limit is no field of a run: it only goes with a complexity report (ADR-0013).
        return complexity_limit_message(control_id, "coverage")
    if len(run_fields) == 1:
        what = f"{run_fields[0]} es de una ejecución y no se aplicaría. Quítalo, o escríbelo"
    else:
        what = (
            f"{_names(run_fields)} son de una ejecución y no se aplicarían. Quítalos, o escríbelos"
        )
    reader = f"El control '{control_id}' lee la ejecución de '{reads}' y no ejecuta nada"
    return f"{reader}: {what} en '{reads}'."


def _without(control: dict[str, object], names: Sequence[str]) -> dict[str, object]:
    return {key: value for key, value in control.items() if key not in names}


def load_config(path_or_dir: Path, profiles_dir: Path | None = None) -> LictorConfig:
    """Lee y valida lictor.json desde una ruta de archivo o directorio de proyecto."""
    config_path = path_or_dir / CONFIG_FILENAME if path_or_dir.is_dir() else path_or_dir
    if not config_path.is_file():
        msg = f"No se encontró el archivo de configuración: '{config_path}'"
        raise ConfigError(msg)

    try:
        raw_text = config_path.read_text(encoding="utf-8")
        parsed = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        msg = f"Error al leer JSON de configuración en '{config_path}': {exc}"
        raise ConfigError(msg) from exc

    if not isinstance(parsed, dict):
        msg = f"El contenido de '{config_path}' debe ser un objeto JSON"
        raise ConfigError(msg)

    written, left = _written_file(parsed, profiles_dir, config_path)
    merged = _merge_profile_defaults(left, written, profiles_dir, config_path.parent)
    try:
        config = LictorConfig.model_validate(merged)
    except ValidationError as exc:
        msg = f"Configuración inválida en '{config_path}': {_validation_text(exc)}"
        raise ConfigError(msg) from exc
    _reject_unrunnable_agent_runs(config, written, config_path)
    profile = load_profile(config.profile, profiles_dir)
    _reject_stale_agent_commands(config, written, profile)
    _reject_unheard_env(config, profile)
    _reject_entries(config, profile)
    return config


def _reject_unheard_env(config: LictorConfig, profile: Profile) -> None:
    """Refuse a variable a service Lictor doesn't start names in `env` and no verification command
    inherits (0.39.0): nothing would reach the service with it."""
    heard = {*profile.verification.inherit, *config.verification.inherit}
    problems = [
        f"El servicio de fuera '{service.id}' nombra en `env` la variable {name}, que no está en "
        "`verification.inherit`: ninguna orden la vería. Añádela allí."
        for service in config.services
        for name in service.env
        if name not in heard
    ]
    if problems:
        raise ConfigError("\n".join(problems))


def _reject_entries(config: LictorConfig, profile: Profile) -> None:
    """Refuse the entry points and the test base that name what isn't there, all at once (0.39.0).

    It reads the resolved configuration: the services and controls the profile brings, and every
    path that ends up protected, whoever protects it.
    """
    services = {service.id for service in config.services}
    problems = [
        f"El punto de entrada '{point.id}' necesita el servicio '{need}', que `services` no declara"
        for point in config.entry_points
        for need in point.needs
        if need not in services
    ]
    if config.base is not None:
        problems += _base_control_problems(config, config.base)
        problems += _base_path_problems(config, config.base, profile)
        pieces = services | {point.id for point in config.entry_points}
        problems += [
            f"base.uncovered nombra '{left.piece}', que no es un servicio ni un punto de entrada"
            for left in config.base.uncovered
            if left.piece not in pieces
        ]
    if problems:
        raise ConfigError("\n".join(problems))


def _base_control_problems(config: LictorConfig, base: BaseConfig) -> list[str]:
    """Why the control `base` names can't prove a test base: it needs a command whose cases are
    read, that blocks, and that a run executes."""
    control = next((c for c in config.controls if c.id == base.control), None)
    if control is None:
        why = "no existe"
    elif isinstance(control, ReaderControlConfig):
        why = f"lee la ejecución de '{control.reads}' y no ejecuta nada"
    elif control.report != "junit":
        why = f'no deja un informe JUnit (report: "{control.report}")'
    elif control.mode != "block":
        why = f'no bloquea (mode: "{control.mode}")'
    elif control.stage == "check":
        why = 'solo corre en `lictor check` (stage: "check")'
    else:
        return []
    return [f"La base de pruebas nombra el control '{base.control}', que {why}"]


def _base_path_problems(config: LictorConfig, base: BaseConfig, profile: Profile) -> list[str]:
    forbidden = _union(profile.forbidden_paths, config.forbidden_paths)
    problems = (_base_path_problem(path, config.paths, forbidden) for path in base.paths)
    return [problem for problem in problems if problem is not None]


def _base_path_problem(path: str, paths: PathsConfig, forbidden: Sequence[str]) -> str | None:
    """Why a path of the test base isn't only the person's, if it isn't.

    The driver's paths are usually protected too, from the implementer: the driver writes them.
    """
    for own in paths.driver:
        if path_within(path, (own,)):
            return (
                f"'{path}' es de la base de pruebas y está en '{own}', que escribe el driver: "
                "lleva la base a una carpeta propia"
            )
        if path_within(own, (path,)):
            return (
                f"'{path}' es de la base de pruebas y contiene '{own}', que escribe el driver: da "
                f"a la base una carpeta propia, como '{PurePosixPath(own).parent / 'base'}'"
            )
    if path_within(path, paths.protected) or forbidden_paths([path], forbidden):
        return None
    return (
        f"'{path}' es de la base de pruebas y el agente puede escribirla: añádela a "
        "`paths.protected`"
    )


def domain_entry_points(config: LictorConfig) -> tuple[EntryPoint, ...]:
    """The project's entry points as the domain sees them, in the order they are declared."""
    return tuple(point.domain() for point in config.entry_points)


def domain_base(config: LictorConfig) -> Base | None:
    """The project's test base as the domain sees it, or None if it declares none."""
    return config.base.domain() if config.base is not None else None


def _written_file(
    parsed: dict[str, object], profiles_dir: Path | None, config_path: Path
) -> tuple[LictorFile, dict[str, object]]:
    """What `lictor.json` writes, validated, with what is left of it to merge; or one error with
    everything wrong in it.

    The profile it names, the keys that no longer exist and its values don't depend on one
    another, so they are told together, in that order; what needs the merge comes after.
    """
    profile, problems = _resolved_profile(parsed.get("profile"), profiles_dir)
    problems += _allow_empty_problems(parsed, profile)
    # A null agent_commands is left out, as it always was.
    if parsed.get("agent_commands") is not None:
        problems.append(agent_commands_message())
    if "conventions" in parsed:
        problems.append(conventions_message())
    refused = _profile_only_fields(parsed)
    problems += [_profile_only_message(name) for name in refused]
    if profile is not None:
        exclusive = _exclusive_fields(profile, parsed)
        problems += [_EXCLUSIVE_MESSAGES[name](profile.name) for name in exclusive]
        refused += exclusive
    left = _left_to_validate(parsed, refused)
    try:
        written = LictorFile.model_validate(left)
    except ValidationError as exc:
        if not problems:
            msg = f"Configuración inválida en '{config_path}': {_validation_text(exc)}"
            raise ConfigError(msg) from exc
        problems += _validation_problems(exc)
    if len(problems) == 1:
        raise ConfigError(problems[0])
    if problems:
        raise ConfigError(_problems_message(config_path, problems))
    return written, left


def _resolved_profile(
    reference: object, profiles_dir: Path | None
) -> tuple[Profile | None, list[str]]:
    """The profile `lictor.json` names, or why it doesn't load (retired, unknown, another
    version). One not named, or not a text, is the validation's to tell."""
    if not isinstance(reference, str) or not reference:
        return None, []
    try:
        return load_profile(reference, profiles_dir), []
    except ConfigError as exc:
        return None, [str(exc)]


def _left_to_validate(parsed: dict[str, object], refused: Sequence[str]) -> dict[str, object]:
    """What `lictor.json` writes without what is already told in Lictor's words, never named
    again by pydantic: the keys that no longer exist and each field refused (`section.key`).

    The rest of a section stays, so a wrong value beside a refused field is told in the same
    error. A section left empty goes whole: the person wrote nothing else in it.
    """
    left = {
        key: value for key, value in parsed.items() if key not in ("agent_commands", "conventions")
    }
    for name in refused:
        section, _, key = name.rpartition(".")
        part = left.get(section)
        if not section:
            left.pop(key, None)
        elif isinstance(part, dict):
            left[section] = _without(part, (key,))
            if not left[section]:
                del left[section]
    controls = left.get("controls")
    if isinstance(controls, list):
        left["controls"] = [
            _without(c, ("allow_empty",)) if isinstance(c, dict) else c for c in controls
        ]
    return left


def _problems_message(config_path: Path, problems: Sequence[str]) -> str:
    """Every problem of the file, one per line, under a header with how many there are."""
    lines = ["- " + problem.replace("\n", "\n  ") for problem in problems]
    header = f"Configuración inválida en '{config_path}': {len(problems)} problemas"
    return "\n".join([header, *lines])


# What only the profile declares, each with the message that says where the project's own goes.
# The fields only the profile declares that have a sentence of their own: where the project's goes.
_OWN_MESSAGES: Final[Mapping[str, Callable[[], str]]] = {
    "acceptance.needs_plugins": needs_plugins_message,
    "survey": survey_message,
    "refactor_hints": refactor_hints_message,
}


# Every field of a profile a project never writes (ADR-0020): what the profile has and the file
# a person writes doesn't, taken from the models so that a new one is refused the same way.
_PROFILE_ONLY_FIELDS: Final = tuple(
    sorted(set(Profile.model_fields) - set(LictorFile.model_fields))
)
_PROFILE_ONLY_ACCEPTANCE: Final = tuple(
    sorted(set(ProfileAcceptance.model_fields) - set(AcceptanceConfig.model_fields))
)
_PROFILE_ONLY_VERIFICATION: Final = tuple(
    sorted(set(ProfileVerification.model_fields) - set(ProjectVerification.model_fields))
)


def _profile_only_fields(parsed: Mapping[str, object]) -> list[str]:
    """Every field written that only the profile declares, as `section.key`, even when the
    profile declares none."""
    sections = (
        ("acceptance.", parsed.get("acceptance"), _PROFILE_ONLY_ACCEPTANCE),
        ("", parsed, _PROFILE_ONLY_FIELDS),
        ("verification.", parsed.get("verification"), _PROFILE_ONLY_VERIFICATION),
    )
    return [
        f"{prefix}{key}"
        for prefix, written, keys in sections
        for key in keys
        if isinstance(written, dict) and key in written
    ]


def _profile_only_message(name: str) -> str:
    """Its own sentence where it has one; else the common one, never pydantic's."""
    own = _OWN_MESSAGES.get(name)
    return own() if own is not None else profile_only_message(name)


# What the project may write only where its profile declares nothing (ADR-0020), with what it is
# told. The profile's `prepare` is the contract of the hashed environment and its `driver_hints`
# the instructions of its oracle: replacing either changes what the profile guarantees. Excluding
# code from the profile's code paths would weaken `L0-alcance`.
_EXCLUSIVE_MESSAGES: Final[Mapping[str, Callable[[str], str]]] = {
    "acceptance.driver_hints": driver_hints_message,
    "verification.prepare": prepare_message,
    "code_exclude": code_exclude_message,
}


def _exclusive_fields(profile: Profile, written: Mapping[str, object]) -> list[str]:
    """Every field written that its profile already declares, as `section.key`."""
    refused = {
        "acceptance.driver_hints": _written(written, "acceptance", "driver_hints")
        and bool(_driver_hints_of(profile)),
        "verification.prepare": _written(written, "verification", "prepare")
        and bool(profile.verification.prepare),
        "code_exclude": bool(written.get("code_exclude")) and bool(profile.code_paths),
    }
    return [name for name, found in refused.items() if found]


def _written(written: Mapping[str, object], section: str, key: str) -> bool:
    """Tell whether `lictor.json` gives `section.key` a value that isn't empty."""
    part = written.get(section)
    return isinstance(part, dict) and bool(part.get(key))


def _driver_hints_of(profile: Profile) -> str:
    return profile.acceptance.driver_hints if profile.acceptance is not None else ""


def _union(profile: Sequence[str], project: Sequence[str]) -> tuple[str, ...]:
    """The profile's values, then the project's it lacks: adding only ever rejects more."""
    return tuple(dict.fromkeys([*profile, *project]))


def _reject_unrunnable_agent_runs(
    config: LictorConfig, written: LictorFile, config_path: Path
) -> None:
    """Refuse an `agent_run` or `agent_fix` the project writes and the agent couldn't run.

    One inherited from the profile under tools the project narrowed is only left untold
    (`domain_controls`): nobody asked for it there.
    """
    asked = {
        (change.id, name)
        for change in written.controls
        for name in _AGENT_COMMANDS
        if name in change.model_fields_set and getattr(change, name) is not None
    }
    problems = [
        problem
        for control in config.controls
        for name in _AGENT_COMMANDS
        if _asked_and_not_granted(asked, control, name)
        for problem in agent_run_problems([_only(control, name)], config.agent_tools)
    ]
    if problems:
        msg = f"Configuración inválida en '{config_path}': " + "\n".join(problems)
        raise ConfigError(msg)


def _asked_and_not_granted(
    asked: Collection[tuple[str, str]],
    control: CommandControlConfig | ReaderControlConfig,
    name: str,
) -> bool:
    """Whether the project wrote this command and it needs a rule of its own: the `agent_run` of
    a control granted to the agent doesn't (S17)."""
    if (control.id, name) not in asked:
        return False
    return not (name == "agent_run" and granted_check(control))


def _only(
    control: CommandControlConfig | ReaderControlConfig, name: str
) -> CommandControlConfig | ReaderControlConfig:
    """The control with only one of the agent's commands, to judge that one alone."""
    others = {other: None for other in _AGENT_COMMANDS if other != name and hasattr(control, other)}
    return control.model_copy(update=others)


def _changed_runs(config: LictorConfig, written: LictorFile) -> set[str]:
    """The controls whose command the project changed: their `run`, or a reader's `adds`.

    A reader also changes when the control it reads does: what its `agent_run` measures runs that.
    """
    changes = {change.id: change.model_fields_set for change in written.controls}
    ran = {cid for cid, fields in changes.items() if "run" in fields}
    readers = {
        c.id
        for c in config.controls
        if isinstance(c, ReaderControlConfig)
        and ({"adds", "reads"} & changes.get(c.id, set()) or c.reads in ran)
    }
    return ran | readers


def _reject_stale_agent_commands(
    config: LictorConfig, written: LictorFile, profile: Profile
) -> None:
    """Refuse an agent's command inherited from the profile by a control whose run changed (F83).

    The profile's `agent_run` or `agent_fix` was written for its own `run`: under another one it
    may check or fix something else, and the attempt it costs is how it shows. The fix is always to
    write it, or `null`, so it is an error and not a warning.
    """
    fields = {change.id: change.model_fields_set for change in written.controls}
    theirs = {control.id: control for control in profile.controls}
    problems = [
        stale_agent_command_message(cid, name, inherited)
        for cid in sorted(_changed_runs(config, written))
        if (base := theirs.get(cid)) is not None
        for name in _AGENT_COMMANDS
        if name not in fields.get(cid, set())
        and (inherited := getattr(base, name, None)) is not None
    ]
    if problems:
        raise ConfigError("\n".join(problems))


_AGENT_COMMANDS: Final = ("agent_run", "agent_fix")


def _validation_text(exc: ValidationError) -> str:
    """Lictor's own messages alone when every error is one: they say what to fix.

    Pydantic's dump of the merged configuration would bury them; any other error keeps it.
    """
    return "\n".join(_validation_problems(exc))


def _validation_problems(exc: ValidationError) -> list[str]:
    """Each of Lictor's own messages apart, or pydantic's whole text as one."""
    errors = exc.errors()
    if all(error["type"] == "value_error" for error in errors):
        return [str(error["msg"]).removeprefix("Value error, ") for error in errors]
    return [str(exc)]


def _allow_empty_problems(raw: Mapping[str, object], profile: Profile | None) -> list[str]:
    """Each control with the old field, naming what the profile declares instead."""
    controls = raw.get("controls")
    if not isinstance(controls, list):
        return []
    return [
        _allow_empty_in_profile(profile, control_id)
        if profile is not None
        else allow_empty_message(control_id, None)
        for control in controls
        if isinstance(control, dict) and "allow_empty" in control
        for control_id in [str(control.get("id", ""))]
    ]


def _allow_empty_in_profile(profile: Profile, control_id: str) -> str:
    """Name the codes that apply instead: the control's own, or its read control's."""
    by_id = {c.id: c for c in profile.controls}
    control = by_id.get(control_id)
    if isinstance(control, ReaderControlConfig):
        read = by_id.get(control.reads)
        codes = read.empty_exit_codes if isinstance(read, CommandControlConfig) else None
        return allow_empty_message(control_id, codes, reads=control.reads)
    codes = control.empty_exit_codes if control is not None else None
    return allow_empty_message(control_id, codes)


def _reject_reserved_names(
    project: ProjectVerification, profile: ProfileVerification, oracle: ProfileOracle
) -> None:
    impostor = oracle.interface_impostor
    fixed_by_profile = {
        *(impostor.variables if impostor is not None else []),
        *profile.env,
        *profile.inherit,
        *profile.prepare_inherit,
        *profile.prepare_ask,
        *profile.prepare_home_files,
        profile.plugin_variable,
    }
    for name in (*project.env, *project.inherit, *project.prepare_inherit):
        if name in fixed_by_profile or any(fnmatchcase(name, p) for p in profile.reserved):
            msg = f"verification no puede declarar '{name}': esa variable la gobierna el perfil"
            raise ConfigError(msg)


def _profile_files(profile: ProfileVerification, profiles_dir: Path | None) -> list[Path]:
    sources = [_resolve_profiles_dir(profiles_dir) / file for file in profile.files]
    for source in sources:
        if not source.is_file():
            raise ConfigError(f"Falta el fichero del perfil: '{source}'")
    return sources


def resolve_defences(config: LictorConfig, profiles_dir: Path | None = None) -> Defences:
    """Combine the project's needs with its profile: the profile wins, the project only adds."""
    profile = load_profile(config.profile, profiles_dir)
    _reject_reserved_names(config.verification, profile.verification, profile.oracle)
    _reject_plugin_conditions(config, profile.verification)
    roots = config.sources.domain().paths if config.sources is not None else ()
    code_paths = _union(expand_paths(profile.code_paths, roots), config.code_paths)
    problem = config_exempt_message(profile.driver_exempt_paths) or code_paths_problem(
        code_paths, config.paths.writable
    )
    if problem is not None:
        raise ConfigError(problem)
    return Defences(
        verification=_verification_spec(
            profile.verification, config.verification, profiles_dir, roots, config.paths.driver
        ),
        suppressions=_union(profile.suppressions, config.suppressions),
        banned_patterns=_union(profile.banned_patterns, config.banned_patterns),
        forbidden_paths=_union(profile.forbidden_paths, config.forbidden_paths),
        driver_exempt_paths=profile.driver_exempt_paths,
        driver_hints=expand_text(_driver_hints_of(profile), roots)
        or config.acceptance.driver_hints,
        refactor_hints=profile.refactor_hints,
        code_paths=code_paths,
        code_exclude=tuple(config.code_exclude),
        map_link=profile.oracle.link,
        red_kinds=tuple(profile.oracle.red_kinds),
        impostors=_impostors(profile.oracle),
        declared_impostors=profile.oracle.declared_impostors,
        interface_impostor=_interface_impostor(profile.oracle),
        targets_variable=profile.oracle.targets,
        needs_plugins=dict(profile.acceptance.needs_plugins) if profile.acceptance else {},
        plugins_noted=dict(profile.verification.plugins_noted),
        survey_run=expand_command(profile.survey.run, roots) if profile.survey else None,
        ci_hooks=dict(profile.survey.ci_hooks) if profile.survey is not None else {},
        module_names_advice=profile.survey.advice.module_names if profile.survey else None,
        detect=tuple(profile.detect),
    )


def _reject_plugin_conditions(config: LictorConfig, profile: ProfileVerification) -> None:
    """A control that runs only with a plugin needs the profile's command that lists them."""
    if profile.plugins_command:
        return
    for control in config.controls:
        if control.when_plugin is not None:
            raise ConfigError(plugin_without_list_message(control.id))


def _verification_spec(
    profile: ProfileVerification,
    project: ProjectVerification,
    profiles_dir: Path | None,
    roots: Sequence[str],
    driver: Sequence[str] = (),
) -> VerificationEnvSpec:
    """The verification environment: the profile's, with what the project adds to it.

    The roots and the driver's paths go in its fixed variables, so every command gets them, the
    survey included, and neither the project nor the caller can set them: `LICTOR_*` is reserved
    (ADR-0027, point 3).
    """
    fixed = {SOURCES_VARIABLE: sources_value(roots)} if roots else {}
    if driver:
        fixed[DRIVER_VARIABLE] = driver_value(driver)
    return VerificationEnvSpec(
        prepare=profile.prepare or project.prepare,
        prepare_inherit=[*profile.prepare_inherit, *project.prepare_inherit],
        prepare_ask=profile.prepare_ask,
        prepare_home_files=profile.prepare_home_files,
        inherit=[*profile.inherit, *project.inherit],
        asked_inherit=project.inherit,
        asked_prepare_inherit=project.prepare_inherit,
        env={**project.env, **profile.env, **fixed},
        files_dir_command=profile.files_dir_command,
        files=_profile_files(profile, profiles_dir),
        plugin_variable=profile.plugin_variable,
        plugins=profile.plugins,
        plugins_command=profile.plugins_command,
    )


def _impostors(oracle: ProfileOracle) -> Impostors | None:
    imp = oracle.impostors
    if imp is None:
        return None
    return Impostors(
        imp.pattern, tuple(StubConstant(r.code, r.name, r.double) for r in imp.replacements)
    )


def _interface_impostor(oracle: ProfileOracle) -> InterfaceImpostor | None:
    face = oracle.interface_impostor
    if face is None:
        return None
    return InterfaceImpostor(
        face.variable, face.control, tuple(face.modes), face.gherkin, face.entries
    )


# `lictor.json` as a commit holds it, relative to the project's root: `./` makes git read it
# there, which may be a folder of the repository (`project_root_of`), not its root.
CONFIG_AT_COMMIT: Final = f"./{CONFIG_FILENAME}"


def unattended_in(text: str) -> bool:
    """Whether a `lictor.json`, as a commit holds it, allows an assertion without a terminal
    (0.38.2, ADR-0025).

    Only its `assertion` key is read, with the model the tree's is loaded with: the rest may be
    another version's or another profile's. Anything but a valid `true` allows nothing: not JSON,
    no key, `false`, `"yes"`, `1`, a key too many. It fails closed."""
    try:
        data = json.loads(text)
    except ValueError:
        return False
    raw = data.get("assertion") if isinstance(data, dict) else None
    if raw is None:
        return False
    try:
        return AssertionConfig.model_validate(raw).unattended
    except ValidationError:
        return False


def config_fingerprint(config: LictorConfig, defences: Defences) -> str:
    """Hash what a run depends on: the resolved values, whatever file each one came from."""
    payload = fingerprint_payload(config, defences)
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def fingerprint_payload(config: LictorConfig, defences: Defences) -> dict[str, object]:
    """What `config_fingerprint` hashes, as JSON values.

    Files count by name and content, so moving the installation doesn't look like a change.
    """
    resolved = asdict(defences)
    resolved["verification"]["files"] = {
        source.name: hashlib.sha256(source.read_bytes()).hexdigest()
        for source in defences.verification.files
    }
    # The person's names again, apart from the profile's, only for a warning (0.38.3): `inherit`
    # and `prepare_inherit` already have them.
    for told_only in ("asked_inherit", "asked_prepare_inherit"):
        del resolved["verification"][told_only]
    # Retention is read only when a run starts: changing it mustn't keep one from resuming.
    # So are the blind spots a person accepts: only the reports read them (ADR-0015).
    # The budget is each invocation's own: a resume may bring another (S61). The selector of the
    # agent's loop decides nothing, and one that selects nothing is found mid-run: fixing it
    # mustn't keep the run from resuming. Nor does whether the agent runs the whole acceptance
    # (0.38.0): the verification runs it all the same. Nor do the agent's turn limits change what
    # a green proves: whoever sees a cut call in a pause raises its role's and resumes; the
    # journal keeps each call's limit, so the report stays exact. Nor does the suite's budget
    # (0.38.0): it never changes what a green proves, and whoever sees it warned mid-run adjusts
    # it and resumes. Nor does `acceptance.parallel` (0.38.2): if the person's word is true it
    # changes no proof, and whoever sees the runs step on each other must be able to go back to 1
    # and resume; what was used stays in `driver.measured`. Nor does what a control `executes`
    # (0.38.2): it changes no command and no verdict, only facts that are told; what reaches an
    # agent of it (`ci_only_rule`) is the start's and lives in the state, and a command declared
    # without a JUnit vouches for nothing (`unexecuted`), so a change mid-run can only move a file
    # between told classes or judge what wasn't judged, never silence it. Nor does whether
    # `driver` is written rather than left to its default (0.38.2): only `doctor` reads it; the
    # value it resolves to is in the control.
    # `assertion` is the exception: it does change what an asserted green means (0.38.2). It
    # stays out because it is never read from the tree a resume compares, only from the commit the
    # run started from, which can't change under the run; inside, it would also change every
    # project's fingerprint, with the key or without it.
    # `entry_points` and `base` are in, since a driver's verdict depends on them (0.39.0), but
    # only when written: a project without them keeps its fingerprint. What the person accepts
    # that the base doesn't cover stays out, as the blind spots do.
    project = config.model_dump(
        mode="json",
        exclude={
            "assertion": True,
            "driver_written": True,
            "backend": {"max_turns"},
            "retention": True,
            "blind_spots": True,
            "base": {"uncovered"},
            "limits": {"budget"},
            "acceptance": {"agent_select", "agent_whole", "budget_s", "parallel"},
            "controls": {"__all__": {"budget_s", "executes"}},
        },
    )
    if resolved["interface_impostor"] is not None and not project["entry_points"]:
        # Whether the profile observes them changes a verdict only where there is one to observe.
        del resolved["interface_impostor"]["entries"]
    for name in ("entry_points", "base"):
        if not project[name]:
            del project[name]
    return {"config": project, "defences": resolved}


def export_config_schema(output_path: Path | None = None) -> dict[str, object]:
    """Exporta el JSON Schema de lictor.json (`LictorFile`) y opcionalmente lo guarda en disco."""
    schema: dict[str, object] = LictorFile.model_json_schema()
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(schema, indent=2, ensure_ascii=False) + "\n"
        output_path.write_text(payload, encoding="utf-8")
    return schema
