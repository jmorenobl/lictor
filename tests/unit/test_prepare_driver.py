from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, call

import pytest

from lictor.application.ports import Clock, EventLog, Executor, Vcs
from lictor.application.repair_start import REPAIR_COMMIT_MESSAGE
from lictor.application.skill import LICTOR_SKILLS
from lictor.application.usecases.prepare_driver import (
    PrepareDriver,
    PrepareDriverRequest,
    PrepareDriverResult,
    _discarded_paths,
)
from lictor.domain.controls import AgentFix
from lictor.domain.declared_conflict import conflict_record, read_declaration
from lictor.domain.driver_rejections import DriverRejection
from lictor.domain.driver_repair import (
    FROM_HEAD,
    GONE,
    IDS_MAX_CHARS,
    JUDGED,
    TAMPERED,
    UNCHANGED,
    RepairBase,
)
from lictor.domain.driver_verdict import RED_RULE, RESPECIFIED
from lictor.domain.errors import CandidateError
from lictor.domain.generated import Generated
from lictor.domain.hints import ScopedHint, precedence_block
from lictor.domain.model import (
    DELETED_MODE,
    AgentResult,
    AgentStatus,
    AgentTask,
    Candidate,
    Event,
    Health,
    PermissionDenial,
    Tokens,
    TreeChange,
)
from lictor.domain.prompt_lists import PendingScenario
from lictor.domain.rules import STATE_CHANGED_OUTSIDE_COPY
from lictor.domain.services import ExternalService, Service


def _changed(path: str) -> TreeChange:
    return TreeChange(path, "100644", "100644")


def _driver_request(tmp_path: Path) -> PrepareDriverRequest:
    return PrepareDriverRequest(
        project_root=tmp_path,
        run_id="R",
        model="m",
        allowed_tools=[],
        max_turns=1,
        timeout_s=1,
        paths_writable=["src/"],
        paths_driver=["tests/acceptance/"],
        paths_protected=[],
        driver_hints="",
        hints="",
        green_ids=[],
        driver_attempts=0,
    )


def test_prepare_driver_executes_task_and_emits_event(tmp_path: Path) -> None:
    # Setup files
    features_dir = tmp_path / "features"
    features_dir.mkdir()
    (features_dir / "test.feature").write_text("Feature: Test\n", encoding="utf-8")

    vcs = MagicMock(spec=Vcs)
    vcs.changes.return_value = [_changed("tests/acceptance/test_foo.py"), _changed("src/foo.py")]

    executor = MagicMock(spec=Executor)
    agent_result = AgentResult(
        status="ok",
        turns=3,
        duration_ms=1200,
        tokens=Tokens(input=100, output=50),
        cost_usd=0.01,
    )
    executor.run.return_value = agent_result
    executor.health.return_value = Health(ok=True, cli_version="1.0", auth_status="ok")

    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-10-30T14:30:00Z"

    use_case = PrepareDriver(
        vcs=vcs,
        executor=executor,
        event_log=event_log,
        clock=clock,
    )

    req = PrepareDriverRequest(
        project_root=tmp_path,
        run_id="20261030-143000-abcd",
        model="claude-3-7-sonnet",
        allowed_tools=["Bash(*)"],
        max_turns=40,
        timeout_s=600,
        paths_writable=["src/"],
        paths_driver=["tests/acceptance/"],
        paths_protected=["features/", "tests/acceptance/"],
        driver_hints="Usa el perfil asignado.",
        hints="Python 3.12",
        green_ids=[],
        driver_attempts=0,
        effort="max",
    )

    result = use_case.execute(req)

    executor.run.assert_called_once()
    task = executor.run.call_args[0][0]
    assert task.role == "driver"
    assert (task.model, task.effort) == ("claude-3-7-sonnet", "max")
    assert "Feature: Test" in task.prompt
    assert task.prompt_sha.startswith("sha256:")

    assert result.driver_attempts == 1
    assert result.agent_result.status == "ok"

    assert event_log.append.call_count == 2
    event = event_log.append.call_args[0][0]
    assert isinstance(event, Event)
    assert event.type == "lictor.agent.finished.v1"
    assert event.data["role"] == "driver"
    assert event.data["status"] == "ok"


def test_prepare_driver_reverts_unauthorized_paths(tmp_path: Path) -> None:
    features_dir = tmp_path / "features"
    features_dir.mkdir()
    (features_dir / "test.feature").write_text("Feature: Test\n", encoding="utf-8")

    vcs = MagicMock(spec=Vcs)
    # Status includes unauthorized file modified by agent
    vcs.changes.return_value = [
        _changed("tests/acceptance/test_foo.py"),
        _changed("pyproject.toml"),
    ]

    executor = MagicMock(spec=Executor)
    executor.run.return_value = AgentResult(status="ok")

    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-10-30T14:30:00Z"

    use_case = PrepareDriver(
        vcs=vcs,
        executor=executor,
        event_log=event_log,
        clock=clock,
    )

    req = PrepareDriverRequest(
        project_root=tmp_path,
        run_id="20261030-143000-abcd",
        model="claude-3-7-sonnet",
        allowed_tools=[],
        max_turns=40,
        timeout_s=600,
        paths_writable=["src/"],
        paths_driver=["tests/acceptance/"],
        paths_protected=["features/", "tests/acceptance/"],
        driver_hints="",
        hints="",
        green_ids=[],
        driver_attempts=1,
        last_error="Error anterior",
    )

    result = use_case.execute(req)

    workspace = executor.run.call_args.args[0].cwd
    assert vcs.capture.call_args_list == [
        call(workspace, skip=[]),
        call(workspace, skip=["pyproject.toml"]),
    ]
    assert result.reverted_files == ("pyproject.toml",)
    assert event_log.append.call_args_list[1].args[0].data["reverted_files"] == ["pyproject.toml"]


def test_prepare_driver_does_not_increment_attempts_on_rate_limit(tmp_path: Path) -> None:
    features_dir = tmp_path / "features"
    features_dir.mkdir()
    (features_dir / "test.feature").write_text("Feature: Test\n", encoding="utf-8")

    vcs = MagicMock(spec=Vcs)
    vcs.changes.return_value = []

    executor = MagicMock(spec=Executor)
    executor.run.return_value = AgentResult(status="rate_limited")

    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-10-30T14:30:00Z"

    use_case = PrepareDriver(
        vcs=vcs,
        executor=executor,
        event_log=event_log,
        clock=clock,
    )

    req = PrepareDriverRequest(
        project_root=tmp_path,
        run_id="run1",
        model="fake",
        allowed_tools=[],
        max_turns=1,
        timeout_s=1,
        paths_writable=["src/"],
        paths_driver=["tests/acceptance/"],
        paths_protected=[],
        driver_hints="",
        hints="",
        green_ids=[],
        driver_attempts=0,
    )

    result = use_case.execute(req)
    # Rate limit should NOT burn an attempt!
    assert result.driver_attempts == 0
    assert result.agent_result.status == "rate_limited"


def test_prepare_driver_handles_curly_braces_in_hints_and_templates(tmp_path: Path) -> None:
    features_dir = tmp_path / "features"
    features_dir.mkdir()
    (features_dir / "test.feature").write_text("Feature: Test\n", encoding="utf-8")

    vcs = MagicMock(spec=Vcs)
    vcs.changes.return_value = []

    executor = MagicMock(spec=Executor)
    executor.run.return_value = AgentResult(status="ok")

    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-10-30T14:30:00Z"

    use_case = PrepareDriver(
        vcs=vcs,
        executor=executor,
        event_log=event_log,
        clock=clock,
    )

    req = PrepareDriverRequest(
        project_root=tmp_path,
        run_id="run1",
        model="fake",
        allowed_tools=[],
        max_turns=1,
        timeout_s=1,
        paths_writable=["src/"],
        paths_driver=["tests/acceptance/"],
        paths_protected=[],
        driver_hints="JSON snippet: {'key': 'val'}",
        hints="Regex pattern: {foo}",
        green_ids=[],
        driver_attempts=0,
        last_error="Crash in dict {'a': 1}",
        prompt_template=(
            "{repo} {features} {driver_paths} {writable} {protected_sin_driver} "
            "{green_ids} {driver_hints} {hints} {bloque_de_reparacion} literal {'x': 1}"
        ),
    )

    result = use_case.execute(req)
    assert result.agent_result.status == "ok"


def _execute_driver(
    tmp_path: Path,
    agent: AgentResult,
    agent_failures: int = 0,
    moved: tuple[str, ...] = (),
    **overrides: Any,
) -> tuple[PrepareDriverResult, MagicMock, MagicMock]:
    vcs = MagicMock(spec=Vcs)
    vcs.changes.return_value = []
    vcs.restore.return_value = list(moved)
    executor = MagicMock(spec=Executor)
    executor.run.return_value = agent
    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-10-30T14:30:00Z"
    use_case = PrepareDriver(vcs=vcs, executor=executor, event_log=event_log, clock=clock)
    request = PrepareDriverRequest(
        project_root=tmp_path,
        run_id="run1",
        model="fake",
        allowed_tools=[],
        max_turns=1,
        timeout_s=1,
        paths_writable=["src/"],
        paths_driver=["tests/acceptance/"],
        paths_protected=[],
        driver_hints="",
        hints="",
        green_ids=[],
        driver_attempts=1,
        agent_failures=agent_failures,
    )
    return use_case.execute(replace(request, **overrides)), executor, event_log


@pytest.mark.parametrize(
    ("status", "failures", "expected"),
    [
        ("ok", 1, ("ok", 2, 0)),
        ("error", 0, ("error", 1, 1)),
        ("max_turns", 0, ("error", 2, 0)),
        ("timeout", 1, ("error", 2, 0)),
        ("error", 1, ("unavailable", 1, 2)),
        ("auth", 0, ("unavailable", 1, 0)),
        ("rate_limited", 0, ("rate_limited", 1, 0)),
    ],
)
def test_prepare_driver_signal(
    tmp_path: Path, status: AgentStatus, failures: int, expected: tuple[str, int, int]
) -> None:
    result, _, _ = _execute_driver(tmp_path, AgentResult(status=status), failures)

    assert (result.agent_signal, result.driver_attempts, result.agent_failures) == expected


@pytest.mark.parametrize(
    ("text", "signal", "kind"),
    [
        ('{"scenarios": ["RIT-003", "CON-006"]}', "spec_conflict", "scenarios"),
        ('{"rules": ["a", "b"]}', "spec_conflict", "rules"),
        ('{"driver": ["tests/acceptance/test_rit.py"]}', "spec_conflict", "driver"),
        # N1: no pending scenario named, and N2: nothing declared, never stop the driver.
        ('{"scenarios": ["CON-006"]}', "ok", "no_id"),
        ('{"scenarios": [], "rules": []}', "ok", "empty"),
        ("ninguno que declarar", "ok", "unformed"),
    ],
)
def test_the_driver_stops_only_for_a_conflict_lictor_can_check(
    tmp_path: Path, text: str, signal: str, kind: str
) -> None:
    agent = AgentResult(status="ok", conflict=read_declaration(text))

    result, _, event_log = _execute_driver(
        tmp_path, agent, pending=[PendingScenario("features/r.feature", "RIT-003", "")]
    )

    assert result.agent_signal == signal
    assert result.conflict is not None
    assert result.conflict.kind == kind
    events = [call.args[0] for call in event_log.append.call_args_list]
    [finished] = [e for e in events if e.type == "lictor.agent.finished.v1"]
    assert finished.data["conflict"] == conflict_record(result.conflict)


def test_a_driver_that_declares_nothing_records_no_conflict(tmp_path: Path) -> None:
    result, _, event_log = _execute_driver(tmp_path, AgentResult(status="ok"))

    assert result.conflict is None
    events = [call.args[0] for call in event_log.append.call_args_list]
    [finished] = [e for e in events if e.type == "lictor.agent.finished.v1"]
    assert "conflict" not in finished.data


def test_the_driver_hears_the_generic_traps_and_the_shape_of_a_conflict(tmp_path: Path) -> None:
    """N5 of 0.31.0: what cost a real project 10,27 $ of rejected driver calls, told once."""
    _, executor, _ = _execute_driver(tmp_path, AgentResult(status="ok"))

    prompt = " ".join(_prompt(executor).split())
    assert 'no deja escapar el "no encontrado" del código que ya existe' in prompt
    assert "nunca dentro de una función que ya recorre un escenario en verde" in prompt
    assert "Cada paso de cada escenario pendiente tiene su definición" in prompt
    assert 'LICTOR: SPEC_CONFLICT {"scenarios": ["<ID pendiente>"' in prompt
    assert "si no lo hay, no la escribas" in prompt


def test_the_driver_hears_when_a_silence_is_a_conflict_and_when_it_says_what_it_chose(
    tmp_path: Path,
) -> None:
    _, executor, _ = _execute_driver(tmp_path, AgentResult(status="ok"))

    prompt = " ".join(_prompt(executor).split())
    assert "si dos lecturas razonables darían un Entonces distinto" in prompt
    assert "no nombra por dónde se entra y lo eliges tú, va siempre en esa línea" in prompt
    assert 'LICTOR: DECIDED {"decisions": [{"what": "<qué decidiste' in prompt
    assert "No sustituye al conflicto ni lo evita" in prompt
    assert "cada marca va en su propia línea" in prompt


def test_prepare_driver_tampering_with_the_repository_is_rejected(tmp_path: Path) -> None:
    result, _, event_log = _execute_driver(
        tmp_path, AgentResult(status="ok"), moved=(".git/config",)
    )

    assert (result.agent_signal, result.driver_attempts) == ("rejected", 2)
    assert result.tree is None
    assert ".git/config" in (result.error or "")
    types = [call_.args[0].type for call_ in event_log.append.call_args_list]
    assert "lictor.state.tampered.v1" in types


def test_prepare_driver_retry_keeps_the_previous_raw_output(tmp_path: Path) -> None:
    _, executor, _ = _execute_driver(tmp_path, AgentResult(status="error"), 1)

    raw_path = executor.run.call_args.args[0].raw_path
    assert raw_path.name == "002-driver-r1.json"
    assert raw_path.parent.name == "driver"


def test_prepare_driver_records_denials(tmp_path: Path) -> None:
    denial = PermissionDenial(tool="Bash", target="curl -V")
    agent = AgentResult(status="ok", exit_code=0, permission_denials=(denial,))

    _, _, event_log = _execute_driver(tmp_path, agent)

    _, finished, denied = [call.args[0] for call in event_log.append.call_args_list]
    assert finished.data["exit_code"] == 0
    assert finished.data["signal"] == "ok"
    assert denied.type == "lictor.agent.denied.v1"
    assert denied.scenarioid is None
    assert denied.data["role"] == "driver"


def test_prepare_driver_reverts_forbidden_paths_in_project_code(tmp_path: Path) -> None:
    (tmp_path / "features").mkdir()
    vcs = MagicMock(spec=Vcs)
    vcs.changes.return_value = [
        _changed("src/evil.pth"),
        _changed("tests/acceptance/conftest.py"),
        _changed("tests/acceptance/CLAUDE.md"),
        _changed("tests/acceptance/.claude/conftest.py"),
        _changed("src/iva.py"),
    ]
    executor = MagicMock(spec=Executor)
    executor.run.return_value = AgentResult(status="ok")
    use_case = PrepareDriver(
        vcs=vcs, executor=executor, event_log=MagicMock(spec=EventLog), clock=MagicMock(spec=Clock)
    )

    result = use_case.execute(
        PrepareDriverRequest(
            project_root=tmp_path,
            run_id="R",
            model="m",
            allowed_tools=[],
            max_turns=1,
            timeout_s=1,
            paths_writable=["src/"],
            paths_driver=["tests/acceptance/"],
            paths_protected=[],
            driver_hints="",
            hints="",
            green_ids=[],
            driver_attempts=0,
            forbidden_paths=["*.pth", "conftest.py", "CLAUDE.md", ".claude"],
            driver_exempt_paths=["conftest.py"],
        )
    )

    # In its own paths it keeps only what the profile exempts, and only where nothing else matches.
    assert result.reverted_files == (
        "src/evil.pth",
        "tests/acceptance/CLAUDE.md",
        "tests/acceptance/.claude/conftest.py",
    )


def test_prepare_driver_discards_a_path_the_harness_names_whatever_exempts_it(
    tmp_path: Path,
) -> None:
    """0.37.0, P3: an imported `conftest.py` is the harness's: no exemption, no own path."""
    (tmp_path / "features").mkdir()
    vcs = MagicMock(spec=Vcs)
    vcs.changes.return_value = [
        _changed("tests/acceptance/conftest.py"),
        _changed("tests/acceptance/guia.md"),
        _changed("tests/acceptance/test_a.py"),
        _changed("src/reglas.md"),
    ]
    executor = MagicMock(spec=Executor)
    executor.run.return_value = AgentResult(status="ok")
    use_case = PrepareDriver(
        vcs=vcs, executor=executor, event_log=MagicMock(spec=EventLog), clock=MagicMock(spec=Clock)
    )

    result = use_case.execute(
        PrepareDriverRequest(
            project_root=tmp_path,
            run_id="R",
            model="m",
            allowed_tools=[],
            max_turns=1,
            timeout_s=1,
            paths_writable=["src/"],
            paths_driver=["tests/acceptance/"],
            paths_protected=[],
            driver_hints="",
            hints="",
            green_ids=[],
            driver_attempts=0,
            forbidden_paths=["conftest.py"],
            driver_exempt_paths=["conftest.py"],
            harness_named=[
                "tests/acceptance/conftest.py",
                "tests/acceptance/guia.md",
                "src/reglas.md",
            ],
        )
    )

    assert result.reverted_files == (
        "tests/acceptance/conftest.py",
        "tests/acceptance/guia.md",
        "src/reglas.md",
    )


def test_the_driver_never_writes_the_configuration_whatever_holds_or_exempts_it(
    tmp_path: Path,
) -> None:
    """0.39.0: neither a `paths.driver` that holds it nor an exemption makes it the driver's."""
    request = PrepareDriverRequest(
        project_root=tmp_path,
        run_id="R",
        model="m",
        allowed_tools=[],
        max_turns=1,
        timeout_s=1,
        paths_writable=[""],
        paths_driver=[""],
        paths_protected=[],
        driver_hints="",
        hints="",
        green_ids=[],
        driver_attempts=0,
        forbidden_paths=["lictor.json"],
        driver_exempt_paths=["lictor.json"],
    )
    changes = [_changed("lictor.json"), _changed("tests/lictor.json"), _changed("tests/test_a.py")]

    assert _discarded_paths(changes, request) == ["lictor.json"]


def test_prepare_driver_discards_a_protected_file_inside_writable(tmp_path: Path) -> None:
    """S59: the driver writes its stubs in the agent's paths, never the person's files there."""
    (tmp_path / "features").mkdir()
    vcs = MagicMock(spec=Vcs)
    vcs.changes.return_value = [
        _changed("src/app/servicios.py"),
        _changed("src/app/migrations/0003_triggers.py"),
        _changed("tests/acceptance/test_a.py"),
    ]
    executor = MagicMock(spec=Executor)
    executor.run.return_value = AgentResult(status="ok")
    use_case = PrepareDriver(
        vcs=vcs, executor=executor, event_log=MagicMock(spec=EventLog), clock=MagicMock(spec=Clock)
    )

    result = use_case.execute(
        PrepareDriverRequest(
            project_root=tmp_path,
            run_id="R",
            model="m",
            allowed_tools=[],
            max_turns=1,
            timeout_s=1,
            paths_writable=["src/"],
            paths_driver=["tests/acceptance/"],
            paths_protected=["tests/acceptance/", "src/app/migrations/0003_triggers.py"],
            driver_hints="",
            hints="",
            green_ids=[],
            driver_attempts=0,
            forbidden_paths=[],
            driver_exempt_paths=[],
        )
    )

    assert result.reverted_files == ("src/app/migrations/0003_triggers.py",)


def test_prepare_driver_discards_a_change_to_a_generated_file_head_had(tmp_path: Path) -> None:
    """ADR-0024: the driver may add a generated file for its stubs, never rewrite one."""
    (tmp_path / "features").mkdir()
    vcs = MagicMock(spec=Vcs)
    vcs.changes.return_value = [
        TreeChange("src/prestamos/migrations/0002_multa.py", "100644", DELETED_MODE),
        _changed("src/prestamos/migrations/0001_initial.py"),
        _changed("tests/acceptance/test_a.py"),
    ]
    executor = MagicMock(spec=Executor)
    executor.run.return_value = AgentResult(status="ok")
    use_case = PrepareDriver(
        vcs=vcs, executor=executor, event_log=MagicMock(spec=EventLog), clock=MagicMock(spec=Clock)
    )

    result = use_case.execute(
        PrepareDriverRequest(
            project_root=tmp_path,
            run_id="R",
            model="m",
            allowed_tools=[],
            max_turns=1,
            timeout_s=1,
            paths_writable=["src/"],
            paths_driver=["tests/acceptance/"],
            paths_protected=["tests/acceptance/"],
            driver_hints="",
            hints="",
            green_ids=[],
            driver_attempts=0,
            forbidden_paths=[],
            driver_exempt_paths=[],
            generated=Generated(("src/*/migrations",)),
        )
    )

    assert result.reverted_files == ("src/prestamos/migrations/0001_initial.py",)
    assert "solo se añaden ficheros nuevos" in executor.run.call_args.args[0].prompt


def test_prepare_driver_discards_links_even_in_its_own_paths(tmp_path: Path) -> None:
    (tmp_path / "features").mkdir()
    vcs = MagicMock(spec=Vcs)
    vcs.changes.return_value = [TreeChange("tests/acceptance/enlace.py", "120000", "000000")]
    executor = MagicMock(spec=Executor)
    executor.run.return_value = AgentResult(status="ok")
    use_case = PrepareDriver(
        vcs=vcs, executor=executor, event_log=MagicMock(spec=EventLog), clock=MagicMock(spec=Clock)
    )

    result = use_case.execute(_driver_request(tmp_path))

    assert result.reverted_files == ("tests/acceptance/enlace.py",)


def test_prepare_driver_with_an_unreadable_result_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "features").mkdir()
    vcs = MagicMock(spec=Vcs)
    vcs.capture.side_effect = CandidateError("repositorio anidado")
    executor = MagicMock(spec=Executor)
    executor.run.return_value = AgentResult(status="ok")
    use_case = PrepareDriver(
        vcs=vcs, executor=executor, event_log=MagicMock(spec=EventLog), clock=MagicMock(spec=Clock)
    )

    result = use_case.execute(_driver_request(tmp_path))

    assert result.agent_signal == "rejected"
    assert result.error == "repositorio anidado"
    assert result.driver_attempts == 1


def test_prepare_driver_reads_nothing_after_a_rate_limit(tmp_path: Path) -> None:
    (tmp_path / "features").mkdir()
    vcs = MagicMock(spec=Vcs)
    executor = MagicMock(spec=Executor)
    executor.run.return_value = AgentResult(status="rate_limited")
    use_case = PrepareDriver(
        vcs=vcs, executor=executor, event_log=MagicMock(spec=EventLog), clock=MagicMock(spec=Clock)
    )

    result = use_case.execute(_driver_request(tmp_path))

    vcs.capture.assert_not_called()
    assert result.tree is None


def _prompt(executor: MagicMock) -> str:
    task: AgentTask = executor.run.call_args.args[0]
    return task.prompt


def test_the_greens_of_integrated_files_are_counted_not_named(tmp_path: Path) -> None:
    """Their files are a line each (S65): naming every green grew the prompt with the project."""
    _, executor, _ = _execute_driver(
        tmp_path,
        AgentResult(status="ok"),
        green_ids=["IVA-001", "NIF-001", "NIF-002"],
        integrated_files=["features/nif.feature"],
        integrated_green_ids=["NIF-001", "NIF-002"],
    )

    lines = [line for line in _prompt(executor).splitlines() if "ya funcionan" in line]
    assert lines == [
        "- Los escenarios IVA-001 ya funcionan y sus tests deben pasar, como los 2 de los "
        "ficheros integrados."
    ]


def test_driver_prompt_names_greens_and_reopened_scenarios(tmp_path: Path) -> None:
    _, executor, _ = _execute_driver(
        tmp_path, AgentResult(status="ok"), green_ids=["IVA-002"], reopened_ids=["IVA-001"]
    )

    lines = _prompt(executor).splitlines()
    assert any("IVA-002 ya funcionan" in line for line in lines)
    reopened = [line for line in lines if "cambiaron desde que se implementaron" in line]
    assert reopened == [
        "- Los escenarios IVA-001 cambiaron desde que se implementaron: "
        "actualiza sus tests para que comprueben lo que piden ahora."
    ]


def test_driver_prompt_names_an_integrated_feature_and_carries_the_rest_whole(
    tmp_path: Path,
) -> None:
    """S65: an integrated feature's driver is sealed; whole, it filled half the context."""
    features = tmp_path / "features"
    (features / "hito1").mkdir(parents=True)
    integrated = "Característica: Hecha\n  @A-001\n  Escenario: Uno\n    Dado algo antiguo\n"
    (features / "hito1" / "hecha.feature").write_text(integrated, encoding="utf-8")
    (features / "nueva.feature").write_text("Característica: Nueva\n", encoding="utf-8")
    request = replace(_driver_request(tmp_path), integrated_files=["features/hito1/hecha.feature"])

    prompt = PrepareDriver(
        vcs=MagicMock(), executor=MagicMock(), event_log=MagicMock(), clock=MagicMock()
    ).prompt(request)

    assert "Característica: Nueva" in prompt
    assert "Dado algo antiguo" not in prompt
    assert (
        "# features/hito1/hecha.feature: integrado, con todos sus escenarios en verde y su driver "
        "sellado; no escribas nada para él. Sus pasos ya existen en tests/acceptance/: léelo si "
        "vas a reutilizar el texto de alguno."
    ) in prompt


def test_driver_prompt_without_reopened_scenarios_says_nothing_of_them(tmp_path: Path) -> None:
    _, executor, _ = _execute_driver(tmp_path, AgentResult(status="ok"))
    prompt = _prompt(executor)
    assert "cambiaron desde" not in prompt
    assert "{reabiertos}" not in prompt


def test_driver_cli_version_comes_from_the_call_not_from_a_health_check(tmp_path: Path) -> None:
    _, executor, event_log = _execute_driver(
        tmp_path, AgentResult(status="ok", cli_version="2.1.316")
    )

    finished = [
        call_.args[0]
        for call_ in event_log.append.call_args_list
        if call_.args[0].type == "lictor.agent.finished.v1"
    ]
    assert [e.data["cli_version"] for e in finished] == ["2.1.316"]
    executor.health.assert_not_called()


def test_driver_prompt_is_saved_beside_the_raw_output(tmp_path: Path) -> None:
    _, executor, event_log = _execute_driver(tmp_path, AgentResult(status="ok"))

    task = executor.run.call_args.args[0]
    prompt_file = task.raw_path.with_suffix(".prompt.md")
    assert prompt_file.read_text(encoding="utf-8") == task.prompt
    (finished,) = [
        call_.args[0]
        for call_ in event_log.append.call_args_list
        if call_.args[0].type == "lictor.agent.finished.v1"
    ]
    assert finished.data["prompt"]["path"] == prompt_file.relative_to(tmp_path).as_posix()
    assert prompt_file.name == task.raw_path.name.replace(".json", ".prompt.md")


def test_driver_prompt_forbids_the_suppressions_of_the_profile(tmp_path: Path) -> None:
    _, executor, _ = _execute_driver(
        tmp_path, AgentResult(status="ok"), suppressions=["# noqa", "# type: ignore"]
    )

    assert "- No añadas supresiones: # noqa, # type: ignore." in _prompt(executor)


def test_driver_start_is_in_the_journal_before_the_call(tmp_path: Path) -> None:
    _, _, event_log = _execute_driver(
        tmp_path, AgentResult(status="ok"), driver_attempts=1, max_driver_attempts=2
    )

    events = [call_.args[0] for call_ in event_log.append.call_args_list]
    assert [e.type for e in events][:2] == ["lictor.agent.started.v1", "lictor.agent.finished.v1"]
    assert (events[0].scenarioid, events[0].data["attempt"], events[0].data["max_attempts"]) == (
        None,
        2,
        2,
    )


def test_driver_prompt_names_the_only_commands_bash_admits(tmp_path: Path) -> None:
    """F37: the driver tried an interpreter through Bash to count the scenarios, and was denied."""
    _, executor, _ = _execute_driver(
        tmp_path,
        AgentResult(status="ok"),
        check_commands=["make lint", "make test", "uv run python {lictor_files}/m.py"],
        allowed_tools=["Bash(make:*)", "Bash(uv run python {lictor_files}/m.py:*)"],
    )

    prompt = _prompt(executor)
    assert executor.run.call_args.args[0].excluded_skills == LICTOR_SKILLS
    # F83: Bash by prefix; its call has no copy of the profile's files, so what names them goes.
    assert "Lictor te concede en Bash las órdenes que empiezan por: `make`." in prompt
    assert (
        "El proyecto se comprueba con estas órdenes; no las relances sin haber cambiado nada:\n"
        "  - `make lint`\n  - `make test`\n"
    ) in prompt
    assert "lictor_files" not in prompt
    assert "Otra orden\n  puede denegarse y costarte turnos." in prompt
    assert "Lee con Read, Grep y Glob" in prompt
    # S31: the agent tried pipes and `;` first, and each denial cost turns.
    assert "Una orden por llamada a Bash: una tubería (`|`), `;` o `&&` se deniega" in prompt


def test_the_driver_hears_the_fixes_after_its_checks_since_its_commit_passes_them(
    tmp_path: Path,
) -> None:
    """G3: the driver's commit passes the blocking controls, so it hears their fixes too."""
    _, executor, _ = _execute_driver(
        tmp_path,
        AgentResult(status="ok"),
        check_commands=["make lint"],
        fixes=[AgentFix("format", "make fmt")],
        allowed_tools=["Bash(make:*)"],
    )

    assert (
        "  - `make lint`\n- Tras tu último cambio, ejecuta `make fmt` (el control format bloquea) "
        "y después las comprobaciones.\n- Cada test debe llevar"
    ) in _prompt(executor)


def test_without_fixes_nothing_stands_between_the_checks_and_the_next_rule(tmp_path: Path) -> None:
    _, executor, _ = _execute_driver(
        tmp_path, AgentResult(status="ok"), check_commands=["make lint"], allowed_tools=[]
    )

    assert "  - `make lint`\n- Cada test debe llevar" in _prompt(executor)


def test_the_driver_hears_the_form_of_the_stubs_only_with_declared_impostors(
    tmp_path: Path,
) -> None:
    _, declared, _ = _execute_driver(tmp_path, AgentResult(status="ok"), declared_impostors=True)
    _, plain, _ = _execute_driver(tmp_path / "otro", AgentResult(status="ok"))

    assert "`lictor-impostor: <A> | <B>`" in _prompt(declared)
    assert "su traza.\n- Cada stub falla en una línea sola" in _prompt(declared)
    assert "lictor-impostor" not in _prompt(plain)
    assert "su traza.\n- Un test cuyo escenario espera un error" in _prompt(plain)


def test_the_driver_ranks_the_projects_instructions_and_names_the_code_by_them(
    tmp_path: Path,
) -> None:
    # F79, 0.37.0: the driver fixes the names of the interface before anything is implemented.
    _, executor, _ = _execute_driver(tmp_path, AgentResult(status="ok"))

    prompt = _prompt(executor)
    assert precedence_block("driver") in prompt
    assert "no el idioma del Gherkin" in prompt
    assert "y las instrucciones del perfil, después los valores literales" in prompt
    assert "declara el conflicto con tu marca `LICTOR: SPEC_CONFLICT`)" in prompt
    assert "{precedencia}" not in prompt
    assert "{conventions}" not in prompt


def test_the_stubs_fail_never_return_and_only_fail_their_test_in_any_profile(
    tmp_path: Path,
) -> None:
    """ADR-0020: a constant is an impostor, not a stub; a stub's signal is outside the domain."""
    _, executor, _ = _execute_driver(tmp_path, AgentResult(status="ok"))

    prompt = " ".join(_prompt(executor).split())
    assert (
        'falla con el error de "no implementado" de tu lenguaje y nunca devuelve un valor' in prompt
    )
    assert "recógelo en el driver, en cada test, y conviértelo en el fallo de ese test" in prompt
    assert "comprueba cuál es (su clase o su mensaje), no solo que lo hay" in prompt


@pytest.mark.parametrize(
    ("interface_impostor", "said", "unsaid"),
    [
        (True, "alterando lo que devuelve la interfaz", "una persona lo registre"),
        (False, "al final del run, una persona lo afirma", "alterando"),
    ],
)
def test_the_driver_hears_how_an_already_met_scenario_is_judged(
    tmp_path: Path, interface_impostor: bool, said: str, unsaid: str
) -> None:
    _, executor, _ = _execute_driver(
        tmp_path, AgentResult(status="ok"), interface_impostor=interface_impostor
    )

    prompt = " ".join(_prompt(executor).split())
    assert said in prompt
    assert unsaid not in prompt
    assert "lo cambies para que falle." in prompt


def test_the_forbidden_paths_name_their_exception_only_when_there_is_one(tmp_path: Path) -> None:
    _, executor, _ = _execute_driver(
        tmp_path, AgentResult(status="ok"), forbidden_paths=["conftest.py"]
    )
    _, exempt, _ = _execute_driver(
        tmp_path,
        AgentResult(status="ok"),
        forbidden_paths=["conftest.py"],
        driver_exempt_paths=["conftest.py"],
    )

    assert "en ninguna carpeta: conftest.py. Se descartan" in " ".join(_prompt(executor).split())
    assert "conftest.py, salvo" not in " ".join(_prompt(executor).split())
    assert "conftest.py, salvo conftest.py dentro de tests/acceptance/." in " ".join(
        _prompt(exempt).split()
    )


def test_the_driver_prompt_without_lists_reads_whole(tmp_path: Path) -> None:
    _, executor, _ = _execute_driver(tmp_path, AgentResult(status="ok"))

    prompt = _prompt(executor)
    assert "{regla_" not in prompt
    assert "ninguno ya funcionan" not in prompt
    assert "- No implementes la funcionalidad.\n- Trabajas en una copia" in prompt


def test_the_reopened_and_the_retired_go_each_on_its_line(tmp_path: Path) -> None:
    """S23: the driver hears which scenarios left the specification, beside the reopened ones."""
    _, executor, _ = _execute_driver(
        tmp_path, AgentResult(status="ok"), reopened_ids=["A-1"], retired_ids=["B-2"]
    )

    prompt = _prompt(executor)
    assert (
        "actualiza sus tests para que comprueben lo que piden ahora.\n- Los escenarios B-2 se"
        in (prompt)
    )


_PREVIOUS = DriverRejection(
    1, "escenarios", tests=(("IVA-002", RED_RULE), ("IVA-003", RESPECIFIED)), accepted=("IVA-001",)
)


def _repair(
    tmp_path: Path, base: RepairBase, *, has_tree: bool = True, **overrides: Any
) -> tuple[PrepareDriverResult, MagicMock, MagicMock, MagicMock]:
    """A retry after a rejection, over a repository whose HEAD tree is `head-tree`."""
    (tmp_path / "features").mkdir(exist_ok=True)
    vcs = MagicMock(spec=Vcs)
    vcs.changes.return_value = []
    vcs.has_tree.return_value = has_tree
    vcs.get_tree.return_value = "head-tree"
    vcs.commit_tree.return_value = Candidate("loose", "attempt-tree", "head")
    executor = MagicMock(spec=Executor)
    executor.run.return_value = AgentResult(status="ok")
    event_log = MagicMock(spec=EventLog)
    use_case = PrepareDriver(vcs=vcs, executor=executor, event_log=event_log, clock=MagicMock())
    request = replace(
        _driver_request(tmp_path),
        driver_attempts=1,
        last_error="Falló escenarios\n- IVA-002: su test no falla por un rojo válido.",
        failed_at="escenarios",
        base=base,
        rejections=(_PREVIOUS,),
    )
    result = use_case.execute(replace(request, **overrides))
    return result, executor, event_log, vcs


def _started(event_log: MagicMock) -> Event:
    [started] = [
        c.args[0]
        for c in event_log.append.call_args_list
        if c.args[0].type == "lictor.agent.started.v1"
    ]
    return started


def test_a_retry_works_on_a_copy_of_its_attempts_tree(tmp_path: Path) -> None:
    """F2 of the first review: the retry started from HEAD with the condensed error alone, and an
    attempt rejected for one `skip` mark rewrote 78 tests."""
    result, executor, event_log, vcs = _repair(tmp_path, RepairBase(tree="attempt-tree"))

    vcs.commit_tree.assert_called_once_with("attempt-tree", REPAIR_COMMIT_MESSAGE)
    vcs.advance_head.assert_not_called()
    assert vcs.export_copy.call_args.args[0] == "loose"
    assert result.base == RepairBase(tree="attempt-tree")
    started = _started(event_log)
    assert (started.data["repairs"], started.data["from"]) == (1, "attempt-tree")
    prompt = _prompt(executor)
    assert "Tu copia tiene el driver del intento anterior tal como lo dejó: repáralo." in prompt
    assert "En el intento 1 el rojo aceptó los tests de IVA-001." in prompt
    assert "El intento anterior falló:\nFalló escenarios\n- IVA-002:" in prompt
    assert "No cambies los tests de IVA-003: los decide una persona." in prompt
    # What it may not write is still measured against HEAD, never against its base.
    vcs.changes.assert_called_once_with(vcs.capture.return_value)


def test_a_retry_whose_tree_git_no_longer_has_starts_from_head_and_says_so(
    tmp_path: Path,
) -> None:
    result, executor, event_log, vcs = _repair(
        tmp_path, RepairBase(tree="attempt-tree"), has_tree=False
    )

    vcs.commit_tree.assert_not_called()
    assert vcs.export_copy.call_args.args[0] == "HEAD"
    assert result.base == RepairBase(reason=GONE)
    assert (_started(event_log).data["repairs"], _started(event_log).data["from"]) == (None, "HEAD")
    prompt = _prompt(executor)
    assert "porque lo que dejó el intento anterior ya no se conserva" in prompt
    # I1: its copy starts over, so it is never told to keep tests it may not have.
    assert "No cambies" not in prompt
    assert "Lictor no pudo probar los tests de IVA-003" in prompt


def test_a_retry_whose_tree_is_heads_starts_from_head_and_says_so(tmp_path: Path) -> None:
    """M16 of the second review: `commit_tree` refuses HEAD's own tree."""
    result, executor, _, vcs = _repair(tmp_path, RepairBase(tree="head-tree"))

    vcs.commit_tree.assert_not_called()
    assert vcs.export_copy.call_args.args[0] == "HEAD"
    assert result.base == RepairBase(reason=UNCHANGED)
    assert "porque el intento anterior no cambió nada" in _prompt(executor)


def test_a_retry_after_tampering_starts_from_head_and_says_so(tmp_path: Path) -> None:
    result, executor, _, vcs = _repair(tmp_path, RepairBase(reason=TAMPERED), failed_at="L0-estado")

    vcs.has_tree.assert_not_called()
    assert vcs.export_copy.call_args.args[0] == "HEAD"
    assert result.base == RepairBase(reason=TAMPERED)
    prompt = _prompt(executor)
    assert "porque el estado de la ejecución cambió fuera de tu copia: escribe el driver." in prompt
    assert "repáralo" not in prompt
    # I1: `_PREVIOUS` left IVA-003 to a person, and this copy starts over without its test.
    assert "No cambies" not in prompt
    assert "si tu copia no los tiene, escríbelos de nuevo" in prompt
    # N9: the implementer's «Implementa el escenario de nuevo» isn't the driver's.
    assert "Implementa el escenario" not in prompt
    assert STATE_CHANGED_OUTSIDE_COPY in prompt


def test_a_retry_hears_what_lictor_discarded_from_its_attempt(tmp_path: Path) -> None:
    """N2 of the second review: its copy lacks a file the attempt wrote and the driver may not."""
    _, executor, _, _ = _repair(
        tmp_path, RepairBase(tree="attempt-tree", discarded=("conftest.py",))
    )

    assert (
        "tal como lo dejó, sin lo que Lictor descartó porque no puedes escribirlo (conftest.py): "
        "repáralo."
    ) in _prompt(executor)


def test_a_copy_with_the_attempt_is_told_even_without_an_error(tmp_path: Path) -> None:
    """N8: the block follows the base, not only the error."""
    _, executor, _, _ = _repair(tmp_path, RepairBase(tree="attempt-tree"), last_error=None)

    prompt = _prompt(executor)
    assert "Tu copia tiene el driver del intento anterior tal como lo dejó: repáralo." in prompt
    assert "El intento anterior falló" not in prompt


def test_the_call_after_attempt_0_repairs_heads_driver_and_hears_its_rejection(
    tmp_path: Path,
) -> None:
    """0.36.0: attempt 0 spends no call, so the first call follows a rejection all the same; its
    copy of HEAD is the judged driver, whose tests a person decides it doesn't change."""
    attempt_0 = replace(_PREVIOUS, attempt=0)

    _, executor, event_log, vcs = _repair(
        tmp_path, RepairBase(reason=JUDGED), driver_attempts=0, rejections=(attempt_0,)
    )

    prompt = _prompt(executor)
    assert "Tu copia tiene el driver del proyecto, que Lictor ya juzgó" in prompt
    assert "El driver del proyecto falló:" in prompt
    assert "IVA-002: su test no falla por un rojo válido." in prompt
    assert "No cambies los tests de IVA-003: los decide una persona." in prompt
    assert vcs.export_copy.call_args.args[0] == "HEAD"
    assert _started(event_log).data["attempt"] == 1


def test_the_first_call_has_no_repair_block(tmp_path: Path) -> None:
    _, executor, event_log, vcs = _repair(
        tmp_path, FROM_HEAD, driver_attempts=0, rejections=(), last_error=None, failed_at=None
    )

    assert "Tu copia" not in _prompt(executor)
    assert "El intento anterior" not in _prompt(executor)
    assert vcs.export_copy.call_args.args[0] == "HEAD"
    assert (_started(event_log).data["repairs"], _started(event_log).data["from"]) == (None, "HEAD")


def test_the_repair_block_is_bounded_per_list_and_by_the_error(tmp_path: Path) -> None:
    """M6 of the first review: 24 tests to fix, a line each, went past `error_max_chars`."""
    ids = tuple(f"S-{n:03}" for n in range(400))
    previous = DriverRejection(
        1, "mapeo", tests=tuple((sid, RESPECIFIED) for sid in ids), accepted=ids
    )
    request = replace(
        _driver_request(tmp_path),
        driver_attempts=1,
        last_error="e" * 4000,
        base=RepairBase(tree="t"),
        rejections=(previous,),
    )
    (tmp_path / "features").mkdir()

    prompt = PrepareDriver.prompt(request)
    block = prompt[prompt.index("Tu copia") :]

    assert len(block) < 4000 + 2 * IDS_MAX_CHARS + 800
    assert "S-399" not in block
    assert block.endswith("rehaz un fichero entero en vez de repararlo, sin cambiar esos tests.\n")


def test_the_driver_hears_the_scoped_hints_of_the_files_it_writes_for(tmp_path: Path) -> None:
    """0.34.0: each entry once, those that hold a pending file; an integrated one picks none."""
    scoped = (
        ScopedHint(("features/fase2",), "Notas del driver de la fase 2.", ("driver",)),
        ScopedHint(("features/fase2", "features/fase3"), "Fases 2 y 3."),
        ScopedHint(("features/fase1",), "Fase 1, integrada."),
        ScopedHint(("features/fase3",), "Solo del implementador.", ("implement",)),
    )

    _, executor, _ = _execute_driver(
        tmp_path,
        AgentResult(status="ok"),
        hints="Común.",
        scoped_hints=scoped,
        pending_files=["features/fase2/a.feature", "features/fase3/b.feature"],
    )

    prompt = _prompt(executor)
    assert (
        "Contexto del proyecto: Común.\nContexto de estos escenarios:\n"
        "Notas del driver de la fase 2.\n\nFases 2 y 3.\nSi el contexto de estos escenarios "
        "choca con el del proyecto, gana el de\nestos escenarios." in prompt
    )
    assert "Fase 1, integrada." not in prompt
    assert "Solo del implementador." not in prompt


def test_the_driver_prompt_opens_with_the_pending_scenarios_before_the_features(
    tmp_path: Path,
) -> None:
    (tmp_path / "features").mkdir()
    (tmp_path / "features" / "iva.feature").write_text("Feature: IVA\n", encoding="utf-8")
    request = replace(
        _driver_request(tmp_path),
        pending=[PendingScenario("features/iva.feature", "IVA-001", "Importe negativo")],
    )

    prompt = PrepareDriver.prompt(request)

    listed = prompt.index("features/iva.feature\n- IVA-001: Importe negativo")
    assert listed < prompt.index("Feature: IVA") < prompt.index("Reglas:")
    assert "{pendientes}" not in PrepareDriver.prompt(_driver_request(tmp_path))


def test_the_driver_never_gets_lictors_delete_command(tmp_path: Path) -> None:
    """0.36.0: only the implementer and the refactor may delete; the driver's retry starts from
    its attempt, so a stray file there persists (a known limit of ADR-0010's amendment)."""
    _, executor, _ = _execute_driver(
        tmp_path, AgentResult(status="ok"), allowed_tools=["Bash(make:*)"]
    )

    task = executor.run.call_args.args[0]
    assert task.allowed_tools == ("Bash(make:*)",)
    assert "lictor_remove" not in task.prompt
    assert "Para borrar un fichero" not in task.prompt
    assert "Lictor te concede en Bash las órdenes que empiezan por: `make`." in task.prompt


def test_the_prompt_says_how_the_services_of_the_acceptance_are_reached(tmp_path: Path) -> None:
    """0.39.0: their variables and who starts them; one the acceptance doesn't need, nothing."""
    services = (
        ExternalService("app", "listo", ("APP_URL",)),
        Service("db", "serve", "listo", ports=("sql",)),
        Service("otro", "serve", "listo"),
    )
    _, executor, _ = _execute_driver(
        tmp_path, AgentResult(status="ok"), services=services, acceptance_needs=("app", "db")
    )
    told = _prompt(executor)
    _, silent, _ = _execute_driver(tmp_path, AgentResult(status="ok"), services=services)

    assert (
        "- `app` (de fuera: Lictor no lo arranca, solo comprueba que responde); variables: "
        "`APP_URL`\n- `db` (lo arranca Lictor); variables: `LICTOR_SERVICE_DB_PORT_SQL`\n\n"
    ) in told
    assert "`otro`" not in told
    assert "Servicios que necesita la aceptación" not in _prompt(silent)
    assert "{servicios}" not in _prompt(silent)
