"""The repository's scripts, loaded by path because they aren't part of the package."""

import ast
import importlib.util
import json
import re
import stat
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any, NamedTuple

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
FAKE_TOOL = """#!/bin/sh
echo "$0 $*" >> "{log}"
case "$1" in
  export)
    while [ "$1" != "--output-file" ]; do shift; done
    echo "paquete==1.0" > "$2"
    ;;
  pip-audit)
    cat "$3" >> "{log}"
    exit {audit_exit}
    ;;
esac
"""


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / "scripts" / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fake_tools(tmp_path: Path, audit_exit: int) -> Path:
    log = tmp_path / "llamadas"
    for name in ("uv", "uvx"):
        tool = tmp_path / name
        tool.write_text(FAKE_TOOL.format(log=log, audit_exit=audit_exit), encoding="utf-8")
        tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    return log


@pytest.mark.parametrize("audit_exit", [0, 1])
def test_the_audit_reads_the_locked_requirements_and_reports_their_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, audit_exit: int
) -> None:
    log = _fake_tools(tmp_path, audit_exit)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")

    assert _load("audit_dependencies").main(accepted=()) == audit_exit

    calls = log.read_text(encoding="utf-8")
    assert "export --frozen --no-emit-project --format requirements-txt" in calls
    assert "pip-audit -r" in calls
    assert "--disable-pip --require-hashes" in calls
    assert "paquete==1.0" in calls, "pip-audit debía leer lo exportado de uv.lock"


def test_the_audit_stops_if_the_export_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "uv").write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
    (tmp_path / "uv").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")

    with pytest.raises(subprocess.CalledProcessError):
        _load("audit_dependencies").main(accepted=())


def _accepted(version: str) -> tuple[object, ...]:
    module = _load("audit_dependencies")
    return (module.Accepted("Paquete", version, ("PYSEC-1", "GHSA-2"), "sin arreglo"),)


def test_an_accepted_advisory_is_ignored_for_the_locked_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = _fake_tools(tmp_path, 0)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")

    assert _load("audit_dependencies").main(accepted=_accepted("1.0")) == 0

    assert "--ignore-vuln PYSEC-1 --ignore-vuln GHSA-2" in log.read_text(encoding="utf-8")


@pytest.mark.parametrize("version", ["0.9", "1.1"])
def test_an_accepted_advisory_expires_when_the_lock_moves(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    version: str,
) -> None:
    log = _fake_tools(tmp_path, 0)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")

    assert _load("audit_dependencies").main(accepted=_accepted(version)) == 1

    assert "pip-audit" not in log.read_text(encoding="utf-8"), "no debía auditar con la excepción"
    assert f"Paquete=={version} ya no está en uv.lock (está 1.0)" in capsys.readouterr().err


def test_the_accepted_advisories_match_the_lock() -> None:
    module = _load("audit_dependencies")
    lock = (REPO_ROOT / "uv.lock").read_text(encoding="utf-8")
    for entry in module.ACCEPTED:
        assert f'name = "{entry.package}"\nversion = "{entry.version}"' in lock, entry
        assert entry.ids, entry
        assert entry.reason, entry


# What `mutmut results --all true` lists: three killed, one survived, one never checked.
RESULTS = (
    "    lictor.domain.rules.x_f__mutmut_1: killed\\n"
    "    lictor.domain.rules.x_f__mutmut_2: killed\\n"
    "    lictor.domain.rules.xǁAǁg__mutmut_1: survived\\n"
    "    lictor.domain.model.x_h__mutmut_1: killed\\n"
    "    lictor.domain.model.x_h__mutmut_2: not checked\\n"
)
FAKE_MUTMUT = """#!/bin/sh
echo "$*" >> llamadas
case "$1" in
  run) exit {run_exit} ;;
  results) printf '{results}' ;;
esac
"""


def _fake_mutmut(tmp_path: Path, run_exit: int = 0, results: str = RESULTS) -> Path:
    tool = tmp_path / "mutmut"
    tool.write_text(FAKE_MUTMUT.format(run_exit=run_exit, results=results), encoding="utf-8")
    tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    return tool


@pytest.mark.parametrize("run_exit", [0, 3])
def test_mutation_score_counts_every_mutant_and_keeps_the_pass_exit_code(
    tmp_path: Path, run_exit: int
) -> None:
    tool = _fake_mutmut(tmp_path, run_exit)
    report = tmp_path / "informe" / "score.json"
    report.parent.mkdir()
    report.write_text("viejo", encoding="utf-8")

    code = _load("mutation_score").main([str(report)], mutmut=[str(tool)], root=tmp_path)

    assert code == run_exit
    calls = (tmp_path / "llamadas").read_text(encoding="utf-8")
    assert calls == "run --max-children 4\nresults --all true\n"
    counts = json.loads(report.read_text(encoding="utf-8"))
    assert (counts["killed"], counts["survived"], counts["total"]) == (3, 1, 5)
    assert counts["no_tests"] == counts["timeout"] == counts["skipped"] == 0
    survivors = report.with_name("mutation-survivors.txt").read_text(encoding="utf-8")
    assert survivors == (
        "    lictor.domain.rules.xǁAǁg__mutmut_1: survived\n"
        "    lictor.domain.model.x_h__mutmut_2: not checked\n"
    )


def test_mutation_score_counts_as_mutmut_exports_them() -> None:
    """The keys and outcomes of `mutmut export-cicd-stats`: what isn't one counts in total alone."""
    script = _load("mutation_score")
    statuses = [
        "killed", "survived", "no tests", "skipped", "suspicious", "timeout",
        "check was interrupted by user", "segfault", "not checked", "caught by type check",
    ]  # fmt: skip

    assert script.counts_of(statuses) == {
        "killed": 1,
        "survived": 1,
        "no_tests": 1,
        "skipped": 1,
        "suspicious": 1,
        "timeout": 1,
        "check_was_interrupted_by_user": 1,
        "segfault": 1,
        "total": 10,
    }


def test_the_mutation_pass_is_bounded_in_memory_and_in_workers(tmp_path: Path) -> None:
    """A runaway mutant gets a MemoryError instead of filling the machine (2026-11-16, 13,8 GB)."""
    tool = tmp_path / "mutmut"
    tool.write_text(
        FAKE_MUTMUT.format(run_exit=0, results=RESULTS).replace(
            'echo "$*" >> llamadas', 'echo "$*" >> llamadas\n[ "$1" = run ] && ulimit -d > limite'
        ),
        encoding="utf-8",
    )
    tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    script = _load("mutation_score")

    script.main([str(tmp_path / "score.json")], mutmut=[str(tool)], root=tmp_path)

    calls = (tmp_path / "llamadas").read_text(encoding="utf-8").splitlines()
    assert calls[0] == f"run --max-children {script.MAX_CHILDREN}"
    if sys.platform == "linux":
        limit_kb = int((tmp_path / "limite").read_text(encoding="utf-8"))
        assert limit_kb == script.WORKER_MEMORY // 1024
    assert script.MAX_CHILDREN * script.WORKER_MEMORY <= 6 * 1024**3


def test_mutation_score_leaves_no_report_when_nothing_was_listed(tmp_path: Path) -> None:
    report = tmp_path / "score.json"
    report.write_text("viejo", encoding="utf-8")

    code = _load("mutation_score").main([str(report)], mutmut=["false"], root=tmp_path)

    assert code == 1
    assert not report.exists()


FAILED_LISTING = """#!/bin/sh
case "$1" in
  results) echo "    lictor.domain.rules.x_f__mutmut_1: killed"; exit 4 ;;
esac
"""


def test_mutation_score_does_not_pass_off_an_old_score_when_the_listing_fails(
    tmp_path: Path,
) -> None:
    tool = tmp_path / "mutmut"
    tool.write_text(FAILED_LISTING, encoding="utf-8")
    tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    report = tmp_path / "score.json"
    report.write_text('{"killed": 3, "total": 3}', encoding="utf-8")
    report.with_name("mutation-survivors.txt").write_text("de otra pasada", encoding="utf-8")

    code = _load("mutation_score").main([str(report)], mutmut=[str(tool)], root=tmp_path)

    assert code == 4
    assert not report.exists()
    assert not report.with_name("mutation-survivors.txt").exists()


def test_mutation_score_fails_if_the_listing_is_empty(tmp_path: Path) -> None:
    report = tmp_path / "score.json"

    code = _load("mutation_score").main([str(report)], mutmut=["true"], root=tmp_path)

    assert code == 1
    assert not report.exists()


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["score.json", "otro"],
        ["score.json", "--parte", "1/2"],
        ["score.json", "--shard", "0/2"],
        ["score.json", "--shard", "3/2"],
        ["score.json", "--shard", "1-2"],
        ["score.json", "--shard"],
    ],
)
def test_mutation_score_needs_the_report_path_and_a_valid_shard(argv: list[str]) -> None:
    assert _load("mutation_score").main(argv) == 2


# Two mutated modules of very different weight, and a third that is light.
HEAVY = "def f(x):\n" + "".join(f"    x = x + {i}\n" for i in range(40)) + "    return x\n"
LIGHT = "def h(x):\n    return x + 1\n"
SHARDED = """[tool.mutmut]
source_paths = ["src/lictor/domain/", "src/lictor/application/events.py"]
"""


def _mutated_project(tmp_path: Path) -> Path:
    for path, source in (
        ("src/lictor/domain/__init__.py", ""),
        ("src/lictor/domain/rules.py", HEAVY),
        ("src/lictor/domain/model.py", LIGHT),
        ("src/lictor/application/events.py", LIGHT.replace("h", "e")),
    ):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(source, encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(SHARDED, encoding="utf-8")
    return tmp_path


SHARD_RESULTS = RESULTS + "    lictor.application.events.x_e__mutmut_1: survived\\n"


@pytest.mark.parametrize(
    ("shard", "modules", "counts"),
    [
        ("1/2", ["lictor.domain.rules"], (2, 1, 3)),
        ("2/2", ["lictor.application.events", "lictor.domain.model"], (1, 1, 3)),
    ],
)
def test_a_shard_runs_and_counts_only_the_mutants_of_its_modules(
    tmp_path: Path, shard: str, modules: list[str], counts: tuple[int, int, int]
) -> None:
    root = _mutated_project(tmp_path)
    tool = _fake_mutmut(root, results=SHARD_RESULTS)
    report = root / "score.json"

    code = _load("mutation_score").main(
        [str(report), "--shard", shard], mutmut=[str(tool)], root=root
    )

    assert code == 0
    run = (root / "llamadas").read_text(encoding="utf-8").splitlines()[0]
    patterns = [f"{m}.{prefix}*" for m in modules for prefix in ("x_", "xǁ")]
    assert run == " ".join(["run", "--max-children", "4", *patterns])
    found = json.loads(report.read_text(encoding="utf-8"))
    assert (found["killed"], found["survived"], found["total"]) == counts
    survivors = report.with_name("mutation-survivors.txt").read_text(encoding="utf-8")
    assert {line.strip().rsplit(".", 1)[0] for line in survivors.splitlines()} <= set(modules)


def test_a_mutant_of_a_module_no_shard_names_fails_the_shard(tmp_path: Path) -> None:
    root = _mutated_project(tmp_path)
    tool = _fake_mutmut(root, results=RESULTS + "    lictor.otro.x_z__mutmut_1: killed\\n")
    report = root / "score.json"

    code = _load("mutation_score").main(
        [str(report), "--shard", "1/2"], mutmut=[str(tool)], root=root
    )

    assert code == 1
    assert not report.exists()


def test_the_shards_split_every_module_once_by_weight() -> None:
    script = _load("mutation_score")
    weights = {"a": 10, "b": 7, "c": 5, "d": 3, "e": 3, "f": 1}

    split = script.shards(weights, 2)

    assert split == [["a", "d", "f"], ["b", "c", "e"]]
    assert sorted(m for shard in split for m in shard) == sorted(weights)
    assert script.shards(weights, 1) == [sorted(weights)]
    split = script.shards(weights, 3)
    assert split == [["a"], ["b", "e"], ["c", "d", "f"]]
    assert sorted(m for shard in split for m in shard) == sorted(weights)


def test_the_weight_of_a_module_is_the_nodes_of_its_functions(tmp_path: Path) -> None:
    root = _mutated_project(tmp_path)
    (root / "src/lictor/domain/model.py").write_text(
        '"""Un docstring largo que no se muta."""\nX = 1\n\n\nclass A:\n'
        "    def m(self):\n        def inner():\n            return 1\n        return inner\n",
        encoding="utf-8",
    )

    weights = _load("mutation_score").mutated_modules(root)

    # The empty `__init__.py` of `lictor.domain` has no mutants.
    assert set(weights) == {
        "lictor.domain.rules",
        "lictor.domain.model",
        "lictor.application.events",
    }
    assert weights["lictor.domain.rules"] > weights["lictor.application.events"] > 0
    method = ast.parse("def m(self):\n    def inner():\n        return 1\n    return inner\n").body[
        0
    ]
    assert weights["lictor.domain.model"] == sum(1 for _ in ast.walk(method))


JUNIT = """<?xml version="1.0"?>
<testsuites><testsuite name="pytest">
  <testcase classname="tests.unit.test_rules" name="test_fast" time="0.01"/>
  <testcase classname="tests.integration.test_cli" name="test_slow[a]" time="12.5"/>
  <testcase classname="tests.integration.test_cli" name="test_slower" time="30"/>
  <testcase classname="tests.integration.repro.test_baseline" name="test_c0" time="48.6"/>
  <testcase classname="tests.unit.test_rules" name="test_just_under" time="10"/>
</testsuite></testsuites>
"""


def _job(name: str, created: str, started: str, completed: str | None) -> dict[str, object]:
    return {
        "name": name,
        "created_at": f"2026-11-12T11:{created}Z",
        "started_at": f"2026-11-12T11:{started}Z",
        "completed_at": f"2026-11-12T11:{completed}Z" if completed else None,
    }


JOBS = {
    "jobs": [
        _job("Puertas (ubuntu-24.04, Python 3.12)", "00:00", "00:06", "01:06"),
        _job("Repro (macos-15, Python 3.14, parte 1 de 4)", "00:00", "10:00", "21:00"),
        _job("Lictor se verifica a sí mismo", "00:00", "00:06", "05:06"),
        _job("Mutación", "00:00", "00:06", "10:36"),
        _job("Presupuesto", "00:00", "21:10", None),
    ]
}


def test_slow_tests_names_only_the_cases_outside_repro_over_the_limit() -> None:
    warnings = _load("ci_budget").slow_tests(JUNIT)

    assert warnings == [
        "tests.integration.test_cli::test_slow[a] tarda 12.5 s: más de 10 s sin la marca repro",
    ]


def test_a_case_outside_repro_from_30_s_on_is_too_slow_and_repro_never_is() -> None:
    errors = _load("ci_budget").too_slow_tests(JUNIT)

    assert errors == [
        "tests.integration.test_cli::test_slower tarda 30.0 s: desde 30 s sin la marca repro "
        "falla; bájalo de nivel, o márcalo repro con su motivo",
    ]


def test_a_job_over_its_budget_warns_and_its_queue_is_shown_apart() -> None:
    budget = _load("ci_budget")
    jobs = budget.finished_jobs(JOBS)

    assert [job.name for job in jobs] == [
        "Puertas (ubuntu-24.04, Python 3.12)",
        "Repro (macos-15, Python 3.14, parte 1 de 4)",
        "Lictor se verifica a sí mismo",
        "Mutación",
    ]
    assert budget.job_warnings(jobs) == [
        "Repro (macos-15, Python 3.14, parte 1 de 4): 11.0 min, presupuesto 10 min "
        "(cola aparte: 10.0 min)",
        "Mutación: 10.5 min, presupuesto 10 min (cola aparte: 0.1 min)",
    ]


def test_the_queue_alone_never_breaks_the_critical_path() -> None:
    budget = _load("ci_budget")
    queued = {"jobs": [_job("Puertas (macos-15, Python 3.14)", "00:00", "30:00", "32:00")]}

    assert budget.job_warnings(budget.finished_jobs(queued)) == []


def test_a_critical_path_over_its_budget_warns() -> None:
    budget = _load("ci_budget")
    slow = {"jobs": [_job("Otro trabajo", "00:00", "00:00", "13:00")]}

    assert budget.job_warnings(budget.finished_jobs(slow)) == [
        "Camino crítico sin cola: 13.0 min, presupuesto 12 min"
    ]


def test_the_summary_shows_every_job_and_the_path_with_and_without_queue() -> None:
    budget = _load("ci_budget")

    text = budget.summary(budget.finished_jobs(JOBS))

    assert "| Repro (macos-15, Python 3.14, parte 1 de 4) | 11.0 | 10.0 | 10 |" in text
    assert "| Lictor se verifica a sí mismo | 5.0 | 0.1 | 6 |" in text
    assert "| Mutación | 10.5 | 0.1 | 10 |" in text
    assert text.endswith("Camino crítico: 11.0 min sin cola (presupuesto 12), 21.0 min con ella.\n")


def test_jobs_warns_writes_the_summary_and_still_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps(JOBS), encoding="utf-8")
    step_summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(step_summary))

    code = _load("ci_budget").main(["jobs", str(jobs)])

    assert code == 0
    assert capsys.readouterr().out.startswith("::warning::Repro (macos-15")
    assert "Camino crítico" in step_summary.read_text(encoding="utf-8")


def test_slow_tests_warns_and_fails_only_from_the_limit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("RUNNER_OS", raising=False)  # macOS's runner has its own limit
    junit = tmp_path / "junit.xml"
    junit.write_text(JUNIT, encoding="utf-8")

    assert _load("ci_budget").main(["slow-tests", str(junit)]) == 1
    out = capsys.readouterr().out
    assert (out.count("::warning::"), out.count("::error::")) == (1, 1)

    junit.write_text(JUNIT.replace('time="30"', 'time="29.9"'), encoding="utf-8")
    assert _load("ci_budget").main(["slow-tests", str(junit)]) == 0
    assert capsys.readouterr().out.count("::warning::") == 2


def test_macos_fails_a_slow_test_only_from_its_own_limit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """macOS runs the same steps up to 4 times slower: 30 s there is no wrong level."""
    junit = tmp_path / "junit.xml"
    junit.write_text(JUNIT.replace('time="30"', 'time="59.9"'), encoding="utf-8")
    monkeypatch.setenv("RUNNER_OS", "macOS")

    assert _load("ci_budget").main(["slow-tests", str(junit)]) == 0
    assert capsys.readouterr().out.count("::warning::") == 2

    junit.write_text(JUNIT.replace('time="30"', 'time="60"'), encoding="utf-8")
    assert _load("ci_budget").main(["slow-tests", str(junit)]) == 1
    assert capsys.readouterr().out.count("::error::") == 1
    assert _load("ci_budget").slow_test_limit("Linux") == 30.0


def test_ci_budget_needs_a_known_command_and_a_path() -> None:
    budget = _load("ci_budget")

    assert budget.main([]) == 2
    assert budget.main(["otro", "x"]) == 2


def test_the_ci_names_match_the_budgets() -> None:
    """A renamed job would silently lose its budget."""
    workflows = REPO_ROOT / ".github" / "workflows"
    names = [
        name
        for file in ("ci.yml", "suite-completa.yml")
        for job in yaml.safe_load((workflows / file).read_text(encoding="utf-8"))["jobs"].values()
        if "name" in job
        for name in _named_by_os(job)
    ]
    budgeted = [prefix for prefix, _ in _load("ci_budget").JOB_BUDGETS_MIN]

    assert all(any(name.startswith(prefix) for name in names) for prefix in budgeted), names


def _named_by_os(job: dict[str, Any]) -> list[str]:
    """A job's name with each OS of its matrix, which a budget may name."""
    matrix = job.get("strategy", {}).get("matrix", {})
    systems = {str(cell["os"]) for cell in matrix.get("include", []) if "os" in cell}
    systems |= {str(os_name) for os_name in matrix.get("os", [])}
    name = str(job["name"])
    if "${{ matrix.os }}" not in name or not systems:
        return [name]
    return [name.replace("${{ matrix.os }}", os_name) for os_name in sorted(systems)]


def test_each_os_of_the_gates_has_a_cut_of_its_own_budget() -> None:
    """The cut is about 2.5 times the budget: macOS is slower than the runners usually differ."""
    ci = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))
    budget = _load("ci_budget")

    for job in (ci["jobs"]["gates"], ci["jobs"]["gates-macos"]):
        assert job["timeout-minutes"] == round(2.5 * budget.budget_of(str(job["name"]))), job


def test_macos_runs_the_same_steps_as_linux() -> None:
    """macOS left the pull request for master, not the steps it runs."""
    jobs = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))[
        "jobs"
    ]

    for linux, macos in (("gates", "gates-macos"), ("repro", "repro-macos")):
        assert jobs[macos]["steps"] == jobs[linux]["steps"], macos
        assert jobs[macos]["runs-on"].startswith("macos"), macos
        assert jobs[linux]["runs-on"].startswith("ubuntu"), linux
    assert jobs["repro-macos"]["strategy"] == jobs["repro"]["strategy"]


def _answer(code: int, out: str = "", err: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["gh", "api"], code, out, err)


def test_the_api_is_asked_again_after_a_failure_and_its_answer_used() -> None:
    budget = _load("ci_budget")
    answers = [_answer(1, err="gh: HTTP 502: Bad Gateway"), _answer(0, out=json.dumps(JOBS))]
    asked: list[str] = []
    waits: list[float] = []

    def ask(endpoint: str) -> subprocess.CompletedProcess[str]:
        asked.append(endpoint)
        return answers.pop(0)

    fetched = budget.fetch_jobs("repos/r/x", ask=ask, wait=waits.append)

    assert fetched == JOBS
    assert asked == ["repos/r/x", "repos/r/x"]
    assert waits == [budget.API_RETRY_WAITS_S[0]]


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (_answer(1, err="algo\ngh: HTTP 502: Bad Gateway\n"), "gh: HTTP 502: Bad Gateway"),
        (_answer(0, out="<html>502</html>"), "la respuesta no es JSON"),
        (_answer(0, out="[]"), "la respuesta no es un objeto JSON"),
        (_answer(1), "sin mensaje"),
    ],
)
def test_an_api_that_never_answers_well_gives_a_failure_with_its_last_reason(
    answer: subprocess.CompletedProcess[str], reason: str
) -> None:
    budget = _load("ci_budget")
    waits: list[float] = []

    fetched = budget.fetch_jobs("e", ask=lambda _: answer, wait=waits.append)

    assert fetched == budget.ApiFailure(attempts=3, reason=reason)
    assert waits == list(budget.API_RETRY_WAITS_S)
    assert "\n" not in fetched.warning
    assert "El presupuesto no se comprobó" in fetched.warning


def test_an_api_that_runs_out_of_time_is_asked_again() -> None:
    budget = _load("ci_budget")

    def ask(endpoint: str) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(["gh", "api", endpoint], budget.API_TIMEOUT_S)

    fetched = budget.fetch_jobs("e", ask=ask, wait=lambda _: None)

    assert fetched == budget.ApiFailure(attempts=3, reason="sin respuesta en 60 s")


def test_a_long_api_error_is_cut_for_its_annotation() -> None:
    budget = _load("ci_budget")

    fetched = budget.fetch_jobs("e", ask=lambda _: _answer(1, err="x" * 500), wait=lambda _: None)

    assert isinstance(fetched, budget.ApiFailure)
    assert len(fetched.reason) == 200
    assert fetched.reason.endswith("…")


def test_no_gh_at_all_is_the_job_s_own_failure_and_is_not_hidden() -> None:
    budget = _load("ci_budget")

    def ask(endpoint: str) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("gh")

    with pytest.raises(FileNotFoundError):
        budget.fetch_jobs("e", ask=ask, wait=lambda _: None)


def _fake_gh(tmp_path: Path, script: str) -> None:
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)


def _api_jobs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, Path]:
    budget = _load("ci_budget")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:/usr/bin:/bin")
    monkeypatch.setattr(budget, "API_RETRY_WAITS_S", (0.0, 0.0))
    step_summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(step_summary))
    return budget, step_summary


def test_api_jobs_warns_and_passes_when_the_api_keeps_failing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_gh(tmp_path, 'echo "gh: HTTP 502: Bad Gateway" >&2; exit 1')
    budget, step_summary = _api_jobs(tmp_path, monkeypatch)

    assert budget.main(["api-jobs", "repos/r/actions/runs/1/attempts/1/jobs"]) == 0
    out = capsys.readouterr().out
    assert out == (
        "::warning::Sin datos de los trabajos: la API de GitHub falló 3 veces "
        "(gh: HTTP 502: Bad Gateway). El presupuesto no se comprobó en esta ejecución.\n"
    )
    assert "Sin datos de los trabajos" in step_summary.read_text(encoding="utf-8")


def test_api_jobs_checks_the_budget_with_what_the_api_gives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    answer = tmp_path / "jobs.json"
    answer.write_text(json.dumps(JOBS), encoding="utf-8")
    _fake_gh(tmp_path, f'[ "$1 $2" = "api repos/r/jobs" ] && cat "{answer}"')
    budget, step_summary = _api_jobs(tmp_path, monkeypatch)

    assert budget.main(["api-jobs", "repos/r/jobs"]) == 0
    assert capsys.readouterr().out.startswith("::warning::Repro (macos-15")
    assert "Camino crítico" in step_summary.read_text(encoding="utf-8")


def test_the_ci_asks_the_api_through_the_script() -> None:
    """A step of its own around `gh api` failed the job on a 502, before the script ran."""
    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert 'ci_budget.py "$COMMAND"' in ci
    assert "'apart-jobs' || 'api-jobs'" in ci
    assert "gh api" not in ci


def _long_job(name: str, started: str, completed: str | None) -> dict[str, object]:
    """A job created at 10:00 that may run longer than an hour."""
    return {
        "name": name,
        "created_at": "2026-11-12T10:00:00Z",
        "started_at": f"2026-11-12T{started}:00Z",
        "completed_at": f"2026-11-12T{completed}:00Z" if completed else None,
    }


FULL_SUITE = {
    "jobs": [
        _long_job("Suite completa / Suite completa (macos-15, Python 3.12)", "10:05", "11:35"),
        _long_job("Suite completa / Suite completa (ubuntu-24.04, Python 3.13)", "10:01", "10:41"),
        _long_job("Suite completa / Presupuesto", "11:36", None),
    ]
}


def test_the_full_suite_has_a_budget_per_job_and_no_critical_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Its jobs run apart: only the one over 60 min warns, and no path of a pull request."""
    answer = tmp_path / "jobs.json"
    answer.write_text(json.dumps(FULL_SUITE), encoding="utf-8")
    _fake_gh(tmp_path, f'cat "{answer}"')
    budget, step_summary = _api_jobs(tmp_path, monkeypatch)

    assert budget.main(["apart-jobs", "repos/r/jobs"]) == 0

    assert capsys.readouterr().out == (
        "::warning::Suite completa / Suite completa (macos-15, Python 3.12): 90.0 min, "
        "presupuesto 60 min (cola aparte: 5.0 min)\n"
    )
    text = step_summary.read_text(encoding="utf-8")
    assert (
        "| Suite completa / Suite completa (ubuntu-24.04, Python 3.13) | 40.0 | 1.0 | 60 |" in text
    )
    assert "Camino crítico" not in text


def test_the_full_suite_steals_work_and_checks_its_budget() -> None:
    """With the default distribution macOS ran every repro case in one worker, over 90 min."""
    workflow = (REPO_ROOT / ".github" / "workflows" / "suite-completa.yml").read_text(
        encoding="utf-8"
    )
    runs = [line for line in workflow.splitlines() if "uv run pytest" in line]

    assert len(runs) == 6
    assert all("-n auto --dist worksteal" in line for line in runs), runs
    assert "ci_budget.py apart-jobs" in workflow


def _full_suite() -> dict[str, Any]:
    path = REPO_ROOT / ".github" / "workflows" / "suite-completa.yml"
    jobs: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]
    return jobs


def test_each_day_the_three_pythons_run_the_three_thirds_and_each_runs_all_in_three_days() -> None:
    turn = _load("ci_repro_turn")

    for day in range(20_000, 20_007):
        assert sorted(turn.groups(day).values()) == [1, 2, 3]
        for python in turn.PYTHONS:
            assert {turn.groups(day + later)[python] for later in range(3)} == {1, 2, 3}


def test_the_turn_writes_a_group_for_each_python_of_the_matrix(
    capsys: pytest.CaptureFixture[str],
) -> None:
    turn = _load("ci_repro_turn")

    assert turn.main() == 0

    name, _, value = capsys.readouterr().out.strip().partition("=")
    assert name == "groups"
    pythons = _full_suite()["full"]["strategy"]["matrix"]["python"]
    assert list(json.loads(value)) == pythons
    assert len(pythons) == 3


SPLIT_CELL = "matrix.os == 'macos-15' && (github.event_name == 'schedule' || inputs.split_macos)"


def test_only_the_night_splits_repro_on_macos_and_its_cells_say_so_in_their_name() -> None:
    """By hand and before a release macOS runs every case. The name keeps the trend of the split
    cells apart from the nights that ran them all."""
    full = _full_suite()["full"]

    assert full["env"]["SPLITS_REPRO"] == f"${{{{ {SPLIT_CELL} }}}}"
    assert full["name"].endswith(f"${{{{ {SPLIT_CELL} && ', un tercio de repro' || '' }}}})")


def test_a_split_cell_runs_everything_and_its_third_even_if_the_rest_failed() -> None:
    steps = _full_suite()["full"]["steps"]
    split = [step for step in steps if "env.SPLITS_REPRO == 'true'" in step.get("if", "")]
    rest, third = split

    assert '-m "not repro and not toolchain"' in rest["run"]
    assert "--splits" not in rest["run"]
    assert '-m "repro and not toolchain"' in third["run"]
    assert '--splits 3 --group "$REPRO_GROUP"' in third["run"]
    assert third["if"].startswith("${{ !cancelled() &&")
    whole = [step for step in steps if '-m "not toolchain"' in step.get("run", "")]
    assert len(whole) == 3
    assert not any("--splits" in step["run"] for step in whole)


def test_without_its_turn_a_split_cell_fails_instead_of_being_skipped() -> None:
    """A failed `turn` leaves `--group` empty, which pytest refuses (test_repro_layers.py)."""
    jobs = _full_suite()

    assert "if" not in jobs["turn"]
    assert "continue-on-error" not in jobs["turn"]
    assert jobs["full"]["needs"] == "turn"
    assert jobs["full"]["if"] == "${{ !cancelled() }}"
    assert "outputs.groups || '{}'" in jobs["full"]["env"]["REPRO_GROUP"]


def _night(minutes: float, name: str = "Suite completa (macos-15, Python 3.12)") -> list[Any]:
    """One night with one job of `minutes`, created and started at 10:00."""
    budget = _load("ci_budget")
    start = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    return [budget.Job(name, start, start, start + timedelta(minutes=minutes))]


@pytest.mark.parametrize(
    ("nights", "fails"),
    [
        ([50, 70, 70, 50, 50], False),  # two slow nights: the median is 50
        ([70, 70, 70, 50, 50], True),  # three of five over: the median is 70
        ([70, 70, 70, 70], False),  # four nights: no trend yet
        ([50, 50, 50, 50, 50, 90, 90, 90], False),  # only the last five count
        ([60, 60, 60, 60, 60], False),  # at the budget is within it
    ],
)
def test_the_nightly_fails_when_the_median_of_five_nights_passes_a_budget(
    nights: list[float], fails: bool
) -> None:
    budget = _load("ci_budget")
    rows = budget.trend_rows(
        [_night(minutes) for minutes in nights], {"Suite completa (macos-15, Python 3.12)"}
    )
    errors = budget.trend_errors(rows)

    assert bool(errors) is fails
    if fails:
        assert errors == [
            "Suite completa (macos-15, Python 3.12): mediana de 70.0 min en sus últimas 5 "
            "noches (70.0, 70.0, 70.0, 50.0, 50.0), presupuesto 60 min"
        ]


@pytest.mark.parametrize("conclusion", ["cancelled", "failure"])
def test_only_a_job_that_succeeded_is_a_night_of_it(conclusion: str) -> None:
    """A macOS job that found no runner ends cancelled; a failed one may have stopped early or hung
    to its cut: the trend waits for five nights that ran."""
    other = {**_long_job("Suite completa (macos-15)", "10:05", "10:20"), "conclusion": conclusion}
    ran = {**_long_job("Suite completa (ubuntu-24.04)", "10:01", "10:41"), "conclusion": "success"}

    jobs = _load("ci_budget").ran_jobs({"jobs": [other, ran]})

    assert [job.name for job in jobs] == ["Suite completa (ubuntu-24.04)"]


@pytest.mark.parametrize("fails", [False, True])
def test_trend_reads_this_night_and_the_scheduled_ones_before_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], fails: bool
) -> None:
    """Over the budget it fails the night, or only warns with `TREND_FAILS` off."""
    slow = {
        "jobs": [
            {**_long_job("Suite completa (macos-15)", "10:00", "11:20"), "conclusion": "success"}
        ]
    }
    answers = tmp_path / "answers"
    answers.mkdir()
    (answers / "jobs.json").write_text(json.dumps(slow), encoding="utf-8")
    runs = {"workflow_runs": [{"id": n} for n in (9, 8, 7, 6, 5)]}
    (answers / "runs.json").write_text(json.dumps(runs), encoding="utf-8")
    _fake_gh(
        tmp_path,
        f'case "$2" in *workflows/suite-completa.yml/runs*schedule*) cat "{answers}/runs.json";; '
        f'*/runs/*/jobs*) echo "$2" >> "{answers}/asked"; cat "{answers}/jobs.json";; '
        "*) exit 1;; esac",
    )
    budget, step_summary = _api_jobs(tmp_path, monkeypatch)
    monkeypatch.setattr(budget, "TREND_FAILS", fails)

    assert budget.main(["trend", "o/r", "9"]) == int(fails)

    asked = (answers / "asked").read_text(encoding="utf-8").split()
    assert [line.split("/")[5] for line in asked] == ["9", "8", "7", "6", "5"]
    out = capsys.readouterr().out
    annotation = "error" if fails else "warning"
    assert f"::{annotation}::Suite completa (macos-15): mediana de 80.0 min" in out
    assert "mediana de 80.0 min" in step_summary.read_text(encoding="utf-8")


MACOS = "Suite completa (macos-15, Python 3.12)"
LINUX = "Suite completa (ubuntu-24.04, Python 3.12)"


def _ended(name: str, minutes: float | None) -> dict[str, object]:
    """A job as the API gives it: `None` is one cancelled after 15 min without a runner."""
    start = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    return {
        "name": name,
        "started_at": start.isoformat(),
        "completed_at": (start + timedelta(minutes=15 if minutes is None else minutes)).isoformat(),
        "conclusion": "cancelled" if minutes is None else "success",
    }


class Trend(NamedTuple):
    """What `trend` did: its exit code, its annotations, its summary and what it asked the API."""

    code: int
    out: str
    summary: str
    asked: list[str]


type RunTrend = Callable[[list[dict[str, float | None]]], Trend]


@pytest.fixture
def run_trend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> RunTrend:
    """Run `trend` over nights given from the newest, each job with its minutes."""

    def run(nights: list[dict[str, float | None]]) -> Trend:
        asked, step_summary, budget, run_id = _serve_nights(tmp_path, monkeypatch, nights)
        code = budget.main(["trend", "o/r", run_id])
        return Trend(
            code,
            capsys.readouterr().out,
            step_summary.read_text(encoding="utf-8"),
            asked.read_text(encoding="utf-8").split(),
        )

    return run


def _serve_nights(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, nights: list[dict[str, float | None]]
) -> tuple[Path, Path, ModuleType, str]:
    """A `gh` that answers with these nights, and where it writes what it was asked."""
    answers = tmp_path / "answers"
    answers.mkdir()
    ids = [100 - number for number in range(len(nights))]
    for run_id, night in zip(ids, nights, strict=True):
        jobs = {"jobs": [_ended(name, minutes) for name, minutes in night.items()]}
        (answers / f"{run_id}.json").write_text(json.dumps(jobs), encoding="utf-8")
    runs = {"workflow_runs": [{"id": run_id} for run_id in ids[1:]]}
    (answers / "runs.json").write_text(json.dumps(runs), encoding="utf-8")
    _fake_gh(
        tmp_path,
        f'echo "$2" >> "{answers}/asked"\n'
        f'case "$2" in */workflows/*) cat "{answers}/runs.json";; '
        f'*) run="${{2#*/runs/}}"; cat "{answers}/${{run%%/*}}.json";; esac',
    )
    budget, step_summary = _api_jobs(tmp_path, monkeypatch)
    return answers / "asked", step_summary, budget, str(ids[0])


@pytest.mark.parametrize(
    ("minutes", "code", "row"),
    [
        (
            [None, None, 50, 70, 70, 50, 50],
            0,
            "| 5 de 5 | 50.0, 70.0, 70.0, 50.0, 50.0 | 50.0 | 60 |",
        ),
        (
            [None, 70, 70, 70, 50, 50],
            1,
            "| 5 de 5 | 70.0, 70.0, 70.0, 50.0, 50.0 | 70.0 | 60 |",
        ),
        (
            [70, None, 70, None, 70, 50, 50],
            1,
            "| 5 de 5 | 70.0, 70.0, 70.0, 50.0, 50.0 | 70.0 | 60 |",
        ),
    ],
)
def test_a_night_without_a_runner_neither_breaks_the_trend_nor_adds_to_it(
    run_trend: RunTrend, minutes: list[float | None], code: int, row: str
) -> None:
    trend = run_trend([{MACOS: value} for value in minutes])

    assert trend.code == code
    assert f"| {MACOS} {row}" in trend.summary
    assert ("::error::" in trend.out) is bool(code)
    assert "::warning::" not in trend.out
    assert ("Tendencia: dentro." in trend.summary) is not bool(code)


@pytest.mark.parametrize(
    ("minutes", "good", "shown"),
    [
        # Over the budget in all four, and still no red: there is no median of five.
        ([70, None, 70, 70, 70], 4, "70.0, 70.0, 70.0, 70.0"),
        # Never a good night: the job is still told.
        ([None, None, None, None, None], 0, "—"),
    ],
)
def test_a_job_without_five_good_nights_warns_that_it_has_no_trend(
    run_trend: RunTrend, minutes: list[float | None], good: int, shown: str
) -> None:
    trend = run_trend([{MACOS: value, LINUX: 30} for value in minutes])

    gap = f"{MACOS}: sin tendencia, {good} de 5 noches buenas en las últimas 5 programadas"
    assert trend.code == 0
    assert trend.out == f"::warning::{gap}\n"
    assert f"| {MACOS} | {good} de 5 | {shown} | — | 60 |" in trend.summary
    assert f"- {gap}" in trend.summary
    assert "Tendencia: dentro" not in trend.summary


def test_a_job_over_its_budget_fails_the_night_while_another_has_no_trend(
    run_trend: RunTrend,
) -> None:
    trend = run_trend([{MACOS: 70, LINUX: None}, *[{MACOS: 70, LINUX: 30}] * 4])

    over = (
        f"{MACOS}: mediana de 70.0 min en sus últimas 5 noches "
        "(70.0, 70.0, 70.0, 70.0, 70.0), presupuesto 60 min"
    )
    gap = f"{LINUX}: sin tendencia, 4 de 5 noches buenas en las últimas 5 programadas"
    assert trend.code == 1
    assert trend.out == f"::warning::{gap}\n::error::{over}\n"
    assert trend.summary.endswith(f"\n- {over}\n- {gap}\n")


@pytest.mark.parametrize("old", [[70] * 5, [70, 70]])
def test_a_job_taken_out_of_the_matrix_is_no_longer_judged(
    run_trend: RunTrend, old: list[float]
) -> None:
    """Neither over its budget nor without a trend; one cancelled tonight is still judged."""
    nights: list[dict[str, float | None]] = [{MACOS: None}]
    nights += [{MACOS: 50, LINUX: minutes} for minutes in old]
    nights += [{MACOS: 50}] * (5 - len(old))

    trend = run_trend(nights)

    assert trend.code == 0
    assert trend.out == ""
    assert LINUX not in trend.summary
    assert f"| {MACOS} | 5 de 5 |" in trend.summary


def test_the_split_nights_start_a_trend_of_their_own(run_trend: RunTrend) -> None:
    """The nights that ran every case, over their budget, don't fail the first split ones."""
    split = f"{MACOS[:-1]}, un tercio de repro)"

    trend = run_trend([{split: 30}, *[{MACOS: 70}] * 4])

    gap = f"{split}: sin tendencia, 1 de 5 noches buenas en las últimas 5 programadas"
    assert (trend.code, trend.out) == (0, f"::warning::{gap}\n")


def test_the_trend_s_summary_has_a_row_per_budgeted_job(run_trend: RunTrend) -> None:
    trend = run_trend([{MACOS: 50, "Dependencias y secretos": 1, "Presupuesto": 1}] * 5)

    assert trend.code == 0
    assert trend.out == ""
    assert trend.summary == (
        "| Trabajo | Noches | Minutos | Mediana (min) | Presupuesto (min) |\n"
        "|:--|--:|:--|--:|--:|\n"
        "| Dependencias y secretos | 5 de 5 | 1.0, 1.0, 1.0, 1.0, 1.0 | 1.0 | 3 |\n"
        f"| {MACOS} | 5 de 5 | 50.0, 50.0, 50.0, 50.0, 50.0 | 50.0 | 60 |\n"
        "\n"
        "Tendencia: dentro.\n"
    )


def test_the_trend_reads_the_last_attempt_of_each_night(run_trend: RunTrend) -> None:
    """Without `attempts/` GitHub gives the last one: a job rerun into a success is a night."""
    trend = run_trend([{MACOS: 50}] * 3)

    assert trend.asked[1:] == [
        f"repos/o/r/actions/runs/{run_id}/jobs?per_page=100" for run_id in (100, 99, 98)
    ]


def test_a_skipped_job_has_no_row_in_the_trend() -> None:
    skipped = {**_ended(LINUX, 0), "conclusion": "skipped"}
    payload = {"jobs": [skipped, _ended(MACOS, None), _ended("Presupuesto", 1)]}

    assert _load("ci_budget").budgeted_names(payload) == {MACOS}


def test_trend_warns_and_passes_when_the_api_keeps_failing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_gh(tmp_path, 'echo "gh: HTTP 502: Bad Gateway" >&2; exit 1')
    budget, _ = _api_jobs(tmp_path, monkeypatch)

    assert budget.main(["trend", "o/r", "9"]) == 0
    assert capsys.readouterr().out.startswith("::warning::Sin datos de los trabajos")


def test_the_trend_runs_only_the_scheduled_night_never_a_release() -> None:
    """Called by release.yml the event is the tag's push: the trend skips, the release goes on.
    Over its budget it fails the night: `TREND_FAILS` is on, and nothing continues on its error.
    """
    workflow = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "suite-completa.yml").read_text(encoding="utf-8")
    )
    trend = workflow["jobs"]["trend"]

    assert trend["if"] == "always() && github.event_name == 'schedule'"
    assert "continue-on-error" not in trend
    assert 'ci_budget.py trend "$REPO" "$RUN_ID"' in trend["steps"][-1]["run"]
    assert workflow["jobs"]["budget"]["continue-on-error"] is True
    assert _load("ci_budget").TREND_FAILS is True


# `ci_changes.py`: a change that touches only `site/` doesn't run the Python suite.


@pytest.mark.parametrize(
    ("paths", "suite"),
    [
        (["site/src/layouts/Base.astro", "site/README.md"], False),
        (["site/src/a.ts", "src/lictor/cli.py"], True),
        (["pyproject.toml"], True),
        ([".github/workflows/web.yml"], True),
        (["README.md"], True),
        (["sitex/a.ts"], True),
        (["site"], True),
        ([], True),
    ],
)
def test_only_paths_under_site_skip_the_suite(paths: list[str], suite: bool) -> None:
    assert _load("ci_changes").needs_suite(paths) is suite


@pytest.mark.parametrize(
    ("event", "before", "compared"),
    [
        ("pull_request", "", ("HEAD^1", "HEAD")),
        ("push", "a" * 40, ("a" * 40, "HEAD")),
        ("push", "0" * 40, None),
        ("push", "", None),
        ("workflow_dispatch", "a" * 40, None),
    ],
)
def test_a_pull_request_compares_its_merge_commit_and_a_push_its_before(
    event: str, before: str, compared: tuple[str, str] | None
) -> None:
    assert _load("ci_changes").revisions(event, before) == compared


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def _repository(root: Path) -> Path:
    root.mkdir()
    _git(root, "init", "-q", "-b", "master")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.com")
    (root / "site").mkdir()
    (root / "site" / "a.ts").write_text("a\n", encoding="utf-8")
    (root / "src.py").write_text("x = 1\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "base")
    return root


def _suite(root: Path, event: str, before: str = "", draft: str = "") -> tuple[int, str]:
    out = subprocess.run(
        # `-B`: with an exact environment its bytecode would land in the verification
        # environment, which `L0-entorno` then finds changed (testing.md).
        [sys.executable, "-I", "-B", str(REPO_ROOT / "scripts" / "ci_changes.py")],
        cwd=root,
        env={"EVENT": event, "BEFORE": before, "DRAFT": draft, "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    return out.returncode, out.stdout


def test_a_push_that_touches_only_site_skips_the_suite(tmp_path: Path) -> None:
    root = _repository(tmp_path / "repo")
    before = _git(root, "rev-parse", "HEAD")
    (root / "site" / "a.ts").write_text("b\n", encoding="utf-8")
    _git(root, "commit", "-qam", "web")

    assert _suite(root, "push", before) == (0, "suite=false\nlayer=master\n")


def test_moving_a_file_out_of_site_runs_the_suite(tmp_path: Path) -> None:
    """A rename counts its source and its destination: `--no-renames`."""
    root = _repository(tmp_path / "repo")
    before = _git(root, "rev-parse", "HEAD")
    _git(root, "mv", "site/a.ts", "a.ts")
    _git(root, "commit", "-qm", "fuera")

    assert _suite(root, "push", before) == (0, "suite=true\nlayer=master\n")


def test_a_pull_request_compares_the_merge_commit_with_its_base(tmp_path: Path) -> None:
    """What `actions/checkout` checks out for a pull request: the branch merged on its base."""
    root = _repository(tmp_path / "repo")
    _git(root, "checkout", "-q", "-b", "rama")
    (root / "site" / "a.ts").write_text("b\n", encoding="utf-8")
    _git(root, "commit", "-qam", "web")
    _git(root, "checkout", "-q", "master")
    (root / "src.py").write_text("x = 2\n", encoding="utf-8")
    _git(root, "commit", "-qam", "python en master, ya probado")
    _git(root, "merge", "-q", "--no-ff", "-m", "merge", "rama")

    assert _suite(root, "pull_request") == (0, "suite=false\nlayer=pr\n")


def test_a_before_git_cant_find_runs_the_suite(tmp_path: Path) -> None:
    """A force-push leaves `before` out of the history: no diff, so the whole suite."""
    root = _repository(tmp_path / "repo")

    assert _suite(root, "push", "f" * 40) == (0, "suite=true\nlayer=master\n")
    assert _suite(root, "workflow_dispatch") == (0, "suite=true\nlayer=pr\n")


def test_a_draft_pull_request_runs_the_draft_layer(tmp_path: Path) -> None:
    root = _repository(tmp_path / "repo")

    assert _suite(root, "pull_request", draft="true") == (0, "suite=true\nlayer=draft\n")


@pytest.mark.parametrize(
    ("event", "draft", "layer"),
    [
        ("push", "", "master"),
        ("pull_request", "true", "draft"),
        # `ready_for_review` is a `pull_request` event whose pull request is no longer a draft.
        ("pull_request", "false", "pr"),
        ("pull_request", "", "pr"),
        # An event nobody foresaw runs the whole pull request's layer, never less.
        ("workflow_dispatch", "true", "pr"),
        ("", "", "pr"),
    ],
)
def test_each_event_runs_its_layer(event: str, draft: str, layer: str) -> None:
    assert _load("ci_changes").layer(event, draft) == layer


SUITE_RUNS = "needs.changes.outputs.suite != 'false'"
# Each job of the suite and the layers it runs in (scripts/ci_changes.py), as its `if` says.
LAYER_RUNS = {
    "needs.changes.outputs.layer != 'master'": {"draft", "pr"},
    "needs.changes.outputs.layer == 'pr'": {"pr"},
    "needs.changes.outputs.layer == 'master'": {"master"},
}


def _layers_of(condition: str) -> set[str]:
    """The layers a job's `if` runs it in: its suite condition and then one of LAYER_RUNS."""
    suite, _, layer = condition.partition(" && ")
    assert suite == SUITE_RUNS, condition
    return LAYER_RUNS[layer]


def _ci_passed_layers(script: str) -> dict[str, tuple[set[str], set[str]]]:
    """Each layer of `CI passed`'s script, with the jobs of its suite and those that always run."""
    layers = {}
    for name, suite, always in re.findall(
        r'^\s*(\w+)\) suite="([^"]*)"; always="([^"]*)" ;;$', script, re.MULTILINE
    ):
        layers[name] = (set(suite.split()), set(always.split()))
    return layers


def test_the_heavy_jobs_of_the_ci_depend_on_the_changes_and_ci_passed_on_all() -> None:
    """A new heavy job without the condition would run on every web change; one missing from
    `CI passed` could fail without blocking a merge; and `CI passed` expects each job in the
    layers its `if` runs it in, or it would fail a layer that skips it by design."""
    ci = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))
    jobs = ci["jobs"]
    always = {"changes", "supply-chain", "budget", "ci-passed"}
    heavy = [name for name in jobs if name not in always]

    assert heavy, "the suite's jobs"
    for name in heavy:
        assert jobs[name]["needs"] == "changes", name
    assert jobs["supply-chain"]["if"] == "needs.changes.outputs.layer != 'master'"
    assert set(jobs["ci-passed"]["needs"]) == set(jobs) - {"budget", "ci-passed"}
    assert jobs["ci-passed"]["if"] == "always()"
    step = jobs["ci-passed"]["steps"][0]
    assert set(re.findall(r"\S+=\$\{\{ \S+ \}\}", step["env"]["RESULTS"])) == {
        f"{name}=${{{{ needs.{name}.result }}}}" for name in jobs["ci-passed"]["needs"]
    }
    layers = _ci_passed_layers(step["run"])
    assert set(layers) == {"draft", "pr", "master"}
    for layer, (suite, runs_always) in layers.items():
        assert suite == {name for name in heavy if layer in _layers_of(jobs[name]["if"])}, layer
        assert runs_always == {"changes"} | ({"supply-chain"} if layer != "master" else set())
    assert jobs["changes"]["steps"][0]["with"]["fetch-depth"] == 0


def _ci_passed(layer: str, ran: set[str]) -> subprocess.CompletedProcess[str]:
    """Run `CI passed`'s script for `layer`, with the jobs in `ran` successful and the rest
    skipped."""
    jobs = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))[
        "jobs"
    ]
    step = jobs["ci-passed"]["steps"][0]
    results = " ".join(
        f"{name}={'success' if name in ran else 'skipped'}" for name in jobs["ci-passed"]["needs"]
    )
    env = {"SUITE": "true", "LAYER": layer, "RESULTS": results, "PATH": "/usr/bin:/bin"}
    return subprocess.run(
        ["bash", "-e", "-c", step["run"]], env=env, capture_output=True, text=True, check=False
    )


def test_a_drafts_ci_passed_fails_even_when_its_fast_layer_passes() -> None:
    """Fable's review of 0.36.0: a draft's success would stand for the same SHA once the pull
    request is ready, and could let it merge before the full layer finishes; it fails instead of
    skipping, since a skipped required check counts as passed."""
    jobs = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))[
        "jobs"
    ]
    layers = _ci_passed_layers(jobs["ci-passed"]["steps"][0]["run"])

    for layer, (suite, always) in layers.items():
        passed = _ci_passed(layer, suite | always)
        assert (passed.returncode == 0) is (layer != "draft"), (layer, passed.stdout)
    draft = _ci_passed("draft", layers["draft"][0] | layers["draft"][1])
    assert draft.stdout.strip() == (
        "::error::Borrador: solo la capa rápida; marca la PR como lista para la CI completa"
    )
    failed = _ci_passed("draft", layers["draft"][1])
    assert failed.returncode == 1
    assert "In the 'draft' layer 'gates' ended as 'skipped', not 'success'" in failed.stdout


def test_the_full_suite_audits_dependencies_and_secrets_as_a_pull_request_does() -> None:
    """Master doesn't repeat the audit, so the nightly and each release run it: an advisory
    published after the last pull request shows the next morning, and blocks a release."""
    workflows = REPO_ROOT / ".github" / "workflows"
    ci = yaml.safe_load((workflows / "ci.yml").read_text("utf-8"))["jobs"]["supply-chain"]
    full = yaml.safe_load((workflows / "suite-completa.yml").read_text("utf-8"))["jobs"]

    assert full["supply-chain"]["steps"] == ci["steps"]
    assert full["supply-chain"]["name"] == ci["name"]
    assert "if" not in full["supply-chain"]
    assert "continue-on-error" not in full["supply-chain"]
    assert "supply-chain" in full["budget"]["needs"]


def test_macos_runs_on_master_alone_and_master_repeats_no_linux_job() -> None:
    """macOS holds no pull request; and master, whose branch was up to date with it before the
    merge, runs only what the pull request didn't."""
    jobs = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))[
        "jobs"
    ]
    heavy = {
        name: _layers_of(job["if"])
        for name, job in jobs.items()
        if job.get("needs") == "changes" and name != "supply-chain"
    }

    for name, layers in heavy.items():
        assert ("master" in layers) is str(jobs[name]["runs-on"]).startswith("macos"), name
        assert layers == {"master"} or "master" not in layers, name
    assert {name for name, layers in heavy.items() if "draft" in layers} == {"gates"}
    gates_python = jobs["gates"]["strategy"]["matrix"]["python"]
    assert "layer == 'draft'" in gates_python, gates_python
    assert '["3.12"]' in gates_python, gates_python


def test_a_skipped_job_doesnt_count_for_the_budget() -> None:
    skipped = {**_job("Mutación", "00:00", "00:00", "00:00"), "conclusion": "skipped"}

    jobs = _load("ci_budget").finished_jobs({"jobs": [skipped, JOBS["jobs"][0]]})

    assert [job.name for job in jobs] == ["Puertas (ubuntu-24.04, Python 3.12)"]
