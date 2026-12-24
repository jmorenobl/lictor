"""The services a verification's commands need, and when each starts, resets and stops (0.38.1).

A project declares its long-running commands (a backend, a database) in `services`, and which
verification commands need each one in `needs`. Lictor starts a service once per clone, when the
first command that needs it comes, and stops it after the last one; between two commands that
need it, it starts again unless the person declared how it is cleaned (`reset`) or that it keeps
no state (`stateless`). A service runs the candidate's code, so it never outlives its clone.

What decides is pure and lives here: `before_actions` and `after_actions` say what to do around
each command, and `service_actions` folds them over a whole plan, which is what the table tests
hold. Running the actions is the application's (`ServiceSession`); keeping the process alive,
and ending it when Lictor dies, the adapter's.

A project may also declare a service Lictor doesn't start (`ExternalService`, 0.39.0, ADR-0031):
it is only probed, before anything starts and after the command. What its silence costs, and
whom, is `domain/external_service.py`.
"""

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, fields, replace
from typing import Final, Literal

from lictor.domain.controls import ACCEPTANCE_ID, CommandControl, Control

# The id of a service and the name of a port: what a variable's name can carry, in lower case.
SERVICE_NAME: Final = re.compile(r"[a-z][a-z0-9_]*")
PORT_PLACEHOLDER: Final = re.compile(r"\{port\.([^{}]*)\}")
REPORT_PLACEHOLDER: Final = "{out}"
# The consumer that only starts and stops a service, to prove it starts on HEAD (D6).
PROBE_ID: Final = "servicios"
# How many lines of a service's log a reason carries.
LOG_TAIL_LINES: Final = 40

type Sharing = Literal["restart", "reset", "stateless"]
type StopStatus = Literal["ok", "failed", "timeout", "none"]


@dataclass(frozen=True)
class Service:
    """A long-running command some verification commands need, as the project declares it."""

    id: str
    start: str
    ready: str
    stop: str | None = None
    reset: str | None = None
    stateless: bool = False
    detached: bool = False
    ports: tuple[str, ...] = ()
    ready_timeout_s: int = 60
    stop_timeout_s: int = 30
    reset_timeout_s: int = 60

    @property
    def sharing(self) -> Sharing:
        """How two commands that need it share it: started again, reset, or as it is."""
        if self.reset is not None:
            return "reset"
        if self.stateless:
            return "stateless"
        return "restart"

    @property
    def commands(self) -> tuple[tuple[str, str], ...]:
        """Its own commands, by field name: `start`, `ready` and those it declares."""
        named = (("start", self.start), ("ready", self.ready))
        rest = (("stop", self.stop), ("reset", self.reset))
        return (*named, *((name, cmd) for name, cmd in rest if cmd is not None))


@dataclass(frozen=True)
class ExternalService:
    """A service Lictor doesn't start, only probes (0.39.0): it answers or it doesn't.

    Nothing of it runs the commit that is verified, and Lictor can't tell what it runs. `env`
    are the names of the variables that say how it is reached, never their values.
    """

    id: str
    ready: str
    env: tuple[str, ...] = ()
    ready_timeout_s: int = 10

    @property
    def commands(self) -> tuple[tuple[str, str], ...]:
        """Its only command, by field name."""
        return (("ready", self.ready),)


type Declared = Service | ExternalService


def started(declared: Sequence[Declared]) -> tuple[Service, ...]:
    """The services Lictor starts, in their order."""
    return tuple(service for service in declared if isinstance(service, Service))


def external(declared: Sequence[Declared]) -> tuple[ExternalService, ...]:
    """The services Lictor only probes, in their order."""
    return tuple(service for service in declared if isinstance(service, ExternalService))


@dataclass(frozen=True)
class Consumer:
    """A verification command and the services it needs: a control, the acceptance, a probe."""

    id: str
    needs: tuple[str, ...] = ()


def fill_ports(command: str, ports: Mapping[str, int]) -> str:
    """The command with each `{port.<name>}` written as the port Lictor chose for it."""
    return PORT_PLACEHOLDER.sub(lambda m: str(ports.get(m.group(1), m.group(0))), command)


def port_names(command: str) -> frozenset[str]:
    """The names of the ports a command writes as `{port.<name>}`."""
    return frozenset(PORT_PLACEHOLDER.findall(command))


def port_variable(service_id: str, port: str) -> str:
    """The variable a command that needs the service reads the port from."""
    return f"LICTOR_SERVICE_{service_id.upper()}_PORT_{port.upper()}"


def service_env(service: Service, ports: Mapping[str, int]) -> dict[str, str]:
    """The variables of a service's ports, for its own commands and those that need it."""
    return {port_variable(service.id, name): str(ports[name]) for name in service.ports}


def services_by_port(services: Sequence[Declared], env: Mapping[str, str]) -> dict[int, str]:
    """Which service Lictor gave each port to, read from the variables a command got."""
    return {
        int(port): service.id
        for service in services
        for name in service_ports(service)
        if (port := env.get(port_variable(service.id, name))) is not None
    }


def needed[S: (Service, ExternalService, Declared)](
    consumer: Consumer, services: Sequence[S]
) -> tuple[S, ...]:
    """The services a command needs, in the order `services` declares them."""
    return tuple(service for service in services if service.id in consumer.needs)


def needed_ids(consumers: Sequence[Consumer], services: Sequence[Declared]) -> tuple[str, ...]:
    """The services some command needs, in the order `services` declares them."""
    wanted = {name for consumer in consumers for name in consumer.needs}
    return tuple(service.id for service in services if service.id in wanted)


def consumers_of(controls: Sequence[Control], acceptance_needs: Sequence[str]) -> list[Consumer]:
    """Every command of a project that runs, with what it needs: its controls, then the
    acceptance."""
    found = [
        Consumer(control.id, control.needs)
        for control in controls
        if isinstance(control, CommandControl)
    ]
    return [*found, Consumer(ACCEPTANCE_ID, tuple(acceptance_needs))]


# What a session knows of each service.


@dataclass(frozen=True)
class Down:
    """Not running: never started in this clone, stopped, or found dead."""


@dataclass(frozen=True)
class Up:
    """Running; `used` once a command used it since it started or was last reset."""

    used: bool = False


@dataclass(frozen=True)
class Broken:
    """It failed to start twice in this session: no command that needs it runs, and nothing
    retries it."""

    reason: str


type ServiceState = Down | Up | Broken
DOWN: Final = Down()


@dataclass(frozen=True)
class Start:
    service: str


@dataclass(frozen=True)
class Reset:
    service: str


@dataclass(frozen=True)
class Stop:
    service: str


@dataclass(frozen=True)
class Run:
    """A command of the plan runs: only in the folded plan, `service_actions`."""

    consumer: str


@dataclass(frozen=True)
class Probe:
    """Ask a service Lictor doesn't start whether it answers: never start it."""

    service: str


type Action = Start | Reset | Stop | Probe


def before_actions(
    consumer: Consumer, states: Mapping[str, ServiceState], services: Sequence[Declared]
) -> tuple[Start | Reset | Probe, ...]:
    """What to do before a command: probe what Lictor doesn't start, then start what is down and
    reset what another command used. Probing goes first: while one doesn't answer nothing starts.

    A broken service gets nothing: the command is told it isn't there.
    """
    actions: list[Start | Reset | Probe] = [*_probes(consumer, services)]
    for service in needed(consumer, started(services)):
        state = states.get(service.id, DOWN)
        if isinstance(state, Down):
            actions.append(Start(service.id))
        elif isinstance(state, Up) and state.used and service.sharing == "reset":
            actions.append(Reset(service.id))
    return tuple(actions)


def _probes(consumer: Consumer, services: Sequence[Declared]) -> tuple[Probe, ...]:
    return tuple(Probe(service.id) for service in needed(consumer, external(services)))


def after_actions(
    index: int,
    consumers: Sequence[Consumer],
    states: Mapping[str, ServiceState],
    services: Sequence[Declared],
) -> tuple[Stop | Probe, ...]:
    """What to do after the command at `index`: probe again what Lictor doesn't start, then stop
    a service started again for each command, and one no later command of the plan needs."""
    later = {name for consumer in consumers[index + 1 :] for name in consumer.needs}
    stops = tuple(
        Stop(service.id)
        for service in needed(consumers[index], started(services))
        if isinstance(states.get(service.id, DOWN), Up)
        and (service.sharing == "restart" or service.id not in later)
    )
    return (*_probes(consumers[index], services), *stops)


def service_actions(
    consumers: Sequence[Consumer], services: Sequence[Declared]
) -> tuple[Action | Run, ...]:
    """The whole plan of a verification where every service starts: what runs, and around it
    what starts, resets and stops. The session takes the same steps one command at a time."""
    states: dict[str, ServiceState] = {}
    plan: list[Action | Run] = []
    running: list[str] = []
    for index, consumer in enumerate(consumers):
        before = before_actions(consumer, states, services)
        plan.extend((*before, Run(consumer.id)))
        running.extend(action.service for action in before if isinstance(action, Start))
        for service in needed(consumer, started(services)):
            states[service.id] = Up(used=True)
        after = after_actions(index, consumers, states, services)
        plan.extend(after)
        for stop in (action for action in after if isinstance(action, Stop)):
            states[stop.service] = DOWN
            running.remove(stop.service)
    plan.extend(Stop(name) for name in reversed(running))
    return tuple(plan)


def unprobed(started_or_broken: Collection[str], wanted: Sequence[str]) -> tuple[str, ...]:
    """The services some command needs that the checks on HEAD neither started nor saw fail:
    each one is started and stopped once, before anything is spent (D6)."""
    return tuple(name for name in wanted if name not in started_or_broken)


# What a command is given when its service isn't there, and how a stop ended.


@dataclass(frozen=True)
class ServiceDown:
    """A service a command needs didn't start, or died while the command ran; or, `external`, one
    Lictor doesn't start and that doesn't answer (0.39.0).

    Of an external one, `answered` says it did before some command of this session, `order` which
    was the last, and `after` that it was found silent after that command, not before the next.
    """

    service: str
    reason: str
    external: bool = False
    answered: bool = False
    order: str = ""
    after: bool = False


@dataclass(frozen=True)
class NotStarted:
    """The guard couldn't start the service's command: its program, its directory."""

    reason: str


@dataclass(frozen=True)
class StopReport:
    """How a service's instance ended: its `stop`, whether the group had to be killed, the code
    `start` ended with if it did by itself, and whether its guard was lost."""

    stop: StopStatus = "none"
    forced: bool = False
    exit_code: int | None = None
    guard_lost: bool = False
    survivors: int = 0  # how many of its group the last SIGKILL found alive (0.38.3)


@dataclass(frozen=True)
class ServiceUse:
    """What one service did in one verification, or in one run of the red check."""

    id: str
    starts: int = 0
    resets: int = 0
    start_ms: int = 0  # from launching it to its `ready`, summed
    reset_ms: int = 0
    died: int = 0  # found dead before or after a command
    reset_failed: int = 0  # a reset that failed, and was replaced by a stop and a start
    forced_stops: int = 0
    failed_stops: int = 0
    guard_lost: int = 0
    survivor_stops: int = 0  # stops whose last SIGKILL found some of the group alive (0.38.3)
    probes: int = 0  # how many times one Lictor doesn't start was probed (0.39.0)
    probe_ms: int = 0
    unanswered: int = 0  # the probes it didn't answer
    broken: str | None = None

    @property
    def troubled(self) -> bool:
        """Whether a person should hear of it: a forced stop, a lost guard, a death or a probe
        that got no answer."""
        return any(getattr(self, name) for name, _ in _ALARMS)


_COUNTS: Final = tuple(f.name for f in fields(ServiceUse) if f.name not in ("id", "broken"))


def service_uses_record(uses: Sequence[ServiceUse]) -> dict[str, dict[str, object]]:
    """What the journal keeps of each service's use, by its id: its non-zero counts."""
    record: dict[str, dict[str, object]] = {}
    for use in uses:
        entry: dict[str, object] = {
            name: getattr(use, name) for name in _COUNTS if getattr(use, name)
        }
        if use.broken is not None:
            entry["broken"] = use.broken
        record[use.id] = entry
    return record


def uses_from_record(record: object) -> tuple[ServiceUse, ...]:
    """The uses the journal kept, as `service_uses_record` wrote them; anything else is none."""
    if not isinstance(record, dict):
        return ()
    found: list[ServiceUse] = []
    for name, entry in record.items():
        if not isinstance(entry, dict):
            continue
        counts = {k: v for k, v in entry.items() if k in _COUNTS and isinstance(v, int)}
        broken = entry.get("broken")
        found.append(
            ServiceUse(str(name), broken=broken if isinstance(broken, str) else None, **counts)
        )
    return tuple(found)


def external_ids(uses: Sequence[ServiceUse]) -> tuple[str, ...]:
    """The services Lictor didn't start that these uses probed: only those are ever probed."""
    return tuple(use.id for use in uses if use.probes)


def external_record(uses: Sequence[ServiceUse]) -> dict[str, object]:
    """What an event keeps of them: their ids, or nothing without one."""
    found = external_ids(uses)
    return {"external": list(found)} if found else {}


def merge_uses(a: Sequence[ServiceUse], b: Sequence[ServiceUse]) -> tuple[ServiceUse, ...]:
    """The uses of two sessions added up, service by service, in the order first seen; the
    last broken reason stays."""
    merged: dict[str, ServiceUse] = {}
    for use in (*a, *b):
        known = merged.get(use.id)
        if known is None:
            merged[use.id] = use
            continue
        sums = {name: getattr(known, name) + getattr(use, name) for name in _COUNTS}
        merged[use.id] = replace(known, broken=use.broken or known.broken, **sums)
    return tuple(merged.values())


def services_report(
    verifications: Sequence[Sequence[ServiceUse]], red: Sequence[ServiceUse]
) -> list[str]:
    """The report's lines of each service: its starts and resets per verification, what a start
    took, its starts in the red, and what went wrong; of one Lictor doesn't start, its probes.
    Nothing without a service."""
    red_uses = {use.id: use for use in merge_uses(red, ())}
    names = list(dict.fromkeys([u.id for uses in verifications for u in uses] + list(red_uses)))
    lines: list[str] = []
    for name in names:
        per = [use for uses in verifications for use in uses if use.id == name]
        in_red = red_uses.get(name)
        whole = merge_uses(per, [in_red] if in_red is not None else [])[0]
        parts = [*_per_verification(per), *_whole_parts(whole, in_red)]
        lines.append(f"- **{name}**: " + "; ".join(parts))
    return lines


def _per_verification(per: Sequence[ServiceUse]) -> list[str]:
    if not per:
        return []
    parts = [f"{len(per)} verificaciones"]
    if external_ids(per):
        return parts
    parts.append(f"arranques por verificación {_mean_max([u.starts for u in per])}")
    if any(u.resets for u in per):
        parts.append(f"limpiezas por verificación {_mean_max([u.resets for u in per])}")
    return parts


def _whole_parts(whole: ServiceUse, in_red: ServiceUse | None) -> list[str]:
    parts: list[str] = []
    if whole.probes:
        mean = _decimal(whole.probe_ms / whole.probes / 1000)
        parts.append(f"de fuera, sondeos {whole.probes}, {mean} s de media")
    elif whole.starts:
        parts.append(f"arranque medio {_decimal(whole.start_ms / whole.starts / 1000)} s")
    if in_red is not None and not whole.probes:
        parts.append(f"arranques en el rojo {in_red.starts}")
    parts.extend(
        f"{label} {getattr(whole, field)}" for field, label in _TROUBLES if getattr(whole, field)
    )
    return parts


_TROUBLES: Final = (
    ("died", "muertes"),
    ("reset_failed", "limpiezas fallidas"),
    ("forced_stops", "paradas forzadas"),
    ("failed_stops", "paradas que fallaron"),
    ("guard_lost", "guardianes perdidos"),
    ("survivor_stops", "paradas con procesos vivos al final"),
    ("unanswered", "sondeos sin respuesta"),
)


def _decimal(value: float) -> str:
    """A number with one decimal and a decimal comma: `19,1`."""
    return f"{value:.1f}".replace(".", ",")


def _mean_max(values: Sequence[int]) -> str:
    return f"{_decimal(sum(values) / len(values))} de media, {max(values)} como máximo"


def service_troubles(uses: Sequence[ServiceUse]) -> list[str]:
    """What a person should hear at once of a verification's services: a death, a forced stop,
    a lost guard or a probe without an answer, one line per service."""
    return [
        f"El servicio '{use.id}': "
        + ", ".join(f"{label} {getattr(use, f)}" for f, label in _ALARMS if getattr(use, f))
        for use in uses
        if use.troubled
    ]


_ALARMS: Final = (
    ("died", "muertes"),
    ("forced_stops", "paradas forzadas"),
    ("guard_lost", "guardianes perdidos"),
    ("unanswered", "sondeos sin respuesta"),
)


# What a declaration can't say. Each problem is one text; the loader raises them together.


def service_problems(
    services: Sequence[Declared],
    controls: Sequence[Control],
    acceptance_commands: Sequence[str],
    acceptance_needs: Sequence[str],
) -> list[str]:
    """What is wrong in the services and in what needs them, as the person is told.

    `acceptance_commands` are the acceptance's `run` and its `agent_select`, if any.
    """
    commands = [c for c in controls if isinstance(c, CommandControl)]
    consumers = [*((c.id, c.needs) for c in commands), (ACCEPTANCE_ID, acceptance_needs)]
    problems = _declaration_problems(services) + _undeclared(services, consumers)
    for control in commands:
        problems.extend(_control_problems(control))
    if any(port_names(text) for text in acceptance_commands):
        problems.append(_port_in_command("la aceptación"))
    return problems


def _undeclared(
    services: Sequence[Declared], consumers: Sequence[tuple[str, Sequence[str]]]
) -> list[str]:
    known = {service.id for service in services}
    return [
        f"'{consumer}' necesita '{name}', que services no declara"
        for consumer, needs in consumers
        for name in needs
        if name not in known
    ]


def _control_problems(control: CommandControl) -> list[str]:
    problems: list[str] = []
    if control.needs and control.agent_fix is not None:
        problems.append(
            f"El arreglo de '{control.id}' (agent_fix) corre sin servicios: Lictor lo aplica "
            "en un clon aparte. Quita agent_fix, o needs."
        )
    if control.needs and control.report == "api":
        problems.append(
            f"La base de la API de '{control.id}' se mide en otro clon, sin servicios: una "
            "medida de la API no necesita ninguno. Quita needs."
        )
    texts = (control.run, control.agent_run, control.agent_fix)
    if any(port_names(text) for text in texts if text is not None):
        problems.append(_port_in_command(f"el control '{control.id}'"))
    return problems


def _declaration_problems(services: Sequence[Declared]) -> list[str]:
    problems: list[str] = []
    seen: set[str] = set()
    for service in services:
        if service.id in seen:
            problems.append(f"'{service.id}' está dos veces en services")
        seen.add(service.id)
        if isinstance(service, Service):
            problems.extend(_service_problems(service))
        problems.extend(_command_problems(service, service_ports(service)))
    return problems


def service_ports(service: Declared) -> tuple[str, ...]:
    """The ports Lictor chooses for it: none for one it doesn't start."""
    return service.ports if isinstance(service, Service) else ()


def _service_problems(service: Service) -> list[str]:
    problems = [
        f"El puerto '{port}' está dos veces en el servicio '{service.id}'"
        for index, port in enumerate(service.ports)
        if port in service.ports[:index]
    ]
    if service.reset is not None and service.stateless:
        problems.append(
            f"'{service.id}': reset y stateless se excluyen: con stateless no hay nada que limpiar"
        )
    if service.detached and service.stop is None:
        problems.append(f"'{service.id}' es detached: sin stop nada lo pararía")
    return problems


def _command_problems(service: Declared, ports: Collection[str]) -> list[str]:
    """What the service's own commands name that nothing gives them."""
    problems: list[str] = []
    for name, command in service.commands:
        unknown = sorted(port_names(command) - set(ports))
        problems.extend(
            f"'{service.id}' usa {{port.{port}}} en {name} y ports no lo declara"
            for port in unknown
        )
        if REPORT_PLACEHOLDER in command:
            problems.append(f"'{service.id}' usa {{out}} en {name}: un servicio no deja informe")
    return problems


def _port_in_command(owner: str) -> str:
    return (
        f"{owner.capitalize()} escribe un {{port.x}}: el puerto llega por la variable "
        "LICTOR_SERVICE_<ID>_PORT_<NOMBRE>, nunca en el texto de la orden, que es lo que se "
        "concede al agente"
    )


def unported(services: Sequence[Service], needs: Collection[str]) -> tuple[str, ...]:
    """The services of `needs` that declare no port: two runs of them at once would collide."""
    return tuple(s.id for s in services if s.id in needs and not s.ports)


def service_programs(services: Sequence[Declared]) -> dict[str, str]:
    """Each order of each service, by a label that completes «el comando …»: `doctor` looks for
    the first word of each where the commands look for theirs."""
    return {
        f"{name} del servicio '{service.id}'": command
        for service in services
        for name, command in service.commands
    }


def services_summary(declared: Sequence[Declared], needs: Collection[str]) -> list[str]:
    """One line per service of `needs` for the driver's prompt: who starts it, and the names of
    the variables that say how it is reached, never a value."""
    lines: list[str] = []
    for service in needed(Consumer(ACCEPTANCE_ID, tuple(needs)), declared):
        if isinstance(service, Service):
            who = "lo arranca Lictor"
            names = tuple(port_variable(service.id, port) for port in service.ports)
        else:
            who, names = "de fuera: Lictor no lo arranca, solo comprueba que responde", service.env
        variables = ", ".join(f"`{name}`" for name in names)
        reached = f"variables: {variables}" if variables else "sin variables"
        lines.append(f"`{service.id}` ({who}); {reached}")
    return lines


def services_block(declared: Sequence[Declared], needs: Collection[str]) -> str:
    """What the driver's prompt says of the services the acceptance needs (0.39.0); nothing
    without one. They are there when Lictor runs it, and the driver only reaches them."""
    lines = services_summary(declared, needs)
    if not lines:
        return ""
    head = (
        "Servicios que necesita la aceptación: responden mientras Lictor la ejecuta. Se llega a "
        "ellos por estas variables de entorno, que el driver lee sin copiar su valor; el driver "
        "no los arranca ni los para."
    )
    return "\n".join([head, *(f"- {line}" for line in lines)]) + "\n\n"


def service_warnings(
    services: Sequence[Declared],
    consumers: Sequence[Consumer],
    *,
    interface_impostor: bool,
    parallel: int = 1,
) -> list[str]:
    """What `doctor` warns of the services, stopping nothing: what would collide, leak, never
    start or cost a start per command, what a service Lictor doesn't start can't give (0.39.0),
    and what the interface's impostor can't reach (D8)."""
    warnings: list[str] = []
    for service in services:
        users = [c.id for c in consumers if service.id in c.needs]
        warnings.extend(
            _service_warnings(service, users)
            if isinstance(service, Service)
            else _external_warnings(service, users, parallel)
        )
    acceptance = next((c for c in consumers if c.id == ACCEPTANCE_ID), None)
    if interface_impostor and acceptance is not None and acceptance.needs:
        warnings.append(
            "El impostor de la interfaz no entra en los servicios de la aceptación. Un escenario "
            "nuevo cuyo test entra por un servicio que Lictor arranca se prueba con las constantes "
            "de sus stubs, que llegan a él. Uno que el código ya cumple y cuyo test no llama al "
            "código desde sus pasos y abre conexiones o lanza procesos no lo puede probar Lictor: "
            "va a tu afirmación, con lo que Lictor vio de él."
        )
    return warnings


def _service_warnings(service: Service, users: Sequence[str]) -> list[str]:
    name = f"El servicio '{service.id}'"
    if not users:
        return [f"{name} no lo necesita ninguna orden: no se arranca nunca."]
    warnings: list[str] = []
    if not service.ports:
        warnings.append(
            f"{name} no declara ports: dos runs a la vez chocarían en el puerto que fije."
        )
    if service.sharing == "stateless":
        warnings.append(
            f"{name} es stateless: una orden ve lo que dejó la anterior en la misma verificación."
        )
    if service.sharing == "restart" and len(users) > 1:
        warnings.append(
            f"{name} lo necesitan {len(users)} órdenes y no tiene reset: se arranca una vez por "
            "orden; con reset, una por verificación."
        )
    return warnings


def _external_warnings(service: ExternalService, users: Sequence[str], parallel: int) -> list[str]:
    """What a service Lictor only probes can't give: Lictor can't tell a dependency from the
    deployed product, so it says what each would mean."""
    name = f"'{service.id}'"
    if not users:
        return [f"El servicio de fuera {name} no lo necesita ninguna orden: no se sondea nunca."]
    warnings: list[str] = []
    if ACCEPTANCE_ID in users:
        warnings.append(
            f"`acceptance.needs` nombra el servicio de fuera {name}, que Lictor no arranca: "
            "comprueba que responde, no qué ejecuta. Si es una dependencia del código, los "
            "verdes siguen siendo del commit. Si es el producto desplegado, un escenario nuevo "
            "cuyo test solo entre por él no puede ponerse en verde: irá a cuarentena o, si ya se "
            "cumple allí, a tu afirmación de lo desplegado. Para que un escenario nuevo pueda "
            "ponerse en verde, lo que ejecuta el commit tiene que arrancarlo Lictor: un servicio "
            "con `start` que lo despliegue desde el clon."
        )
        if parallel > 1:
            warnings.append(
                f"`acceptance.parallel` es {parallel}: las ejecuciones del rojo comparten {name}: "
                "Lictor no puede darle una a cada una."
            )
    if not service.env:
        warnings.append(
            f"{name} no nombra ninguna variable en `env`: nada dice cómo se llega a él."
        )
    return warnings


# The texts, in Spanish, for the agent and the person.


def log_tail(text: str, lines: int = LOG_TAIL_LINES) -> str:
    """The last lines of a service's log."""
    return "\n".join(text.rstrip("\n").splitlines()[-lines:])


def _with_tail(text: str, tail: str) -> str:
    return f"{text}\nFinal de su log:\n{tail}" if tail.strip() else text


def service_not_ready(service: str, seconds: int, tail: str) -> str:
    """A service whose `ready` never ended with 0 within its bound."""
    return _with_tail(
        f"El servicio '{service}' no estuvo listo en {seconds} s: su ready nunca terminó con 0.",
        tail,
    )


def service_not_answering(service: str, seconds: int, tail: str) -> str:
    """A service Lictor doesn't start whose `ready` never ended with 0 within its bound: a clause
    that a sentence can go on from, then its log."""
    return _with_tail(
        f"el servicio de fuera '{service}' no responde (`ready` no terminó con 0 en {seconds} s)",
        tail,
    )


def missing_env(service: str, names: Sequence[str]) -> str:
    """What only the person has: the variables that say how to reach it aren't exported."""
    told = ", ".join(f"`{name}`" for name in names)
    return (
        f"Falta en el entorno {told}, con lo que se llega al servicio de fuera '{service}': "
        "expórtalo antes de lanzar."
    )


def raise_it(reason: str) -> str:
    """What to do about a service Lictor doesn't start that didn't answer, where there is no run
    to resume: `reason` is `service_not_answering`'s."""
    head, _, tail = reason.partition("\n")
    told = f"{head}. Lictor no lo arranca: levántalo y vuelve a lanzar."
    return f"{told}\n{tail}" if tail else told


def unjudged_on_head(control_id: str, down: ServiceDown) -> str:
    """A control of HEAD that told nothing: the service is told whole by its own check."""
    head = down.reason.partition("\n")[0]
    return f"El control '{control_id}' no se pudo juzgar en HEAD: {head}."


def check_unanswered(external: Mapping[str, ServiceDown]) -> str:
    """What a check of the project says when nothing but these services failed it, by the order
    each one kept from being judged."""
    orders = ", ".join(external)
    down = next(iter(external.values()))
    return f"No se pudo juzgar {orders}: {raise_it(down.reason)}"


def service_start_failed(service: str, reason: str, tail: str) -> str:
    """A service whose `start` couldn't run, or ended before it was ready."""
    return _with_tail(f"El servicio '{service}' no arrancó: {reason}.", tail)


def start_ended(exit_code: int | None) -> str:
    """Why a start failed when it ended by itself."""
    code = "" if exit_code is None else f" con código {exit_code}"
    return f"start terminó{code} antes de estar listo"


def service_unavailable(consumer: str, service: str, reason: str) -> str:
    """What a control or the acceptance whose service isn't there reads instead of its result."""
    return f"'{consumer}' no se ejecutó: necesita el servicio '{service}'.\n{reason}"


def service_died(service: str) -> str:
    """A service that died while a command that needs it ran."""
    return (
        f"El servicio '{service}' murió mientras corría la orden: su resultado puede deberse a eso."
    )


def stop_forced(service: str) -> str:
    """A stop that had to kill the group."""
    return f"El servicio '{service}' no paró con SIGTERM y hubo que matar su grupo."


def reset_failed(service: str, reason: str) -> str:
    """A reset that failed, replaced by a stop and a start."""
    return f"El reset del servicio '{service}' falló ({reason}): se paró y se arrancó de nuevo."


def service_down_on_driver(service: str, reason: str) -> str:
    """The red check's run over the driver's commit with a service that didn't start."""
    return (
        f"El servicio '{service}' no arrancó sobre el commit del driver; en HEAD arrancaba.\n"
        f"{reason}"
    )


def service_untold(service: str, reason: str) -> str:
    """A run of the red check whose service didn't start or died: it told nothing."""
    return f"la aceptación no dijo nada: el servicio '{service}' no estuvo. {reason}"


def head_service_failed(reason: str) -> str:
    """The check on HEAD of a service some command needs, which didn't start."""
    return (
        f"{reason}\nEl rojo necesita lo que lo necesita, y sin él no se puede empezar. Si el "
        "servicio aún no existe en HEAD, no lo declares todavía en needs."
    )
