"""RefactorScenario: the call after each implemented green (ADR-0010), and what it left."""

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from lictor.application.ports import Clock, EventLog, Executor, SpecSource, Vcs
from lictor.application.skill import LICTOR_SKILLS
from lictor.application.usecases.refactor_scenario import (
    RefactorScenario,
    RefactorScenarioRequest,
    RefactorScenarioResult,
    RefactorSkipped,
)
from lictor.domain.api import REFACTOR_API
from lictor.domain.complexity import OverLimit
from lictor.domain.controls import CODE_REPORTS, GREEN_COVERAGE, CommandControl, ReaderControl
from lictor.domain.duplication import Duplication
from lictor.domain.entry_points import EntryPoint, EntryTarget
from lictor.domain.errors import SealTamperedError
from lictor.domain.hints import ScopedHint, precedence_block
from lictor.domain.line_span import LineSpan
from lictor.domain.model import (
    AgentResult,
    AgentTask,
    Event,
    OpenDeclaration,
    Scenario,
    ScenarioId,
    TreeChange,
)
from lictor.domain.refactor import Measure, Outside
from lictor.domain.refactor_scope import CodePaths
from lictor.domain.reports import Clone, CloneOccurrence, FunctionComplexity

SCENARIO_TEXT = "@IVA-001\nEscenario: IVA general\n  Entonces el total es 121"


def _execute(
    tmp_path: Path, result: AgentResult, **overrides: Any
) -> tuple[RefactorScenarioResult, MagicMock, MagicMock, MagicMock]:
    executor = MagicMock(spec=Executor)
    executor.run.return_value = result
    if (run := overrides.pop("run", None)) is not None:
        executor.run.side_effect = run
    spec_source = MagicMock(spec=SpecSource)
    spec_source.scenario_text.return_value = SCENARIO_TEXT
    spec_source.verify_seal.return_value = overrides.pop("sealed", True)
    vcs = MagicMock(spec=Vcs)
    vcs.capture.return_value = "arbol"
    vcs.changes.return_value = overrides.pop(
        "changes", [TreeChange("src/iva.py", "100644", "100644")]
    )
    vcs.parent_of.return_value = "padre"
    vcs.changed_paths.return_value = ["src/iva.py", "tests/unit/test_iva.py"]
    vcs.added_paths.return_value = overrides.pop("added", [])
    vcs.changed_lines.return_value = overrides.pop(
        "green_lines", {"src/iva.py": (LineSpan(1, 20),), "tests/unit/test_iva.py": ()}
    )
    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-11-18T10:00:00Z"
    fields: dict[str, Any] = {
        "project_root": tmp_path,
        "run_id": "run",
        "scenario": Scenario(
            id=ScenarioId("IVA-001"), name="N", file="features/iva.feature", line=1
        ),
        "attempt_slot": 2,
        "refactor_of": "verde",
        "model": "m",
        "allowed_tools": [],
        "max_turns": 1,
        "timeout_s": 1,
        "paths_writable": ["src/", "tests/unit/"],
        "paths_protected": ["pyproject.toml"],
        "paths_driver": ["tests/acceptance/"],
        "suppressions": ["# noqa"],
        "green_ids": ["IVA-001"],
        "check_commands": ["pruebas"],
        "hints": "Contexto.",
        "refactor_hints": "- Funciones cortas.",
        "code_paths": CodePaths(("src/",)),
    }
    # Without a control of the code there is nothing to ask, and no call: unless a test says what
    # its green measured, one that didn't measure makes the call, as before 0.31.0.
    controls = list(overrides.pop("controls", []))
    if not any(c.report in CODE_REPORTS for c in controls if isinstance(c, CommandControl)):
        controls.append(_UNMEASURED)
    use_case = RefactorScenario(vcs, executor, spec_source, event_log, clock)
    res = use_case.execute(RefactorScenarioRequest(**{**fields, **overrides, "controls": controls}))
    assert isinstance(res, RefactorScenarioResult)
    return res, executor, event_log, vcs


# A control of the code whose measure the green never left: the refactor is called.
_UNMEASURED = CommandControl(
    id="clones", level="L1", run="repetido {out}", report="duplication", mode="measure"
)


def _skipped(tmp_path: Path, **overrides: Any) -> tuple[RefactorSkipped, MagicMock, MagicMock]:
    executor = MagicMock(spec=Executor)
    spec_source = MagicMock(spec=SpecSource)
    spec_source.verify_seal.return_value = True
    vcs = MagicMock(spec=Vcs)
    vcs.parent_of.return_value = "padre"
    vcs.changed_lines.return_value = {"src/iva.py": (LineSpan(1, 20),)}
    event_log = MagicMock(spec=EventLog)
    fields: dict[str, Any] = {
        "project_root": tmp_path,
        "run_id": "run",
        "scenario": Scenario(
            id=ScenarioId("IVA-001"), name="N", file="features/iva.feature", line=1
        ),
        "attempt_slot": 2,
        "refactor_of": "verde",
        "model": "m",
        "allowed_tools": [],
        "max_turns": 1,
        "timeout_s": 1,
        "paths_writable": ["src/"],
        "paths_protected": [],
        "paths_driver": ["tests/acceptance/"],
        "suppressions": [],
        "green_ids": ["IVA-001"],
        "check_commands": ["pruebas"],
        "hints": "",
        "refactor_hints": "",
        "code_paths": CodePaths(("src/",)),
    }
    use_case = RefactorScenario(vcs, executor, spec_source, event_log, MagicMock(spec=Clock))
    res = use_case.execute(RefactorScenarioRequest(**{**fields, **overrides}))
    assert isinstance(res, RefactorSkipped)
    return res, executor, event_log


def _task(executor: MagicMock) -> AgentTask:
    task = executor.run.call_args.args[0]
    assert isinstance(task, AgentTask)
    return task


def _events(event_log: MagicMock) -> list[Event]:
    return [call.args[0] for call in event_log.append.call_args_list]


def test_the_refactor_hears_the_cost_of_the_whole_acceptance_from_ten_seconds(
    tmp_path: Path,
) -> None:
    """0.38.0: no order for a scenario, so once, at the end; below ten seconds, nothing."""
    _, quick, _, _ = _execute(tmp_path, AgentResult(status="ok"), acceptance_ms=9_000)
    _, slow, _, _ = _execute(tmp_path, AgentResult(status="ok"), acceptance_ms=41_000)

    assert "tarda ahora" not in _task(quick).prompt
    assert "{bucle}" not in _task(quick).prompt
    assert (
        "- La aceptación entera tarda ahora unos 41 s, y Lictor la ejecuta cuando termines. "
        "Ejecútala una sola vez, al final.\n- Antes de terminar, comprueba tu trabajo"
    ) in _task(slow).prompt


def test_the_prompt_names_the_scenario_its_commit_and_the_profiles_goals(tmp_path: Path) -> None:
    _, executor, _, vcs = _execute(tmp_path, AgentResult(status="ok"))

    task = _task(executor)
    assert task.role == "refactor"
    assert SCENARIO_TEXT in task.prompt
    assert "El commit de ese escenario cambió: src/iva.py, tests/unit/test_iva.py." in task.prompt
    assert "- Funciones cortas." in task.prompt
    assert "Una orden por llamada a Bash: una tubería (`|`), `;` o `&&` se deniega" in task.prompt
    assert "el escenario en verde debe seguir funcionando" in task.prompt
    assert "{" not in task.prompt.replace("{out}", "")
    vcs.changed_paths.assert_called_once_with("padre", "verde")


def test_the_call_takes_the_requests_model_and_effort(tmp_path: Path) -> None:
    _, executor, _, _ = _execute(
        tmp_path, AgentResult(status="ok"), model="model-r-1", effort="low"
    )

    assert (_task(executor).model, _task(executor).effort) == ("model-r-1", "low")


def test_its_evidence_goes_beside_the_attempt_that_turned_it_green(tmp_path: Path) -> None:
    _, executor, event_log, _ = _execute(tmp_path, AgentResult(status="ok"))

    assert _task(executor).raw_path == (
        tmp_path / ".lictor" / "runs" / "run" / "IVA-001" / "002-refactor.json"
    )
    started, finished = _events(event_log)
    assert (started.data["role"], started.data["attempt"], started.data["max_attempts"]) == (
        "refactor",
        2,
        1,
    )
    assert (finished.data["role"], finished.data["attempt"]) == ("refactor", 2)


def test_every_measure_it_can_take_is_offered_with_its_command(tmp_path: Path) -> None:
    coverage = ReaderControl(
        id="coverage", level="L2", reads="unit", adds="--cov", agent_run="pruebas --cov"
    )

    _, executor, _, _ = _execute(tmp_path, AgentResult(status="ok"), controls=[coverage])

    prompt = _task(executor).prompt
    assert "  - coverage: `pruebas --cov`." in prompt
    assert "  - `pruebas`\n  - `pruebas --cov`\n" in prompt


def test_a_call_that_changes_nothing_says_so(tmp_path: Path) -> None:
    res, _, _, _ = _execute(tmp_path, AgentResult(status="ok"), changes=[])

    assert (res.agent_signal, res.tree, res.changed) == ("ok", "arbol", False)


def test_a_call_with_changes_leaves_its_tree(tmp_path: Path) -> None:
    res, _, _, _ = _execute(tmp_path, AgentResult(status="ok"))

    assert (res.tree, res.changed, res.keeps) == ("arbol", True, False)


def test_a_failed_backend_keeps_the_attempt_and_counts_the_failure(tmp_path: Path) -> None:
    res, _, _, _ = _execute(tmp_path, AgentResult(status="error"))

    assert (res.agent_signal, res.keeps, res.agent_failures) == ("error", True, 1)


def test_a_tampered_seal_stops_before_the_agent(tmp_path: Path) -> None:
    with pytest.raises(SealTamperedError):
        _execute(tmp_path, AgentResult(status="ok"), sealed=False)


_COMPLEXITY = CommandControl(
    id="complexity",
    level="L1",
    run="medir {out}",
    report="complexity",
    mode="measure",
    limit=10,
    agent_run="uv run python {lictor_files}/medir.py src",
)
_RULE = "Bash(uv run python {lictor_files}/medir.py:*)"


def _over(*values: int) -> dict[str, Measure]:
    functions = tuple(
        FunctionComplexity("src/iva.py", f"f{i}", i, v, i) for i, v in enumerate(values, 1)
    )
    over = OverLimit(10, functions)
    return {
        "complexity": Measure(misses=(("excess", over.excess), ("peak", over.peak)), findings=over)
    }


def test_the_refactor_hears_what_its_green_left_above_the_limit(tmp_path: Path) -> None:
    """ADR-0013, point 6: the functions, wherever they are, and the command to measure them."""
    tool = tmp_path / "perfil" / "medir.py"
    tool.parent.mkdir()
    tool.write_text("print('mide')\n", encoding="utf-8")
    seen: dict[str, Any] = {}

    def run(task: AgentTask) -> AgentResult:
        [rule] = [t for t in task.allowed_tools if "medir.py" in t]
        files = rule.removeprefix("Bash(uv run python ").removesuffix("/medir.py:*)")
        seen["copy"] = (Path(files) / "medir.py").read_text(encoding="utf-8")
        seen["outside"] = not Path(files).is_relative_to(tmp_path)
        return AgentResult(status="ok")

    _, executor, _, _ = _execute(
        tmp_path,
        AgentResult(status="ok"),
        controls=[_COMPLEXITY],
        baseline=_over(12, 3),
        agent_files=[tool],
        allowed_tools=["Bash(pruebas:*)", _RULE],
        run=run,
    )

    task = _task(executor)
    assert "- C1 src/iva.py:1 `f1`: 12" in task.prompt
    assert "Complejidad, con un límite de 10 por función" in task.prompt
    assert "{lictor_files}" not in task.prompt
    command = next(line for line in task.prompt.splitlines() if line.startswith("Mídela tú"))
    assert "/medir.py src`, sola" in command
    assert "  - `pruebas`\n  - `uv run python " in task.prompt
    assert seen == {"copy": "print('mide')\n", "outside": True}


def test_without_the_profiles_files_the_rule_and_the_command_go(tmp_path: Path) -> None:
    _, executor, _, _ = _execute(
        tmp_path,
        AgentResult(status="ok"),
        controls=[_COMPLEXITY, _UNMEASURED],  # the call is made: one measure is missing
        baseline=_over(),
        allowed_tools=["Bash(pruebas:*)", _RULE],
    )

    task = _task(executor)
    assert [t for t in task.allowed_tools if "lictor_remove.py" not in t] == ["Bash(pruebas:*)"]
    assert "- Ninguna función de lo que cambió este escenario supera el límite." in task.prompt
    assert "Mídela tú" not in task.prompt


def test_a_green_without_a_measure_of_complexity_says_nothing_of_it(tmp_path: Path) -> None:
    _, executor, _, _ = _execute(tmp_path, AgentResult(status="ok"), controls=[_COMPLEXITY])

    assert "Complejidad, con un límite" not in _task(executor).prompt


_DUPLICATION = CommandControl(
    id="duplication",
    level="L1",
    run="repetido {out}",
    report="duplication",
    mode="measure",
    agent_run="uv run python {lictor_files}/repetido.py src",
)


def _clone(*files: str, tokens: int = 60) -> Clone:
    return Clone(tuple(CloneOccurrence(f, 1, 9, 0, tokens) for f in files))


def _repeated(*clones: Clone) -> dict[str, Measure]:
    in_clones = sum(o.tokens for c in clones for o in c.occurrences)
    duplication = Duplication(50, in_clones, clones)
    return {"duplication": Measure(misses=(("duplicated", in_clones),), findings=duplication)}


def test_the_refactor_hears_both_measures_of_the_code_in_their_order(tmp_path: Path) -> None:
    """ADR-0014, points 6 and 7: one block per control; F84: only what its scenario changed."""
    tools = []
    for name in ("medir.py", "repetido.py"):
        tool = tmp_path / "perfil" / name
        tool.parent.mkdir(exist_ok=True)
        tool.write_text("", encoding="utf-8")
        tools.append(tool)

    _, executor, _, _ = _execute(
        tmp_path,
        AgentResult(status="ok"),
        controls=[_COMPLEXITY, _DUPLICATION],
        baseline={
            **_over(12),
            **_repeated(
                _clone("src/otro.py", "src/mas.py", tokens=90), _clone("src/iva.py", "src/b.py")
            ),
        },
        agent_files=tools,
        allowed_tools=[
            "Bash(pruebas:*)",
            _RULE,
            "Bash(uv run python {lictor_files}/repetido.py:*)",
        ],
    )

    prompt = _task(executor).prompt
    assert prompt.index("Complejidad, con un límite") < prompt.index("Código repetido")
    lines = prompt.splitlines()
    first = lines.index(next(line for line in lines if line.startswith("Código repetido"))) + 1
    assert lines[first] == "- D1 src/iva.py:1-9 y src/b.py:1-9: 60 tokens"
    assert "src/otro.py" not in prompt
    assert "Fuera de lo que cambió este escenario hay 1 clon: no son de este refactor." in lines
    assert "un clon de los que se nombran abajo (src/b.py)" in prompt
    assert "más tokens en clones que el verde en todo el proyecto (300)" in prompt
    assert sum(line.startswith("Mídel") for line in lines) == 2
    assert "{medidas_del_codigo}" not in prompt
    checks = prompt.split("no las relances sin haber cambiado nada.\n")[1].split("\n\n")[0]
    assert "/repetido.py src`" in checks


def test_a_green_without_a_measure_of_duplication_says_nothing_of_it(tmp_path: Path) -> None:
    _, executor, _, _ = _execute(tmp_path, AgentResult(status="ok"), controls=[_DUPLICATION])

    assert "Código repetido" not in _task(executor).prompt


_COVERAGE = ReaderControl(
    id="coverage",
    level="L2",
    reads="unit",
    adds="--cov=src --cov-report=json:{out}",
    report="coverage",
    agent_run="uv run python {lictor_files}/cobertura.py tests",
)


def test_the_refactor_hears_what_its_green_left_untested_and_measures_with_its_report(
    tmp_path: Path,
) -> None:
    """F71: the green's counts in the prompt, and its report next to the profile's module."""
    tool = tmp_path / "perfil" / "cobertura.py"
    tool.parent.mkdir()
    tool.write_text("print('mide')\n", encoding="utf-8")
    step = tmp_path / ".lictor" / "runs" / "run" / "IVA-001" / "002-verify"
    step.mkdir(parents=True)
    (step / "control_coverage.xml").write_text('{"totals": {}}', encoding="utf-8")
    seen: dict[str, Any] = {}

    def run(task: AgentTask) -> AgentResult:
        [rule] = [t for t in task.allowed_tools if "cobertura.py" in t]
        files = Path(rule.removeprefix("Bash(uv run python ").removesuffix("/cobertura.py:*)"))
        seen["verde"] = (files / GREEN_COVERAGE).read_text(encoding="utf-8")
        return AgentResult(status="ok")

    _, executor, _, _ = _execute(
        tmp_path,
        AgentResult(status="ok"),
        controls=[_COVERAGE],
        installed_plugins=[],
        baseline={"coverage": Measure(misses=(("lines", 712), ("branches", 327)))},
        baseline_step=step,
        agent_files=[tool],
        allowed_tools=["Bash(uv run python {lictor_files}/cobertura.py:*)"],
        run=run,
    )

    task = _task(executor)
    line = next(line for line in task.prompt.splitlines() if line.startswith("  - coverage:"))
    assert "/cobertura.py tests`. El verde dejaba 712 líneas y 327 ramas sin cubrir" in line
    assert "{lictor_files}" not in task.prompt
    assert "cúbrelo con un test unitario o no lo partas" in task.prompt
    assert seen == {"verde": '{"totals": {}}'}


def test_without_the_profiles_files_a_measure_that_needs_them_is_not_offered(
    tmp_path: Path,
) -> None:
    _, executor, _, _ = _execute(
        tmp_path,
        AgentResult(status="ok"),
        controls=[_COVERAGE],
        baseline={"coverage": Measure(misses=(("lines", 712), ("branches", 327)))},
    )

    assert "  - coverage:" not in _task(executor).prompt


def test_the_refactor_puts_the_projects_instructions_above_the_profiles_goals(
    tmp_path: Path,
) -> None:
    # F79, Fable #11, C4 of 0.37.0: the profile's style yields to the project's instructions.
    _, executor, _, _ = _execute(tmp_path, AgentResult(status="ok"))

    prompt = _task(executor).prompt
    assert precedence_block("refactor") in prompt
    assert "las instrucciones del proyecto, después los objetivos de calidad" in prompt
    assert "(si falta una decisión, deja ese código como está)" in prompt
    assert "{precedencia}" not in prompt


def test_a_green_measured_against_its_base_tells_the_refactor_not_to_break_the_api(
    tmp_path: Path,
) -> None:
    """ADR-0017: the refactor is discarded if it breaks what its green didn't, in either mode."""
    green = {"api": Measure(breaks=frozenset())}

    _, executor, _, _ = _execute(tmp_path, AgentResult(status="ok"), baseline=green)

    assert REFACTOR_API in _task(executor).prompt


def test_a_green_without_a_comparison_says_nothing_of_the_api(tmp_path: Path) -> None:
    _, executor, _, _ = _execute(tmp_path, AgentResult(status="ok"), baseline={"api": Measure()})

    assert "API pública" not in _task(executor).prompt


def test_without_a_control_of_the_tests_the_refactor_isnt_told_they_guard_it(
    tmp_path: Path,
) -> None:
    _, executor, _, _ = _execute(tmp_path, AgentResult(status="ok"), suppressions=[])

    prompt = " ".join(_task(executor).prompt.split())
    assert "Puedes reorganizar los tests unitarios para que sigan al código." in prompt
    assert "deje más sin probar" not in prompt
    assert "No añadas supresiones: ningún comentario ni llamada que calle un aviso" in prompt


def test_with_a_control_of_the_tests_the_refactor_hears_fewer_discards_it(tmp_path: Path) -> None:
    _, executor, _, _ = _execute(
        tmp_path, AgentResult(status="ok"), baseline={"unit": Measure(passed=3)}
    )

    prompt = " ".join(_task(executor).prompt.split())
    assert "un refactor que pase menos tests, o deje más sin probar que el verde, se descarta" in (
        prompt
    )
    assert "o deje más sin probar que el verde; quitar código probado no cuenta en contra" in prompt


def test_the_refactor_prompt_has_every_rule_in_place(tmp_path: Path) -> None:
    _, executor, _, _ = _execute(tmp_path, AgentResult(status="ok"))

    prompt = _task(executor).prompt
    assert "{regla_" not in prompt
    assert "- No cambies el comportamiento: el escenario en verde debe seguir funcionando" in prompt


def test_the_refactor_prompt_names_the_tests_only_the_ci_runs(tmp_path: Path) -> None:
    """S58: a refactor changes what they use as much as an implementation does."""
    rule = "- Hay tests que solo ejecuta la CI: tests/e2e/, 2 tests.\n"
    _, executor, _, _ = _execute(tmp_path, AgentResult(status="ok"), ci_only=rule)

    prompt = _task(executor).prompt
    assert rule in prompt
    assert prompt.index("solo ejecuta la CI") < prompt.index("Trabajas en una copia sin historial")


# Nothing to ask, no call (amendment of 0.31.0 of ADR-0010).


def test_with_nothing_found_on_its_lines_the_refactor_is_not_called(tmp_path: Path) -> None:
    """Everything measured, nothing named: no call, no prompt, no event, no evidence."""
    elsewhere = FunctionComplexity("src/otro.py", "f", 1, 14, 9)
    over = OverLimit(10, (elsewhere,))
    baseline = {
        "complexity": Measure(misses=(("excess", 4), ("peak", 4)), findings=over),
        **_repeated(),
    }

    res, executor, event_log = _skipped(
        tmp_path, controls=[_COMPLEXITY, _DUPLICATION], baseline=baseline
    )

    assert res == RefactorSkipped("no_findings", Outside(1, 0))
    executor.run.assert_not_called()
    event_log.append.assert_not_called()
    assert not (tmp_path / ".lictor").exists()


def test_without_a_control_of_the_code_the_refactor_is_not_called(tmp_path: Path) -> None:
    res, executor, _ = _skipped(tmp_path)

    assert res == RefactorSkipped("no_measures", Outside())
    executor.run.assert_not_called()


def test_the_refactor_hears_the_guarded_tests_that_arent_greens(tmp_path: Path) -> None:
    """A1 (0.33.0, M6)."""
    _, executor, _, _ = _execute(tmp_path, AgentResult(status="ok"), guarded_ids=["IVA-003"])

    assert "- El código ya cumple IVA-003, que espera que una persona lo afirme" in (
        _task(executor).prompt
    )


def test_the_refactor_hears_the_scoped_hints_of_its_scenario_for_its_role(tmp_path: Path) -> None:
    """0.34.0: those of its feature file that are for the refactor."""
    scoped = (
        ScopedHint(("features/iva.feature",), "Para el refactor.", ("refactor",)),
        ScopedHint(("features/iva.feature",), "Para el implementador.", ("implement",)),
        ScopedHint(("features/nif.feature",), "De otro fichero."),
    )

    _, executor, _, _ = _execute(tmp_path, AgentResult(status="ok"), scoped_hints=scoped)

    prompt = _task(executor).prompt
    assert (
        "Contexto del proyecto: Contexto.\nContexto de estos escenarios:\nPara el refactor.\n"
        in (prompt)
    )
    assert "Para el implementador." not in prompt
    assert "De otro fichero." not in prompt
    assert "{contexto_con_alcance}" not in prompt


# The threshold is the goal, and what stays open has a reason (0.36.0).


def test_the_refactor_hears_how_to_leave_a_finding_open_and_to_delete(tmp_path: Path) -> None:
    _, executor, _, _ = _execute(
        tmp_path, AgentResult(status="ok"), controls=[_COMPLEXITY], baseline=_over(12, 3)
    )

    task = _task(executor)
    assert "Cada una es tu objetivo: tiene que quedar en 10 o menos." in task.prompt
    assert 'terminando tu respuesta con una línea `LICTOR: OPEN {"C1": "<motivo' in task.prompt
    [remove] = [t for t in task.allowed_tools if t.endswith("lictor_remove.py:*)")]
    command = remove.removeprefix("Bash(").removesuffix(":*)")
    assert f"- Para borrar un fichero, ejecuta `{command} <ruta> [<ruta>…]`" in task.prompt
    # 0.37.0: a green's refactor has no phase, and Lictor's skill stays out of it.
    assert (task.phase, task.excluded_skills) == (None, LICTOR_SKILLS)
    # What Bash admits is written from the same rules the call gets (0.36.0).
    assert f"Lictor te concede en Bash las órdenes que empiezan por: `{command}`." in task.prompt


def test_the_reasons_it_declares_are_kept_only_for_the_ids_it_was_shown(tmp_path: Path) -> None:
    answer = AgentResult(
        status="ok",
        declared_open=OpenDeclaration((("C1", "bajarla rompe la API"), ("Z9", "inventado"))),
    )

    res, _, _, _ = _execute(tmp_path, answer, controls=[_COMPLEXITY], baseline=_over(12, 3))

    assert res.declared == {"C1": "bajarla rompe la API"}


def test_a_file_the_green_added_with_a_scratch_name_is_asked_to_be_renamed(
    tmp_path: Path,
) -> None:
    """aip §22.4: `tests/unit/test_tmp_probe.py` stayed; a test file is renamed, not deleted."""
    _, executor, _, _ = _execute(
        tmp_path,
        AgentResult(status="ok"),
        controls=[_COMPLEXITY],
        baseline=_over(12, 3),
        added=["tests/unit/test_tmp_probe.py"],
    )

    task = _task(executor)
    assert "- N1 tests/unit/test_tmp_probe.py" in task.prompt
    assert "Un fichero de tests se renombra o se integra en otro, nunca se borra" in task.prompt


def test_two_clone_families_between_the_same_files_show_their_own_ids(tmp_path: Path) -> None:
    """Looked up by a key of their files alone, both showed as `D2` and `D1` never appeared."""
    first = Clone(
        (CloneOccurrence("src/iva.py", 1, 5, 0, 60), CloneOccurrence("src/b.py", 1, 5, 0, 60))
    )
    second = Clone(
        (CloneOccurrence("src/iva.py", 10, 15, 0, 60), CloneOccurrence("src/b.py", 20, 25, 0, 60))
    )

    _, executor, _, _ = _execute(
        tmp_path,
        AgentResult(status="ok"),
        controls=[_DUPLICATION],
        baseline=_repeated(first, second),
    )

    prompt = _task(executor).prompt
    assert "- D1 src/iva.py:1-5 y src/b.py:1-5" in prompt
    assert "- D2 src/iva.py:10-15 y src/b.py:20-25" in prompt


def test_a_scratch_name_outside_what_the_agent_may_write_is_not_asked(tmp_path: Path) -> None:
    """A feature, the driver's file or a document is no agent's to rename (0.36.0)."""
    _, executor, _, _ = _execute(
        tmp_path,
        AgentResult(status="ok"),
        controls=[_COMPLEXITY],
        baseline=_over(12, 3),
        added=["features/debug_mode.feature", "tests/acceptance/test_debug.py", "docs/probe.md"],
    )

    prompt = _task(executor).prompt
    assert "nombre provisional" not in prompt
    assert "debug_mode" not in prompt


def test_the_refactor_hears_the_entry_points_beside_the_project_s_context(tmp_path: Path) -> None:
    point = EntryPoint("cli", "cli", EntryTarget("app.main", "main"), (), ("con la CLI",), "")
    _, executor, _, _ = _execute(tmp_path, AgentResult(status="ok"), entry_points=(point,))

    assert "\nPuntos de entrada: `cli` (`app.main:main`).\n" in _task(executor).prompt
