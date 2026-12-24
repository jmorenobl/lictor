"""When each service starts, resets and stops around a verification's commands, what a
declaration can't say, and what the journal keeps of a service's use (0.38.1)."""

import pytest

from lictor.domain.controls import ACCEPTANCE_ID, CommandControl, ReaderControl
from lictor.domain.services import (
    DOWN,
    PROBE_ID,
    Broken,
    Consumer,
    ExternalService,
    Probe,
    Reset,
    Run,
    Service,
    ServiceDown,
    ServiceState,
    ServiceUse,
    Start,
    Stop,
    Up,
    after_actions,
    before_actions,
    check_unanswered,
    consumers_of,
    external,
    external_ids,
    external_record,
    fill_ports,
    head_service_failed,
    log_tail,
    merge_uses,
    missing_env,
    needed,
    needed_ids,
    port_names,
    port_variable,
    raise_it,
    reset_failed,
    service_actions,
    service_died,
    service_down_on_driver,
    service_env,
    service_not_answering,
    service_not_ready,
    service_problems,
    service_programs,
    service_start_failed,
    service_troubles,
    service_unavailable,
    service_untold,
    service_uses_record,
    service_warnings,
    services_by_port,
    services_report,
    services_summary,
    start_ended,
    started,
    stop_forced,
    unjudged_on_head,
    unported,
    unprobed,
    uses_from_record,
)

API = Service("api", "python api.py {port.http}", "python ready.py {port.http}", ports=("http",))
API_RESET = Service("api", "python api.py", "python ready.py", reset="python reset.py")
API_FREE = Service("api", "python api.py", "python ready.py", stateless=True)
DB = Service("db", "python db.py", "python db_ready.py", reset="python db_reset.py")


def _c(name: str, *needs: str) -> Consumer:
    return Consumer(name, needs)


@pytest.mark.parametrize(
    ("consumers", "services", "plan"),
    [
        pytest.param(
            [_c("lint"), _c(ACCEPTANCE_ID)],
            [API],
            (Run("lint"), Run(ACCEPTANCE_ID)),
            id="nadie lo necesita",
        ),
        pytest.param(
            [_c("lint"), _c(ACCEPTANCE_ID, "api")],
            [API],
            (Run("lint"), Start("api"), Run(ACCEPTANCE_ID), Stop("api")),
            id="una orden: arranca justo antes y para justo después",
        ),
        pytest.param(
            [_c("db", "api"), _c("lint"), _c(ACCEPTANCE_ID, "api")],
            [API],
            (
                Start("api"),
                Run("db"),
                Stop("api"),
                Run("lint"),
                Start("api"),
                Run(ACCEPTANCE_ID),
                Stop("api"),
            ),
            id="dos con restart: para tras cada orden",
        ),
        pytest.param(
            [_c("db", "api"), _c("lint"), _c(ACCEPTANCE_ID, "api")],
            [API_RESET],
            (Start("api"), Run("db"), Run("lint"), Reset("api"), Run(ACCEPTANCE_ID), Stop("api")),
            id="dos con reset: un arranque y una limpieza",
        ),
        pytest.param(
            [_c("db", "api"), _c(ACCEPTANCE_ID, "api")],
            [API_FREE],
            (Start("api"), Run("db"), Run(ACCEPTANCE_ID), Stop("api")),
            id="dos con stateless: se comparte tal cual",
        ),
        pytest.param(
            [_c("db", "db", "api"), _c(ACCEPTANCE_ID, "db")],
            [API, DB],
            (
                *(Start("api"), Start("db"), Run("db"), Stop("api")),
                *(Reset("db"), Run(ACCEPTANCE_ID), Stop("db")),
            ),
            id="dos servicios: en el orden de services, no en el de needs",
        ),
        pytest.param(
            [_c("a", "api"), _c("b", "db"), _c(ACCEPTANCE_ID)],
            [API_RESET, DB],
            (
                Start("api"),
                Run("a"),
                Stop("api"),
                Start("db"),
                Run("b"),
                Stop("db"),
                Run(ACCEPTANCE_ID),
            ),
            id="con reset para cuando nadie después lo necesita",
        ),
    ],
)
def test_the_plan_of_a_verification(
    consumers: list[Consumer], services: list[Service], plan: tuple[object, ...]
) -> None:
    assert service_actions(consumers, services) == plan


def test_the_services_of_a_command_go_in_the_order_services_declares() -> None:
    assert needed(_c("x", "db", "api"), [API, DB]) == (API, DB)
    assert needed_ids([_c("x", "db"), _c("y", "api", "db")], [API, DB]) == ("api", "db")
    assert needed_ids([_c("x")], [API, DB]) == ()


@pytest.mark.parametrize(
    ("state", "service", "actions"),
    [
        pytest.param(DOWN, API, (Start("api"),), id="abajo arranca"),
        pytest.param(Up(), API_RESET, (), id="arriba sin usar no hace nada"),
        pytest.param(Up(used=True), API_RESET, (Reset("api"),), id="usado con reset se limpia"),
        pytest.param(Up(used=True), API_FREE, (), id="usado sin estado se comparte"),
        pytest.param(Up(used=True), API, (), id="usado con restart no ocurre"),
        pytest.param(Broken("no"), API, (), id="roto no se reintenta"),
    ],
)
def test_before_a_command(
    state: ServiceState, service: Service, actions: tuple[object, ...]
) -> None:
    states: dict[str, ServiceState] = {} if state is DOWN else {"api": state}
    assert before_actions(_c("x", "api"), states, [service]) == actions


def test_before_a_command_that_needs_nothing_nothing_happens() -> None:
    assert before_actions(_c("x"), {}, [API]) == ()


@pytest.mark.parametrize(
    ("service", "later", "state", "stops"),
    [
        pytest.param(API, True, Up(used=True), (Stop("api"),), id="restart para aunque vuelva"),
        pytest.param(API_RESET, True, Up(used=True), (), id="reset sigue si alguien vuelve"),
        pytest.param(API_RESET, False, Up(used=True), (Stop("api"),), id="reset para al final"),
        pytest.param(API_FREE, False, Up(used=True), (Stop("api"),), id="stateless para al final"),
        pytest.param(API, True, DOWN, (), id="lo que no está arriba no se para"),
        pytest.param(API, True, Broken("no"), (), id="lo roto no se para"),
    ],
)
def test_after_a_command(
    service: Service, later: bool, state: ServiceState, stops: tuple[object, ...]
) -> None:
    consumers = [_c("x", "api"), _c("y", "api" if later else "db")]
    assert after_actions(0, consumers, {"api": state}, [service]) == stops


def test_after_the_last_command_a_shared_service_stops() -> None:
    consumers = [_c("x", "api"), _c("y", "api")]
    assert after_actions(1, consumers, {"api": Up(used=True)}, [API_RESET]) == (Stop("api"),)


def test_a_probe_starts_what_head_neither_started_nor_saw_fail() -> None:
    assert unprobed({"api"}, ("api", "db", "cache")) == ("db", "cache")
    assert unprobed(set(), ()) == ()
    assert PROBE_ID == "servicios"


def test_every_command_that_runs_is_a_consumer_and_the_acceptance_goes_last() -> None:
    lint = CommandControl("lint", "L1", "ruff", "exit-code")
    db = CommandControl("db", "L2", "db", "exit-code", needs=("api",))
    reader = ReaderControl("cov", "L2", "unit", "--cov {out}")

    assert consumers_of([lint, reader, db], ["api"]) == [
        Consumer("lint"),
        Consumer("db", ("api",)),
        Consumer(ACCEPTANCE_ID, ("api",)),
    ]


def test_ports_go_in_a_service_command_and_in_variables() -> None:
    assert fill_ports("serve --a {port.http} --b {port.db}", {"http": 8001, "db": 8002}) == (
        "serve --a 8001 --b 8002"
    )
    assert fill_ports("serve {port.other}", {"http": 1}) == "serve {port.other}"
    assert port_names("a {port.http} b {port.db} {port.http}") == {"http", "db"}
    assert port_names("nothing {out}") == frozenset()
    assert port_variable("api", "http") == "LICTOR_SERVICE_API_PORT_HTTP"
    assert service_env(API, {"http": 9000}) == {"LICTOR_SERVICE_API_PORT_HTTP": "9000"}
    assert service_env(API_RESET, {}) == {}


def test_each_port_lictor_gave_says_whose_it_is() -> None:
    """One Lictor doesn't start has none of its own, whatever its variable says."""
    api = Service("api", "s", "r", ports=("http", "admin"))
    declared = [api, Service("cola", "s", "r", ports=("tcp",)), ExternalService("fuera", "r")]
    env = {
        "LICTOR_SERVICE_API_PORT_HTTP": "9000",
        "LICTOR_SERVICE_API_PORT_ADMIN": "9001",
        "LICTOR_SERVICE_FUERA_PORT_HTTP": "9002",
        "OTRA": "9003",
    }

    assert services_by_port(declared, env) == {9000: "api", 9001: "api"}


def test_how_two_commands_share_a_service() -> None:
    assert API.sharing == "restart"
    assert API_RESET.sharing == "reset"
    assert API_FREE.sharing == "stateless"
    assert API.commands == (("start", API.start), ("ready", API.ready))
    full = Service("x", "s", "r", stop="p", reset="c")
    assert full.commands == (("start", "s"), ("ready", "r"), ("stop", "p"), ("reset", "c"))


def _problems(
    services: list[Service],
    controls: list[CommandControl] | None = None,
    acceptance: tuple[str, ...] = ("pytest --junitxml {out}",),
    needs: tuple[str, ...] = (),
) -> list[str]:
    return service_problems(services, controls or [], acceptance, needs)


@pytest.mark.parametrize(
    ("services", "controls", "acceptance", "needs", "expected"),
    [
        pytest.param(
            [API, API], [], ("run {out}",), (), "'api' está dos veces en services", id="id repetido"
        ),
        pytest.param(
            [Service("api", "s {port.h}", "r", ports=("h", "h"))],
            [],
            ("run {out}",),
            (),
            "El puerto 'h' está dos veces en el servicio 'api'",
            id="puerto repetido",
        ),
        pytest.param(
            [API],
            [CommandControl("db", "L2", "db", "exit-code", needs=("cache",))],
            ("run {out}",),
            (),
            "'db' necesita 'cache', que services no declara",
            id="control necesita lo que no existe",
        ),
        pytest.param(
            [API],
            [],
            ("run {out}",),
            ("cache",),
            "'acceptance' necesita 'cache', que services no declara",
            id="aceptación necesita lo que no existe",
        ),
        pytest.param(
            [Service("api", "s", "r", reset="c", stateless=True)],
            [],
            ("run {out}",),
            (),
            "'api': reset y stateless se excluyen: con stateless no hay nada que limpiar",
            id="reset con stateless",
        ),
        pytest.param(
            [Service("api", "s", "r", detached=True)],
            [],
            ("run {out}",),
            (),
            "'api' es detached: sin stop nada lo pararía",
            id="detached sin stop",
        ),
        pytest.param(
            [Service("api", "s", "r {port.web}", stop="p {port.x}", ports=("web",))],
            [],
            ("run {out}",),
            (),
            "'api' usa {port.x} en stop y ports no lo declara",
            id="puerto sin declarar",
        ),
        pytest.param(
            [Service("api", "s {out}", "r")],
            [],
            ("run {out}",),
            (),
            "'api' usa {out} en start: un servicio no deja informe",
            id="out en un servicio",
        ),
        pytest.param(
            [API],
            [CommandControl("db", "L2", "db", "exit-code", needs=("api",), agent_fix="f")],
            ("run {out}",),
            (),
            "El arreglo de 'db' (agent_fix) corre sin servicios: Lictor lo aplica en un clon "
            "aparte. Quita agent_fix, o needs.",
            id="agent_fix con needs",
        ),
        pytest.param(
            [API],
            [CommandControl("publica", "L2", "mide {out}", "api", needs=("api",))],
            ("run {out}",),
            (),
            "La base de la API de 'publica' se mide en otro clon, sin servicios: una medida de "
            "la API no necesita ninguno. Quita needs.",
            id="un control de la API con needs",
        ),
    ],
)
def test_what_a_declaration_cannot_say(
    services: list[Service],
    controls: list[CommandControl],
    acceptance: tuple[str, ...],
    needs: tuple[str, ...],
    expected: str,
) -> None:
    assert _problems(services, controls, acceptance, needs) == [expected]


@pytest.mark.parametrize(
    ("controls", "acceptance", "owner"),
    [
        pytest.param(
            [CommandControl("db", "L2", "db {port.http}", "exit-code")],
            ("r {out}",),
            "El control 'db'",
            id="run",
        ),
        pytest.param(
            [CommandControl("db", "L2", "db", "exit-code", agent_run="a {port.h}")],
            ("r {out}",),
            "El control 'db'",
            id="agent_run",
        ),
        pytest.param(
            [CommandControl("db", "L2", "db", "exit-code", agent_fix="f {port.h}")],
            ("r {out}",),
            "El control 'db'",
            id="agent_fix",
        ),
        pytest.param([], ("r {port.http} {out}",), "La aceptación", id="aceptación"),
        pytest.param(
            [], ("r {out}", "sel {scenario} {port.h}"), "La aceptación", id="agent_select"
        ),
    ],
)
def test_a_port_never_goes_in_the_text_of_a_command_that_needs_it(
    controls: list[CommandControl], acceptance: tuple[str, ...], owner: str
) -> None:
    (problem,) = _problems([API], controls, acceptance)
    assert problem.startswith(f"{owner} escribe un {{port.x}}")
    assert "LICTOR_SERVICE_<ID>_PORT_<NOMBRE>" in problem


def test_a_sound_declaration_has_no_problem() -> None:
    db = CommandControl("db", "L2", "db", "exit-code", needs=("api", "db"))
    assert _problems([API, DB], [db], needs=("api",)) == []
    assert _problems([], [CommandControl("lint", "L1", "ruff", "exit-code")]) == []


def test_the_services_without_ports_of_what_runs_in_parallel() -> None:
    assert unported([API, Service("db", "s", "r")], {"api", "db"}) == ("db",)
    assert unported([API], {"db"}) == ()


def test_what_the_journal_keeps_of_a_use_and_reads_back() -> None:
    uses = (
        ServiceUse("api", starts=1, resets=2, start_ms=900),
        ServiceUse("db", broken="no arrancó"),
    )

    record = service_uses_record(uses)

    assert record == {
        "api": {"starts": 1, "resets": 2, "start_ms": 900},
        "db": {"broken": "no arrancó"},
    }
    assert uses_from_record(record) == uses
    assert uses_from_record(None) == ()
    assert uses_from_record({"api": "x", "db": {"starts": "1", "died": 2}}) == (
        ServiceUse("db", died=2),
    )


def test_the_uses_of_two_sessions_add_up() -> None:
    a = (ServiceUse("api", starts=1, start_ms=100), ServiceUse("db", forced_stops=1))
    b = (ServiceUse("api", starts=2, died=1, broken="x"),)

    assert merge_uses(a, b) == (
        ServiceUse("api", starts=3, start_ms=100, died=1, broken="x"),
        ServiceUse("db", forced_stops=1),
    )
    assert merge_uses(b, (ServiceUse("api"),)) == b


def test_a_person_hears_of_a_forced_stop_a_lost_guard_or_a_death() -> None:
    assert not ServiceUse("api", starts=3).troubled
    assert ServiceUse("api", forced_stops=1).troubled
    assert ServiceUse("api", guard_lost=1).troubled
    assert ServiceUse("api", died=1).troubled


def test_the_texts() -> None:
    assert log_tail("a\nb\nc\n", 2) == "b\nc"
    assert service_not_ready("api", 60, "") == (
        "El servicio 'api' no estuvo listo en 60 s: su ready nunca terminó con 0."
    )
    assert service_not_ready("api", 60, "boom").endswith("Final de su log:\nboom")
    assert service_start_failed("api", "x", "  ") == "El servicio 'api' no arrancó: x."
    assert start_ended(3) == "start terminó con código 3 antes de estar listo"
    assert start_ended(None) == "start terminó antes de estar listo"
    assert service_unavailable("db", "api", "r") == (
        "'db' no se ejecutó: necesita el servicio 'api'.\nr"
    )
    assert "'api' murió" in service_died("api")
    assert "'api' no paró con SIGTERM" in stop_forced("api")
    assert reset_failed("api", "código 1") == (
        "El reset del servicio 'api' falló (código 1): se paró y se arrancó de nuevo."
    )
    assert service_down_on_driver("api", "r") == (
        "El servicio 'api' no arrancó sobre el commit del driver; en HEAD arrancaba.\nr"
    )
    assert (
        service_untold("api", "r") == "la aceptación no dijo nada: el servicio 'api' no estuvo. r"
    )
    assert head_service_failed("r").startswith("r\nEl rojo necesita")


def test_doctor_looks_for_every_order_of_every_service() -> None:
    assert service_programs([API, DB]) == {
        "start del servicio 'api'": "python api.py {port.http}",
        "ready del servicio 'api'": "python ready.py {port.http}",
        "start del servicio 'db'": "python db.py",
        "ready del servicio 'db'": "python db_ready.py",
        "reset del servicio 'db'": "python db_reset.py",
    }


def test_a_well_declared_service_warns_of_nothing() -> None:
    consumers = [_c("int", "api"), _c(ACCEPTANCE_ID)]

    assert service_warnings([API], consumers, interface_impostor=True) == []


@pytest.mark.parametrize(
    ("service", "consumers", "warned"),
    [
        (API, [_c("int")], "no lo necesita ninguna orden: no se arranca nunca."),
        (API_RESET, [_c("int", "api")], "no declara ports: dos runs a la vez chocarían"),
        (API_FREE, [_c("int", "api")], "es stateless: una orden ve lo que dejó la anterior"),
        (API, [_c("a", "api"), _c("b", "api")], "lo necesitan 2 órdenes y no tiene reset"),
    ],
)
def test_doctor_warns_of_what_a_service_would_cost_or_leak(
    service: Service, consumers: list[Consumer], warned: str
) -> None:
    warnings = service_warnings([service], consumers, interface_impostor=False)

    assert any(warned in warning for warning in warnings), warnings
    assert all(warning.startswith("El servicio 'api'") for warning in warnings)


def test_a_service_that_nothing_needs_warns_only_of_that() -> None:
    warnings = service_warnings([API_FREE], [_c("int")], interface_impostor=False)

    assert warnings == ["El servicio 'api' no lo necesita ninguna orden: no se arranca nunca."]


@pytest.mark.parametrize(
    ("impostor", "needs", "warned"),
    [(True, ("api",), True), (False, ("api",), False), (True, (), False)],
)
def test_the_interface_impostor_doesnt_reach_the_acceptances_services(
    impostor: bool, needs: tuple[str, ...], warned: bool
) -> None:
    consumers = [_c("int", "api"), Consumer(ACCEPTANCE_ID, needs)]

    warnings = service_warnings([API], consumers, interface_impostor=impostor)

    assert any("El impostor de la interfaz no entra" in w for w in warnings) is warned


def test_the_report_tells_each_services_starts_per_verification_and_its_troubles() -> None:
    verifications = [
        [ServiceUse("db", starts=1, resets=2, start_ms=2000)],
        [ServiceUse("db", starts=2, start_ms=4000, died=1), ServiceUse("api", starts=1)],
    ]
    red = [ServiceUse("db", starts=3, start_ms=3000, forced_stops=1)]

    lines = services_report(verifications, red)

    assert lines == [
        "- **db**: 2 verificaciones; arranques por verificación 1,5 de media, 2 como máximo; "
        "limpiezas por verificación 1,0 de media, 2 como máximo; arranque medio 1,5 s; "
        "arranques en el rojo 3; muertes 1; paradas forzadas 1",
        "- **api**: 1 verificaciones; arranques por verificación 1,0 de media, 1 como máximo; "
        "arranque medio 0,0 s",
    ]


def test_a_service_only_the_red_started_is_told_by_its_red() -> None:
    lines = services_report([], [ServiceUse("db", starts=2, start_ms=1000, guard_lost=1)])

    assert lines == [
        "- **db**: arranque medio 0,5 s; arranques en el rojo 2; guardianes perdidos 1"
    ]


def test_without_services_the_report_has_no_line_of_them() -> None:
    assert services_report([], []) == []
    assert services_report([[]], []) == []


def test_a_person_hears_at_once_a_death_a_forced_stop_or_a_lost_guard() -> None:
    uses = [
        ServiceUse("db", starts=1, resets=3, reset_failed=1),
        ServiceUse("api", starts=1, died=1, forced_stops=2),
        ServiceUse("cola", guard_lost=1),
    ]

    assert service_troubles(uses) == [
        "El servicio 'api': muertes 1, paradas forzadas 2",
        "El servicio 'cola': guardianes perdidos 1",
    ]


def test_a_stop_that_left_processes_alive_is_counted_for_the_report_alone() -> None:
    """F2 (0.38.3): a measure, never an alarm: the SIGTERM's grace is only the leader's."""
    use = ServiceUse("api", starts=1, survivor_stops=2)

    assert service_uses_record([use]) == {"api": {"starts": 1, "survivor_stops": 2}}
    assert uses_from_record(service_uses_record([use])) == (use,)
    assert merge_uses([use], [use]) == (ServiceUse("api", starts=2, survivor_stops=4),)
    [line] = services_report([[use]], [])
    assert line.endswith("; paradas con procesos vivos al final 2")
    assert not use.troubled
    assert service_troubles([use]) == []


# --- 0.39.0 (ADR-0031): a service Lictor doesn't start is only probed --------------------------

APP = ExternalService("app", "sh lista.sh", ("APP_URL",))


def test_an_external_service_is_probed_first_and_after_and_never_started() -> None:
    plan = service_actions([_c("int", "api", "app"), _c("lint"), _c("e2e", "app")], [API, APP])

    assert plan == (
        *(Probe("app"), Start("api"), Run("int"), Probe("app"), Stop("api")),
        Run("lint"),
        *(Probe("app"), Run("e2e"), Probe("app")),
    )


def test_what_is_declared_is_told_apart_by_who_starts_it() -> None:
    assert started([API, APP, DB]) == (API, DB)
    assert external([API, APP, DB]) == (APP,)
    assert needed(_c("x", "app", "api"), [API, APP]) == (API, APP)
    assert needed_ids([_c("x", "app")], [API, APP]) == ("app",)
    assert service_programs([API, APP]) == {
        "start del servicio 'api'": "python api.py {port.http}",
        "ready del servicio 'api'": "python ready.py {port.http}",
        "ready del servicio 'app'": "sh lista.sh",
    }


def test_an_external_service_is_declared_once_and_without_ports_of_lictor() -> None:
    twice = service_problems([APP, APP], [], [], ("app",))
    ported = service_problems([ExternalService("app", "r {port.http}")], [], [], ())

    assert any("'app' está dos veces" in problem for problem in twice)
    assert any("{port.http} en ready" in problem for problem in ported)
    assert service_problems([APP], [], [], ("app",)) == []


def test_the_journal_names_only_the_services_that_were_probed() -> None:
    uses = [ServiceUse("api", starts=1), ServiceUse("app", probes=2, probe_ms=30, unanswered=1)]

    assert external_ids(uses) == ("app",)
    assert external_record(uses) == {"external": ["app"]}
    assert external_record(uses[:1]) == {}
    assert uses_from_record(service_uses_record(uses)) == tuple(uses)
    assert merge_uses(uses, uses)[1] == ServiceUse("app", probes=4, probe_ms=60, unanswered=2)


def test_a_probe_without_answer_is_told_at_once_and_in_the_report() -> None:
    use = ServiceUse("app", probes=4, probe_ms=2000, unanswered=1)

    assert use.troubled
    assert not ServiceUse("app", probes=4).troubled
    assert service_troubles([use]) == ["El servicio 'app': sondeos sin respuesta 1"]
    assert services_report([[use], [use]], [use]) == [
        "- **app**: 2 verificaciones; de fuera, sondeos 12, 0,5 s de media; sondeos sin respuesta 3"
    ]


def test_the_acceptances_external_service_warns_of_what_its_greens_are_worth() -> None:
    warnings = service_warnings([APP], [_c(ACCEPTANCE_ID, "app")], interface_impostor=False)
    parallel = service_warnings(
        [APP], [_c(ACCEPTANCE_ID, "app")], interface_impostor=False, parallel=2
    )

    assert warnings == [
        "`acceptance.needs` nombra el servicio de fuera 'app', que Lictor no arranca: comprueba "
        "que responde, no qué ejecuta. Si es una dependencia del código, los verdes siguen siendo "
        "del commit. Si es el producto desplegado, un escenario nuevo cuyo test solo entre por él "
        "no puede ponerse en verde: irá a cuarentena o, si ya se cumple allí, a tu afirmación de "
        "lo desplegado. Para que un escenario nuevo pueda ponerse en verde, lo que ejecuta el "
        "commit tiene que arrancarlo Lictor: un servicio con `start` que lo despliegue desde el "
        "clon."
    ]
    assert parallel == [
        *warnings,
        "`acceptance.parallel` es 2: las ejecuciones del rojo comparten 'app': Lictor no puede "
        "darle una a cada una.",
    ]


def test_an_external_service_says_how_it_is_reached_and_who_needs_it() -> None:
    bare = ExternalService("app", "r")

    assert service_warnings([bare], [_c("int", "app")], interface_impostor=False, parallel=4) == [
        "'app' no nombra ninguna variable en `env`: nada dice cómo se llega a él."
    ]
    assert service_warnings([bare], [_c("int")], interface_impostor=False) == [
        "El servicio de fuera 'app' no lo necesita ninguna orden: no se sondea nunca."
    ]
    assert service_warnings([APP], [_c("int", "app")], interface_impostor=False) == []


def test_the_summary_names_variables_and_never_a_value() -> None:
    assert services_summary([API, DB, APP], ["app", "api", "db"]) == [
        "`api` (lo arranca Lictor); variables: `LICTOR_SERVICE_API_PORT_HTTP`",
        "`db` (lo arranca Lictor); sin variables",
        "`app` (de fuera: Lictor no lo arranca, solo comprueba que responde); variables: `APP_URL`",
    ]
    assert services_summary([API, APP], []) == []


def test_the_texts_of_a_service_that_does_not_answer() -> None:
    reason = service_not_answering("app", 10, "rechazada")
    down = ServiceDown("app", reason, external=True)

    assert reason == (
        "el servicio de fuera 'app' no responde (`ready` no terminó con 0 en 10 s)\n"
        "Final de su log:\nrechazada"
    )
    assert raise_it(reason) == (
        "el servicio de fuera 'app' no responde (`ready` no terminó con 0 en 10 s). Lictor no lo "
        "arranca: levántalo y vuelve a lanzar.\nFinal de su log:\nrechazada"
    )
    assert "\n" not in raise_it(service_not_answering("app", 10, ""))
    assert missing_env("app", ["A", "B"]) == (
        "Falta en el entorno `A`, `B`, con lo que se llega al servicio de fuera 'app': expórtalo "
        "antes de lanzar."
    )
    assert unjudged_on_head("unit", down) == (
        "El control 'unit' no se pudo juzgar en HEAD: el servicio de fuera 'app' no responde "
        "(`ready` no terminó con 0 en 10 s)."
    )
    assert check_unanswered({"unit": down, ACCEPTANCE_ID: down}) == (
        f"No se pudo juzgar unit, {ACCEPTANCE_ID}: {raise_it(reason)}"
    )
