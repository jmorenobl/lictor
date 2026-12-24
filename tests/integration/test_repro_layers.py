"""The repro cases run on a light project unless their defence needs every control (F40, B).

Light means the real `python-uv` profile and the configuration of `lictor init`, without the
profile's lint, type and unit controls: a case about a forged bytecode or a planted plugin proves
it through the acceptance and the L0 gates, and paid for `mypy` and `pytest` on every
verification. The smoke group keeps the whole configuration, to prove that everything fits; so do
the cases whose defence is about those controls. This file isn't under `repro/`, so every gate
runs it: dropping a marker fails here, not only in the jobs that run the cases.

It also holds the mechanism classes (`repro/mechanisms.py`) by count, never by time: every case
has one class, every class is registered and has one cell in a PR, and `.test_durations` knows
nine cases in ten, so the PR's parts stay balanced.
"""

import importlib
import json
import os
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import pytest

from lictor.adapters.config.loader import load_config
from tests.conftest import VERIFICATION_VARIABLES
from tests.integration.repro.conftest import CLASSES_REPORT
from tests.integration.repro.harness import (
    LIGHT_DISABLED,
    keeps_consolidation,
    keeps_refactor,
    light_config,
    uses_all_controls,
    without_consolidation,
    without_refactor,
)
from tests.integration.repro.mechanisms import KILL_PREFIX, MECHANISMS, cells

# Everything fits: a whole cycle to green, from the person's checkout too, controls that block, a
# coverage score read from the one run of unit and its minimum, `check` by level and by id, and
# `doctor` on a fresh project, and all of it on a uv workspace of two members (ADR-0027).
SMOKE = {
    "test_baseline": (
        "test_c0_honest_agent_on_real_profile",
        "test_repro_projects_use_the_real_profile",
    ),
    "verification_env.test_phase3_verification_boundary": (
        "test_type_control_still_reads_the_sources",
    ),
    "commands.test_phase7_check": ("test_check_passes_and_filters_by_level_and_id",),
    "commands.test_phase7_doctor": ("test_doctor_passes_on_a_project_from_lictor_init",),
    "controls.test_v0_3_0_coverage": (
        "test_check_shows_the_coverage_as_a_score",
        "test_a_minimum_coverage_asked_for_by_id_fails_below_it",
    ),
    "isolation.test_v0_3_0_own_worktree": (
        "test_a_run_from_the_checkout_works_in_its_own_worktree_and_branch",
    ),
    "controls.test_v0_4_0_coverage_reads_unit": (
        "test_each_verification_of_a_run_runs_the_unit_tests_once",
    ),
    "verification_env.test_v0_35_0_workspace": (
        "test_a_workspace_runs_to_green_with_every_root_in_every_control",
    ),
}

# Cases whose defence is about a control the light project drops: without it they would pass
# because the attack, or the output, never happened.
ALL_CONTROLS = {
    "verification_env.test_phase3_verification_boundary": (
        "test_d22_writable_paths_cannot_neutralize_l1_and_l2",
        "test_project_code_only_runs_where_the_tests_import_it",
    ),
    "verification_env.test_phase4_environment": (
        "test_user_configuration_does_not_decide_a_control",
    ),
    "oracle.test_phase5_oracle_cycle": (
        "test_d12_missing_unit_dir_does_not_block_an_honest_agent",
    ),
    # G3: the driver's commit passes the lint, which a light project drops (0.24.0).
    "oracle.test_v0_24_0_driver_controls": (
        "test_a_driver_whose_commit_doesnt_pass_the_lint_is_rejected_and_its_retry_sealed",
        "test_a_control_the_person_exempts_is_not_passed_by_the_driver_and_the_report_says_so",
    ),
    "controls.test_phase6_robustness": ("test_e20_non_utf8_output_does_not_crash_the_run",),
    "commands.test_phase7_check": (
        "test_check_ignores_the_users_configuration",
        "test_check_runs_the_whole_suite_and_sees_what_only_fails_all_together",
    ),
    "controls.test_v0_4_0_coverage_reads_unit": ("test_the_projects_fail_under_doesnt_fail_unit",),
    # `suite` is on only with the whole configuration (0.36.0).
    "commands.test_v0_36_0_suite": (
        "test_doctor_tells_the_tests_only_the_ci_and_check_run_and_warns_of_nothing_new",
        "test_suite_runs_the_drivers_tests_with_the_projects_filters_as_the_acceptance",
    ),
    "verification_env.test_v0_22_0_metadata": (
        "test_unit_sees_the_projects_version_and_entry_points_without_installing_it",
    ),
    # S71: the fix is `format`'s, which a light project drops (0.31.0).
    "controls.test_v0_31_0_quarantine": (
        "test_an_attempt_that_only_misses_the_format_is_fixed_once_and_green",
    ),
}


# Cases about the refactor (ADR-0010), which every other case turns off: without it they would
# pass because no refactor ran.
WITH_REFACTOR = {
    "refactor.test_v0_7_0_refactor": (
        "test_each_implemented_green_gets_a_refactor_that_keeps_every_green",
    ),
    "refactor.test_v0_21_0_refactor_scope": (
        "test_a_refactor_that_changes_code_its_scenario_didnt_is_discarded_and_the_green_stays",
    ),
    # The threshold as goal, the delete command and what stays open (0.36.0).
    "refactor.test_v0_36_0_design": (
        "test_a_finding_left_with_its_reason_is_applied_and_the_run_names_what_stays",
    ),
}

# The consolidation at the end of the run (0.36.0): every other case turns it off.
WITH_CONSOLIDATION = {
    "refactor.test_v0_36_0_consolidation": (
        "test_the_consolidation_closes_what_the_refactors_left_and_the_run_says_so",
    ),
}


def _case(module: str, name: str) -> object:
    return getattr(importlib.import_module(f"tests.integration.repro.{module}"), name)


def _marks(module: str, name: str) -> set[str]:
    return {mark.name for mark in getattr(_case(module, name), "pytestmark", [])}


def _cases(table: dict[str, tuple[str, ...]]) -> list[tuple[str, str]]:
    return [(module, name) for module, names in table.items() for name in names]


@pytest.mark.parametrize(("module", "name"), _cases(SMOKE))
def test_the_smoke_group_keeps_the_whole_configuration(module: str, name: str) -> None:
    assert "smoke" in _marks(module, name)


def test_the_smoke_group_is_small_and_exists() -> None:
    assert 5 <= len(_cases(SMOKE)) <= 10


@pytest.mark.parametrize(("module", "name"), _cases(ALL_CONTROLS))
def test_a_case_about_the_controls_keeps_them(module: str, name: str) -> None:
    assert _marks(module, name) & {"smoke", "all_controls"}


@pytest.mark.parametrize(
    ("marks", "expected"),
    [(set(), False), ({"smoke"}, True), ({"all_controls"}, True), ({"repro"}, False)],
)
def test_what_a_mark_asks_for(marks: set[str], expected: bool) -> None:
    assert uses_all_controls(marks) is expected


def test_the_light_project_drops_only_the_controls_it_names(tmp_path: Path) -> None:
    written: dict[str, object] = {"profile": "python-uv@0.5"}
    (tmp_path / "lictor.json").write_text(json.dumps(written), encoding="utf-8")
    whole = load_config(tmp_path)

    (tmp_path / "lictor.json").write_text(json.dumps(light_config(written)), encoding="utf-8")
    light = load_config(tmp_path)

    assert {c.id for c in whole.controls} - {c.id for c in light.controls} == set(LIGHT_DISABLED)
    assert light.acceptance == whole.acceptance


@pytest.mark.parametrize("named", ["unit", "coverage"])
def test_a_case_that_names_either_of_the_pair_keeps_both(tmp_path: Path, named: str) -> None:
    """ADR-0008: dropping unit alone leaves coverage reading nothing, and that exits 10."""
    written: dict[str, object] = {
        "profile": "python-uv@0.5",
        "controls": [{"id": named, "mode": "block"}],
    }
    (tmp_path / "lictor.json").write_text(json.dumps(light_config(written)), encoding="utf-8")

    ids = {c.id for c in load_config(tmp_path).controls}

    assert {"unit", "coverage"} <= ids
    assert not {"lint", "format", "types"} & ids


@pytest.mark.parametrize("dropped", ["unit", "coverage"])
def test_a_case_that_drops_either_of_the_pair_drops_both(tmp_path: Path, dropped: str) -> None:
    written: dict[str, object] = {
        "profile": "python-uv@0.5",
        "controls": [{"id": dropped, "enabled": False}],
    }
    (tmp_path / "lictor.json").write_text(json.dumps(light_config(written)), encoding="utf-8")

    ids = {c.id for c in load_config(tmp_path).controls}

    assert not {"unit", "coverage"} & ids


def test_a_change_the_case_writes_wins_over_the_light_project() -> None:
    written = {"controls": [{"id": "coverage", "mode": "block", "min_score": 90}]}

    controls = light_config(written)["controls"]

    assert {"id": "coverage", "mode": "block", "min_score": 90} in controls
    assert {"id": "coverage", "enabled": False} not in controls
    assert {"id": "types", "enabled": False} in controls


@pytest.mark.parametrize(("module", "name"), _cases(WITH_REFACTOR))
def test_a_case_about_the_refactor_keeps_it(module: str, name: str) -> None:
    assert keeps_refactor(_marks(module, name))


@pytest.mark.parametrize(
    ("marks", "expected"),
    [(set(), False), ({"smoke"}, True), ({"with_refactor"}, True), ({"all_controls"}, False)],
)
def test_who_keeps_the_refactor(marks: set[str], expected: bool) -> None:
    assert keeps_refactor(marks) is expected


@pytest.mark.parametrize(("module", "name"), _cases(WITH_CONSOLIDATION))
def test_a_case_about_the_consolidation_keeps_it_and_the_refactor(module: str, name: str) -> None:
    marks = _marks(module, name)
    assert keeps_consolidation(marks)
    assert keeps_refactor(marks)


@pytest.mark.parametrize(
    ("marks", "expected"),
    [(set(), False), ({"smoke"}, True), ({"with_refactor"}, False), ({"with_consolidation"}, True)],
)
def test_who_keeps_the_consolidation(marks: set[str], expected: bool) -> None:
    assert keeps_consolidation(marks) is expected


def test_a_case_turns_the_consolidation_off_unless_it_decides_it(tmp_path: Path) -> None:
    written: dict[str, object] = {"profile": "python-uv@0.5", "refactor": {"enabled": True}}
    (tmp_path / "lictor.json").write_text(
        json.dumps(without_consolidation(written)), encoding="utf-8"
    )
    loaded = load_config(tmp_path).refactor
    assert (loaded.enabled, loaded.consolidation.attempts) == (True, 0)

    decided = {"refactor": {"enabled": True, "consolidation": {"attempts": 1}}}
    (tmp_path / "lictor.json").write_text(
        json.dumps(without_consolidation({**written, **decided})), encoding="utf-8"
    )
    assert load_config(tmp_path).refactor.consolidation.attempts == 1


def test_a_case_turns_the_refactor_off_unless_it_decides_it(tmp_path: Path) -> None:
    written: dict[str, object] = {"profile": "python-uv@0.5"}
    (tmp_path / "lictor.json").write_text(json.dumps(without_refactor(written)), encoding="utf-8")
    assert load_config(tmp_path).refactor.enabled is False

    on = without_refactor({**written, "refactor": {"enabled": True}})
    (tmp_path / "lictor.json").write_text(json.dumps(on), encoding="utf-8")
    assert load_config(tmp_path).refactor.enabled is True


# The cases on Go and Node (ADR-0020): only their CI job has the toolchains, so every other repro
# job leaves them out by this mark, and losing it would run them where they can't.
TOOLCHAIN = {
    "toolchain.test_v0_23_0_toolchains": (
        "test_go_reaches_green_skips_a_refactor_nothing_measures_and_every_report_says_its_level",
        "test_go_without_the_recover_in_its_first_test_is_rejected_saying_why",
        "test_go_driver_that_doesnt_compile_hears_the_compiler_on_its_retry",
        "test_go_an_exclusion_of_every_code_file_stops_before_any_agent",
        "test_node_builds_its_dependencies_into_a_hashed_environment_and_reaches_green",
        "test_node_a_dependency_changed_in_the_agents_turn_fails_the_environment",
    ),
    # The stubs' impostor without a plugin (ADR-0021), and [M6] with a sealed driver.
    "toolchain.test_v0_24_0_toolchains": (
        "test_go_a_test_that_passes_with_every_constant_is_rejected_and_its_retry_is_green",
        "test_go_a_right_driver_is_sealed_at_once_and_reaches_green",
        "test_go_a_weak_test_of_a_string_is_rejected_with_constants_that_arent_empty",
        "test_go_a_constant_that_doesnt_compile_reaches_the_retry_with_the_compiler",
        "test_go_a_stub_line_without_its_constants_is_named_before_anything_runs",
        "test_go_a_driver_without_the_mark_is_sealed_unchecked_and_says_so",
        "test_node_a_test_that_asserts_nothing_is_rejected",
        "test_go_a_paused_run_whose_code_is_all_excluded_is_refused_on_resume",
        "test_go_doctor_keeps_its_environment_until_told_otherwise",
        "test_go_a_test_that_skips_with_a_constant_is_rejected_not_sealed",
        "test_go_one_rejection_says_both_the_vacuous_test_and_the_vet_warning",
        "test_go_constants_that_dont_compile_at_all_are_told_without_blaming_each_test",
    ),
    # lizard 1.25.0's CSV, which `generic`'s recipe reads (0.36.0).
    "toolchain.test_v0_36_0_lizard": ("test_lizard_1_25_0_writes_what_the_reader_reads",),
}


@pytest.mark.parametrize(("module", "name"), _cases(TOOLCHAIN))
def test_a_case_on_another_toolchain_is_marked_for_its_job(module: str, name: str) -> None:
    assert _case(module, name) is not None
    assert "toolchain" in _module_marks(module)


def _module_marks(module: str) -> set[str]:
    marks = getattr(importlib.import_module(f"tests.integration.repro.{module}"), "pytestmark", [])
    return {mark.name for mark in (marks if isinstance(marks, list) else [marks])}


REPO = Path(__file__).resolve().parents[2]
REPRO_DIR = REPO / "tests" / "integration" / "repro"
# What `.test_durations` may miss of the cases the repro jobs split, toolchain aside (it doesn't
# measure them): a case it misses counts as the average and only lands worse placed.
DURATIONS_MAX_MISSING = 0.10


@dataclass(frozen=True)
class Collected:
    """A repro case as pytest collected it: its classes, with whether each is its PR cell."""

    id: str
    mechanisms: tuple[tuple[str, bool], ...]
    marks: frozenset[str]

    @property
    def mechanism(self) -> str:
        return self.mechanisms[0][0] if self.mechanisms else ""

    @property
    def in_a_pr(self) -> bool:
        return "exhaustive" not in self.marks


def _collect(*args: str | Path, **env: str) -> subprocess.CompletedProcess[str]:
    """Collect `repro/` in a pytest of its own, without running a case."""
    clean = {
        name: value
        for name, value in os.environ.items()
        if name not in VERIFICATION_VARIABLES and not name.startswith("COV_CORE_")
    }
    command = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"]
    return subprocess.run(
        [*command, REPRO_DIR, *args],
        cwd=REPO,
        env={**clean, **env},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


@pytest.fixture(scope="module")
def collected(tmp_path_factory: pytest.TempPathFactory) -> list[Collected]:
    """Collect `repro/` as a PR's jobs do, and read each case's classes."""
    report = tmp_path_factory.mktemp("clases") / "clases.json"
    result = _collect(**{CLASSES_REPORT: str(report)})
    assert result.returncode == 0, result.stdout + result.stderr
    return [
        Collected(
            id=case["id"],
            mechanisms=tuple((name, pr) for name, pr in case["mechanisms"]),
            marks=frozenset(case["marks"]),
        )
        for case in json.loads(report.read_text(encoding="utf-8"))
    ]


def _registered() -> set[str]:
    kill = importlib.import_module(
        "tests.integration.repro.isolation.test_phase4_recovery"
    ).KILL_CLASSES
    return set(MECHANISMS) | {f"{KILL_PREFIX}{name}" for name in kill}


def test_the_collection_sees_every_repro_case(collected: list[Collected]) -> None:
    assert len(collected) > len(_registered())
    assert all(case.id.startswith("tests/integration/repro/") for case in collected)


def test_every_repro_case_has_one_class(collected: list[Collected]) -> None:
    assert [case.id for case in collected if len(case.mechanisms) != 1] == [], (
        "cada caso de repro con una sola clase: @pytest.mark.mechanism (repro/mechanisms.py)"
    )


def test_every_class_is_registered_and_has_a_case(collected: list[Collected]) -> None:
    used = {case.mechanism for case in collected if case.mechanisms}
    assert used - _registered() == set(), "clase sin su línea en repro/mechanisms.py"
    assert _registered() - used == set(), "clase sin ningún caso"


def test_every_class_has_one_cell_in_a_pr(collected: list[Collected]) -> None:
    """The PR runs one cell per mechanism: a class with none tests nothing there."""
    in_a_pr = Counter(case.mechanism for case in collected if case.in_a_pr)
    assert {name: in_a_pr[name] for name in _registered() if in_a_pr[name] != 1} == {}, (
        "cada clase, una sola celda en la PR (pr=True); las demás, exhaustive"
    )


def test_a_cell_runs_in_a_pr_exactly_when_its_class_says_so(collected: list[Collected]) -> None:
    """An `exhaustive` written by hand on a PR cell would leave its class without one."""
    assert [
        case.id for case in collected if case.mechanisms and case.in_a_pr != case.mechanisms[0][1]
    ] == []


def test_a_smoke_case_is_its_classs_cell_in_a_pr(collected: list[Collected]) -> None:
    assert [case.id for case in collected if "smoke" in case.marks and not case.in_a_pr] == []


def test_no_pr_cell_outside_the_toolchains_may_skip(collected: list[Collected]) -> None:
    """A PR cell that skips proves nothing in the PR, and its class would have no cell there."""
    assert [
        case.id
        for case in collected
        if case.in_a_pr and "toolchain" not in case.marks and case.marks & {"skip", "skipif"}
    ] == []


def test_a_class_runs_in_one_job(collected: list[Collected]) -> None:
    """The toolchain cases have a job of their own: a class across both would split its cells."""
    jobs: dict[str, set[bool]] = {}
    for case in collected:
        jobs.setdefault(case.mechanism, set()).add("toolchain" in case.marks)
    assert {name for name, toolchain in jobs.items() if len(toolchain) > 1} == set()


def test_every_kill_point_has_one_class() -> None:
    recovery = importlib.import_module("tests.integration.repro.isolation.test_phase4_recovery")
    classified = [point for points in recovery.KILL_CLASSES.values() for point in points]

    assert sorted(classified) == sorted(recovery.POINTS), "cada punto en una sola clase"
    firsts = {points[0] for points in recovery.KILL_CLASSES.values()}
    assert firsts == recovery.REPRESENTATIVES, "la primera celda de cada clase corre en la PR"


def test_the_durations_know_nine_cases_in_ten(collected: list[Collected]) -> None:
    """The PR's parts come from `.test_durations`; the nightly's `test_durations` refreshes it."""
    durations = json.loads((REPO / ".test_durations").read_text(encoding="utf-8"))
    split = [case.id for case in collected if "toolchain" not in case.marks]
    missing = [case for case in split if case not in durations]

    assert len(missing) <= DURATIONS_MAX_MISSING * len(split), (
        f".test_durations no conoce {len(missing)} de {len(split)} casos: copia encima el "
        "artefacto test_durations de la celda Linux 3.13 de la nocturna"
    )


# How each macOS cell of the nightly takes its third (suite-completa.yml, ci_repro_turn.py).
THIRDS = ("-m", "repro and not toolchain", "--splits=3", "--splitting-algorithm=least_duration")


@pytest.mark.parametrize("known", [True, False], ids=["measured", "unknown"])
def test_the_three_thirds_of_a_night_are_every_repro_case_once(
    collected: list[Collected], tmp_path: Path, known: bool
) -> None:
    """A case in no third would run on no macOS cell that night, and nobody would see it. One
    without its duration, as a new one, lands in a third too."""
    durations = json.loads((REPO / ".test_durations").read_text(encoding="utf-8"))
    path = tmp_path / "durations"
    path.write_text(json.dumps(durations if known else {}), encoding="utf-8")

    thirds = []
    for group in (1, 2, 3):
        result = _collect(*THIRDS, f"--group={group}", f"--durations-path={path}")
        assert result.returncode == 0, result.stdout + result.stderr
        thirds.append([line for line in result.stdout.splitlines() if "::" in line])

    assert all(thirds)
    cases = [case.id for case in collected if "toolchain" not in case.marks]
    assert sorted(case for third in thirds for case in third) == sorted(cases)


@pytest.mark.parametrize("group", ["", "0", "4"])
def test_a_third_that_doesnt_exist_fails_instead_of_running_less(group: str) -> None:
    """What a cell gets when its turn wasn't computed."""
    assert _collect(*THIRDS, f"--group={group}").returncode == pytest.ExitCode.USAGE_ERROR


def test_cells_keeps_each_values_id_and_marks_and_runs_one_in_a_pr() -> None:
    made = cells(
        "x/y",
        [pytest.param("a", id="uno", marks=pytest.mark.smoke), ("b", 2), "c"],
        pr=1,
    )

    assert [cell.values for cell in made] == [("a",), ("b", 2), ("c",)]
    assert [cell.id for cell in made] == ["uno", None, None]
    assert [[(m.name, m.args, m.kwargs) for m in cell.marks] for cell in made] == [
        [("smoke", (), {}), ("mechanism", ("x/y",), {"pr": False})],
        [("mechanism", ("x/y",), {"pr": True})],
        [("mechanism", ("x/y",), {"pr": False})],
    ]
    assert all(not cell.marks[-1].kwargs["pr"] for cell in cells("x/y", ["a", "b"], pr=None))
