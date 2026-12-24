"""ConsolidateRun: one call of the consolidation at the end of the run (0.36.0)."""

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from lictor.application.ports import Clock, EventLog, Executor, SpecSource, Vcs
from lictor.application.skill import LICTOR_SKILLS
from lictor.application.usecases.consolidate_run import ConsolidateRun, ConsolidateRunRequest
from lictor.domain.complexity import OverLimit
from lictor.domain.consolidation import consolidation_scope
from lictor.domain.controls import CommandControl
from lictor.domain.duplication import Duplication
from lictor.domain.errors import SealTamperedError
from lictor.domain.hints import precedence_block
from lictor.domain.line_span import LineSpan
from lictor.domain.model import AgentResult, AgentTask, Event, OpenDeclaration, TreeChange
from lictor.domain.refactor import Measure
from lictor.domain.refactor_scope import CodePaths, refactor_scope
from lictor.domain.reports import Clone, CloneOccurrence, FunctionComplexity

_CODE = CodePaths(("src/",))
_COMPLEXITY = CommandControl(
    id="complexity",
    level="L1",
    run="complejidad {out}",
    report="complexity",
    mode="measure",
    limit=10,
)
_F = FunctionComplexity("src/iva.py", "calcula", 1, 14, 20)
_OUTSIDE = FunctionComplexity("src/viejo.py", "antiguo", 1, 18, 30)
_MEASURES = {"complexity": Measure(findings=OverLimit(10, (_F, _OUTSIDE)))}


def _scope() -> Any:
    changed = {"src/iva.py": (LineSpan(5, 6),), "src/quieto.py": (LineSpan(1, 3),)}
    findings = [m.findings for m in _MEASURES.values() if m.findings is not None]
    return consolidation_scope(refactor_scope(changed, _CODE, findings), _CODE)


def _execute(
    tmp_path: Path, result: AgentResult, **overrides: Any
) -> tuple[Any, MagicMock, MagicMock, MagicMock]:
    executor = MagicMock(spec=Executor)
    executor.run.return_value = result
    spec_source = MagicMock(spec=SpecSource)
    spec_source.verify_seal.return_value = overrides.pop("sealed", True)
    vcs = MagicMock(spec=Vcs)
    vcs.capture.return_value = "arbol"
    vcs.changes.return_value = overrides.pop(
        "changes", [TreeChange("src/iva.py", "100644", "100644")]
    )
    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-12-15T10:00:00Z"
    fields: dict[str, Any] = {
        "project_root": tmp_path,
        "run_id": "run",
        "attempt": 1,
        "attempts": 2,
        "base": "b" * 40,
        "scope": _scope(),
        "model": "m",
        "allowed_tools": [],
        "max_turns": 7,
        "timeout_s": 1,
        "paths_writable": ["src/", "tests/unit/"],
        "paths_protected": ["pyproject.toml"],
        "paths_driver": ["tests/acceptance/"],
        "suppressions": ["# noqa"],
        "green_ids": ["IVA-001", "IVA-002"],
        "check_commands": ["pruebas"],
        "hints": "Contexto.",
        "refactor_hints": "- Funciones cortas.",
        "controls": [_COMPLEXITY],
        "baseline": _MEASURES,
    }
    use_case = ConsolidateRun(vcs, executor, spec_source, event_log, clock)
    res = use_case.execute(ConsolidateRunRequest(**{**fields, **overrides}))
    return res, executor, event_log, vcs


def _task(executor: MagicMock) -> AgentTask:
    task = executor.run.call_args.args[0]
    assert isinstance(task, AgentTask)
    return task


def _events(event_log: MagicMock) -> list[Event]:
    return [call.args[0] for call in event_log.append.call_args_list]


def test_the_call_is_the_refactors_role_with_its_turns_and_evidence_of_its_own(
    tmp_path: Path,
) -> None:
    res, executor, event_log, _ = _execute(tmp_path, AgentResult(status="ok"))

    task = _task(executor)
    assert task.role == "refactor"
    # 0.37.0: the harness is told it is the consolidation, and Lictor's skills stay out.
    assert (task.phase, task.excluded_skills) == ("consolidation", LICTOR_SKILLS)
    assert task.max_turns == 7
    assert task.raw_path == tmp_path / ".lictor" / "runs" / "run" / "consolidation" / "001.json"
    assert any("lictor_remove.py" in rule for rule in task.allowed_tools)
    started, finished = _events(event_log)
    assert (started.scenarioid, started.data["phase"]) == (None, "consolidation")
    assert (finished.scenarioid, finished.data["phase"]) == (None, "consolidation")
    assert finished.data["role"] == "refactor"
    assert (res.tree, res.changed, res.agent_signal) == ("arbol", True, "ok")


def test_the_consolidation_hears_the_cost_of_the_whole_acceptance(tmp_path: Path) -> None:
    """0.38.0: it has no scenario, so no `agent_whole`: only the cost, from ten seconds."""
    _, quick, _, _ = _execute(tmp_path, AgentResult(status="ok"))
    _, slow, _, _ = _execute(tmp_path, AgentResult(status="ok"), acceptance_ms=67_000)

    assert "tarda ahora" not in _task(quick).prompt
    assert "{bucle}" not in _task(quick).prompt
    assert (
        "- La aceptación entera tarda ahora unos 67 s, y Lictor la ejecuta cuando termines. "
        "Ejecútala una sola vez, al final.\n- Antes de terminar, comprueba tu trabajo"
    ) in _task(slow).prompt


def test_the_prompt_ranks_the_projects_instructions_above_the_quality_goals(
    tmp_path: Path,
) -> None:
    """0.37.0, P4 and C4: the consolidation gets the refactor's variant of the precedence."""
    _, executor, _, _ = _execute(tmp_path, AgentResult(status="ok"))

    prompt = _task(executor).prompt
    assert precedence_block("refactor") in prompt
    assert "las instrucciones del proyecto, después los objetivos de calidad" in prompt
    assert "(si falta una decisión, deja ese código como está)" in prompt
    assert "{precedencia}" not in prompt
    assert "{conventions}" not in prompt


def test_the_prompt_asks_for_the_works_findings_in_the_files_that_hold_them(
    tmp_path: Path,
) -> None:
    _, executor, _, _ = _execute(tmp_path, AgentResult(status="ok"), base_ref="main")

    prompt = _task(executor).prompt
    assert "escribió el trabajo desde `main`" in prompt
    assert "Es el intento 1 de 2." in prompt
    assert "- C1 src/iva.py:1 `calcula`: 14" in prompt
    assert "en lo que escribió el trabajo, medida en la verificación de HEAD" in prompt
    assert "modificar los ficheros con un hallazgo de los que se nombran abajo (src/iva.py)" in (
        prompt
    )
    assert "src/quieto.py" not in prompt  # a file of the work with no finding is not its scope
    assert "Fuera de lo que escribió el trabajo hay 1 función por encima del límite" in prompt
    assert "antiguo" not in prompt  # counted, never named
    assert "este escenario" not in prompt
    assert "LICTOR: OPEN" in prompt
    assert "{" not in prompt.replace('{"C1"', "")


def test_a_discarded_attempt_is_told_to_the_next_one(tmp_path: Path) -> None:
    failure = {"failed_at": "L0-alcance", "error": "fuera de su alcance"}

    _, executor, _, _ = _execute(
        tmp_path, AgentResult(status="ok"), attempt=2, previous_failure=failure
    )

    prompt = _task(executor).prompt
    assert "El intento anterior se descartó en L0-alcance:\nfuera de su alcance" in prompt
    assert _task(executor).raw_path.name == "002.json"


def test_no_reason_a_refactor_declared_reaches_its_prompt(tmp_path: Path) -> None:
    """Only the person reads them (0.36.0, condition iii): nothing in the request carries one."""
    _, executor, _, _ = _execute(tmp_path, AgentResult(status="ok"))

    assert "motivo:" not in _task(executor).prompt


def test_the_reasons_it_declares_are_judged_against_the_ids_it_was_shown(tmp_path: Path) -> None:
    declared = OpenDeclaration((("C1", "cambiaría el comportamiento"), ("C9", "no existe")))

    res, _, _, _ = _execute(tmp_path, AgentResult(status="ok", declared_open=declared))

    assert res.declared == {"C1": "cambiaría el comportamiento"}


def test_a_call_that_changed_nothing_says_so(tmp_path: Path) -> None:
    res, _, _, _ = _execute(tmp_path, AgentResult(status="ok"), changes=[])

    assert res.changed is False


def test_a_seal_changed_outside_lictor_stops_it(tmp_path: Path) -> None:
    with pytest.raises(SealTamperedError):
        _execute(tmp_path, AgentResult(status="ok"), sealed=False)


def test_a_clone_of_the_work_is_asked_with_its_other_place(tmp_path: Path) -> None:
    clone = Clone(
        (
            CloneOccurrence("src/iva.py", 5, 12, 0, 60),
            CloneOccurrence("src/viejo.py", 40, 47, 0, 60),
        )
    )
    measures = {"clones": Measure(findings=Duplication(50, 120, (clone,)))}
    changed = {"src/iva.py": (LineSpan(5, 6),)}
    scope = consolidation_scope(
        refactor_scope(changed, _CODE, [measures["clones"].findings]), _CODE
    )
    control = CommandControl(
        id="clones", level="L1", run="repetido {out}", report="duplication", mode="measure"
    )

    _, executor, _, _ = _execute(
        tmp_path, AgentResult(status="ok"), scope=scope, baseline=measures, controls=[control]
    )

    prompt = _task(executor).prompt
    assert "D1 " in prompt
    assert "un clon de los que se nombran abajo (src/iva.py, src/viejo.py)" in prompt
