"""A fresh driver's steps enter through the entry point they name (0.39.0, ADR-0029): what the red
check observes, what it rejects, and what it leaves for the run's end. Against the doubles of
`test_check_red`: each run's report is real JUnit, picked by what the run was told."""

import html
import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from lictor.application.interface_check import RunBroken
from lictor.application.usecases.check_red import CheckRed, CheckRedRequest
from lictor.application.verification_env import ServiceHosting
from lictor.domain.driver_measures import ENTRY_RUN
from lictor.domain.entry_points import EntryPoint, EntryTarget, ScenarioStep
from lictor.domain.external_service import Unanswered
from lictor.domain.interface_proof import InterfaceImpostor
from lictor.domain.model import CommandOutput
from tests.environments import APP, OutsideApp
from tests.unit.test_check_red import (
    _GIVEN_SHOWN,
    _case_xml,
    _events,
    _impostor_check,
    _ImpostorRunner,
    _rejection,
    _suite,
)

CLI = EntryPoint(
    "cli", "cli", EntryTarget("typer.testing", "CliRunner.invoke"), (), ("con la CLI",), ""
)
REMOTE = EntryPoint("instalacion", "http", None, ("instancia",), ("en la instalación",), "")
FACE = InterfaceImpostor(
    "LICTOR_IMPOSTOR", "control", ("mas", "menos"), "LICTOR_GHERKIN", entries=True
)
STEPS = {
    "IVA-001": (
        ScenarioStep(0, "given", 3, "la espera es de 10 minutos"),
        ScenarioStep(1, "when", 4, "calcula el IVA con la CLI"),
        ScenarioStep(2, "then", 5, "con la CLI se ve 21"),
    ),
    "IVA-002": (
        ScenarioStep(0, "given", 8, "la espera es de 10 minutos"),
        ScenarioStep(1, "when", 9, "calcula el IVA con la CLI"),
        ScenarioStep(2, "then", 10, "se ve en la instalación"),
    ),
}
ENTERS, BELOW = "1:when:cli", ""
STUB, NONE, TRUE = "raise NotImplementedError", "return None", "return True"


def _seen(
    name: str, entered: str, *, last: int = 2, trace: str = "1:aa:x1", altered: str = "0"
) -> str:
    """A test that fails in its Then, as the control that observes the entry points reports it,
    with one value in its Given, whose calls are `trace`."""
    props = {
        "lictor.interface.trace": trace,
        "lictor.interface.entered": entered,
        "lictor.interface.last_step": str(last),
        "lictor.interface.entries": "cli:envuelta",
        "lictor.gherkin.given.values": "1",
        "lictor.gherkin.given.alterable": "0",
        "lictor.gherkin.given.shown": _GIVEN_SHOWN,
        "lictor.gherkin.given.altered": altered,
        "lictor.failure": "assertion",
        "lictor.step": "then",
        "lictor.frame": "tests/acceptance/test_iva.py",
    }
    body = "".join(f'<property name="{k}" value="{html.escape(v)}"/>' for k, v in props.items())
    fails = '<failure message="m"/>'
    return f'<testcase name="{name}"><properties>{body}</properties>{fails}</testcase>'


def _reports(first: str = ENTERS, second: str = ENTERS, **more: str) -> dict[str, tuple[str, int]]:
    """Both tests caught by a constant in a Then. IVA-001's Given reaches no call."""
    red = _suite(*(_case_xml(f"test_iva_00{n}", "not_implemented") for n in (1, 2)))
    caught = _suite(*(_case_xml(f"test_iva_00{n}", "assertion") for n in (1, 2)))
    given = _suite(_seen("test_iva_001", first), _seen("test_iva_002", second, trace="1:bb:y1"))
    change = _suite(
        _seen("test_iva_001", first, altered="1"),
        _seen("test_iva_002", second, trace="1:bb:y2", altered="1"),
    )
    whole = {STUB: red, NONE: caught, TRUE: caught, "dado-control": given, "dado-mas-0": change}
    return {
        key: (report, 1 if "<failure" in report else 0) for key, report in {**whole, **more}.items()
    }


class _Runner(_ImpostorRunner):
    """The runs by what the impostors are told: `dado-control`, `dado-<mode>-<n>`, or else by the
    interface's mode (`interfaz-<mode>`). `faces` keeps what each run told the interface's, and
    `over` the code it ran over, by the run's folder."""

    def __init__(self, reports: dict[str, tuple[str, int]]) -> None:
        super().__init__(reports)
        self.faces: dict[str, dict[str, Any]] = {}
        self.over: dict[str, str] = {}

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandOutput:
        told = json.loads((env or {}).get("LICTOR_GHERKIN") or "{}")
        if told.get("given"):
            target = told.get("given_target")
            key = "dado-control" if target is None else f"dado-{told['mode']}-{target}"
            self.reports = {**self.reports, "interfaz-control": self.reports[key]}
        elif "interfaz-first" in self.reports:
            self.reports = {**self.reports, "interfaz-control": self.reports["interfaz-first"]}
        ran = super().run(cmd, cwd, timeout_s, env)
        where = self.paths[-1].parent.name
        self.over[where] = self.sources[-1]
        if "LICTOR_IMPOSTOR" in (env or {}):
            self.faces[where] = self.told[-1]
        return ran


def _check(
    tmp_path: Path,
    reports: dict[str, tuple[str, int]],
    classes: Mapping[str, str] | None = None,
    **overrides: Any,
) -> tuple[CheckRed, CheckRedRequest, MagicMock, MagicMock, _Runner]:
    fields: dict[str, Any] = {
        "interface_impostor": FACE,
        "targets_variable": "LICTOR_TARGETS",
        "entry_points": (CLI, REMOTE),
        **overrides,
    }
    use_case, request, event_log, spec_source, _ = _impostor_check(tmp_path, reports, **fields)
    runner = _Runner(reports)
    use_case.environment.runner = runner
    spec_source.steps.return_value = STEPS
    if classes is not None:
        assert isinstance(use_case.history, MagicMock)
        use_case.history.classify.side_effect = lambda current: dict(classes)
    return use_case, request, event_log, spec_source, runner


def _runs(runner: _Runner) -> list[str]:
    return [path.parent.name for path in runner.paths]


def test_a_driver_whose_steps_enter_is_sealed_with_what_each_one_showed(tmp_path: Path) -> None:
    use_case, request, event_log, spec_source, _ = _check(tmp_path, _reports(second="1:when:cli"))

    result = use_case.execute(request)

    assert result.ok is True
    assert result.entries_untold == {}
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    told = {key: sealed.data[key] for key in ("entered", "below", "unobserved", "outside")}
    assert told == {
        "entered": {"IVA-001": ["cli"], "IVA-002": ["cli"]},
        "below": [],
        "unobserved": [],
        "outside": ["IVA-002"],
    }
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    entry = measured.data["entry"]
    assert {sid: entry[sid]["outcome"] for sid in entry} == {
        "IVA-001": "entra_antes",
        "IVA-002": "entra",
    }
    phases = measured.data["phases"]
    assert (phases["entry"]["runs"], phases["gherkin"]["runs"]) == (1, 2)
    spec_source.steps.assert_called_once_with(tmp_path / "features")


def test_the_observation_goes_before_the_stubs_and_is_the_given_values_control(
    tmp_path: Path,
) -> None:
    """D-3: with the stubs accepted it costs nothing, and what the Given values reach is said the
    same from its control as from one of their own."""
    own, request, own_log, _, own_runner = _check(tmp_path / "a", _reports(), entry_points=())
    assert own.execute(replace(request, project_root=tmp_path / "a")).ok is True
    use_case, request, event_log, _, runner = _check(tmp_path / "b", _reports())
    assert use_case.execute(replace(request, project_root=tmp_path / "b")).ok is True

    assert _runs(own_runner)[1:] == [
        "impostor-1",
        "impostor-1-solos",
        "impostor-2",
        "stubs-dado-control",
        "stubs-dado-control-bis",
        "stubs-dado-mas-0",
    ]
    assert _runs(runner)[1:] == [
        "entrada-control",
        "impostor-1",
        "impostor-1-solos",
        "impostor-2",
        "stubs-dado-control-bis",
        "stubs-dado-mas-0",
    ]
    [before], [after] = (_events(log, "lictor.driver.measured.v1") for log in (own_log, event_log))
    assert after.data["given"] == before.data["given"]
    assert before.data["given"]["IVA-001"]["unused"]
    assert runner.targets[1] == ["IVA-001", "IVA-002"], "only the tests it judges"
    told = [t.get("entries") for t in runner.told]
    entry = [{"id": "cli", "module": "typer.testing", "name": "CliRunner.invoke"}]
    assert told == [entry, None, None], "only the run that observes, never one that changes"


def test_the_observation_runs_over_what_the_given_values_control_did(tmp_path: Path) -> None:
    """The stubs at the first constant, and wrapped (no line of theirs left out): on any other
    code it couldn't be that control."""
    own, request, _, _, own_runner = _check(tmp_path / "a", _reports(), entry_points=())
    assert own.execute(replace(request, project_root=tmp_path / "a")).ok is True
    use_case, request, _, _, runner = _check(tmp_path / "b", _reports())
    assert use_case.execute(replace(request, project_root=tmp_path / "b")).ok is True

    before, after = own_runner.faces["stubs-dado-control"], runner.faces["entrada-control"]
    assert runner.over["entrada-control"] == own_runner.over["stubs-dado-control"]
    assert NONE in runner.over["entrada-control"]
    assert not any(before["stubs"].values())
    assert not any(after["stubs"].values())
    assert (after["mode"], after["trace"]) == (before["mode"], before["trace"])


def test_without_entry_points_nothing_of_them_is_run_told_or_recorded(tmp_path: Path) -> None:
    for number, change in enumerate(
        (
            {"entry_points": ()},
            {"entry_points": (), "interface_impostor": replace(FACE, entries=False)},
            {"entry_points": (), "interface_impostor": None},
        )
    ):
        use_case, request, event_log, spec_source, runner = _check(
            tmp_path / str(number), _reports(), **change
        )

        assert use_case.execute(request).ok is True

        assert "entrada-control" not in _runs(runner)
        assert all("entries" not in told for told in runner.told)
        spec_source.steps.assert_not_called()
        for call in event_log.append.call_args_list:
            data = call.args[0].data
            assert not {"entry", "entered", "below", "unobserved", "outside"} & data.keys()
            assert "entry" not in data["phases"]


@pytest.mark.parametrize(
    ("change", "found"),
    [
        ({"entry_points": (REMOTE,)}, {"IVA-001": "sin_nombrar", "IVA-002": "fuera"}),
        (
            {"interface_impostor": replace(FACE, entries=False)},
            {"IVA-001": "sin_medir", "IVA-002": "sin_medir"},
        ),
        ({"interface_impostor": None}, {"IVA-001": "sin_medir", "IVA-002": "sin_medir"}),
    ],
    ids=["all outside", "a profile that can't observe", "no impostor"],
)
@pytest.mark.parametrize("fresh", [True, False], ids=["fresh", "sealed"])
def test_with_nothing_to_observe_only_the_points_outside_are_told(
    tmp_path: Path, change: dict[str, Any], found: dict[str, str], fresh: bool
) -> None:
    """The project where no green proves what it names is the one that has to say it."""
    sealed = {} if fresh else {"driver_fresh": False, "driver_attempts": 0, "tree": None}
    use_case, request, event_log, _, runner = _check(tmp_path, _reports(), **change, **sealed)

    result = use_case.execute(request)

    assert result.ok is True
    assert result.entries_untold == {}, "nothing will observe them at the run's end"
    assert "entrada-control" not in _runs(runner)
    assert all("entries" not in told for told in runner.told)
    [told] = _events(event_log, f"lictor.driver.{'sealed' if fresh else 'checked'}.v1")
    assert {key: told.data[key] for key in ("entered", "below", "unobserved", "outside")} == {
        "entered": {"IVA-001": [], "IVA-002": []},
        "below": [],
        "unobserved": [],
        "outside": ["IVA-002"],
    }
    if fresh:
        [measured] = _events(event_log, "lictor.driver.measured.v1")
        entry = measured.data["entry"]
        assert {sid: entry[sid]["outcome"] for sid in entry} == found
        weighed = None if request.interface_impostor is None else ["IVA-001", "IVA-002"]
        given = measured.data["given"]
        assert (given and list(given)) == weighed, "from a control of its own, as before"


def test_a_test_beneath_its_point_that_no_constant_moves_hears_both_in_one_rejection(
    tmp_path: Path,
) -> None:
    passes = _suite(_case_xml("test_iva_001"), _case_xml("test_iva_002", "assertion"))
    use_case, request, event_log, spec_source, _ = _check(
        tmp_path,
        _reports(
            first=BELOW,
            **{NONE: passes, TRUE: passes, "interfaz-mas": passes, "interfaz-menos": passes},
        ),
    )

    result = use_case.execute(request)

    assert result.ok is False
    assert result.rejection is not None
    assert result.rejection.tests == (("IVA-001", "entry_point"),)
    assert result.rejection.accepted == ("IVA-002",)
    error = result.last_error or ""
    assert "- IVA-001: su test no entra por el punto de entrada que nombra su escenario." in error
    assert "«Cuando calcula el IVA con la CLI» (línea 4) nombra el punto de entrada `cli`" in error
    assert "«Entonces con la CLI se ve 21» (línea 5)" in error
    assert "  Además: su test no comprueba lo que devuelven los stubs." in error
    assert _rejection(event_log).data["scenarios"]["IVA-001"] == {
        "verdict": "to_fix",
        "kind": "entry_point",
    }
    spec_source.write_seal.assert_not_called()


@pytest.mark.parametrize("passing", [True, False], ids=["passes", "fails"])
def test_a_reopened_test_is_observed_and_rejected_as_a_new_one(
    tmp_path: Path, passing: bool
) -> None:
    """One that passes with a fresh driver was a person's to decide; one that goes in beneath its
    point is to be written again first, so nobody is asked about it."""
    red = _suite(
        _case_xml("test_iva_001", "not_implemented"),
        _case_xml("test_iva_002", "" if passing else "not_implemented"),
    )
    use_case, request, _, spec_source, _ = _check(
        tmp_path,
        _reports(second=BELOW, **{STUB: red}),
        classes={"IVA-001": "new", "IVA-002": "reopened"},
    )

    result = use_case.execute(request)

    assert result.rejection is not None
    assert result.rejection.tests == (("IVA-002", "entry_point"),)
    assert "Tests que Lictor no puede probar" not in (result.last_error or "")
    spec_source.write_seal.assert_not_called()


def test_a_reopened_test_that_enters_is_still_a_person_s_to_decide(tmp_path: Path) -> None:
    red = _suite(_case_xml("test_iva_001", "not_implemented"), _case_xml("test_iva_002"))
    use_case, request, _, _, _ = _check(
        tmp_path, _reports(**{STUB: red}), classes={"IVA-001": "new", "IVA-002": "reopened"}
    )

    result = use_case.execute(request)

    assert result.ok is True
    assert result.to_assert == ("IVA-002",)


def _iface(name: str, entered: str, *, fails: bool, calls: int = 1) -> str:
    props = {
        "lictor.interface.calls": str(calls),
        "lictor.interface.calls.then": str(calls),
        "lictor.interface.altered": str(calls),
        "lictor.interface.altered.then": str(calls),
        "lictor.interface.entered": entered,
        "lictor.interface.last_step": "2",
    }
    if fails:
        props |= {
            "lictor.failure": "assertion",
            "lictor.step": "then",
            "lictor.frame": "tests/acceptance/test_iva.py",
        }
    body = "".join(f'<property name="{k}" value="{v}"/>' for k, v in props.items())
    failure = '<failure message="m"/>' if fails else ""
    return f'<testcase name="{name}"><properties>{body}</properties>{failure}</testcase>'


def _passing_reports(entered: str, calls: int = 1) -> dict[str, tuple[str, int]]:
    """IVA-002 passes with a fresh driver, and the interface proves it if it calls it."""
    red = _suite(_case_xml("test_iva_001", "not_implemented"), _case_xml("test_iva_002"))
    first = _case_xml("test_iva_001", "assertion")
    caught = _suite(first, _iface("test_iva_002", entered, fails=calls > 0, calls=calls))
    control = _suite(first, _iface("test_iva_002", entered, fails=False, calls=calls))
    return _reports(
        second=entered,
        **{
            STUB: red,
            "interfaz-first": control,
            "interfaz-mas": caught,
            "interfaz-menos": caught,
        },
    )


def test_a_new_test_that_passes_beneath_its_point_is_rejected_though_proved(
    tmp_path: Path,
) -> None:
    use_case, request, _, spec_source, _ = _check(tmp_path, _passing_reports(BELOW))

    result = use_case.execute(request)

    assert result.rejection is not None
    assert result.rejection.tests == (("IVA-002", "entry_point"),)
    spec_source.write_seal.assert_not_called()


CONNECTED = [["when", "connect", "127.0.0.1:41233"]]


def _outside_reports(entered: str, left: object = CONNECTED) -> dict[str, tuple[str, int]]:
    """IVA-002 passes with a fresh driver, calls no code and connects from its When."""
    reports = _passing_reports(entered, calls=0)
    opened = f'<property name="lictor.interface.left" value="{html.escape(json.dumps(left))}"/>'
    first, name, rest = reports["interfaz-first"][0].partition('name="test_iva_002"><properties>')
    return {**reports, "interfaz-first": (first + name + opened + rest, 1)}


def test_one_beneath_its_point_that_also_connects_is_written_again_and_nobody_is_asked(
    tmp_path: Path,
) -> None:
    """P4b: the entry point goes before what the test opened. «Don't change it» beside «call it»
    would leave the agent with two orders."""
    use_case, request, event_log, spec_source, _ = _check(tmp_path, _outside_reports(BELOW))

    result = use_case.execute(request)

    assert result.rejection is not None
    assert result.rejection.tests == (("IVA-002", "entry_point"),)
    assert result.to_assert == ()
    error = result.last_error or ""
    assert "nombra el punto de entrada `cli`" in error
    assert "no lo cambies" not in error
    kept = "".join(p.read_text(encoding="utf-8") for p in tmp_path.rglob("error.txt"))
    assert "nombra el punto de entrada `cli`" in kept
    assert "no lo cambies" not in kept
    assert "Lictor no pudo comprobar" not in kept
    assert list(tmp_path.rglob("to_assert.txt")) == []
    assert _rejection(event_log).data["scenarios"]["IVA-002"]["kind"] == "entry_point"
    spec_source.write_seal.assert_not_called()


@pytest.mark.parametrize("points", [(CLI, REMOTE), (REMOTE,)], ids=["observed", "all outside"])
def test_one_that_connects_and_names_a_point_outside_goes_to_a_person_naming_it(
    tmp_path: Path, points: tuple[EntryPoint, ...]
) -> None:
    """P4b: the point comes from the declaration, so it is said with nothing to observe too."""
    use_case, request, event_log, spec_source, _ = _check(
        tmp_path, _outside_reports(BELOW), entry_points=points
    )
    outside = ScenarioStep(1, "when", 9, "pide el IVA en la instalación")
    spec_source.steps.return_value = {**STEPS, "IVA-002": (outside,)}

    result = use_case.execute(request)

    assert result.to_assert == ("IVA-002",)
    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    kind = sealed.data["scenarios"]["IVA-002"]["kind"]
    assert kind == "interface_final:fuera_del_proceso"
    [told] = tmp_path.rglob("to_assert.txt")
    assert (
        "Su escenario nombra `instalacion`, que corre fuera del proceso. Lo que sí vio:"
    ) in told.read_text(encoding="utf-8")


def test_one_that_opens_nothing_and_names_a_point_outside_hears_how_to_enter(
    tmp_path: Path,
) -> None:
    use_case, request, _, spec_source, _ = _check(tmp_path, _outside_reports(BELOW, []))
    outside = ScenarioStep(1, "when", 9, "pide el IVA en la instalación")
    spec_source.steps.return_value = {**STEPS, "IVA-002": (outside,)}

    result = use_case.execute(request)

    assert result.rejection is not None
    assert result.rejection.tests == (("IVA-002", "interface_fixable"),)
    assert "su escenario nombra `instalacion`, que corre fuera del proceso, y desde" in (
        result.last_error or ""
    )


def test_a_new_test_that_passes_and_enters_is_judged_by_the_interface(tmp_path: Path) -> None:
    use_case, request, event_log, _, runner = _check(tmp_path, _passing_reports(ENTERS))

    assert use_case.execute(request).ok is True

    [sealed] = _events(event_log, "lictor.driver.sealed.v1")
    assert sealed.data["already_met"] == ["IVA-002"]
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    assert list(measured.data["entry"]) == ["IVA-001", "IVA-002"]
    assert list(measured.data["given"]) == ["IVA-001"], "the Given values weigh the pending alone"
    told = {run: "entries" in face for run, face in runner.faces.items() if "interfaz" in run}
    assert told == {"interfaz-control": True, "interfaz-mas": False, "interfaz-menos": False}


def test_a_profile_that_can_t_observe_tells_the_interface_s_control_no_entry(
    tmp_path: Path,
) -> None:
    face = replace(FACE, entries=False)
    use_case, request, _, _, runner = _check(
        tmp_path, _passing_reports(ENTERS), interface_impostor=face
    )

    assert use_case.execute(request).ok is True

    assert "interfaz-control" in runner.faces
    assert all("entries" not in told for told in runner.told)


def test_one_that_enters_where_the_trace_saw_no_call_goes_to_a_person(tmp_path: Path) -> None:
    """M7: before 0.39.0 it was the agent's to fix, which couldn't show more."""
    use_case, request, _, spec_source, _ = _check(tmp_path, _passing_reports(ENTERS, calls=0))

    result = use_case.execute(request)

    assert result.to_assert == ("IVA-002",)
    assert spec_source.write_seal.call_args.kwargs["unproved"] == {
        "IVA-002": "interface_final:a_traves"
    }


def test_a_step_the_red_didn_t_reach_rejects_nothing_and_waits_for_the_run_s_end(
    tmp_path: Path,
) -> None:
    """The When began and entered; the Then never began. A test the observation has no case of is
    not observed: never beneath."""
    given = _suite(_seen("test_iva_001", ENTERS, last=1))
    use_case, request, event_log, _, _ = _check(tmp_path, _reports(**{"dado-control": given}))

    result = use_case.execute(request)

    assert result.ok is True
    assert result.entries_untold == {"IVA-001": [2], "IVA-002": [1]}
    [measured] = _events(event_log, "lictor.driver.measured.v1")
    outcomes = {sid: found["outcome"] for sid, found in measured.data["entry"].items()}
    assert outcomes == {"IVA-001": "sin_observar", "IVA-002": "sin_medir"}


def test_an_observation_that_told_nothing_rejects_the_driver_saying_why(tmp_path: Path) -> None:
    reports = {**_reports(), "dado-control": ("", 2)}
    use_case, request, event_log, spec_source, runner = _check(tmp_path, reports)

    result = use_case.execute(request)

    assert result.failed_at == "impostor"
    assert "La observación de los puntos de entrada no dio resultado" in (result.last_error or "")
    assert _runs(runner)[-1] == "entrada-control", "nothing runs after it"
    assert "entry" not in _events(event_log, "lictor.driver.measured.v1")[0].data
    spec_source.write_seal.assert_not_called()


def test_an_observation_that_changed_the_environment_rejects_as_any_run(tmp_path: Path) -> None:
    use_case, request, _, _, _ = _check(tmp_path, _reports())
    use_case.interface = MagicMock(wraps=use_case.interface, crowded=[], batch_facts=[])
    use_case.interface.service_uses = []
    use_case.interface.observing_run.side_effect = None
    use_case.interface.observing_run.return_value = RunBroken("L0-entorno", "cambió el entorno")

    result = use_case.execute(request)

    assert result.failed_at == "L0-entorno"
    assert "cambió el entorno" in (result.last_error or "")


def test_a_sealed_driver_is_not_judged_again_and_its_steps_wait_for_the_run_s_end(
    tmp_path: Path,
) -> None:
    """Its collateral inherits: nothing observes it, now or later."""
    red = _suite(_case_xml("test_iva_001", "not_implemented"), _case_xml("test_iva_002"))
    use_case, request, event_log, _, runner = _check(
        tmp_path, _reports(**{STUB: red}), driver_fresh=False, driver_attempts=0, tree=None
    )

    result = use_case.execute(request)

    assert _runs(runner) == ["000-red"] or len(runner.paths) == 1
    assert result.entries_untold == {"IVA-001": [1, 2]}
    [checked] = _events(event_log, "lictor.driver.checked.v1")
    assert checked.data["entered"] == {"IVA-001": []}
    assert checked.data["unobserved"] == ["IVA-001"]
    assert checked.data["below"] == []


@pytest.mark.parametrize("falls", [False, True])
def test_a_service_from_outside_silent_in_the_observation_pauses_and_rejects_nothing(
    tmp_path: Path, falls: bool
) -> None:
    """It isn't an observation without a result, which rejects as `impostor` (ADR-0031)."""
    use_case, request, event_log, spec_source, runner = _check(
        tmp_path, _reports(), acceptance_needs=("app",), tree="driver-tree"
    )
    environment = use_case.environment
    environment.spec = replace(environment.spec, services=ServiceHosting((APP,)))
    app = OutsideApp(runner, lambda _cmd: falls and _runs(runner)[-1] == ENTRY_RUN)
    environment.runner = app
    real = use_case.interface.observing_run

    def observing(*args: Any) -> Any:
        app.up = falls  # without a fall of its own, it went down before the observation
        return real(*args)

    with patch.object(use_case.interface, "observing_run", observing):
        result = use_case.execute(request)

    assert (result.ok, result.failed_at) == (False, "external_service")
    assert result.external_pause is not None
    # The red's first run heard it, so it is remembered whichever session finds it silent.
    assert result.external_pause.remember == Unanswered("app", "driver-tree")
    assert (_runs(runner)[-1] == ENTRY_RUN) is falls
    assert _events(event_log, "lictor.driver.rejected.v1") == []
    spec_source.write_seal.assert_not_called()
