import re
import shlex
from collections.abc import Callable, Mapping, Sequence
from fnmatch import fnmatchcase
from pathlib import PurePosixPath
from typing import Annotated, Any, Final, Literal, Self
from unicodedata import normalize

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Discriminator,
    Field,
    StrictBool,
    Tag,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic.config import JsonDict

from lictor.domain.api import reference_name_problem
from lictor.domain.base_proof import Base, Uncovered
from lictor.domain.consolidation import DEFAULT_ATTEMPTS as DEFAULT_CONSOLIDATION_ATTEMPTS
from lictor.domain.controls import (
    COMPLEXITY_REPORTS,
    CommandControl,
    Control,
    ReaderControl,
    allowed_by,
    complexity_limit_message,
    reader_problems,
    stage_problems,
)
from lictor.domain.entry_points import ENTERS, ENTRY_ID, EntryPoint, EntryTarget
from lictor.domain.generated import generated_problem
from lictor.domain.hints import (
    MAX_HINTS_CHARS,
    PromptRole,
    ScopedHint,
    hints_too_long_message,
    scoped_path_problem,
    scoped_too_long_message,
)
from lictor.domain.model import AGENT_ROLES, EFFORTS, Effort, ModelChoice, RoleModels, TurnLimits
from lictor.domain.red_batches import parallel_problem
from lictor.domain.rules import carved_out
from lictor.domain.services import (
    SERVICE_NAME,
    Declared,
    ExternalService,
    Service,
    service_problems,
)
from lictor.domain.sources import Root, Sources
from lictor.domain.stages import ATTEMPT, Stage
from lictor.domain.survey import GROUPS_PLACEHOLDER

ControlLevel = Literal["L1", "L2", "L4", "L5"]
ReportFormat = Literal[
    "exit-code",
    "junit",
    "mutation",
    "coverage",
    "complexity",
    "lizard",
    "duplication",
    "api",
    "structure",
]
ControlMode = Literal["block", "measure"]
SERVICE_NAME_PATTERN: Final = f"^{SERVICE_NAME.pattern}$"
# When a control runs: in every attempt of a run, or only in `lictor check` (ADR-0007).
ProfileStatus = Literal["stable", "beta", "alpha"]
RedKind = Literal["assertion", "not_implemented", "error"]
MapLinkKind = Literal["name", "scenario"]
BackendKind = Literal["claude-cli", "fake"]
BackendAuth = Literal["subscription", "api_key"]

DEFAULT_MODEL = "claude-sonnet-5-5"

_SHORT_MODEL_ALIASES = frozenset(
    {
        "opus",
        "sonnet",
        "haiku",
        "default",
        "latest",
        "claude",
        "claude-opus",
        "claude-sonnet",
        "claude-haiku",
    }
)


def _normalize_path(raw: str) -> PurePosixPath:
    cleaned = raw.strip().strip("/")
    return PurePosixPath(cleaned) if cleaned else PurePosixPath(".")


def _paths_overlap(path_a: str, path_b: str) -> bool:
    norm_a = _normalize_path(path_a)
    norm_b = _normalize_path(path_b)
    return norm_a == norm_b or norm_a.is_relative_to(norm_b) or norm_b.is_relative_to(norm_a)


def _validate_regexes(patterns: list[str]) -> list[str]:
    for pattern in patterns:
        try:
            re.compile(pattern)
        except re.error as exc:
            msg = f"banned_patterns contiene una expresión inválida '{pattern}': {exc}"
            raise ValueError(msg) from exc
    return patterns


def split_command(command: str, owner: str) -> str:
    """Refuse a command `shlex` can't split, naming whose it is: run, it would only raise then."""
    try:
        shlex.split(command)
    except ValueError as exc:
        msg = f"El comando de {owner} no se puede trocear como en una shell ({exc}): {command}"
        raise ValueError(msg) from exc
    return command


def plugin_without_list_message(control_id: str) -> str:
    """Why a control can't need a plugin in a profile that can't list what the environment loads."""
    return (
        f"El control '{control_id}' declara when_plugin, pero su perfil no tiene "
        "verification.plugins_command: sin él nadie sabe qué plugins carga el entorno, y el "
        "control no puede depender de uno. Quita when_plugin."
    )


def _validate_unique_control_ids(controls: list["ControlConfig"]) -> list["ControlConfig"]:
    seen: set[str] = set()
    for ctrl in controls:
        if ctrl.id in seen:
            msg = f"Los id de los controles deben ser únicos; duplicado: '{ctrl.id}'"
            raise ValueError(msg)
        seen.add(ctrl.id)
    return controls


# A generator's command: granted as a prefix, so an empty one would grant every command.
type Generator = Annotated[str, Field(pattern=r"^\S")]
GENERATED_DESCRIPTION: Final = (
    "Rutas de ficheros que escribe un generador, como las migraciones: `*` vale por una carpeta "
    "o un nombre. El agente puede añadir ficheros ahí, pero no cambiar ni borrar los que ya "
    "existen, y su código no cuenta en la complejidad ni en la duplicación."
)
GENERATORS_DESCRIPTION: Final = (
    "Órdenes que escriben los ficheros de paths.generated. El agente puede ejecutarlas, con lo "
    "que les añada detrás."
)


HINTS_DESCRIPTION: Final = (
    "Contexto del proyecto que llega a cada agente de cada escenario. Como mucho "
    f"{MAX_HINTS_CHARS} caracteres: lo que vale solo para unos escenarios va en scoped_hints."
)
SCOPED_HINTS_DESCRIPTION: Final = (
    "Contexto que solo llega a los escenarios de unas carpetas o unos ficheros de features/ "
    "(paths, por prefijo, sin comodines), después de hints y por encima de él si chocan. roles "
    "lo limita a driver, implement o refactor; sin roles, lo oyen los tres. Cada texto, como "
    f"mucho {MAX_HINTS_CHARS} caracteres."
)


def _check_hints_length(hints: str) -> str:
    if len(hints) > MAX_HINTS_CHARS:
        raise ValueError(hints_too_long_message(len(hints)))
    return hints


# The common hints: every prompt carries them, so they are capped as each scoped text is.
type CappedHints = Annotated[str, AfterValidator(_check_hints_length)]


class ScopedHintConfig(BaseModel):
    """A text of `hints` for the scenarios of some feature files, and the roles that hear it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    paths: list[str] = Field(min_length=1)
    text: str = Field(pattern=r"\S")
    roles: list[PromptRole] | None = Field(default=None, min_length=1)

    @field_validator("paths")
    @classmethod
    def _check_paths(cls, paths: list[str]) -> list[str]:
        for path in paths:
            if (problem := scoped_path_problem(path)) is not None:
                raise ValueError(problem)
        return paths

    @field_validator("text")
    @classmethod
    def _check_length(cls, text: str) -> str:
        if len(text) > MAX_HINTS_CHARS:
            raise ValueError(scoped_too_long_message(len(text)))
        return text

    def domain(self) -> ScopedHint:
        """The entry as the domain sees it; without `roles`, every role hears it."""
        if self.roles is None:
            return ScopedHint(tuple(self.paths), self.text)
        return ScopedHint(tuple(self.paths), self.text, tuple(dict.fromkeys(self.roles)))


class PathsConfig(BaseModel):
    """Rutas escribibles, del driver y protegidas del proyecto."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    writable: list[str] = Field(min_length=1)
    driver: list[str] = Field(min_length=1)
    protected: list[str] = Field(min_length=1)
    generated: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_generated(self) -> Self:
        problem = generated_problem(self.generated, self.writable)
        if problem is not None:
            raise ValueError(problem)
        return self

    @model_validator(mode="after")
    def _validate_no_writable_overlap(self) -> Self:
        """A protected path may lie inside a writable one, as a file of the person among the
        agent's (S59); never the same path, nor a writable path inside a protected one."""
        for w_path in self.writable:
            for p_path in self.protected:
                inside = bool(carved_out((w_path,), (p_path,)))
                if not inside and _paths_overlap(w_path, p_path):
                    msg = (
                        "paths.writable y paths.protected no pueden solaparse: "
                        f"'{w_path}' y '{p_path}'"
                    )
                    raise ValueError(msg)
            for d_path in self.driver:
                if _paths_overlap(w_path, d_path):
                    msg = (
                        "paths.writable y paths.driver no pueden solaparse: "
                        f"'{w_path}' y '{d_path}'"
                    )
                    raise ValueError(msg)
        return self


class PathsChange(BaseModel):
    """`paths` tal como lo escribe la persona: cada clave escrita sobre la del perfil.

    `writable` y `driver` sustituyen las del perfil; `protected` se suma a las suyas, porque solo
    puede proteger más (S27). Un perfil sin `paths` necesita las tres.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    writable: list[str] | None = Field(default=None, min_length=1)
    driver: list[str] | None = Field(default=None, min_length=1)
    protected: list[str] | None = Field(
        default=None,
        min_length=1,
        description="Rutas que el agente no puede cambiar: se suman a las del perfil.",
    )
    generated: list[str] = Field(default_factory=list, description=GENERATED_DESCRIPTION)


def driver_hints_message(profile: str) -> str:
    """Why `lictor.json` can't declare the driver's instructions when its profile does."""
    return (
        f"lictor.json no puede declarar acceptance.driver_hints: el perfil {profile} ya las "
        "declara, son las instrucciones de su oráculo y las mejora en cada versión, y una copia "
        "las tapa. Bórralo; lo propio del proyecto va en hints."
    )


def prepare_message(profile: str) -> str:
    """Why `lictor.json` can't declare how the environment is built when its profile does."""
    return (
        f"lictor.json no puede declarar verification.prepare: el perfil {profile} ya construye el "
        "entorno de verificación, y el hash de ese entorno es lo que vigila cada orden. "
        "Sustituirlo cambiaría lo que el perfil garantiza. Bórralo."
    )


def code_exclude_message(profile: str) -> str:
    """Why a project can't exclude code from paths its profile declares: it would weaken the
    refactor's gate (ADR-0010, amendment of 0.23.0)."""
    return (
        f"lictor.json no puede declarar code_exclude: el perfil {profile} ya dice dónde está el "
        "código, y excluir de ahí debilitaría la puerta del refactor, L0-alcance. Bórralo; a "
        "code_paths solo se le pueden añadir rutas."
    )


def profile_only_message(field: str, why: str = "", instead: str = "") -> str:
    """Why `lictor.json` can't declare a field only the profile declares, even when it declares
    none (ADR-0020): one sentence for all of them, with what it is and where the project's goes."""
    reason = f" ({why})" if why else ""
    rest = f"; {instead}" if instead else ""
    return (
        f"lictor.json no puede declarar {field}: solo lo declara el perfil{reason}, y ningún "
        f"proyecto lo escribe. Bórralo{rest}."
    )


def needs_plugins_message() -> str:
    """Why `lictor.json` can't declare what the acceptance needs: the profile's driver uses it."""
    return profile_only_message(
        "acceptance.needs_plugins", "es lo que necesita su driver, que lo usa"
    )


def agent_whole_message() -> str:
    """Why a profile can't declare `acceptance.agent_whole`: only the person writes it (0.38.0)."""
    return (
        "Un perfil no puede declarar acceptance.agent_whole: si el agente ejecuta la aceptación "
        "entera lo decide la persona en su lictor.json."
    )


def parallel_message() -> str:
    """Why a profile can't declare `acceptance.parallel`: what the acceptance's runs share is a
    fact of the project's tests, never of a profile (0.38.2)."""
    return (
        "Un perfil no puede declarar acceptance.parallel: si las ejecuciones de la aceptación no "
        "comparten nada fuera de su clon lo saben los tests del proyecto, y lo afirma la persona "
        "en su lictor.json."
    )


PARALLEL_DESCRIPTION = (
    "Cuántas ejecuciones de la aceptación pueden correr a la vez en las pruebas de los impostores "
    "del driver (por defecto 1, una a una). Con más de 1 afirmas que tus tests de aceptación no "
    "comparten nada fuera de su clon y su TMPDIR (una base de datos del sistema, un puerto fijo, "
    "un fichero en otra ruta, un contenedor con nombre) y que no dependen del tiempo. Lictor "
    "nunca usa más que las CPU del proceso, y vuelve a 1 en cuanto ve que las ejecuciones se "
    "pisan. Los ports de cada servicio deben nombrar todos los puertos que abre: uno que Lictor "
    "no le dio (el 3000 fijo de un servidor de desarrollo) lo comparten las ejecuciones fuera de "
    "su clon, y Lictor no lo ve."
)


# The fields of the acceptance only the person writes, each with why a profile can't: the profile
# refuses them, and its dump never brings them to a project, which would look written (0.38.0).
PERSON_ONLY_ACCEPTANCE: Final[Mapping[str, Callable[[], str]]] = {
    "agent_whole": agent_whole_message,
    "parallel": parallel_message,
}


def agent_commands_message() -> str:
    """Why `lictor.json` can't list the agent's commands: they come from the controls (F83)."""
    return (
        "lictor.json no puede declarar agent_commands: las órdenes del agente salen de los "
        "controles que bloquean y de la aceptación. Bórralo; lo que la tuya cambie va en el "
        "agent_run o el agent_fix de su control."
    )


def conventions_message() -> str:
    """Why `lictor.json` can't have `conventions`: the project's rules are its harness's (0.37.0).

    A key that no longer exists, said in its own words rather than pydantic's.
    """
    return (
        "conventions ya no existe. Las reglas de código del proyecto van en su CLAUDE.md (o "
        "AGENTS.md), versionado, que el agente lee de HEAD. Las que se pueden comprobar, mejor "
        "como test. Lo de una tarea, en hints. Su reviewed ya no hace falta: nada firma esos "
        "ficheros. Borra conventions de lictor.json, con su reviewed."
    )


def stale_agent_command_message(control_id: str, field: str, inherited: str) -> str:
    """What a project is told when it changes a control's run and inherits its agent's command."""
    what = "arreglar" if field == "agent_fix" else "comprobar"
    return (
        f"El control '{control_id}' cambia lo que ejecuta y hereda {field} del perfil "
        f"(`{inherited}`), que puede no {what} lo mismo: escríbelo en lictor.json, o null si el "
        "agente no debe usarlo."
    )


def survey_message() -> str:
    """Why `lictor.json` can't declare the survey: it is the profile's reading of its tools."""
    return profile_only_message(
        "survey",
        "es cómo lee lo que ve cada control",
        "lo que la persona acepta que no se vea va en blind_spots.accepted",
    )


ServiceName = Annotated[str, Field(pattern=SERVICE_NAME_PATTERN)]

NEEDS_DESCRIPTION = (
    "Los servicios (ids de services) que necesita esta orden: Lictor los arranca en su clon antes "
    "de ejecutarla, y le da sus puertos en LICTOR_SERVICE_<ID>_PORT_<NOMBRE>."
)


def reader_needs_message(control_id: str, reads: str) -> str:
    """Why a reader can't need a service: it runs nothing."""
    return (
        f"El control '{control_id}' lee la ejecución de '{reads}' y no ejecuta nada: el needs va "
        f"en '{reads}'."
    )


# Why each field of a service Lictor starts says nothing of one it only probes (0.39.0).
_NOT_EXTERNAL: Final[Mapping[str, str]] = {
    "start": "`start` no correría nunca: quítalo, o quita `external` si lo arranca Lictor",
    "stop": "`stop` no tiene a quién parar",
    "reset": "`reset` no tiene qué dejar como recién arrancado",
    "stateless": "`stateless` no cambia nada: tampoco se rearranca entre órdenes",
    "detached": "`detached` no dice nada sin `start`",
    "ports": "no elige sus `ports`: di en `env` con qué variables se llega a él",
    "stop_timeout_s": "`stop_timeout_s` no acota ninguna parada",
    "reset_timeout_s": "`reset_timeout_s` no acota ninguna limpieza",
}
_READY_TIMEOUT_S: Final = 60
_EXTERNAL_READY_TIMEOUT_S: Final = 10


class ServiceConfig(BaseModel):
    """Una orden de larga duración que necesitan algunas órdenes de verificación (0.38.1).

    Lictor la arranca una vez por clon, cuando llega la primera orden que la necesita, elige sus
    puertos, acota cada espera y la para siempre, también si Lictor muere. Entre dos órdenes que la
    usan se rearranca, salvo con `reset` (cómo se limpia) o `stateless` (no guarda estado).

    Con `external` es un servicio de fuera (0.39.0): Lictor no lo arranca ni lo para, solo
    comprueba con `ready` que responde, antes y después de cada orden que lo necesita.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: ServiceName
    external: bool = Field(
        default=False,
        description=(
            "Lo levanta la persona, y Lictor solo comprueba que responde, nunca qué ejecuta: sin "
            "start, stop, reset, stateless, detached ni ports."
        ),
    )
    env: list[str] = Field(
        default_factory=list,
        description=(
            "Con external, los nombres de las variables con las que se llega a él; cada uno tiene "
            "que estar en verification.inherit."
        ),
    )
    start: str | None = Field(
        default=None,
        min_length=1,
        description=(
            "La orden que se queda en primer plano mientras el servicio vive. Con detached, "
            "termina con 0 y deja algo en marcha. Obligatoria salvo con external."
        ),
    )
    ready: str = Field(
        min_length=1,
        description="La orden que sale con 0 cuando el servicio contesta; se repite, acotada.",
    )
    stop: str | None = Field(
        default=None,
        min_length=1,
        description="La parada limpia; corre siempre, y después Lictor mata el grupo de start.",
    )
    reset: str | None = Field(
        default=None,
        min_length=1,
        description="La orden que lo deja como recién arrancado: así se comparte entre órdenes.",
    )
    stateless: bool = Field(
        default=False,
        description="La persona declara que no guarda estado: se comparte tal cual entre órdenes.",
    )
    detached: bool = Field(
        default=False,
        description="start termina con 0 y deja el servicio en marcha (contenedores): pide stop.",
    )
    ports: list[ServiceName] = Field(
        default_factory=list,
        description=(
            "Los puertos que elige Lictor: {port.<nombre>} en las órdenes del servicio, y "
            "LICTOR_SERVICE_<ID>_PORT_<NOMBRE> en las que lo necesitan."
        ),
    )
    ready_timeout_s: int | None = Field(
        default=None,
        gt=0,
        le=1800,
        description="Cuánto se espera a que ready salga con 0: 60 s, o 10 con external.",
    )
    stop_timeout_s: int = Field(default=30, gt=0, le=600)
    reset_timeout_s: int = Field(default=60, gt=0, le=1800)

    @model_validator(mode="after")
    def _validate_commands(self) -> Self:
        for name in ("start", "ready", "stop", "reset"):
            command = getattr(self, name)
            if command is not None:
                split_command(command, f"{name} del servicio '{self.id}'")
        return self

    @model_validator(mode="after")
    def _validate_who_starts_it(self) -> Self:
        """A service is Lictor's, with `start`, or the person's, with `external`: never guessed
        from what is missing, and each field out of place says why."""
        if self.external:
            problems = [
                f"'{self.id}' es de fuera: Lictor no lo arranca, así que {why}"
                for name, why in _NOT_EXTERNAL.items()
                if name in self.model_fields_set
            ]
        else:
            problems = _starting_problems(self.id, self.start, self.env)
        if problems:
            raise ValueError("\n".join(problems))
        return self

    def domain(self) -> Declared:
        """The service as the domain sees it."""
        if self.external:
            return ExternalService(
                self.id,
                self.ready,
                tuple(self.env),
                self.ready_timeout_s or _EXTERNAL_READY_TIMEOUT_S,
            )
        return Service(
            id=self.id,
            start=self.start or "",
            ready=self.ready,
            stop=self.stop,
            reset=self.reset,
            stateless=self.stateless,
            detached=self.detached,
            ports=tuple(self.ports),
            ready_timeout_s=self.ready_timeout_s or _READY_TIMEOUT_S,
            stop_timeout_s=self.stop_timeout_s,
            reset_timeout_s=self.reset_timeout_s,
        )


def _starting_problems(name: str, start: str | None, env: Sequence[str]) -> list[str]:
    """What a service Lictor starts can't lack, nor say."""
    problems: list[str] = []
    if start is None:
        problems.append(
            f"A '{name}' le falta `start`, la orden que lo arranca; si lo levantas tú y Lictor "
            "solo tiene que comprobar que responde, declara `external: true`"
        )
    if env:
        problems.append(
            f"`env` de '{name}' solo vale con `external`: a un servicio que arranca Lictor se "
            "llega por sus `ports`"
        )
    return problems


def _check_services(
    services: Sequence[ServiceConfig],
    controls: Sequence["CommandControlConfig | ReaderControlConfig"],
    acceptance: "AcceptanceConfig | None",
) -> None:
    """What the services and what needs them can't say, all at once (`service_problems`)."""
    commands = [] if acceptance is None else [acceptance.run, acceptance.agent_select or ""]
    declared = [service.domain() for service in services]
    problems = service_problems(
        declared,
        [domain_control(control) for control in controls],
        commands,
        acceptance.needs if acceptance is not None else (),
    )
    if acceptance is not None:
        shared = parallel_problem(acceptance.parallel, acceptance.needs, declared)
        problems.extend([shared] if shared else [])
    if problems:
        raise ValueError("\n".join(problems))


ENTRY_POINTS_DESCRIPTION: Final = (
    "Por dónde entran las pruebas en el proyecto: con qué llamada, si corre en el proceso de la "
    "aceptación (enters), o qué servicios lo llevan, si corre fuera (needs). Un paso Cuando que "
    "nombra uno en proceso (named_by) entra por él, y un Entonces entra o comprueba lo que "
    "devolvió un paso anterior que entró."
)
BASE_DESCRIPTION: Final = (
    "La base de pruebas: tests de la persona, sin escenario, que recorren la fontanería del "
    "proyecto. control es el control que los ejecuta, paths dónde están (fuera de lo que escribe "
    "el agente) y uncovered lo que no cubren, con su motivo."
)
_MIN_LITERAL: Final = 3


def person_only_entries_message() -> str:
    """Why a profile can't declare `entry_points` nor `base`: they are facts of the project."""
    return "Los puntos de entrada y la base de pruebas los declara el proyecto, no el perfil"


def entry_id_message(written: str) -> str:
    """Why an entry point can't have that id, instead of pydantic's pattern."""
    return (
        f"El id '{written}' de un punto de entrada debe empezar por minúscula y llevar solo "
        "minúsculas, cifras, '-' y '_', hasta 32 caracteres"
    )


def enters_message(owner: str, written: str) -> str:
    """Why an `enters` isn't one, with what was meant when only its colon is missing."""
    module, _, name = written.rpartition(".")
    meant = f"{module}:{name}"
    example = f", como '{meant}'" if ENTERS.fullmatch(meant) else ""
    return (
        f"El punto de entrada '{owner}' tiene `enters` '{written}': se escribe módulo:nombre"
        f"{example}"
    )


class EntryPointConfig(BaseModel):
    """Un punto de entrada del proyecto (0.39.0): cómo se entra en él y cómo lo nombra un paso."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=f"^{ENTRY_ID.pattern}$")
    form: Literal["cli", "http", "worker", "ui", "mcp"]
    enters: str | None = Field(
        default=None,
        pattern=f"^{ENTERS.pattern}$",
        description=(
            "La función o el método (módulo:nombre) cuya llamada desde un paso es entrar, del "
            "proyecto o de una biblioteca. Con él, el punto corre en el proceso de la aceptación."
        ),
    )
    needs: list[str] = Field(
        default_factory=list,
        description="Sin enters: los servicios (ids de services) que lo llevan fuera del proceso.",
    )
    named_by: list[str] = Field(
        default_factory=list,
        description=(
            "Los literales con los que un Cuando o un Entonces lo nombra: tal cual, con "
            "mayúsculas, y de 3 caracteres o más sin contar los espacios de los extremos."
        ),
    )
    how: str = Field(
        default="", max_length=1000, description="Cómo se prueba por él, para el driver."
    )

    # Before the patterns, which stay for the schema: their error would say only the pattern, and
    # bury the other messages of the file under pydantic's text.
    @field_validator("id", mode="before")
    @classmethod
    def _explain_id(cls, value: object) -> object:
        if isinstance(value, str) and not ENTRY_ID.fullmatch(value):
            raise ValueError(entry_id_message(value))
        return value

    @field_validator("enters", mode="before")
    @classmethod
    def _explain_enters(cls, value: object, info: ValidationInfo) -> object:
        if isinstance(value, str) and not ENTERS.fullmatch(value):
            raise ValueError(enters_message(info.data.get("id", ""), value))
        return value

    @field_validator("named_by")
    @classmethod
    def _check_literals(cls, literals: list[str], info: ValidationInfo) -> list[str]:
        """Measured without the spaces at its ends, since `" a "` is in almost any step, and kept
        as written."""
        owner = info.data.get("id", "")
        kept: list[str] = []
        for literal in (normalize("NFC", written) for written in literals):
            if len(literal.strip()) < _MIN_LITERAL:
                msg = (
                    f"El literal '{literal}' de '{owner}' tiene menos de {_MIN_LITERAL} caracteres "
                    "sin contar los espacios de los extremos"
                )
                raise ValueError(msg)
            if literal in kept:
                raise ValueError(f"El literal '{literal}' de '{owner}' está repetido")
            kept.append(literal)
        return kept

    @model_validator(mode="after")
    def _validate_where_it_runs(self) -> Self:
        if (self.enters is None) == (not self.needs):
            msg = (
                f"El punto de entrada '{self.id}' necesita `enters` (corre en el proceso de la "
                "aceptación) o `needs` (lo lleva un servicio), y solo uno"
            )
            raise ValueError(msg)
        return self

    def domain(self) -> EntryPoint:
        """The entry point as the domain sees it."""
        module, _, name = (self.enters or "").partition(":")
        return EntryPoint(
            id=self.id,
            form=self.form,
            enters=EntryTarget(module, name) if self.enters is not None else None,
            needs=tuple(self.needs),
            named_by=tuple(self.named_by),
            how=self.how,
        )


class UncoveredPiece(BaseModel):
    """Un servicio o un punto de entrada que la base de pruebas no cubre, y por qué."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    piece: str
    why: str = Field(min_length=1)


class BaseConfig(BaseModel):
    """La base de pruebas de la persona: qué control la ejecuta y dónde está (0.39.0)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    control: str
    paths: list[str] = Field(min_length=1)
    uncovered: list[UncoveredPiece] = Field(default_factory=list)

    @field_validator("paths")
    @classmethod
    def _check_paths(cls, paths: list[str]) -> list[str]:
        """Compared by their parts, a `..` would leave the folder it seems to be in."""
        for path in paths:
            if not path.strip() or ".." in PurePosixPath(path).parts or path.startswith("/"):
                msg = f"base.paths debe tener rutas relativas dentro del proyecto: '{path}'"
                raise ValueError(msg)
        return paths

    def domain(self) -> Base:
        """The base as the domain sees it."""
        return Base(
            control=self.control,
            paths=tuple(self.paths),
            uncovered=tuple(Uncovered(left.piece, left.why) for left in self.uncovered),
        )


BUDGET_DESCRIPTION = (
    "El presupuesto de la suite: los segundos que esta orden debería tardar. Un run nunca falla "
    "por él: cada ejecución por encima queda en el journal, la terminal avisa la primera vez y el "
    "informe lo cuenta. Solo `lictor check`, con el trabajo cerrado, ejecuta otra vez lo que pasa "
    "de él y falla si las dos ejecuciones pasan. Menor que timeout_s, que es lo único que corta: "
    "al menos el doble de la mediana que da report.md."
)


def _check_budget(owner: str, budget_s: int | None, timeout_s: int) -> None:
    """A budget the timeout would never let show is no budget."""
    if budget_s is not None and budget_s >= timeout_s:
        msg = (
            f"{owner} declara budget_s={budget_s}, que no es menor que su timeout_s={timeout_s}: "
            "el corte llegaría antes de que el presupuesto se viera. Baja budget_s o sube timeout_s"
        )
        raise ValueError(msg)


class AcceptanceChange(BaseModel):
    """La aceptación tal como la escribe la persona: lo que no escribe sale del perfil, campo a
    campo (0.38.0), `run` incluido; sin perfil que lo dé, la carga lo pide."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run: str | None = Field(default=None, min_length=1)
    timeout_s: int = Field(default=600, gt=0)
    failure_exit_codes: list[int] = Field(default=[1], min_length=1)
    # The driver's instructions, only when the profile declares none (ADR-0020): `resolve_defences`
    # takes the profile's, and refuses these beside them.
    driver_hints: str = ""
    # What narrows `run` to one scenario's test in the agent's loop, added after it: `{scenario}`
    # is the ID as written and `{scenario_name}` as a test name has it. Nothing is decided with
    # it: the verification runs the whole acceptance. A project that writes its own `acceptance`
    # inherits the profile's unless it writes another, or `null` to go without.
    agent_select: str | None = None
    needs: list[ServiceName] = Field(default_factory=list, description=NEEDS_DESCRIPTION)
    # Inherited from the profile like every other field; checked against the timeout once
    # resolved, where `timeout_s` is the one that applies (`AcceptanceConfig`).
    budget_s: int | None = Field(default=None, gt=0, description=BUDGET_DESCRIPTION)
    # Whether the implementer checks its work with the whole acceptance too (0.38.0). False takes
    # it out of its commands and its tools, only when it has an order for its scenario: the
    # verification runs it anyway. Only the person writes it, never a profile.
    agent_whole: bool = True
    # How many runs of the acceptance the red check's impostors may run at once (0.38.2): the
    # person's word that its acceptance tests share nothing outside their clone and their
    # `TMPDIR`. Only the person writes it, never a profile; out of the fingerprint.
    parallel: int = Field(default=1, ge=1, le=16, description=PARALLEL_DESCRIPTION)

    @model_validator(mode="after")
    def _validate_agent_select(self) -> Self:
        if self.agent_select is None:
            return self
        split_command(self.agent_select, "acceptance.agent_select")
        if not any(p in self.agent_select for p in ("{scenario}", "{scenario_name}")):
            raise ValueError(
                "acceptance.agent_select debe incluir '{scenario}' o '{scenario_name}': "
                "es lo que acota la aceptación al escenario"
            )
        if "{out}" in self.agent_select:
            raise ValueError("acceptance.agent_select no lleva '{out}': el agente no deja informe")
        return self

    @model_validator(mode="before")
    @classmethod
    def _reject_report(cls, data: object) -> object:
        """The acceptance always reads a JUnit report: a field of one value decides nothing."""
        if isinstance(data, dict) and "report" in data:
            raise ValueError(acceptance_report_message())
        return data

    @model_validator(mode="before")
    @classmethod
    def _reject_needs_plugins(cls, data: object) -> object:
        """Only the profile's acceptance has them: its driver uses them."""
        if (
            isinstance(data, dict)
            and "needs_plugins" in data
            and "needs_plugins" not in cls.model_fields
        ):
            raise ValueError(needs_plugins_message())
        return data

    @model_validator(mode="after")
    def _validate_failure_exit_codes(self) -> Self:
        if 0 in self.failure_exit_codes:
            raise ValueError("acceptance.failure_exit_codes no puede incluir 0")
        return self

    @model_validator(mode="after")
    def _validate_junit_out(self) -> Self:
        if self.run is None:
            return self
        split_command(self.run, "acceptance")
        if "{out}" not in self.run:
            msg = "La sección acceptance debe incluir '{out}' en run: ahí deja su informe JUnit"
            raise ValueError(msg)
        return self


class AcceptanceConfig(AcceptanceChange):
    """Configuración de la suite de aceptación (L3) que decide el proyecto, ya resuelta."""

    run: str = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_budget(self) -> Self:
        _check_budget("La aceptación", self.budget_s, self.timeout_s)
        return self


class ProfileAcceptance(AcceptanceConfig):
    """The acceptance of a profile, with the instructions every driver of the profile gets."""

    # The plugins its driver can't do without, each with how a person adds it (ADR-0015).
    needs_plugins: dict[str, str] = Field(default_factory=dict)
    # Never written by a profile, and never dumped: a profile's acceptance always lets it.
    agent_whole: bool = Field(default=True, exclude=True)
    parallel: int = Field(default=1, exclude=True)

    @model_validator(mode="before")
    @classmethod
    def _reject_person_only(cls, data: object) -> object:
        """What only the person writes is their bet, never a profile's."""
        if isinstance(data, dict):
            for name, message in PERSON_ONLY_ACCEPTANCE.items():
                if name in data:
                    raise ValueError(message())
        return data


class SurveyAdvice(BaseModel):
    """What `doctor` tells of a fact of the survey, in the words of the profile, which knows its
    tools: Lictor only judges whether there is something to tell."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # The folders of tests that share a module name go in place of `{grupos}` (F11 of the
    # 0.34.0's review).
    module_names: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _validate_groups(self) -> Self:
        if self.module_names is not None and GROUPS_PLACEHOLDER not in self.module_names:
            msg = f"survey.advice.module_names debe incluir '{GROUPS_PLACEHOLDER}'"
            raise ValueError(msg)
        return self


class SurveyConfig(BaseModel):
    """The profile's command that reads what each verification command sees (ADR-0015)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run: str = Field(min_length=1)
    # The command each known remote hook of pre-commit runs, by its id (F76): Lictor reads the
    # CI, and only the profile knows which hooks are its tools'.
    ci_hooks: dict[str, str] = Field(default_factory=dict)
    advice: SurveyAdvice = Field(default_factory=SurveyAdvice)

    @model_validator(mode="after")
    def _validate_placeholders(self) -> Self:
        split_command(self.run, "survey")
        for placeholder in ("{in}", "{out}"):
            if placeholder not in self.run:
                msg = f"survey.run debe incluir '{placeholder}'"
                raise ValueError(msg)
        return self


class BlindSpotsConfig(BaseModel):
    """What the person accepts that no control sees, only counted: paths, and «file: command»
    for a step of the CI."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    accepted: list[str] = Field(default_factory=list)


def assertion_message() -> str:
    """Why a profile can't declare `assertion`: only the person allows an assertion without a
    terminal (0.38.2, ADR-0025)."""
    return (
        "Un perfil no puede declarar assertion: si se puede afirmar sin terminal lo permite la "
        "persona en el lictor.json de un commit."
    )


class AssertionConfig(BaseModel):
    """Whether an assertion may be taken without a terminal (0.38.2, ADR-0025).

    The only model for both readings: the tree's `lictor.json` at load and a commit's
    (`unattended_in`), with a strict boolean, so `"yes"` or `1` neither loads nor allows.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    unattended: StrictBool = False


ASSERTION_DESCRIPTION: Final = (
    "Si se puede afirmar sin terminal (`unattended`): solo cuenta en el lictor.json del commit "
    "del que sale el run, o del HEAD de `lictor register`, y esos verdes quedan marcados "
    "«afirmados sin terminal», nunca como respondidos en un terminal."
)


class ApiConfig(BaseModel):
    """What the person accepts to break of the public API that existed (ADR-0017).

    Qualified names, as the report names them: a break of one of them, or of a name under it, is
    told apart and doesn't fail the control.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    accepted: list[str] = Field(default_factory=list)
    # Where the work will be integrated (`origin/main`): every run of it is compared with where it
    # left that branch, not with its own start (H4 of 0.20.0). Without it, the run's start.
    base: str | None = None

    @field_validator("base")
    @classmethod
    def _a_reference(cls, value: str | None) -> str | None:
        if value is not None and (problem := reference_name_problem(value)) is not None:
            raise ValueError(problem)
        return value


class ProfileVerification(BaseModel):
    """Lo que garantiza la verificación: solo lo declara el perfil y ningún proyecto lo cambia."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    prepare: str = ""
    prepare_inherit: list[str] = Field(default_factory=list)
    prepare_ask: dict[str, str] = Field(default_factory=dict)
    prepare_home_files: dict[str, str] = Field(default_factory=dict)
    env: dict[str, str] = Field(default_factory=dict)
    inherit: list[str] = Field(default_factory=list)
    reserved: list[str] = Field(default_factory=list)
    plugin_variable: str = ""
    plugins: list[str] = Field(default_factory=list)
    plugins_command: str = ""
    # Plugins that change what a run of the tests does just by being installed (their order, a
    # random seed): `doctor` names those the environment loads, with why (S11 of 0.25.0).
    plugins_noted: dict[str, str] = Field(default_factory=dict)
    files_dir_command: str = ""
    files: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_files_have_a_destination(self) -> Self:
        if self.files and not self.files_dir_command:
            raise ValueError("verification.files necesita files_dir_command")
        return self

    @model_validator(mode="after")
    def _validate_plugins_have_a_variable(self) -> Self:
        if (self.plugins or self.plugins_command) and not self.plugin_variable:
            raise ValueError("verification.plugins necesita plugin_variable")
        return self


class StubConstantConfig(BaseModel):
    """One constant a stub returns in a run of the stubs' impostors (ADR-0012)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str = Field(min_length=1)  # what replaces the stub's line; may name the pattern's groups
    name: str = Field(min_length=1)  # how messages, measures and the report name it
    double: bool = False  # it answers what a test does with a result with another double


class ImpostorConfig(BaseModel):
    """Lines that mark a stub, and the constants that replace them to prove a test asserts."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pattern: str = Field(min_length=1)
    replacements: list[StubConstantConfig] = Field(min_length=1)

    @field_validator("pattern")
    @classmethod
    def _check_pattern(cls, pattern: str) -> str:
        return _validate_regexes([pattern])[0]

    @model_validator(mode="after")
    def _check_replacements(self) -> Self:
        names = [r.name for r in self.replacements]
        if len(set(names)) != len(names):
            raise ValueError("oracle.impostors.replacements repite un nombre")
        if self.replacements[0].double:
            # The first one is the no-op the stubs keep when the interface judges a test.
            raise ValueError("la primera de oracle.impostors.replacements no puede ser un doble")
        return self


_MODE_NAME = r"^[a-z][a-z0-9_-]*$"


class InterfaceImpostorConfig(BaseModel):
    """How the profile's impostor of the interface is told what to do (ADR-0011).

    Each run of the acceptance gets `variable` with one mode: `control` wraps the interface and
    alters nothing, and each of `modes` alters what it returns to the driver. `gherkin` names the
    variable of the impostor of the Gherkin's value (ADR-0016), told the same modes: with it, a
    test the interface can't prove has each value of its Then changed in turn.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    variable: str = Field(pattern=r"^[A-Z_][A-Z0-9_]*$")
    gherkin: str | None = Field(default=None, pattern=r"^[A-Z_][A-Z0-9_]*$")
    # Each mode names a directory of evidence: `interfaz-<modo>`.
    control: str = Field(pattern=_MODE_NAME)
    modes: list[Annotated[str, Field(pattern=_MODE_NAME)]] = Field(min_length=1)
    # Whether its plugin observes the entry points a project declares (ADR-0029).
    entries: bool = False

    @model_validator(mode="after")
    def _validate_distinct_modes(self) -> Self:
        names = [self.control, *self.modes]
        if len(set(names)) != len(names):
            raise ValueError("oracle.interface_impostor repite un modo")
        if self.gherkin == self.variable:
            raise ValueError("oracle.interface_impostor usa la misma variable para el Gherkin")
        return self

    @property
    def variables(self) -> list[str]:
        """The variables the impostors are told through, which belong to them alone."""
        return [self.variable, *([self.gherkin] if self.gherkin is not None else [])]


class ProfileOracle(BaseModel):
    """What makes the sealed driver a valid oracle: only the profile declares it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    link: MapLinkKind = "name"
    red_kinds: list[RedKind] = Field(default_factory=list)
    impostors: ImpostorConfig | None = None
    # The driver declares each stub's constants on its line, for a profile without a plugin: its
    # tests are judged by what they do with them, not by a failure's class (ADR-0021).
    declared_impostors: bool = False
    interface_impostor: InterfaceImpostorConfig | None = None
    # The variable that tells the profile's plugins which scenarios a run of the red check judges,
    # for it to run their tests alone; without one, every run is of the whole acceptance.
    targets: str | None = Field(default=None, pattern=r"^[A-Z_][A-Z0-9_]*$")


class ProjectVerification(BaseModel):
    """Lo que un proyecto añade a la verificación de su perfil, sin poder quitarle nada.

    `prepare` solo cuando el perfil no construye el entorno (ADR-0020): entonces lo construye el
    proyecto, con su hash.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    prepare: str = ""

    env: dict[str, str] = Field(default_factory=dict)
    inherit: list[str] = Field(default_factory=list)
    prepare_inherit: list[str] = Field(default_factory=list)


def acceptance_report_message() -> str:
    """Say why `acceptance.report` is refused: the oracle needs cases, which only JUnit gives."""
    return (
        "La aceptación siempre lee un informe JUnit, el único que da los casos que se emparejan "
        "con los escenarios: quita acceptance.report."
    )


def allow_empty_message(
    control_id: str, profile_codes: list[int] | None, reads: str | None = None
) -> str:
    """Say what replaces `allow_empty`, with the profile's own codes when they are known.

    A reader has no codes of its own: the codes of the control whose run it reads apply.
    """
    if reads is not None:
        where = (
            f". El control '{control_id}' del perfil lee la ejecución de '{reads}' y no tiene "
            f"empty_exit_codes: valen los de '{reads}'"
            + (f", que declara {profile_codes}" if profile_codes is not None else "")
        )
    elif profile_codes is not None:
        where = f"; el control '{control_id}' del perfil declara {profile_codes}"
    else:
        where = ""
    return (
        f"El control '{control_id}' usa 'allow_empty', que ya no existe: declara los códigos de "
        f"salida de una ejecución sin casos en 'empty_exit_codes'{where}. Una ejecución a medias "
        "no se podrá reanudar tras editar lictor.json: termínala antes o empieza otra con --new."
    )


def _reject_allow_empty_field(data: object) -> object:
    if isinstance(data, dict) and "allow_empty" in data:
        raise ValueError(allow_empty_message(str(data.get("id", "")), None))
    return data


def _check_min_score(control_id: str, report: str, min_score: float | None) -> None:
    if min_score is not None and report not in ("mutation", "coverage"):
        msg = (
            f"El control '{control_id}' declara min_score, que solo vale con report='mutation' "
            "o 'coverage'"
        )
        raise ValueError(msg)


MAX_SKIPPED_DESCRIPTION = (
    "Los casos saltados que `lictor check` admite en el informe JUnit de este control; los "
    "intentos de un run admiten cualquiera. Para un control cuyos tests se saltan mientras no "
    "existe lo que comprueban: al cerrar el hito, ninguno puede seguir saltado (0)."
)


def _check_max_skipped(control_id: str, report: str, max_skipped: int | None) -> None:
    if max_skipped is not None and report != "junit":
        msg = f"El control '{control_id}' declara max_skipped, que solo vale con report='junit'"
        raise ValueError(msg)


LIMIT_DESCRIPTION = (
    "La complejidad ciclomática que ninguna función puede superar; solo, y siempre, con "
    "report='complexity' o 'lizard' (ADR-0013)."
)

AGENT_RUN_DESCRIPTION = (
    "La orden con la que el agente comprueba o mide este control por su cuenta, tal como la "
    "ejecutaría. Sin ella, el agente comprueba un control que bloquea con su run sin el informe. "
    "Con min_score, el prompt le dice el mínimo y esta orden. La verificación nunca la ejecuta, "
    "y tiene que estar permitida por agent_tools. Quien cambia run la escribe también, o null."
)
AGENT_FIX_DESCRIPTION = (
    "La orden con la que el agente deja hecho lo que este control comprueba (un formateador), "
    "que se le da solo mientras el control bloquea en cada intento, y tiene que estar permitida "
    "por agent_tools. Si este control es el primero que bloquea un intento, Lictor la ejecuta una "
    "vez en un clon del candidato y verifica de nuevo el árbol entero; el arreglo se descarta si "
    "cambia ficheros que el intento no tocó. Quien cambia run la escribe también, con los mismos "
    "ficheros, o null."
)


AGENT_DESCRIPTION = (
    "Con false, el agente no recibe una regla para ejecutar la orden de este control: sin ella "
    "solo la ejecuta si agent_tools la permite. Con true (lo de siempre), un control que bloquea "
    "en cada intento se le concede tal cual (S17)."
)
DRIVER_DESCRIPTION = (
    "Con false, el commit del driver no pasa este control antes del sello (G3): para un control "
    "que un driver correcto no puede pasar, como un umbral propio de cobertura o el largo de línea "
    "contra la línea de un stub. Los intentos lo siguen pasando."
)


EXECUTES_DESCRIPTION = (
    "Las rutas de los tests que ejecuta el comando de este control, cuando el análisis del perfil "
    "no sabe leerlo: con ellas, lo que los controles no ven se juzga también para esos tests. "
    "Lista vacía: no ejecuta tests. Solo en un control que ejecuta y cuyo comando el perfil no lee."
)


def executes_message(control_id: str, why: str) -> str:
    return f"executes del control '{control_id}' {why}."


def _check_executes(control_id: str, paths: list[str] | None) -> list[str] | None:
    """Each path relative, inside the project and once; `"."` only written as such (0.38.2).

    `""` and `"/"` would normalise to `"."`, which every test is under: «runs every test» has to
    be written on purpose.
    """
    if paths is None:
        return None
    normalized: list[str] = []
    for raw in paths:
        path = PurePosixPath(raw.strip())
        if raw.strip() in ("", "/") or path.is_absolute() or ".." in path.parts:
            why = f"debe ser una ruta relativa dentro del proyecto: '{raw}'"
            raise ValueError(executes_message(control_id, why))
        if path.as_posix() in normalized:
            raise ValueError(executes_message(control_id, f"repite la ruta '{path.as_posix()}'"))
        normalized.append(path.as_posix())
    return normalized


class CommandControlConfig(BaseModel):
    """Un control que ejecuta su propio comando (`run`) y se juzga por lo que deja."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1)
    level: ControlLevel
    run: str = Field(min_length=1)
    report: ReportFormat
    mode: ControlMode = "block"
    stage: Stage = ATTEMPT
    empty_exit_codes: list[int] = Field(default_factory=list)
    timeout_s: int = Field(default=600, gt=0)
    driver: bool = Field(default=True, description=DRIVER_DESCRIPTION)
    agent: bool = Field(default=True, description=AGENT_DESCRIPTION)
    when_exists: str | None = None
    # A plugin the control needs, as the profile lists them: without it the control is skipped.
    when_plugin: str | None = Field(default=None, min_length=1)
    # The lowest score that passes, in percent; only a mutation or a coverage report has one.
    min_score: float | None = Field(default=None, ge=0, le=100)
    agent_run: str | None = Field(default=None, min_length=1, description=AGENT_RUN_DESCRIPTION)
    agent_fix: str | None = Field(default=None, min_length=1, description=AGENT_FIX_DESCRIPTION)
    limit: int | None = Field(default=None, gt=0, description=LIMIT_DESCRIPTION)
    max_skipped: int | None = Field(default=None, ge=0, description=MAX_SKIPPED_DESCRIPTION)
    needs: list[ServiceName] = Field(default_factory=list, description=NEEDS_DESCRIPTION)
    budget_s: int | None = Field(default=None, gt=0, description=BUDGET_DESCRIPTION)
    # Only the person writes it (0.38.2): the profile's validator refuses it.
    executes: list[str] | None = Field(default=None, description=EXECUTES_DESCRIPTION)

    @model_validator(mode="before")
    @classmethod
    def _reject_allow_empty(cls, data: object) -> object:
        return _reject_allow_empty_field(data)

    @field_validator("executes")
    @classmethod
    def _validate_executes(cls, value: list[str] | None, info: ValidationInfo) -> list[str] | None:
        return _check_executes(str(info.data.get("id", "")), value)

    @model_validator(mode="after")
    def _validate_junit_out(self) -> Self:
        split_command(self.run, f"run del control '{self.id}'")
        if self.report != "exit-code" and "{out}" not in self.run:
            msg = f"El control '{self.id}' con report='{self.report}' debe incluir '{{out}}' en run"
            raise ValueError(msg)
        _check_min_score(self.id, self.report, self.min_score)
        _check_max_skipped(self.id, self.report, self.max_skipped)
        _check_budget(f"El control '{self.id}'", self.budget_s, self.timeout_s)
        if (self.report in COMPLEXITY_REPORTS) != (self.limit is not None):
            raise ValueError(complexity_limit_message(self.id, self.report))
        return self

    @field_validator("when_exists")
    @classmethod
    def _validate_when_exists(cls, value: str | None) -> str | None:
        if value is None:
            return None
        path = PurePosixPath(value.strip())
        if not value.strip() or path.is_absolute() or ".." in path.parts:
            msg = f"when_exists debe ser una ruta relativa dentro del proyecto: '{value}'"
            raise ValueError(msg)
        return path.as_posix()


class ReaderControlConfig(BaseModel):
    """Un control que no ejecuta nada: puntúa la cobertura de la ejecución de otro (ADR-0008).

    `reads` nombra el control que ejecuta, con report "junit", cuya ejecución lee; `adds` son
    los argumentos que ese control recibe al final de su comando, con el `{out}` de este.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1)
    level: ControlLevel
    reads: str = Field(min_length=1)
    adds: str = Field(min_length=1)
    report: Literal["coverage"]
    mode: ControlMode = "block"
    stage: Stage = ATTEMPT
    driver: bool = Field(default=True, description=DRIVER_DESCRIPTION)
    when_plugin: str | None = Field(default=None, min_length=1)
    min_score: float | None = Field(default=None, ge=0, le=100)
    agent_run: str | None = Field(default=None, min_length=1, description=AGENT_RUN_DESCRIPTION)

    @model_validator(mode="before")
    @classmethod
    def _reject_allow_empty(cls, data: object) -> object:
        return _reject_allow_empty_field(data)

    @model_validator(mode="before")
    @classmethod
    def _reject_needs(cls, data: object) -> object:
        """A reader runs nothing, so it needs no service: the one it reads does."""
        if isinstance(data, dict) and "needs" in data:
            raise ValueError(reader_needs_message(str(data.get("id", "")), str(data.get("reads"))))
        return data

    @model_validator(mode="after")
    def _validate_adds_out(self) -> Self:
        split_command(self.adds, f"adds del control '{self.id}'")
        if "{out}" not in self.adds:
            msg = (
                f"El control '{self.id}' debe incluir '{{out}}' en adds: ahí deja la ejecución "
                f"de '{self.reads}' su informe de cobertura"
            )
            raise ValueError(msg)
        return self


def no_shape_message(control_id: str) -> str:
    """What a control that says neither what it runs nor what it reads is told."""
    return f"El control '{control_id}' no dice qué ejecuta: escribe run, o reads y adds"


def two_shapes_message(control_id: str) -> str:
    """What a control that both runs a command and reads another's run is told."""
    return (
        f"El control '{control_id}' escribe run y también reads o adds: un control ejecuta su "
        "comando (run) o lee la ejecución de otro (reads y adds), no las dos cosas. Quita uno."
    )


def _control_shape(data: object) -> str | None:
    if isinstance(data, dict):
        if "reads" in data or "adds" in data:
            return "reads"
        return "run" if "run" in data else None
    if isinstance(data, ReaderControlConfig):
        return "reads"
    return "run" if isinstance(data, CommandControlConfig) else None


def _require_one_shape(data: object) -> object:
    """Name the control when its shape can't be told: never the error of both branches."""
    if isinstance(data, dict):
        has_run, reads = "run" in data, "reads" in data or "adds" in data
        if has_run and reads:
            raise ValueError(two_shapes_message(str(data.get("id", ""))))
        if not has_run and not reads:
            raise ValueError(no_shape_message(str(data.get("id", ""))))
    return data


# A control runs a command or reads the run of another; the type makes them impossible to mix.
type ControlConfig = Annotated[
    Annotated[CommandControlConfig, Tag("run")] | Annotated[ReaderControlConfig, Tag("reads")],
    Discriminator(_control_shape),
    BeforeValidator(_require_one_shape),
]


def domain_control(control: CommandControlConfig | ReaderControlConfig) -> Control:
    """A resolved control as the domain sees it."""
    if isinstance(control, ReaderControlConfig):
        return ReaderControl(
            reads=control.reads, adds=control.adds, report=control.report, **_shared(control)
        )
    return CommandControl(
        run=control.run,
        report=control.report,
        empty_exit_codes=tuple(control.empty_exit_codes),
        timeout_s=control.timeout_s,
        when_exists=control.when_exists,
        agent_fix=control.agent_fix,
        limit=control.limit,
        grants_agent=control.agent,
        max_skipped=control.max_skipped,
        needs=tuple(control.needs),
        budget_s=control.budget_s,
        **_shared(control),
    )


def _shared(control: CommandControlConfig | ReaderControlConfig) -> dict[str, Any]:
    """What both shapes of a control have, as the domain names it."""
    return {
        "id": control.id,
        "level": control.level,
        "mode": control.mode,
        "stage": control.stage,
        "when_plugin": control.when_plugin,
        "min_score": control.min_score,
        "agent_run": control.agent_run,
        "checks_driver": control.driver,
    }


def _check_readers(controls: Sequence[CommandControlConfig | ReaderControlConfig]) -> None:
    """The rules of the pairing, for whoever builds a configuration or a profile (ADR-0008)."""
    problems = reader_problems([domain_control(control) for control in controls])
    if problems:
        raise ValueError("\n".join(problems))


_AGENT_FIELDS: Final = ("agent_run", "agent_fix")


def agent_run_problems(
    controls: Sequence[CommandControlConfig | ReaderControlConfig], agent_tools: Sequence[str]
) -> list[str]:
    """The `agent_run` and `agent_fix` of each control the agent's tools wouldn't let it run.

    What the backend allows (`allowed_by`), so the prompt never names a command it denies (F55,
    F83).
    """
    return [
        f"El {name} del control '{c.id}' ({command}) no lo permite agent_tools: el agente "
        "no podría ejecutarlo. Escribe una orden que empiece como una de sus reglas Bash(...)."
        for c in controls
        for name in _AGENT_FIELDS
        if (command := getattr(c, name, None)) is not None and not allowed_by(command, agent_tools)
    ]


def _unrunnable(
    control: CommandControlConfig | ReaderControlConfig, agent_tools: Sequence[str]
) -> dict[str, None]:
    """The agent's commands of a control its tools don't allow, to drop them.

    The check of a control granted to the agent (S17) is allowed whatever its tools say.
    """
    return {
        name: None
        for name in _AGENT_FIELDS
        if (command := getattr(control, name, None)) is not None
        and not allowed_by(command, agent_tools)
        and not (name == "agent_run" and granted_check(control))
    }


def granted_check(control: CommandControlConfig | ReaderControlConfig) -> bool:
    """Whether the check of `control` reaches the agent by its own rule (S17): one that blocks
    every attempt and that the person didn't keep from it."""
    return control.mode == "block" and control.stage == ATTEMPT and getattr(control, "agent", True)


def _no_default(schema: JsonDict) -> None:
    schema.pop("default", None)


def _unwritten(**constraints: Any) -> Any:
    """A field that is optional to write but never null: its unwritten value is never read.

    Pydantic doesn't validate a default, so the schema shows none, and the type has no None.
    """
    return Field(default=None, json_schema_extra=_no_default, **constraints)


ADDS_DESCRIPTION = (
    "Los argumentos que el control que nombra reads recibe al final de su comando, con el {out} "
    "de este control. Se escribe entero: lo que no escribas no se añade, así que conserva lo que "
    "el perfil pone (por ejemplo, el argumento que anula el umbral propio de la herramienta)."
)


class ControlChange(BaseModel):
    """Un control escrito en lictor.json: cambia, quita o añade uno sobre los del perfil.

    Con el `id` de un control del perfil, cambia solo los campos escritos, y `enabled: false` lo
    quita. Con otro `id`, añade un control: uno que ejecuta necesita `level`, `report` y `run`, y
    uno que lee la ejecución de otro, `level`, `report: "coverage"`, `reads` y `adds`. `run`,
    `reads` y `adds` se escriben o no, pero nunca con null.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1)
    enabled: bool = True
    # Written is in `model_fields_set`: the unwritten value of these is never read, and none
    # takes null, which would mean nothing. Only the last three take it, to clear a value.
    level: ControlLevel = _unwritten()
    run: str = _unwritten(min_length=1)
    reads: str = _unwritten(
        min_length=1,
        description="El id del control, con report junit, cuya ejecución lee este control.",
    )
    adds: str = _unwritten(min_length=1, description=ADDS_DESCRIPTION)
    report: ReportFormat = _unwritten()
    mode: ControlMode = _unwritten()
    stage: Stage = _unwritten()
    empty_exit_codes: list[int] = _unwritten()
    timeout_s: int = _unwritten(gt=0)
    driver: bool = _unwritten(description=DRIVER_DESCRIPTION)
    agent: bool = _unwritten(description=AGENT_DESCRIPTION)
    when_exists: str | None = None
    when_plugin: str | None = Field(default=None, min_length=1)
    min_score: float | None = Field(default=None, ge=0, le=100)
    agent_run: str | None = Field(default=None, min_length=1, description=AGENT_RUN_DESCRIPTION)
    agent_fix: str | None = Field(default=None, min_length=1, description=AGENT_FIX_DESCRIPTION)
    limit: int | None = Field(default=None, gt=0, description=LIMIT_DESCRIPTION)
    max_skipped: int | None = Field(default=None, ge=0, description=MAX_SKIPPED_DESCRIPTION)
    needs: list[ServiceName] = _unwritten(description=NEEDS_DESCRIPTION)
    budget_s: int | None = Field(default=None, gt=0, description=BUDGET_DESCRIPTION)
    executes: list[str] = _unwritten(description=EXECUTES_DESCRIPTION)

    @model_validator(mode="before")
    @classmethod
    def _reject_allow_empty(cls, data: object) -> object:
        return _reject_allow_empty_field(data)


_TURN_DEFAULTS: Final = TurnLimits()
_TURN_UNIT = "Un turno es una llamada al modelo; varias herramientas en paralelo son una."


class TurnLimitsConfig(BaseModel):
    """Turnos que puede usar cada llamada al agente, por papel."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    driver: int = Field(
        default=_TURN_DEFAULTS.driver,
        gt=0,
        description=f"Turnos de cada llamada del driver, que escribe los tests. {_TURN_UNIT}",
    )
    implement: int = Field(
        default=_TURN_DEFAULTS.implement,
        gt=0,
        description=f"Turnos de cada intento de implementación. {_TURN_UNIT}",
    )
    refactor: int = Field(
        default=_TURN_DEFAULTS.refactor,
        gt=0,
        description=f"Turnos de cada refactor tras un verde. {_TURN_UNIT}",
    )

    def limits(self) -> TurnLimits:
        """The limits as the domain takes them."""
        return TurnLimits(driver=self.driver, implement=self.implement, refactor=self.refactor)


_MODEL_ID = "ID completo con versión, nunca un alias corto."
_EFFORT_TEXT = "Sin dar, el del backend."


def _full_model_id(value: str, key: str) -> str:
    """A model ID with its version, never a short alias that changes under the run."""
    cleaned = value.strip()
    if not cleaned:
        msg = f"{key} no puede estar vacío"
        raise ValueError(msg)
    lowered = cleaned.lower()
    if lowered in _SHORT_MODEL_ALIASES or lowered.endswith("-latest"):
        msg = f"{key} no admite alias cortos ('{value}'); usa el ID completo"
        raise ValueError(msg)
    if "-" not in cleaned or not any(ch.isdigit() for ch in cleaned):
        msg = f"{key} debe ser un ID completo con versión ('{value}')"
        raise ValueError(msg)
    return cleaned


class RoleModelsConfig(BaseModel):
    """Modelo de cada llamada al agente, por papel."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    driver: str = Field(
        default=DEFAULT_MODEL, description=f"Modelo del driver, que escribe los tests. {_MODEL_ID}"
    )
    implement: str = Field(
        default=DEFAULT_MODEL, description=f"Modelo de cada intento de implementación. {_MODEL_ID}"
    )
    refactor: str = Field(
        default=DEFAULT_MODEL, description=f"Modelo de cada refactor tras un verde. {_MODEL_ID}"
    )

    @field_validator("*")
    @classmethod
    def _validate_full_model_id(cls, value: str, info: ValidationInfo) -> str:
        return _full_model_id(value, f"backend.model.{info.field_name}")


class RoleEffortsConfig(BaseModel):
    """Esfuerzo que pide al modelo cada llamada al agente, por papel."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    driver: Effort | None = Field(default=None, description=f"Esfuerzo del driver. {_EFFORT_TEXT}")
    implement: Effort | None = Field(
        default=None, description=f"Esfuerzo de cada intento de implementación. {_EFFORT_TEXT}"
    )
    refactor: Effort | None = Field(
        default=None, description=f"Esfuerzo de cada refactor tras un verde. {_EFFORT_TEXT}"
    )

    @model_validator(mode="before")
    @classmethod
    def _explain_effort(cls, data: object) -> object:
        """Each wrong key or value said in a sentence, with what it may be."""
        if not isinstance(data, dict):
            return data
        roles = ", ".join(AGENT_ROLES)
        efforts = ", ".join(EFFORTS)
        for role, effort in data.items():
            if role not in AGENT_ROLES:
                msg = f"backend.effort.{role} no es un papel: los papeles son {roles}"
                raise ValueError(msg)
            if effort is not None and effort not in EFFORTS:
                msg = f"backend.effort.{role} no admite {effort!r}: puede ser {efforts}"
                raise ValueError(msg)
        return data


def _reject_one_for_all(key: str, value: object, example: str, *, was: bool = True) -> object:
    """A value for every role isn't taken: the message gives the shape by role. `was`: the key
    took one before, and the message says it no longer does."""
    if isinstance(value, (int, str)) and not isinstance(value, bool):
        not_one = "ya no es" if was else "no es"
        msg = (
            f"backend.{key} {not_one} un valor para todos ({value!r}): cada papel tiene "
            f"el suyo, p. ej. {example}, y basta con dar los que cambian"
        )
        raise ValueError(msg)
    return value


class BackendConfig(BaseModel):
    """Configuración del backend de agente."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: BackendKind = "claude-cli"
    model: RoleModelsConfig = Field(default_factory=RoleModelsConfig)
    effort: RoleEffortsConfig = Field(default_factory=RoleEffortsConfig)
    auth: BackendAuth = "subscription"
    max_turns: TurnLimitsConfig = Field(default_factory=TurnLimitsConfig)
    timeout_s: int = Field(default=1800, gt=0)

    @field_validator("max_turns", mode="before")
    @classmethod
    def _reject_one_limit_for_all(cls, value: object) -> object:
        if isinstance(value, int) and not isinstance(value, bool):
            msg = (
                f"backend.max_turns ya no es un número para todos ({value}): cada papel tiene "
                'el suyo, p. ej. {"driver": 100, "implement": 80, "refactor": 40}, y basta '
                "con dar los que cambian"
            )
            raise ValueError(msg)
        return value

    @field_validator("model", mode="before")
    @classmethod
    def _reject_one_model_for_all(cls, value: object) -> object:
        example = (
            f'{{"driver": "{DEFAULT_MODEL}", "implement": "{DEFAULT_MODEL}", '
            f'"refactor": "{DEFAULT_MODEL}"}}'
        )
        return _reject_one_for_all("model", value, example)

    @field_validator("effort", mode="before")
    @classmethod
    def _reject_one_effort_for_all(cls, value: object) -> object:
        example = '{"driver": "high", "refactor": "low"}'
        return _reject_one_for_all("effort", value, example, was=False)

    def models(self) -> RoleModels:
        """Each role's model and effort, as the domain takes them."""
        return RoleModels(
            driver=ModelChoice(self.model.driver, self.effort.driver),
            implement=ModelChoice(self.model.implement, self.effort.implement),
            refactor=ModelChoice(self.model.refactor, self.effort.refactor),
        )


class BudgetConfig(BaseModel):
    """Lo que puede gastar cada invocación de `lictor run` antes de pausarse (salida 60)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cost_usd: float | None = Field(
        default=None, gt=0, description="Dólares que puede gastar el agente en una invocación."
    )
    minutes: int | None = Field(
        default=None, gt=0, description="Minutos que puede durar una invocación."
    )


class LimitsConfig(BaseModel):
    """Límites de intentos y tamaño de error."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_attempts: int = Field(default=3, gt=0)
    max_driver_attempts: int = Field(default=2, gt=0)
    # Below this the reason and the first failed case no longer fit, and the agent retries blind.
    error_max_chars: int = Field(default=4000, ge=500)
    # Checked between scenarios and before each driver call; outside the fingerprint, so
    # changing it never blocks a resume.
    budget: BudgetConfig = Field(
        default_factory=BudgetConfig,
        description=(
            "Lo que puede gastar cada invocación de `lictor run`: al pasarlo, termina el "
            "escenario en curso y se pausa con la salida 60, o se pausa antes de llamar al "
            "driver; `lictor run` reanuda con otro igual."
        ),
    )


class HintValue(BaseModel):
    """A value `hints` takes from a project file, as `{name}`, or its default if it can't be read.

    `key` is dotted through the tables of a TOML file: `project.requires-python`.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    file: str = Field(min_length=1)
    key: str = Field(min_length=1)
    default: str


class WorkspaceSpec(BaseModel):
    """Where a project declares its workspace: a file, its table, and the table of a project.

    Keys are dotted through the tables of a TOML file, as `HintValue.key` (ADR-0027, point 1).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    file: str = Field(min_length=1)
    table: str = Field(min_length=1)
    project: str = Field(min_length=1)


class SourcesSpec(BaseModel):
    """How a profile resolves a project's code roots: `root` alone, or one per member."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    root: str = Field(min_length=1, pattern=r"^[A-Za-z0-9._-]+$")
    workspace: WorkspaceSpec | None = None


class RootConfig(BaseModel):
    """A resolved code root and the folder that owns it (`.` for the project's own)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str
    owner: str


class SourcesConfig(BaseModel):
    """The code roots a load resolved; never written by a person (ADR-0027, point 1)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    roots: list[RootConfig]
    without_root: list[str] = Field(default_factory=list)
    workspace: str | None = None

    @classmethod
    def of(cls, sources: Sources) -> "SourcesConfig":
        return cls(
            roots=[RootConfig(path=r.path, owner=r.owner) for r in sources.roots],
            without_root=list(sources.without_root),
            workspace=sources.workspace,
        )

    def domain(self) -> Sources:
        return Sources(
            roots=tuple(Root(r.path, r.owner) for r in self.roots),
            without_root=tuple(self.without_root),
            workspace=self.workspace,
        )


class Profile(BaseModel):
    """Perfil de lenguaje y herramientas distribuido con Lictor."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    # Versions that no longer exist, and what this one changes: a file that asks for one asked
    # for its rules, and getting others under the same name would change them unawares.
    retired_versions: dict[str, str] = Field(default_factory=dict)
    status: ProfileStatus = "stable"
    # The files that tell a project is of this profile. A profile without any is never detected.
    detect: list[str] = Field(default_factory=list)
    # A profile that knows no layout declares neither: the project writes both (ADR-0020).
    paths: PathsConfig | None = None
    acceptance: ProfileAcceptance | None = None
    controls: list[ControlConfig]
    suppressions: list[str] = Field(default_factory=list)
    banned_patterns: list[str] = Field(default_factory=list)
    forbidden_paths: list[str] = Field(default_factory=list)
    driver_exempt_paths: list[str] = Field(default_factory=list)
    verification: ProfileVerification = Field(default_factory=ProfileVerification)
    oracle: ProfileOracle = Field(default_factory=ProfileOracle)
    survey: SurveyConfig | None = None
    agent_tools: list[str] = Field(default_factory=list)
    hints: str = ""
    # The goals every refactor of the profile is told to reach (ADR-0010): only the profile's.
    refactor_hints: str = ""
    # Where the code is: a refactor may change only what its scenario changed there (F84).
    code_paths: list[str] = Field(default_factory=list)
    # What `{name}` in `hints` stands for, read from the project when the hints are written.
    hint_values: dict[str, HintValue] = Field(default_factory=dict)
    gitignore: list[str] = Field(default_factory=list)
    # How a project's code roots are resolved (ADR-0027); a profile without it knows no layout.
    sources: SourcesSpec | None = None
    # The services its controls and acceptance need (0.38.1); no profile declares any yet.
    services: list[ServiceConfig] = Field(default_factory=list)

    @field_validator("controls")
    @classmethod
    def _check_unique_controls(cls, controls: list[ControlConfig]) -> list[ControlConfig]:
        return _validate_unique_control_ids(controls)

    @field_validator("banned_patterns")
    @classmethod
    def _check_regexes(cls, patterns: list[str]) -> list[str]:
        return _validate_regexes(patterns)

    @model_validator(mode="before")
    @classmethod
    def _reject_assertion(cls, data: object) -> object:
        """Only the person allows an assertion without a terminal, never a profile (0.38.2)."""
        if isinstance(data, dict) and "assertion" in data:
            raise ValueError(assertion_message())
        return data

    @model_validator(mode="before")
    @classmethod
    def _reject_entries(cls, data: object) -> object:
        """Only the project knows where it is entered and what its test base is (0.39.0)."""
        if isinstance(data, dict) and ("entry_points" in data or "base" in data):
            raise ValueError(person_only_entries_message())
        return data

    @model_validator(mode="after")
    def _validate_retired_versions(self) -> Self:
        if self.version in self.retired_versions:
            msg = f"El perfil {self.name} retira su propia versión, {self.version}"
            raise ValueError(msg)
        return self

    @model_validator(mode="after")
    def _validate_plugins_can_be_listed(self) -> Self:
        if not self.verification.plugins_command:
            for control in self.controls:
                if control.when_plugin is not None:
                    raise ValueError(plugin_without_list_message(control.id))
        return self

    @model_validator(mode="after")
    def _validate_readers(self) -> Self:
        _check_readers(self.controls)
        return self

    @model_validator(mode="after")
    def _validate_no_run_stage(self) -> Self:
        """No profile declares a control of the run's end (amendment of 0.38.0 of ADR-0007): it
        would change what every project's greens were verified with, unwritten by the person."""
        for control in self.controls:
            if control.stage == "run":
                raise ValueError(
                    f"El perfil {self.name} declara el control '{control.id}' con stage 'run': "
                    "solo la persona lo decide, en su lictor.json."
                )
        return self

    @model_validator(mode="after")
    def _validate_no_executes(self) -> Self:
        """What a command executes is declared only by the person, for a command the profile's
        survey can't read (0.38.2): a profile reads its own commands."""
        for control in self.controls:
            if isinstance(control, CommandControlConfig) and control.executes is not None:
                raise ValueError(
                    f"El perfil {self.name} declara executes en el control '{control.id}': "
                    "solo la persona lo declara, en su lictor.json."
                )
        return self

    @model_validator(mode="after")
    def _validate_needs_can_be_listed(self) -> Self:
        needs = self.acceptance.needs_plugins if self.acceptance is not None else {}
        if needs and not self.verification.plugins_command:
            msg = "acceptance.needs_plugins necesita verification.plugins_command para comprobarlo"
            raise ValueError(msg)
        return self

    @model_validator(mode="after")
    def _validate_impostors_have_red_kinds(self) -> Self:
        """Without the class of each failure rule C rejects right tests too: a profile without
        the plugin declares the driver's own constants instead (ADR-0020, ADR-0021)."""
        if self.oracle.impostors is not None and not self.oracle.red_kinds:
            raise ValueError("oracle.impostors necesita oracle.red_kinds")
        if self.oracle.impostors is not None and self.oracle.declared_impostors:
            raise ValueError(
                "oracle.impostors y oracle.declared_impostors son dos fuentes de las constantes de "
                "los stubs: un perfil declara una"
            )
        return self

    @model_validator(mode="after")
    def _validate_impostor_variable(self) -> Self:
        """The impostors' variables belong to them alone: nothing else may fix or inherit them."""
        oracle = self.oracle
        told: list[tuple[str, str]] = []
        if oracle.interface_impostor is not None:
            told += [("oracle.interface_impostor", v) for v in oracle.interface_impostor.variables]
        if oracle.targets is not None:
            if oracle.targets in (variable for _, variable in told):
                raise ValueError("oracle.targets usa la variable de oracle.interface_impostor")
            told.append(("oracle.targets", oracle.targets))
        verification = self.verification
        taken = {*verification.env, *verification.inherit, verification.plugin_variable}
        for field_name, variable in told:
            if variable in taken:
                raise ValueError(f"{field_name} usa {variable}, que fija verification")
            if not any(fnmatchcase(variable, p) for p in verification.reserved):
                raise ValueError(f"{field_name} usa {variable}, que no está en reserved")
        return self

    @model_validator(mode="after")
    def _validate_agent_runs(self) -> Self:
        problems = agent_run_problems(self.controls, self.agent_tools)
        if problems:
            raise ValueError("\n".join(problems))
        return self

    @model_validator(mode="after")
    def _validate_services(self) -> Self:
        _check_services(self.services, self.controls, self.acceptance)
        return self


class ConsolidationConfig(BaseModel):
    """La consolidación del diseño del trabajo al final del run (ADR-0010, enmienda de 0.36.0)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    attempts: int = Field(
        default=DEFAULT_CONSOLIDATION_ATTEMPTS,
        ge=0,
        description=(
            "Intentos de consolidar al final del run lo que el trabajo dejó abierto (funciones "
            "por encima del límite, clones, módulos muertos, nombres provisionales); 0 la apaga. "
            "Usa el modelo, el esfuerzo y los turnos del refactor, y se para con el presupuesto."
        ),
    )


class RefactorConfig(BaseModel):
    """El paso de refactor tras cada escenario implementado (ADR-0010)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool = True
    consolidation: ConsolidationConfig = Field(default_factory=ConsolidationConfig)


def refactor_hints_message() -> str:
    """Why `lictor.json` can't declare the refactor's goals, and where the project's go."""
    return profile_only_message(
        "refactor_hints",
        "son sus objetivos, que mejora en cada versión, y una copia los tapa",
        "lo propio del proyecto va en hints",
    )


class RetentionConfig(BaseModel):
    """Cuánta evidencia de ejecuciones anteriores se conserva en .lictor/runs/."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Counting the run that starts: it is only read then, so it doesn't decide a resume.
    keep_runs: int = Field(default=10, ge=1)
    # The evidence `lictor retire` keeps in the checkout's .lictor/retired/, counting the new one.
    keep_retired: int = Field(default=10, ge=1)


class ProjectDefences(BaseModel):
    """What a project adds to its profile's defences (ADR-0020): each list joins the profile's.

    `code_exclude` only where the profile declares no code paths. `LictorFile` and `LictorConfig`
    both carry them, as written: `resolve_defences` joins them.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    suppressions: list[str] = Field(default_factory=list)
    banned_patterns: list[str] = Field(default_factory=list)
    forbidden_paths: list[str] = Field(default_factory=list)
    code_paths: list[str] = Field(default_factory=list)
    code_exclude: list[str] = Field(default_factory=list)

    @field_validator("banned_patterns")
    @classmethod
    def _check_regexes(cls, patterns: list[str]) -> list[str]:
        return _validate_regexes(patterns)


class LictorConfig(ProjectDefences):
    """Lo que decide un proyecto (lictor.json); las defensas vienen de su perfil."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str = "0.1"
    profile: str = Field(min_length=1)
    backend: BackendConfig = Field(default_factory=BackendConfig)
    limits: LimitsConfig = Field(default_factory=LimitsConfig)
    retention: RetentionConfig = Field(default_factory=RetentionConfig)
    refactor: RefactorConfig = Field(default_factory=RefactorConfig)
    blind_spots: BlindSpotsConfig = Field(default_factory=BlindSpotsConfig)
    api: ApiConfig = Field(default_factory=ApiConfig)
    paths: PathsConfig
    acceptance: AcceptanceConfig
    controls: list[ControlConfig]
    verification: ProjectVerification = Field(default_factory=ProjectVerification)
    agent_tools: list[str] = Field(default_factory=list)
    generators: list[Generator] = Field(default_factory=list, description=GENERATORS_DESCRIPTION)
    hints: CappedHints = ""
    scoped_hints: list[ScopedHintConfig] = Field(default_factory=list)
    gitignore: list[str] = Field(default_factory=list)
    # Resolved at load from the profile's `sources` and the project's files, never written.
    sources: SourcesConfig | None = None
    # The profile's services, in their order, and then the project's (0.38.1).
    services: list[ServiceConfig] = Field(default_factory=list)
    # As written: only a commit's decides, never this one read from the tree (0.38.2).
    assertion: AssertionConfig = Field(default_factory=AssertionConfig)
    entry_points: list[EntryPointConfig] = Field(default_factory=list)
    base: BaseConfig | None = None
    # Resolved at load, never written: the controls whose `driver` lictor.json writes, `true` or
    # `false`. Written, it is the person's decision, and `doctor` tells it with ✓ (0.38.2).
    driver_written: list[str] = Field(default_factory=list)

    @field_validator("controls")
    @classmethod
    def _check_unique_controls(cls, controls: list[ControlConfig]) -> list[ControlConfig]:
        return _validate_unique_control_ids(controls)

    @model_validator(mode="after")
    def _validate_readers(self) -> Self:
        _check_readers(self.controls)
        return self

    @model_validator(mode="after")
    def _validate_stages(self) -> Self:
        """What can't run at the run's end (amendment of 0.38.0 of ADR-0007)."""
        problems = stage_problems([domain_control(control) for control in self.controls])
        if problems:
            raise ValueError("\n".join(problems))
        return self

    @model_validator(mode="after")
    def _validate_api_base(self) -> Self:
        """`api.base` is what the API control compares with: without one it decides nothing, and
        a reference that doesn't resolve would stop a run for it (M3 of 0.20.0)."""
        if self.api.base is not None and not any(c.report == "api" for c in self.controls):
            raise ValueError(
                f"api.base ({self.api.base!r}) es la base con la que compara el control de la "
                'API, y no hay ninguno activo: quita api.base, o activa el control con report "api"'
            )
        return self

    @model_validator(mode="after")
    def _validate_services(self) -> Self:
        _check_services(self.services, self.controls, self.acceptance)
        return self


def domain_controls(config: LictorConfig) -> tuple[Control, ...]:
    """The resolved controls as the domain sees them, in the order they were declared.

    This is the only conversion: the run and `lictor check` get what it returns (ADR-0009).
    An `agent_run` or `agent_fix` the agent's tools don't allow is dropped: it would name a command
    the backend denies. One the project writes is refused at load instead (`load_config`).
    """
    return tuple(
        domain_control(control.model_copy(update=_unrunnable(control, config.agent_tools)))
        for control in config.controls
    )


def domain_services(config: LictorConfig) -> tuple[Declared, ...]:
    """The resolved services as the domain sees them, the profile's first."""
    return tuple(service.domain() for service in config.services)


def domain_scoped_hints(config: LictorConfig) -> tuple[ScopedHint, ...]:
    """The hints `lictor.json` scopes to some feature files, as the domain sees them."""
    return tuple(hint.domain() for hint in config.scoped_hints)


class LictorFile(ProjectDefences):
    """lictor.json tal como lo escribe la persona: lo que no escribe sale del perfil al cargar.

    Una clave escrita sustituye entera la del perfil, salvo `controls`, que son cambios por `id`
    sobre los del perfil (`ControlChange`), y `paths` y `acceptance`, que se escriben clave a
    clave (`PathsChange`, `AcceptanceChange`).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str = "0.1"
    profile: str = Field(min_length=1)
    backend: BackendConfig = Field(default_factory=BackendConfig)
    limits: LimitsConfig = Field(default_factory=LimitsConfig)
    retention: RetentionConfig = Field(default_factory=RetentionConfig)
    refactor: RefactorConfig = Field(default_factory=RefactorConfig)
    blind_spots: BlindSpotsConfig = Field(default_factory=BlindSpotsConfig)
    api: ApiConfig = Field(default_factory=ApiConfig)
    paths: PathsChange | None = None
    acceptance: AcceptanceChange | None = None
    controls: list[ControlChange] = Field(default_factory=list)
    verification: ProjectVerification = Field(default_factory=ProjectVerification)
    agent_tools: list[str] | None = None
    generators: list[Generator] = Field(default_factory=list, description=GENERATORS_DESCRIPTION)
    hints: CappedHints | None = Field(default=None, description=HINTS_DESCRIPTION)
    scoped_hints: list[ScopedHintConfig] = Field(
        default_factory=list, description=SCOPED_HINTS_DESCRIPTION
    )
    gitignore: list[str] | None = None
    services: list[ServiceConfig] = Field(
        default_factory=list,
        description=(
            "Las órdenes de larga duración (un backend, una base de datos) que necesitan algunas "
            "órdenes de verificación (needs). Se añaden a las del perfil."
        ),
    )
    assertion: AssertionConfig = Field(
        default_factory=AssertionConfig, description=ASSERTION_DESCRIPTION
    )
    entry_points: list[EntryPointConfig] = Field(
        default_factory=list, description=ENTRY_POINTS_DESCRIPTION
    )
    base: BaseConfig | None = Field(default=None, description=BASE_DESCRIPTION)

    @model_validator(mode="before")
    @classmethod
    def _reject_survey(cls, data: object) -> object:
        if isinstance(data, dict) and "survey" in data:
            raise ValueError(survey_message())
        return data

    @field_validator("controls")
    @classmethod
    def _check_unique_changes(cls, controls: list[ControlChange]) -> list[ControlChange]:
        seen: set[str] = set()
        for change in controls:
            if change.id in seen:
                msg = f"El control '{change.id}' está escrito dos veces en controls"
                raise ValueError(msg)
            seen.add(change.id)
        return controls

    @field_validator("entry_points")
    @classmethod
    def _check_unique_points(cls, points: list[EntryPointConfig]) -> list[EntryPointConfig]:
        ids = [point.id for point in points]
        repeated = next((name for name in ids if ids.count(name) > 1), None)
        if repeated is not None:
            raise ValueError(f"El punto de entrada '{repeated}' está escrito dos veces")
        return points
