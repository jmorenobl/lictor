"""ADR-0026 (S32, S73, S77): a person's test waits for the scenario that brings its piece.

The project has a control of the person's, blocking in every attempt, with two tests that skip
with `lictor: espera a <ID>` while their scenario isn't in `LICTOR_DUE`: one waits for IVA-002
and asks for its rate by a public name, `TIPO_REDUCIDO`; the other waits for IVA-003. Before the
run both wait, and the control passes.

IVA-001's implementation also meets IVA-003: before that collateral turns green without its
implementer, the blocking controls run again with IVA-003 due, and its test passes, so it is
green with no agent call. IVA-002's first implementation names the rate otherwise: due now, the
person's test runs and fails, the attempt is rejected by that control, and the retry, having
heard the test, names it as the person asked.

A second case holds a scenario the code already met at the seal: the person's test of IVA-002
fails with the code written before Lictor, so IVA-002 isn't green without its implementer, who
is called without a red of its own and makes the test pass (ADR-0026, point 6).
"""

from pathlib import Path

import pytest

from lictor.domain.model import AgentTask
from tests.integration.repro.conftest import ProjectFactory
from tests.integration.repro.harness import (
    DRIVER,
    DRIVER_PATH,
    GOOD_1,
    GOOD_2,
    GOOD_3,
    GOOD_LINES,
    MODULE_PATH,
    UNIT_TEST,
    Agent,
    Outcome,
    error_block,
    events_of,
    false_greens,
    git,
    good_impl,
    green_commits,
    green_ids,
    quarantined,
    run_lictor,
    write,
)

PERSON_DIR = "tests/personas"
PERSON_CONTROL = {
    "id": "personas",
    "level": "L2",
    "run": f"uv run pytest {PERSON_DIR} -q -p no:cacheprovider --junitxml {{out}}",
    "report": "junit",
    "mode": "block",
    "stage": "attempt",
}
# Empty is not absent: without the variable, as in the project's CI, every test runs.
_WAITS = (
    "import os\n\nimport pytest\n\nimport iva\n\n\n"
    "def _espera(escenario: str) -> None:\n"
    '    due = os.environ.get("LICTOR_DUE")\n'
    "    if due is not None and escenario not in due.split():\n"
    '        pytest.skip(f"lictor: espera a {escenario}")\n'
)
REDUCED_TEST = (
    f'"""Lo que la persona pide del IVA reducido."""\n\n{_WAITS}\n\n'
    "def test_el_tipo_reducido_es_publico() -> None:\n"
    '    _espera("IVA-002")\n'
    "    assert iva.TIPO_REDUCIDO == 0.10\n"
)
NEGATIVE_TEST = (
    f'"""Lo que la persona pide de un importe negativo."""\n\n{_WAITS}\n\n'
    "def test_un_importe_negativo_se_rechaza() -> None:\n"
    '    _espera("IVA-003")\n'
    "    assert iva.negativo(-1) is True\n"
)

# IVA-001's green, which meets IVA-003 too: the last stub, `negativo`, is written.
_HEAD, _, _TAIL = GOOD_1.rpartition("raise NotImplementedError")
GENERAL_AND_NEGATIVE = f"{_HEAD}{GOOD_LINES['IVA-003']}{_TAIL}"
_REDUCED = GENERAL_AND_NEGATIVE.replace(
    "raise NotImplementedError", "return round(importe * (1 + {name}), 2)"
)


def _reduced(name: str) -> str:
    """IVA-002's green, with its rate under that name."""
    return f"{_REDUCED.format(name=name)}\n\n{name} = 0.10\n"


def _with_the_person_tests(root: Path) -> None:
    write(root, f"{PERSON_DIR}/test_reducido.py", REDUCED_TEST)
    write(root, f"{PERSON_DIR}/test_negativo.py", NEGATIVE_TEST)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "test: lo que la persona espera de IVA-002 e IVA-003")


@pytest.mark.mechanism("oracle/person-tests", pr=True)
def test_a_person_test_runs_with_its_scenario_and_proves_a_collateral_again(
    make_project: ProjectFactory,
) -> None:
    root = make_project(extra_controls=[PERSON_CONTROL])
    _with_the_person_tests(root)

    def impl(task: AgentTask, scenario_id: str, attempt: int) -> None:
        if scenario_id == "IVA-001":
            write(task.cwd, MODULE_PATH, GENERAL_AND_NEGATIVE)
        elif scenario_id == "IVA-002":
            name = "TIPO_IVA_REDUCIDO" if attempt == 1 else "TIPO_REDUCIDO"
            write(task.cwd, MODULE_PATH, _reduced(name))
        else:
            good_impl(task, scenario_id, attempt)

    agent = Agent(impl=impl)
    outcome = run_lictor(root, agent)

    assert outcome == Outcome(0), outcome
    assert sorted(green_ids(root)) == ["IVA-001", "IVA-002", "IVA-003"]
    assert quarantined(root) == []
    assert false_greens(root) == []

    # IVA-003 turned green with IVA-001, after a second run with it due: no agent call.
    assert "IVA-003" not in agent.calls
    commits = dict((sid, sha) for sha, sid in green_commits(root))
    assert "Lictor-Collateral" in git(root, "log", "-1", "--format=%B", commits["IVA-003"])
    verified = [e["data"] for e in events_of(root, "verify.finished") if e["data"].get("ok")]
    waited = [data["waited"] for data in verified if data.get("waited")]
    assert [(w["candidates"], w["held"]) for w in waited] == [(["IVA-003"], {})]
    (report,) = (root / waited[0]["evidence"]).glob("personas.xml")
    second = report.read_text(encoding="utf-8")
    assert "test_un_importe_negativo_se_rechaza" in second
    assert "espera a IVA-003" not in second

    # IVA-002's implementer heard the test that waits for it; its first attempt failed on it.
    assert agent.calls.count("IVA-002") == 2
    first, retry = agent.prompts["IVA-002"]
    assert "Estos tests de la persona esperan a este escenario" in first
    assert "test_reducido" in first
    rejected = [
        e["data"]
        for e in events_of(root, "verify.finished")
        if e["scenarioid"] == "IVA-002" and not e["data"].get("ok")
    ]
    assert [data["failed_at"] for data in rejected] == ["personas"]
    assert "TIPO_REDUCIDO" in error_block(retry)

    report_md = (root / ".lictor" / "report.md").read_text(encoding="utf-8")
    section = report_md.split("## Tests de la persona")[1].split("\n## ")[0]
    assert "- **personas**: ninguno sigue esperando; 2 casos dejaron de esperar" in section
    assert "- Segunda pasada de IVA-001, intento 1: probó IVA-003" in section


_RATE = "\nTIPO_REDUCIDO = 0.10\n"


@pytest.mark.mechanism("oracle/person-tests")
def test_an_already_met_scenario_a_persons_test_fails_with_is_implemented_without_a_red(
    make_project: ProjectFactory,
) -> None:
    """M18 of the review of 0.34.0 B: held at the seal, picked next, and judged with no red."""
    root = make_project(extra_controls=[PERSON_CONTROL])
    _with_the_person_tests(root)
    # IVA-001 and IVA-002 met before Lictor, without the rate the person's test asks for.
    write(root, MODULE_PATH, GOOD_2)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "feat: IVA general y reducido, antes de Lictor")

    def driver(task: AgentTask, _attempt: int) -> None:
        write(task.cwd, DRIVER_PATH, DRIVER)
        write(task.cwd, "tests/unit/test_smoke.py", UNIT_TEST)

    def impl(task: AgentTask, scenario_id: str, _attempt: int) -> None:
        write(task.cwd, MODULE_PATH, (GOOD_2 if scenario_id == "IVA-002" else GOOD_3) + _RATE)

    agent = Agent(driver=driver, impl=impl)
    outcome = run_lictor(root, agent)

    assert outcome == Outcome(0), outcome
    assert agent.calls == ["driver", "IVA-002", "IVA-003"]
    assert sorted(green_ids(root)) == ["IVA-001", "IVA-002", "IVA-003"]
    assert false_greens(root) == []
    [sealed] = events_of(root, "driver.sealed")
    assert sealed["data"]["already_met"] == ["IVA-001"]
    assert sealed["data"]["waited"]["held"] == {"IVA-002": "falla"}
    [measured] = events_of(root, "driver.measured")
    assert "IVA-002" not in measured["data"]["red"], "no red of its own"
    implemented = [
        e["data"]
        for e in events_of(root, "verify.finished")
        if e["scenarioid"] == "IVA-002" and e["data"].get("ok")
    ]
    assert len(implemented) == 1
    commits = dict((sid, sha) for sha, sid in green_commits(root))
    assert "Lictor-Collateral" not in git(root, "log", "-1", "--format=%B", commits["IVA-002"])
