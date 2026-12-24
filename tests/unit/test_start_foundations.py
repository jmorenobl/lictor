"""The entry points and the test base, checked on HEAD before anything is spent (ADR-0030)."""

import json
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
from xml.sax.saxutils import quoteattr

import pytest

from lictor.adapters.runner.fake import FakeServiceHost
from lictor.adapters.spec.gherkin_source import GherkinSource
from lictor.adapters.store.clock import FixedClock
from lictor.adapters.vcs.git_cli import GitCli
from lictor.application import base_proof, start_foundations
from lictor.application.base_proof import ProveBase
from lictor.application.entry_check import EntryCheck, HeadAcceptance
from lictor.application.head_run import HeadPlace, run_on_head
from lictor.application.interface_check import AcceptanceSetup, RunBroken
from lictor.application.observed_memory import ObservedMemory
from lictor.application.ports import AuditSink, EventLog
from lictor.application.start_foundations import (
    NO_BASE,
    NO_BASE_NOR_SERVICES,
    NOTHING_PASSED,
    FoundationCheck,
    Foundations,
    HeadGround,
    StartFoundations,
    Watching,
)
from lictor.application.usecases.check_project import CheckProjectRequest
from lictor.application.verification_env import (
    ServiceHosting,
    VerificationEnvironment,
    VerificationEnvSpec,
)
from lictor.domain.base_proof import BASE_CHECK, Base, Uncovered
from lictor.domain.controls import CommandControl
from lictor.domain.entry_points import EntryPoint, EntryTarget
from lictor.domain.entry_start import ENTRIES_CHECK
from lictor.domain.external_service import ExternalServiceDownError
from lictor.domain.interface_proof import InterfaceImpostor
from lictor.domain.model import CommandOutput, TestCaseResult
from lictor.domain.person_tests import WaitRules
from lictor.domain.services import Declared, ExternalService, Service, ServiceDown
from tests.readers import all_readers

CLI = EntryPoint("cli", "cli", EntryTarget("app.main", "main"), (), ("con la CLI",), "")
API = EntryPoint("api", "http", EntryTarget("web", "Client.get"), (), ("la API",), "")
REMOTE = EntryPoint("instalacion", "http", None, ("instancia",), ("en la instalación",), "")
FACE = InterfaceImpostor("LICTOR_CARA", "control", ("mas",), "G", entries=True)
MAIL = Service("correo", "sirve {port.p}", "listo", ports=("p",))
INSTANCE = ExternalService("instancia", "listo", ("URL",), ready_timeout_s=1)
PORT = "LICTOR_SERVICE_CORREO_PORT_P"
FEATURE = """Feature: f
  @A-1
  Scenario: uno
    When entra con la CLI
  @A-2
  Scenario: dos
    When otra vez con la CLI
  @A-3
  Scenario: tres
    When nada
"""

BASE_RUN_S = 24
GREEN_S = 7

type Outcomes = Callable[[Mapping[str, str]], Mapping[str, str] | None]


@dataclass
class _Time:
    """The `time` of the modules that measure: only the doubles' runs move it, never the machine."""

    now: float = 0.0

    def monotonic(self) -> float:
        return self.now


@dataclass
class _Tool:
    """Runs the base: `outcomes` says each test's result from its environment (None: it leaves no
    report). `listo` answers while the service is `up`. Observed, each test enters by `enters`.
    Each run takes `BASE_RUN_S`."""

    time: _Time
    outcomes: Outcomes = lambda _env: {"t": "passed"}
    enters: Mapping[str, str] = field(default_factory=dict)
    states: str = "cli:envuelta,api:sin_cargar"
    up: Callable[[], bool] = lambda: True
    envs: list[dict[str, str]] = field(default_factory=list)

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: Mapping[str, str] | None = None,
        *,
        cancel: threading.Event | None = None,
    ) -> CommandOutput:
        if cmd[0] == "listo":
            return CommandOutput(0 if self.up() else 1, "", "")
        self.time.now += BASE_RUN_S
        told = dict(env or {})
        self.envs.append(told)
        found = self.outcomes(told)
        if found is not None:
            Path(cmd[1]).write_text(self._report(found, told), encoding="utf-8")
        failed = found is None or any(status == "failure" for status in found.values())
        return CommandOutput(1 if failed else 0, "", "")

    def _report(self, found: Mapping[str, str], told: Mapping[str, str]) -> str:
        cases = []
        for name, status in found.items():
            inside = "" if status == "passed" else f"<{status.partition(':')[0]} message='x'/>"
            if status.startswith("skipped:"):
                inside = f"<skipped message={quoteattr(status.partition(':')[2])}/>"
            if FACE.variable in told:
                values = {
                    "entered": self.enters.get(name, ""),
                    "last_step": "-1",
                    "entries": self.states,
                }
                inside += "<properties>{}</properties>".format(
                    "".join(
                        f"<property name='lictor.interface.{key}' value='{value}'/>"
                        for key, value in values.items()
                    )
                )
            cases.append(f"<testcase classname='base' name='{name}'>{inside}</testcase>")
        return f"<testsuite tests='{len(cases)}'>{''.join(cases)}</testsuite>"

    @property
    def observed(self) -> list[dict[str, Any]]:
        return [json.loads(env[FACE.variable]) for env in self.envs if FACE.variable in env]


def _control(*needs: str) -> CommandControl:
    return CommandControl("base", "L2", "base {out}", "junit", needs=needs)


class _Project:
    """A repository with a feature of three scenarios, the first `greens` of them green."""

    def __init__(self, root: Path, *, greens: Sequence[str] = ("A-1", "A-2")) -> None:
        self.root = root / "proyecto"
        (self.root / "features").mkdir(parents=True)
        (self.root / ".lictor").mkdir()
        (self.root / ".gitignore").write_text(".lictor/\n", encoding="utf-8")
        (self.root / "features" / "f.feature").write_text(FEATURE, encoding="utf-8")
        self.git("init", "-q")
        self.git("add", "-A")
        trailers = "\n".join(f"Scenario: {sid}" for sid in greens)
        self.git("commit", "-q", "-m", f"verde\n\n{trailers}")
        self.time = _Time()
        self.tool = _Tool(self.time)
        self.entered: dict[str, str | None] = {"A-1": "0:when:cli", "A-2": "0:when:cli"}
        self.green_states = "cli:envuelta,api:sin_cargar"
        self.asked: list[tuple[str, ...]] = []
        self.ran: Any = None  # what the run of the greens gives instead of its cases

    def git(self, *args: str) -> None:
        who = ["-c", "user.name=a", "-c", "user.email=a@b.c", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", *who, *args], cwd=self.root, check=True, capture_output=True)

    def observing(self, _proving: Any, _where: Path, _told: Any, ids: tuple[str, ...]) -> Any:
        self.asked.append(ids)
        self.time.now += GREEN_S * len(ids)
        if isinstance(self.ran, Exception):
            raise self.ran
        if self.ran is not None:
            return self.ran
        return {
            sid: TestCaseResult(
                "t",
                properties={
                    "lictor.interface.entered": entered,
                    "lictor.interface.last_step": "0",
                    "lictor.interface.entries": self.green_states,
                },
            )
            for sid in ids
            if (entered := self.entered.get(sid)) is not None
        }

    def check(
        self,
        points: Sequence[EntryPoint] = (CLI,),
        base: Base | None = None,
        *,
        services: Sequence[Declared] = (),
        **said: Any,
    ) -> Foundations:
        """What `CheckPreconditions` asks, after running the controls on HEAD (`first`); `needs`
        are the base's, and what isn't known here is the ground's."""
        needs, acceptance = said.pop("needs", ()), said.pop("acceptance", ())
        observes, first = said.pop("observes", True), said.pop("first", True)
        vcs = GitCli(self.root)
        hosting = ServiceHosting(tuple(services), FakeServiceHost())
        spec = VerificationEnvSpec(inherit=("URL", "PATH"), services=hosting)
        audit = AuditSink(MagicMock(spec=EventLog), FixedClock())
        environment = VerificationEnvironment(vcs, self.tool, audit, self.root, spec)
        place = HeadPlace(environment, vcs, all_readers(), self.root)
        control, evidence = _control(*needs), self.root.parent / "evidencia"
        waits = WaitRules.of((), ("A-1", "A-2", "A-3"))
        result = None
        if base is not None and first:
            (evidence / "controles").mkdir(parents=True, exist_ok=True)
            head = run_on_head(
                place,
                "r",
                lambda clone: CheckProjectRequest(
                    self.root,
                    [control],
                    installed_plugins=(),
                    clone=clone,
                    evidence_dir=evidence / "controles",
                    waits=waits,
                ),
            )
            assert head is not None
            result = head.result
            self.tool.envs.clear()

        def observer(_environment: Any, files: Any, steps: Any) -> EntryCheck:
            interface = MagicMock(service_uses=[], crowded=[])
            interface.environment.ensure.return_value = None
            interface.observing_run.side_effect = self.observing
            setup = AcceptanceSetup(self.root, "", "suite {out}", 600, (1,), files)
            return EntryCheck(interface, steps, tuple(points), HeadAcceptance(setup, FACE))

        foundations = StartFoundations(
            points=tuple(points),
            services=services,
            acceptance_needs=acceptance,
            watching=Watching(("tests/a",), ("src/",), "suite", "0.39.0", "python-uv", "0.4"),
            spec_source=GherkinSource(),
            clock=FixedClock(datetime(2026, 12, 24, 10, 2, tzinfo=UTC)),
            memory=ObservedMemory(self.root / ".lictor" / "observed"),
            observer=observer if observes else None,
            base_runs=ProveBase(base, [control], services, acceptance, FACE, ("src/",), points)
            if base is not None
            else None,
        )
        where = HeadGround(place, "r", evidence, result, waits)
        with pytest.MonkeyPatch.context() as patch:
            for module in (base_proof, start_foundations):
                patch.setattr(module, "time", self.time)
            return foundations.execute(replace(where, **said))

    @property
    def kept(self) -> list[Path]:
        return list((self.root / ".lictor" / "observed").glob("*"))


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Project:
    monkeypatch.setenv("URL", "http://instancia")
    return _Project(tmp_path)


BASE = Base("base", ("tests/base",))


def _named(found: Foundations, name: str) -> FoundationCheck:
    return next(check for check in found.checks if check.name == name)


def _messages(check: FoundationCheck) -> list[str]:
    return [problem.message for problem in check.problems]


# --- The entry points ------------------------------------------------------------------------


def test_greens_that_enter_pass_the_check_and_are_observed_once_per_commit(
    project: _Project,
) -> None:
    first = project.check()
    second = project.check()

    entries = _named(first, ENTRIES_CHECK)
    assert (entries.problems, entries.warnings, entries.skipped) == ((), (), None)
    assert entries.detail == (
        "`cli`: 2 escenarios lo nombran; 1 no nombra ninguno. Entonces que casan con un literal: "
        "0. Observado ahora en 2 tests, 14 s."
    )
    assert project.asked == [("A-1", "A-2")], "the second one remembers"
    told = _named(second, ENTRIES_CHECK).detail
    assert told is not None
    assert told.endswith("Observado el 2026-12-24 10:02 UTC en este mismo commit.")
    kept: Any = first.record["entry_points"]
    assert {key: kept[key] for key in ("seen", "below", "observed", "observed_at", "tests")} == {
        "seen": {"cli": "verdes"},
        "below": [],
        "observed": "now",
        "observed_at": "2026-12-24T10:02:00Z",
        "tests": 2,
    }
    assert kept["points"][0]["enters"] == "app.main:main"
    again: Any = second.record["entry_points"]
    assert kept["duration_ms"] == 14_000
    assert (again["observed"], again["tests"], again["duration_ms"]) == ("remembered", 2, 0)
    assert "base" not in first.record


def test_fresh_observes_again_and_a_new_commit_too(project: _Project) -> None:
    project.check()
    project.check(fresh=True)
    assert len(project.asked) == 2

    project.git("commit", "-q", "--allow-empty", "-m", "otro")
    project.check()
    assert len(project.asked) == 3


def test_a_literal_that_names_another_green_runs_only_that_one(project: _Project) -> None:
    project.check([replace(CLI, named_by=("entra con la CLI",))])
    project.check()
    assert project.asked == [("A-1",), ("A-2",)]

    project.check([replace(CLI, enters=EntryTarget("app.main", "otra"))])
    assert project.asked[2:] == [("A-1", "A-2")], "another call is another observation"


def test_a_point_nobody_enters_stops_the_run_and_isn_t_remembered(project: _Project) -> None:
    project.entered = {"A-1": "", "A-2": ""}

    entries = _named(project.check(), ENTRIES_CHECK)

    assert [(p.kind, p.message) for p in entries.problems] == [
        (
            "config",
            "`cli`: ningún test de HEAD entra por él: o `enters` no es lo que llaman los tests, o "
            "falta un test de base que lo recorra",
        )
    ]
    assert entries.warnings[0].startswith(
        "2 verdes nombran `cli` y no entran por él: A-1 (línea 4)"
    )
    assert project.kept == []
    project.check()
    assert len(project.asked) == 2


def test_without_a_green_nor_a_base_a_point_was_never_seen(tmp_path: Path) -> None:
    project = _Project(tmp_path, greens=())

    entries = _named(project.check(), ENTRIES_CHECK)

    assert _messages(entries) == [
        "ningún test de HEAD entra por `cli`: falta un test de base que lo recorra"
    ]
    assert project.asked == []
    assert entries.detail is not None
    assert "Observado" not in entries.detail


def test_greens_that_told_nothing_stop_the_run_with_their_evidence(project: _Project) -> None:
    project.ran = "la aceptación no dejó informe"

    entries = _named(project.check(), ENTRIES_CHECK)

    [message] = _messages(entries)
    assert message.startswith(
        "los tests que nombran un punto de entrada no dijeron nada en HEAD: A-1, A-2. la "
        "aceptación no dejó informe. Lo que dejaron está en "
    )
    assert message.endswith("evidencia/entrada/")
    assert entries.problems[0].kind == "config"
    assert project.kept == []


def test_one_green_that_told_nothing_is_warned_of_and_nothing_is_kept(project: _Project) -> None:
    project.entered = {"A-1": "0:when:cli", "A-2": None}

    entries = _named(project.check(), ENTRIES_CHECK)

    assert entries.problems == ()
    assert entries.warnings == ("nombran un punto de entrada y su test no se pudo observar: A-2",)
    assert project.kept == []


@pytest.mark.parametrize(
    ("ran", "kind", "told"),
    [
        (
            ExternalServiceDownError([ServiceDown("x", "no responde\nmás", external=True)]),
            "environment",
            "no se pudo observar por dónde entran los verdes: no responde",
        ),
        (RunBroken("L0-entorno", "cambió"), "environment", "cambió"),
        (RunBroken("L0-estado", "tocó"), "config", "tocó"),
    ],
)
def test_what_broke_the_observation_is_told_by_who_fixes_it(
    project: _Project, ran: Any, kind: str, told: str
) -> None:
    project.ran = ran

    found = project.check([CLI, API], base=BASE)

    entries = _named(found, ENTRIES_CHECK)
    assert [(p.kind, p.message) for p in entries.problems] == [(kind, told)]
    assert project.tool.observed == [], "the base isn't observed after it"


def test_a_profile_that_can_t_observe_says_so_and_runs_nothing(project: _Project) -> None:
    found = project.check(observes=False)

    entries = _named(found, ENTRIES_CHECK)
    assert entries.problems == ()
    assert entries.warnings == (
        "el perfil python-uv no observa los puntos de entrada: no se comprueba que los tests "
        "entren por ellos",
    )
    assert project.asked == []
    assert list(found.record["entry_points"]) == ["points"]


def test_points_only_outside_the_process_ask_nothing_to_be_observed(project: _Project) -> None:
    found = project.check([REMOTE], observes=False, services=[INSTANCE])

    [warning, literal] = sorted(_named(found, ENTRIES_CHECK).warnings, reverse=True)
    assert "que Lictor no arranca" in warning
    assert "no nombra ningún paso" in literal


def test_what_already_stops_everything_leaves_both_unchecked(project: _Project) -> None:
    found = project.check(base=BASE, needs=("correo",), services=[MAIL], stop="no comprobado: x")

    assert [check.skipped for check in found.checks] == ["no comprobado: x"] * 2
    assert project.asked == project.tool.envs == []


def test_scenarios_that_don_t_load_leave_the_points_unchecked(project: _Project) -> None:
    (project.root / "features" / "f.feature").write_text("Feature: f\n  Scenario: x\n", "utf-8")

    entries = _named(project.check(), ENTRIES_CHECK)

    assert entries.skipped == "no comprobado: los escenarios no cargan"


def test_greens_that_name_no_point_are_observed_only_when_one_wasn_t_seen(tmp_path: Path) -> None:
    project = _Project(tmp_path, greens=("A-1", "A-2", "A-3"))
    project.check()
    assert project.asked == [("A-1", "A-2")], "every point was seen: the rest doesn't run"

    project.entered = {"A-1": "0:when:cli", "A-2": "0:when:cli", "A-3": "0:when:api"}
    unnamed = replace(API, named_by=())
    first = project.check([CLI, unnamed])
    second = project.check([CLI, unnamed])

    entries = _named(first, ENTRIES_CHECK)
    assert (entries.problems, entries.warnings) == ((), ())
    assert entries.detail is not None
    assert entries.detail.endswith(
        "Observado ahora en 3 tests, 21 s (el verde que no nombra ninguno, porque nadie que nombre "
        "`api` entra por él)."
    )
    assert project.asked[1:] == [("A-1", "A-2"), ("A-3",)], "remembered together after it"
    record: Any = second.record["entry_points"]
    assert (record["seen"], record["observed"], record["tests"]) == (
        {"cli": "verdes", "api": "verdes"},
        "remembered",
        3,
    )


def test_a_project_that_names_no_point_yet_adopts_one_its_greens_enter(project: _Project) -> None:
    unnamed = replace(CLI, named_by=())

    entries = _named(project.check([unnamed]), ENTRIES_CHECK)

    assert entries.problems == ()
    project.check([unnamed])
    assert project.asked == [("A-1", "A-2")]


def test_a_point_no_green_at_all_enters_says_its_state_and_judges_only_who_names_it(
    tmp_path: Path,
) -> None:
    project = _Project(tmp_path, greens=("A-1", "A-3"))
    project.entered = {"A-1": "", "A-3": ""}
    project.green_states = "cli:sin_nombre"

    found = project.check()

    entries = _named(found, ENTRIES_CHECK)
    assert _messages(entries) == ["`cli`: `app.main` se cargó y no tiene `main`"]
    assert found.record["entry_points"]["below"] == ["A-1"]
    assert (project.asked, project.kept) == ([("A-1",), ("A-3",)], [])


def test_the_rest_of_the_greens_untold_is_neither_kept_nor_silent(tmp_path: Path) -> None:
    project = _Project(tmp_path, greens=("A-1", "A-3"))
    project.entered = {"A-1": "", "A-3": None}

    [message] = _messages(_named(project.check(), ENTRIES_CHECK))

    assert message.startswith("los tests que no nombran un punto de entrada no dijeron nada")
    assert message.endswith("evidencia/entrada-resto/")
    assert project.kept == []


# --- The base, observed -----------------------------------------------------------------------


def test_the_base_enters_where_no_green_does_and_both_are_remembered(project: _Project) -> None:
    project.tool.enters = {"t": "-1::api,-1::cli"}
    project.tool.states = "cli:envuelta,api:envuelta"

    found = project.check([CLI, API], base=BASE)

    entries = _named(found, ENTRIES_CHECK)
    assert entries.problems == ()
    record: Any = found.record["entry_points"]
    assert (record["seen"], record["tests"]) == ({"cli": "ambos", "api": "base"}, 3)
    [face] = project.tool.observed
    assert face["mode"] == "control"
    assert [Path(root).name for root in face["driver"]] == ["base"]
    assert face["driver"] == [f"{face['root']}/tests/base"]
    assert face["writable"] == [f"{face['root']}/src"]
    assert [point["id"] for point in face["entries"]] == ["cli", "api"]
    assert found.record["base"]["runs"] == 1

    again = project.check([CLI, API], base=BASE)
    assert project.tool.observed == []
    assert len(project.asked) == 1
    assert again.record["base"]["runs"] == 0
    assert len(project.kept) == 2


def test_a_test_of_the_base_that_waits_sees_no_point(project: _Project) -> None:
    project.tool.outcomes = lambda _env: {
        "t": "passed",
        "espera": "skipped:lictor: espera a A-3",
    }
    project.tool.enters = {"t": "-1::cli", "espera": "-1::api"}

    entries = _named(project.check([CLI, API], base=BASE), ENTRIES_CHECK)

    assert _messages(entries) == ["`api`: ningún test importa `web`"]


def test_if_one_point_is_unseen_neither_observation_is_kept(project: _Project) -> None:
    project.tool.enters = {"t": "-1::cli"}

    found = project.check([CLI, API], base=BASE)

    assert _messages(_named(found, ENTRIES_CHECK)) == ["`api`: ningún test importa `web`"]
    assert project.kept == []


def test_a_base_that_told_nothing_when_observed_stops_the_run(project: _Project) -> None:
    project.tool.outcomes = lambda env: None if FACE.variable in env else {"t": "passed"}

    [message] = _messages(_named(project.check([CLI, API], base=BASE), ENTRIES_CHECK))
    assert message.startswith("la base de pruebas no dijo nada al observar por dónde entra")
    assert message.endswith("evidencia/base/entrada/")


# --- The base, without each service -----------------------------------------------------------


def _fails_without(*variables: str) -> Outcomes:
    return lambda env: {
        "t": "passed" if all(name in env for name in variables) else "failure",
        "otro": "passed",
    }


def test_a_base_that_fails_without_each_service_proves_them(project: _Project) -> None:
    project.tool.outcomes = _fails_without(PORT, "URL")

    found = project.check(
        (), base=BASE, needs=("correo", "instancia"), services=[MAIL, INSTANCE], acceptance=()
    )

    [check] = found.checks
    assert (check.name, check.problems, check.warnings) == (BASE_CHECK, (), ())
    assert check.detail == (
        "falla sin `correo` (base::t); falla sin `instancia` (base::t); 2 ejecuciones, 48 s"
    )
    without_mail, without_instance = project.tool.envs
    assert (PORT in without_mail, "URL" in without_mail) == (False, True)
    assert (PORT in without_instance, "URL" in without_instance) == (True, False)
    assert without_mail["LICTOR_DUE"] == "", "as it ran with the other controls"
    record: Any = found.record["base"]
    assert record["pieces"]["correo"] == {
        "outcome": "demostrado",
        "cases": ["base::t"],
        "group": [],
    }
    assert (record["runs"], record["uncovered"]) == (2, [])
    assert list(found.record) == ["base"], "nothing is missing"


def test_what_a_service_proves_is_never_remembered(project: _Project) -> None:
    project.tool.outcomes = _fails_without(PORT)
    for _ in range(2):
        project.check((), base=BASE, needs=("correo",), services=[MAIL])
        assert len(project.tool.envs) == 1
    assert project.kept == []


@pytest.mark.parametrize(
    ("without", "told"),
    [
        ("passed", "la base pasa sin `correo`: ningún test suyo lo usa"),
        ("skipped", "la base se salta sin `correo`: en un run sería un verde vacío"),
    ],
)
def test_a_base_that_doesn_t_need_its_service_stops_the_run(
    project: _Project, without: str, told: str
) -> None:
    project.tool.outcomes = lambda env: {"t": "passed" if PORT in env else without}

    found = project.check((), base=BASE, needs=("correo",), services=[MAIL])

    assert _messages(found.checks[0]) == [told]
    assert found.checks[0].problems[0].kind == "config"


def test_services_that_share_a_variable_are_withdrawn_in_one_run(project: _Project) -> None:
    other = replace(INSTANCE, id="cola")
    project.tool.outcomes = _fails_without("URL")

    found = project.check((), base=BASE, needs=("instancia", "cola"), services=[INSTANCE, other])

    assert len(project.tool.envs) == 1
    assert found.checks[0].warnings == ("`instancia` y `cola`: retirados juntos (comparten `URL`)",)
    pieces: Any = found.record["base"]
    assert pieces["pieces"]["cola"]["group"] == ["instancia", "cola"]


def test_what_can_t_be_withdrawn_or_wasn_t_told_is_only_a_warning(project: _Project) -> None:
    mute = ExternalService("mudo", "listo")
    project.tool.outcomes = lambda env: {"t": "passed"} if PORT in env else None

    found = project.check((), base=BASE, needs=("mudo", "correo"), services=[mute, MAIL])

    assert found.checks[0].problems == ()
    assert found.checks[0].warnings == (
        "`mudo` no se puede retirar: no declara variables",
        "retirado `correo`, la base no dijo nada: no se sabe si lo usa",
    )


def test_what_the_acceptance_needs_and_the_base_doesn_t_is_a_problem_unless_accepted(
    project: _Project,
) -> None:
    found = project.check((), base=BASE, services=[MAIL], acceptance=("correo",))
    assert "la base no necesita `correo`" in _messages(found.checks[0])[0]

    accepting = replace(BASE, uncovered=(Uncovered("correo", "fase 5"),))
    found = project.check((), base=accepting, services=[MAIL], acceptance=("correo",))
    assert found.checks[0].problems == ()
    assert found.checks[0].detail == "sin cubrir `correo`: fase 5; 0 ejecuciones, 0 s"
    assert found.record["base"]["uncovered"] == [{"piece": "correo", "why": "fase 5"}]


def test_another_service_that_goes_silent_meanwhile_says_nothing_of_the_base(
    project: _Project,
) -> None:
    """Withdrawing the mail, the instance stops answering: the machine's (40), not the base's."""
    project.tool.outcomes = _fails_without(PORT)
    project.tool.up = lambda: all(PORT in env for env in project.tool.envs)

    found = project.check((), base=BASE, needs=("correo", "instancia"), services=[MAIL, INSTANCE])

    [problem] = found.checks[0].problems
    assert problem.kind == "environment"
    assert "El control 'base' no se pudo juzgar en HEAD" in problem.message
    assert len(project.tool.envs) == 1, "nothing else is withdrawn after it"


def test_a_base_whose_control_failed_or_never_ran_isn_t_judged(project: _Project) -> None:
    untold = "no comprobado: el control 'base' de la base no pasó en HEAD"
    project.tool.outcomes = lambda _env: {"t": "failure"}
    project.entered = {"A-1": "", "A-2": ""}

    for first in (True, False):
        found = project.check(base=BASE, needs=("correo",), services=[MAIL], first=first)
        assert [check.skipped for check in found.checks] == [untold, untold]
        assert project.tool.envs == []


def test_a_base_where_every_test_waits_proves_nothing_and_excuses_no_point(
    project: _Project,
) -> None:
    project.tool.outcomes = lambda _env: {"t": "skipped:lictor: espera a A-3"}
    project.entered = {"A-1": "", "A-2": ""}

    found = project.check(base=BASE, needs=("correo",), services=[MAIL])

    base = _named(found, BASE_CHECK)
    assert (base.problems, base.warnings) == ((), (NOTHING_PASSED,))
    assert "base" not in found.record
    assert found.record["base_missing"] == "sin_comprobar", "declared, and nothing was proved"
    assert _named(found, ENTRIES_CHECK).problems != ()
    assert project.tool.envs == []


def test_entry_points_without_a_base_are_warned_of(project: _Project) -> None:
    assert _named(project.check(), BASE_CHECK).warnings == (NO_BASE_NOR_SERVICES,)
    with_services = project.check(services=[MAIL])
    assert _named(with_services, BASE_CHECK).warnings == (NO_BASE,)
    assert "base" not in with_services.record
    assert with_services.record["base_missing"] == "sin_declarar"
