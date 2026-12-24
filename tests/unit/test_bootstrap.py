import json
import os
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from lictor.adapters.agents.claude_cli import HARNESS_ROOTS
from lictor.adapters.agents.fake import FakeExecutor
from lictor.adapters.config.loader import config_fingerprint, load_config, resolve_defences
from lictor.adapters.config.models import DEFAULT_MODEL, domain_controls
from lictor.adapters.store.clock import FixedClock
from lictor.adapters.store.jsonl_eventlog import JsonlEventLog
from lictor.adapters.vcs.git_cli import GitCli
from lictor.bootstrap import (
    _added_driver_controls,
    bootstrap_init,
    bootstrap_runtime,
    proof_defences,
    unattended_reader,
    with_harness_roots,
)
from lictor.domain.controls import controls_of_stage
from lictor.domain.errors import ConfigError
from lictor.domain.model import ModelChoice, RoleModels
from lictor.domain.prompt_budget import PromptBudget
from lictor.domain.proof_level import PROVED, proof_level
from lictor.domain.stages import ATTEMPT
from lictor.orchestration.graph import worst_driver_prompt


def test_bootstrap_init(tmp_path: Path) -> None:
    init_uc = bootstrap_init(tmp_path)
    assert init_uc is not None


def test_bootstrap_runtime_with_existing_config(tmp_path: Path) -> None:
    config_file = tmp_path / "lictor.json"
    config_file.write_text(
        """{
  "profile": "python-uv@0.6",
  "backend": {
    "kind": "claude-cli",
    "model": {"driver": "claude-opus-4-6", "implement": "claude-3-5-sonnet"},
    "effort": {"refactor": "low"},
    "auth": "subscription"
  },
  "limits": {
    "max_attempts": 3,
    "max_driver_attempts": 2,
    "error_max_chars": 4000
  },
  "paths": {
    "writable": ["src/"],
    "driver": ["tests/acceptance/"],
    "protected": ["features/", "lictor.json"]
  },
  "acceptance": {
    "run": "echo test {out}"
  },
  "controls": [
    {"id": "c1", "level": "L1", "run": "echo c1", "report": "exit-code"}
  ],
  "agent_tools": ["Bash(test:*)"],
  "hints": "project hints",
  "gitignore": [".venv/"]
}""",
        encoding="utf-8",
    )

    fake_exec = FakeExecutor(mode="good")
    clock = FixedClock("2026-10-30T10:00:00Z")
    event_log = JsonlEventLog(tmp_path / ".lictor" / "journal.jsonl")

    res = bootstrap_runtime(
        project_root=tmp_path,
        executor=fake_exec,
        clock=clock,
        event_log=event_log,
    )

    assert res.config.profile == "python-uv@0.6"
    assert res.executor is fake_exec
    assert res.graph_context.project_root == tmp_path
    assert res.graph_context.models == RoleModels(
        driver=ModelChoice("claude-opus-4-6"),
        implement=ModelChoice("claude-3-5-sonnet"),
        refactor=ModelChoice(DEFAULT_MODEL, "low"),
    )
    # The driver's prompt is measured against the model that reads it: the driver's.
    assert res.preconditions.prompt_budget == PromptBudget(200_000, "claude-opus-4-6")
    assert [c.id for c in res.graph_context.controls] == [
        "lint",
        "format",
        "types",
        "unit",
        "coverage",
        "complexity",
        "duplication",
        "structure",
        "api",
        "c1",
    ]


def test_bootstrap_hands_the_acceptance_failure_codes_to_the_graph(tmp_path: Path) -> None:
    config = {
        "profile": "python-uv@0.6",
        "backend": {"kind": "fake", "model": {"driver": "claude-sonnet-4-5-20250929"}},
        "paths": {"writable": ["src/"], "driver": ["tests/"], "protected": ["lictor.json"]},
        "acceptance": {"run": "suite {out}", "failure_exit_codes": [1, 2]},
        "controls": [],
        "agent_tools": [],
        "hints": "",
        "gitignore": [],
    }
    (tmp_path / "lictor.json").write_text(json.dumps(config), encoding="utf-8")

    runtime = bootstrap_runtime(tmp_path)

    assert runtime.graph_context.acceptance_failure_exit_codes == [1, 2]


def test_the_red_check_and_the_probe_share_one_measure_of_parallel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`acceptance.parallel` reaches both through one `RedBatches` (0.38.2, C1): an interference
    the red check saw keeps the probe at the end of the run in serial."""
    config = {
        "profile": "python-uv@0.6",
        "backend": {"kind": "fake", "model": {"driver": "claude-sonnet-4-5-20250929"}},
        "paths": {"writable": ["src/"], "driver": ["tests/"], "protected": ["lictor.json"]},
        "acceptance": {"run": "suite {out}", "parallel": 4},
    }
    (tmp_path / "lictor.json").write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr("lictor.bootstrap.process_cpus", lambda: 2)

    context = bootstrap_runtime(tmp_path).graph_context
    red = context.check_red.interface.batches
    probe = context.assert_scenarios.interface.batches

    assert probe is red
    assert (red.parallel, red.cpus) == (4, 2)
    assert probe.workers(3, control=True) == 2  # no more than the CPUs
    red.interference()
    assert probe.workers(3, control=True) == 1


def test_without_parallel_both_run_one_at_a_time(tmp_path: Path) -> None:
    _fake_project(tmp_path)

    context = bootstrap_runtime(tmp_path).graph_context

    assert context.check_red.interface.batches.parallel == 1
    assert context.assert_scenarios.interface.batches.workers(3, control=True) == 1


def _fake_project(root: Path) -> None:
    config = {
        "profile": "python-uv@0.6",
        "backend": {"kind": "fake", "model": {"driver": "claude-sonnet-4-5-20250929"}},
        "paths": {"writable": ["src/"], "driver": ["tests/"], "protected": ["lictor.json"]},
        "acceptance": {"run": "suite {out}"},
    }
    (root / "lictor.json").write_text(json.dumps(config), encoding="utf-8")


class _OtherHarness(FakeExecutor):
    def harness_roots(self) -> tuple[str, ...]:
        return (".otro", "OTRO.md")


def test_every_request_forbids_the_backends_harness_roots(tmp_path: Path) -> None:
    """0.37.0, P3: the roots are the backend's, joined to the profile's `forbidden_paths`."""
    _fake_project(tmp_path)

    runtime = bootstrap_runtime(tmp_path, executor=_OtherHarness())

    forbidden = runtime.graph_context.forbidden_paths
    assert {".otro", "OTRO.md"} <= set(forbidden)
    assert not set(HARNESS_ROOTS) & set(forbidden)
    assert "conftest.py" in forbidden  # the profile's stay
    assert list(forbidden).index("conftest.py") < list(forbidden).index(".otro")


def test_the_fingerprint_is_the_profiles_not_the_backends(tmp_path: Path) -> None:
    """The roots are a constant of the adapter: they don't decide whether a run resumes."""
    _fake_project(tmp_path)

    runtime = bootstrap_runtime(tmp_path, executor=_OtherHarness())

    config = load_config(tmp_path)
    assert runtime.config_hash == config_fingerprint(config, resolve_defences(config))


def test_the_profiles_driver_exemption_stays_outside_the_harness(tmp_path: Path) -> None:
    _fake_project(tmp_path)
    defences = resolve_defences(load_config(tmp_path))

    joined = with_harness_roots(defences, HARNESS_ROOTS)

    assert list(joined.driver_exempt_paths) == ["conftest.py"]
    assert set(HARNESS_ROOTS) <= set(joined.forbidden_paths)


@pytest.mark.parametrize("exempt", [["conftest.py", "CLAUDE.md"], [".Claude"], ["*.md"]])
def test_a_driver_exemption_over_a_harness_root_exits_10(tmp_path: Path, exempt: list[str]) -> None:
    """The sealed driver would plant a `CLAUDE.md` as well as an attempt in `src/` would."""
    _fake_project(tmp_path)
    defences = replace(resolve_defences(load_config(tmp_path)), driver_exempt_paths=exempt)

    with pytest.raises(ConfigError, match="driver_exempt_paths"):
        with_harness_roots(defences, HARNESS_ROOTS)


def test_a_run_gets_only_the_attempt_controls_and_the_check_ones_apart(tmp_path: Path) -> None:
    """ADR-0007: the run never runs a `check` control, and only looks for `attempt` programs."""
    config = {
        "profile": "python-uv@0.6",
        "backend": {"kind": "fake", "model": {"driver": "claude-sonnet-4-5-20250929"}},
        "controls": [
            {"id": "unit", "stage": "check"},
            {"id": "coverage", "stage": "check"},
            {"id": "audit", "level": "L4", "run": "auditar", "report": "exit-code"},
            {
                "id": "mutation",
                "level": "L5",
                "run": "mutar {out}",
                "report": "mutation",
                "stage": "check",
            },
        ],
    }
    (tmp_path / "lictor.json").write_text(json.dumps(config), encoding="utf-8")

    runtime = bootstrap_runtime(tmp_path)

    context = runtime.graph_context
    assert [c.id for c in context.controls] == [
        "lint",
        "format",
        "types",
        "audit",
        "complexity",
        "duplication",
        "structure",
        "api",
    ]
    assert [c.id for c in context.check_controls] == ["unit", "coverage", "mutation", "suite"]
    checks = runtime.preconditions
    assert "del control 'unit'" not in checks.commands
    assert "del control 'audit'" in checks.commands
    # A reader runs nothing: it names no program to look for, and doctor still tells it.
    assert "coverage" not in checks.check_stage_commands
    assert list(checks.check_stage_ids) == ["unit", "coverage", "mutation", "suite"]
    assert list(checks.check_stage_commands) == ["unit", "mutation", "suite"]
    assert checks.check_stage_commands["mutation"] == "mutar {out}"


def test_doctor_hears_which_controls_write_their_driver(tmp_path: Path) -> None:
    """0.38.2: a written `"driver": true` is told with ✓; the default still warns."""
    arch = {"level": "L1", "run": "lint-imports", "report": "exit-code"}
    config = {
        "profile": "python-uv@0.6",
        "backend": {"kind": "fake", "model": {"driver": "claude-sonnet-4-5-20250929"}},
        "controls": [{"id": "arquitectura", **arch, "driver": True}, {"id": "capas", **arch}],
    }
    (tmp_path / "lictor.json").write_text(json.dumps(config), encoding="utf-8")

    checks = bootstrap_runtime(tmp_path).preconditions

    assert list(checks.stub_checked_controls) == ["arquitectura", "capas"]
    assert set(checks.driver_written) == {"arquitectura"}


def test_the_survey_hears_what_lictor_json_declares_each_control_executes(
    tmp_path: Path,
) -> None:
    """0.38.2: from the controls the survey is asked about, so every reader sees the same."""
    mutation = {"level": "L5", "run": "uv run python tools/m.py", "report": "exit-code"}
    config = {
        "profile": "python-uv@0.6",
        "backend": {"kind": "fake", "model": {"driver": "claude-sonnet-4-5-20250929"}},
        "controls": [{"id": "mutation", **mutation, "executes": ["tests/unit"]}],
    }
    (tmp_path / "lictor.json").write_text(json.dumps(config), encoding="utf-8")

    survey = bootstrap_runtime(tmp_path).preconditions.survey

    assert survey is not None
    assert dict(survey.declared) == {"mutation": ("tests/unit",)}


def test_doctor_hears_which_check_controls_cant_run_at_the_end(tmp_path: Path) -> None:
    """0.38.2: the API control is judged against every attempt; `run` isn't offered to it."""
    config = {
        "profile": "python-uv@0.6",
        "backend": {"kind": "fake", "model": {"driver": "claude-sonnet-4-5-20250929"}},
        "controls": [{"id": "api", "stage": "check"}, {"id": "types", "stage": "check"}],
    }
    (tmp_path / "lictor.json").write_text(json.dumps(config), encoding="utf-8")

    checks = bootstrap_runtime(tmp_path).preconditions

    assert {"api", "types"} <= set(checks.check_stage_ids)
    assert list(checks.run_refused_ids) == ["api"]


def test_a_run_never_schedules_the_whole_suite_of_the_profile(tmp_path: Path) -> None:
    """`python-uv`'s `suite` only runs in `lictor check`: no attempt of a run pays for it."""
    config = {
        "profile": "python-uv@0.6",
        "backend": {"kind": "fake", "model": {"driver": "claude-sonnet-4-5-20250929"}},
    }
    (tmp_path / "lictor.json").write_text(json.dumps(config), encoding="utf-8")

    runtime = bootstrap_runtime(tmp_path)
    context = runtime.graph_context

    assert "suite" not in [c.id for c in context.controls]
    assert [c.id for c in context.check_controls] == ["suite"]
    # Nor HEAD before the run, nor the driver's commit.
    assert "suite" not in [c.id for c in runtime.preconditions.head_controls]
    assert "suite" not in runtime.preconditions.stub_checked_controls
    assert list(runtime.preconditions.profile_check_ids) == ["suite"]


@pytest.mark.parametrize("unattended", [True, False])
def test_doctor_hears_the_trees_key_and_reads_the_commits(tmp_path: Path, unattended: bool) -> None:
    """`doctor` gets the tree's word, to warn that it doesn't count, and the commit reader the
    graph gets, to say whether HEAD allows it (0.38.2)."""
    config = {
        "profile": "python-uv@0.6",
        "backend": {"kind": "fake", "model": {"driver": "claude-sonnet-4-5-20250929"}},
        "assertion": {"unattended": unattended},
    }
    (tmp_path / "lictor.json").write_text(json.dumps(config), encoding="utf-8")

    runtime = bootstrap_runtime(tmp_path)

    assert runtime.preconditions.unattended_in_tree is unattended
    assert runtime.preconditions.unattended_at is runtime.unattended_at
    assert runtime.graph_context.unattended_at is runtime.unattended_at


def test_python_uv_resolves_to_the_proved_level(tmp_path: Path) -> None:
    (tmp_path / "lictor.json").write_text('{"profile": "python-uv@0.6"}', encoding="utf-8")
    config = load_config(tmp_path)
    controls = controls_of_stage(domain_controls(config), ATTEMPT)

    defences = proof_defences(resolve_defences(config), controls)

    assert defences.plugin_controls == (("coverage", "pytest_cov.plugin"),)
    assert proof_level(defences, ("pytest_cov.plugin",)).level == PROVED
    assert proof_level(defences, ("pytest_cov.plugin",)).gaps == ()


def test_doctor_names_only_the_blocking_controls_the_project_added_on_the_driver(
    tmp_path: Path,
) -> None:
    """S39: the profile's controls tolerate its stubs; one exempt from the driver passes none."""
    added = [
        {"id": "arquitectura", "level": "L2", "run": "lint-imports", "report": "exit-code"},
        {"id": "exenta", "level": "L2", "run": "x", "report": "exit-code", "driver": False},
        {"id": "medida", "level": "L2", "run": "y", "report": "exit-code", "mode": "measure"},
    ]
    config_text = json.dumps({"profile": "python-uv@0.6", "controls": added})
    (tmp_path / "lictor.json").write_text(config_text, encoding="utf-8")
    config = load_config(tmp_path)

    found = _added_driver_controls(config, controls_of_stage(domain_controls(config), ATTEMPT))

    assert found == ("arquitectura",)


def _git(root: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Ana",
        "GIT_AUTHOR_EMAIL": "ana@example.com",
        "GIT_COMMITTER_NAME": "Ana",
        "GIT_COMMITTER_EMAIL": "ana@example.com",
    }
    done = subprocess.run(
        [shutil.which("git") or "git", *args],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return done.stdout.strip()


def _commit_config(repo: Path, project: Path, config: dict[str, object]) -> str:
    (project / "lictor.json").write_text(json.dumps(config), encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "config")
    return _git(repo, "rev-parse", "HEAD")


@pytest.mark.parametrize("folder", ["", "app"])
def test_a_commits_lictor_json_is_what_allows_never_the_tree(tmp_path: Path, folder: str) -> None:
    """P6 and mutant 1: read from the commit, relative to the project's root, which may be a
    folder of the repository; a commit without the file, or a revision git can't read, allows
    nothing (mutant 11)."""
    repo = tmp_path / "repo"
    project = repo / folder if folder else repo
    project.mkdir(parents=True)
    _git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("x\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "sin lictor.json")
    bare = _git(repo, "rev-parse", "HEAD")
    without = _commit_config(repo, project, {"profile": "python-uv@0.6"})
    allowing = _commit_config(
        repo, project, {"profile": "python-uv@0.6", "assertion": {"unattended": True}}
    )
    (project / "lictor.json").write_text(json.dumps({"profile": "python-uv@0.6"}), "utf-8")

    allows = unattended_reader(GitCli(project))

    assert allows(allowing) is True
    assert allows(without) is False
    assert allows(bare) is False
    assert allows("0" * 40) is False
    assert allows("HEAD") is True, "the tree says false; the commit decides"
    (project / "lictor.json").write_text(
        json.dumps({"profile": "python-uv@0.6", "assertion": {"unattended": True}}), "utf-8"
    )
    _git(repo, "reset", "-q", "--soft", without)
    assert allows("HEAD") is False, "written and not committed allows nothing"


def test_the_entry_points_reach_every_prompt_the_probe_and_the_run_s_end(tmp_path: Path) -> None:
    """0.39.0 (ADR-0029): what observes at the run's end exists only with a point in process, and
    `doctor` measures the driver's prompt with them."""
    _fake_project(tmp_path)
    (tmp_path / "features").mkdir()
    (tmp_path / "features" / "iva.feature").write_text(
        "# language: es\nCaracterística: IVA\n  @IVA-001\n  Escenario: general\n"
        "    Cuando calcula el IVA con la CLI\n    Entonces se ve 21\n",
        encoding="utf-8",
    )
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "base"]):
        identity = ["-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", *identity, *args], cwd=tmp_path, check=True)
    without = bootstrap_runtime(tmp_path).graph_context
    declared = json.loads((tmp_path / "lictor.json").read_text(encoding="utf-8"))
    point = {"id": "cli", "form": "cli", "enters": "app.main:main", "named_by": ["con la CLI"]}
    (tmp_path / "lictor.json").write_text(
        json.dumps({**declared, "entry_points": [point]}), encoding="utf-8"
    )
    context = bootstrap_runtime(tmp_path).graph_context

    assert (without.entry_points, without.observe_entries) == ((), None)
    assert "Puntos de entrada" not in worst_driver_prompt(without)
    assert [point.id for point in context.entry_points] == ["cli"]
    assert context.assert_scenarios.acceptance.entry_points == context.entry_points
    assert context.assert_scenarios.spec_source is not None
    told = worst_driver_prompt(context)
    assert "- `cli` (cli), en proceso, por `app.main:main`. Lo nombran: «con la CLI»." in told
    assert "Lictor lo comprueba." in told
    blind = worst_driver_prompt(replace(context, observe_entries=None))
    assert "- `cli` (cli), en proceso" in blind
    assert "Lictor lo comprueba" not in blind, "it never says it does what it can't"
    assert context.observe_entries is not None
    check = context.observe_entries.check()
    assert check.points == context.entry_points
    assert check.head is not None
    assert check.head.setup.acceptance_run == "suite {out}"
