import ast
import json
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, fields, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
import yaml
from pydantic import ValidationError

from lictor.adapters.agents.claude_cli import HARNESS_ROOTS
from lictor.adapters.config.loader import (
    DEFAULT_PROFILES_DIR,
    PackagedProfiles,
    _resolve_acceptance,
    _resolve_controls,
    config_fingerprint,
    declared_profile,
    detect_profile,
    export_config_schema,
    init_config_file,
    list_profiles,
    load_config,
    load_profile,
    missing_acceptance_run_message,
    project_root_of,
    render_hints,
    resolve_defences,
)
from lictor.adapters.config.models import (
    DEFAULT_MODEL,
    AcceptanceConfig,
    BackendConfig,
    CommandControlConfig,
    ControlChange,
    ControlConfig,
    LictorConfig,
    LimitsConfig,
    PathsConfig,
    Profile,
    ProfileVerification,
    ProjectVerification,
    ReaderControlConfig,
    RetentionConfig,
    RoleEffortsConfig,
    RoleModelsConfig,
    SurveyAdvice,
    SurveyConfig,
    TurnLimitsConfig,
    agent_commands_message,
    agent_run_problems,
    conventions_message,
    domain_control,
    domain_controls,
    survey_message,
)
from lictor.adapters.config.profiles.python_uv import (
    lictor_api,
    lictor_complexity,
    lictor_coverage,
    lictor_deprecations,
    lictor_doubles,
    lictor_duplication,
    lictor_gherkin,
    lictor_impostor,
    lictor_metadata,
    lictor_module_names,
    lictor_outcome,
    lictor_project_path,
    lictor_structure,
    lictor_survey,
    lictor_targets,
    lictor_with_src,
)
from lictor.adapters.config.profiles.python_uv.lictor_project_path import (
    pytest_load_initial_conftests,
)
from lictor.domain.controls import (
    AgentCommands,
    AgentFix,
    CommandControl,
    agent_commands,
    granted_tools,
)
from lictor.domain.errors import ConfigError, ExitCode
from lictor.domain.interface_proof import InterfaceImpostor
from lictor.domain.model import (
    AGENT_ROLES,
    EFFORTS,
    ROLE_TEXT,
    ModelChoice,
    RoleModels,
    TurnLimits,
)
from lictor.domain.rules import StubConstant, banned_matches, harness_exempt_message

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_load_python_uv_profile() -> None:
    profile = load_profile("python-uv")
    assert profile.name == "python-uv"
    assert profile.version == "0.6"
    assert profile.status == "stable"
    assert profile.detect == ["pyproject.toml"]
    assert "tests/acceptance/" in profile.paths.driver
    assert "tests/acceptance/" in profile.paths.protected
    assert [c.id for c in profile.controls] == [
        "lint",
        "format",
        "types",
        "unit",
        "coverage",
        "complexity",
        "duplication",
        "structure",
        "api",
        "suite",
    ]


@pytest.mark.parametrize(
    "line",
    [
        'sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))',
        "sys.path.append('src')",
        "sys.path[:0] = ['src']",
        "sys.path = ['src', *sys.path]",
        "sys.path += ['src']",
        "sys.path.extend(['src'])",
    ],
)
def test_the_profile_refuses_reordering_the_import_path(line: str) -> None:
    """`src` goes behind the dependencies on purpose: in front, it can replace one (F12)."""
    assert banned_matches([line], load_profile("python-uv").banned_patterns)


@pytest.mark.parametrize(
    "line", ["import sys", "print(sys.path)", "assert 'src' in sys.path", "sys.path == []"]
)
def test_the_profile_lets_code_read_the_import_path(line: str) -> None:
    assert banned_matches([line], load_profile("python-uv").banned_patterns) == []


def test_the_driver_is_told_not_to_touch_the_import_path() -> None:
    hints = load_profile("python-uv").acceptance.driver_hints

    assert "sys.path" in hints
    assert "ya está en el path" in hints


def test_load_profile_with_version_suffix() -> None:
    profile = load_profile("python-uv@0.6")
    assert profile.name == "python-uv"
    assert profile.version == "0.6"


def test_load_profile_unknown_or_wrong_version_raises_config_error() -> None:
    with pytest.raises(ConfigError) as exc_info:
        load_profile("nonexistent-profile")
    assert exc_info.value.exit_code == ExitCode.PRECONDITION

    with pytest.raises(ConfigError):
        load_profile("python-uv@9.9")


def test_list_profiles_includes_python_uv() -> None:
    profiles = list_profiles()
    names = [p.name for p in profiles]
    assert "python-uv" in names


def test_each_profile_adds_its_section_to_the_skill(tmp_path: Path) -> None:
    packaged = PackagedProfiles()
    assert packaged.names() == ["generic", "python-uv"]
    assert "uv add --dev" in (packaged.profile_text("python-uv", "skill") or "")

    profile = (DEFAULT_PROFILES_DIR / "python-uv.json").read_text(encoding="utf-8")
    (tmp_path / "a.json").write_text(profile.replace('"python-uv"', '"a"', 1), encoding="utf-8")
    (tmp_path / "b.json").write_text(profile.replace('"python-uv"', '"b"', 1), encoding="utf-8")
    (tmp_path / "b.skill.md").write_text("Lo de b.\n", encoding="utf-8")
    profiles = PackagedProfiles(tmp_path)
    assert profiles.names() == ["a", "b"]
    # A profile without a section adds nothing.
    assert profiles.profile_text("a", "skill") is None
    assert profiles.profile_text("b", "skill") == "Lo de b.\n"
    # Each skill takes the file of its own suffix.
    assert profiles.profile_text("b", "bootstrap") is None


@pytest.mark.parametrize(
    ("name", "why"),
    [
        ("cobol", r"Perfil desconocido: 'cobol'\. Los de esta versión: generic, python-uv"),
        ("python-uv@0.1", "ya no existe: usa python-uv@0.6"),
        (
            "python-uv@0.2",
            "ya no existe: usa python-uv@0.6, que hace fallar en unit los tests que usan lo que "
            "quitará la próxima versión mayor de pytest",
        ),
        ("python-uv@9.9", "no coincide"),
    ],
)
def test_a_profile_asked_for_is_refused_as_init_would_refuse_it(name: str, why: str) -> None:
    with pytest.raises(ConfigError, match=why):
        PackagedProfiles().requested(name)


def test_a_profile_asked_for_with_its_version_gives_its_name() -> None:
    assert PackagedProfiles().requested("python-uv@0.6") == "python-uv"
    assert PackagedProfiles().requested("python-uv") == "python-uv"


def test_the_detected_profile_is_the_one_init_would_choose(tmp_path: Path) -> None:
    assert PackagedProfiles().detected(tmp_path) is None

    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    assert PackagedProfiles().detected(tmp_path) == "python-uv"


def test_the_project_root_is_found_from_a_subdirectory(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    deep = repo / "src" / "pkg"
    deep.mkdir(parents=True)
    # Outside a repository and without lictor.json, the directory itself.
    assert project_root_of(deep) == deep.resolve()

    (repo / ".git").mkdir()
    assert project_root_of(deep) == repo.resolve()

    (repo / "src" / "lictor.json").write_text("{}", encoding="utf-8")
    assert project_root_of(deep) == (repo / "src").resolve()


def test_the_project_root_stops_at_the_repository(tmp_path: Path) -> None:
    """A `lictor.json` above the repository belongs to another project."""
    (tmp_path / "lictor.json").write_text("{}", encoding="utf-8")
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    # A linked worktree has a `.git` file, not a directory.
    (repo / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")

    assert project_root_of(repo / "src") == repo.resolve()


def test_the_declared_profile_is_read_even_from_a_file_that_doesnt_load(tmp_path: Path) -> None:
    """The skill helps most when `lictor.json` is broken, so it reads only the profile."""
    assert declared_profile(tmp_path) is None

    (tmp_path / "lictor.json").write_text(
        '{"profile": "python-uv@0.1", "acceptance": {"report": "junit"}}', encoding="utf-8"
    )
    assert declared_profile(tmp_path) == "python-uv"


@pytest.mark.parametrize(
    ("content", "why"),
    [
        ("{roto", "`lictor.json` no se pudo leer"),
        ("[]", "no dice su perfil"),
        ('{"profile": 3}', "no dice su perfil"),
        ('{"profile": "@0.2"}', "no dice su perfil"),
    ],
)
def test_a_lictor_json_without_a_readable_profile_says_why(
    tmp_path: Path, content: str, why: str
) -> None:
    (tmp_path / "lictor.json").write_text(content, encoding="utf-8")

    with pytest.raises(ConfigError, match=why):
        declared_profile(tmp_path)


def test_controls_must_have_unique_ids(tmp_path: Path) -> None:
    profile = load_profile("python-uv")
    dup_control = profile.controls[0]
    raw = profile.model_dump()
    raw["controls"] = [dup_control.model_dump(), dup_control.model_dump()]

    with pytest.raises(ValidationError, match="únicos"):
        Profile.model_validate(raw)

    init_config_file(tmp_path, profile_name="python-uv")
    cfg_raw = load_config(tmp_path).model_dump()
    cfg_raw["controls"] = [dup_control.model_dump(), dup_control.model_dump()]
    with pytest.raises(ValidationError, match="únicos"):
        LictorConfig.model_validate(cfg_raw)


@pytest.mark.parametrize("level", ["L1", "L2", "L4", "L5"])
def test_control_allowed_levels(level: str) -> None:
    ctrl = CommandControlConfig.model_validate(
        {
            "id": "chk",
            "level": level,
            "run": "cmd check",
            "report": "exit-code",
            "mode": "block",
        }
    )
    assert ctrl.level == level


@pytest.mark.parametrize("invalid_level", ["L0", "L3", "L6", "invalid"])
def test_control_rejects_disallowed_levels(invalid_level: str) -> None:
    with pytest.raises(ValidationError):
        CommandControlConfig.model_validate(
            {
                "id": "chk",
                "level": invalid_level,
                "run": "cmd check",
                "report": "exit-code",
                "mode": "block",
            }
        )


def test_junit_report_requires_out_placeholder_in_control() -> None:
    with pytest.raises(ValidationError, match=r"\{out\}"):
        CommandControlConfig.model_validate(
            {
                "id": "unit",
                "level": "L2",
                "run": "cmd test tests/unit",
                "report": "junit",
                "mode": "block",
            }
        )

    valid = CommandControlConfig.model_validate(
        {
            "id": "unit",
            "level": "L2",
            "run": "cmd test tests/unit --xml {out}",
            "report": "junit",
            "mode": "block",
        }
    )
    assert "{out}" in valid.run


def test_the_acceptance_needs_out_where_it_leaves_its_report() -> None:
    with pytest.raises(ValidationError, match=r"\{out\}"):
        AcceptanceConfig.model_validate({"run": "cmd acceptance"})

    assert AcceptanceConfig.model_validate({"run": "cmd {out}"}).run == "cmd {out}"


def test_a_control_whose_command_doesnt_split_is_refused_at_load_naming_it() -> None:
    """ADR-0008, point 1: an unclosed quote is a configuration error, not a crash in a run."""
    with pytest.raises(ValidationError, match=r"run del control 'unit'.*No closing quotation"):
        CommandControlConfig.model_validate(
            {"id": "unit", "level": "L2", "run": "cmd 'tests --xml {out}", "report": "junit"}
        )


def test_an_acceptance_whose_command_doesnt_split_is_refused_at_load() -> None:
    with pytest.raises(ValidationError, match=r"acceptance.*No closing quotation"):
        AcceptanceConfig.model_validate({"run": 'cmd "{out}'})


def test_a_project_control_that_doesnt_split_stops_the_load(tmp_path: Path) -> None:
    (tmp_path / "lictor.json").write_text(
        json.dumps(
            {
                "profile": "python-uv",
                "controls": [{"id": "lint", "run": "uv run ruff check 'src"}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match=r"run del control 'lint'"):
        load_config(tmp_path)


@pytest.mark.parametrize("report", ["junit", "exit-code"])
def test_the_acceptance_report_is_refused_and_says_why(report: str) -> None:
    """ADR-0009: the acceptance always reads JUnit, so the field decided nothing."""
    with pytest.raises(ValidationError, match=r"quita acceptance\.report"):
        AcceptanceConfig.model_validate({"run": "cmd {out}", "report": report})


def test_paths_allows_driver_inside_protected() -> None:
    paths = PathsConfig(
        writable=["src/", "tests/unit/"],
        driver=["tests/acceptance/"],
        protected=["features/", "tests/acceptance/", "lictor.json"],
    )
    assert "tests/acceptance/" in paths.driver
    assert "tests/acceptance/" in paths.protected


def test_paths_allows_a_protected_path_inside_writable() -> None:
    """S59: a file of the person among the agent's, which the agent may not change."""
    paths = PathsConfig(
        writable=["src/"],
        driver=["tests/acceptance/"],
        protected=["src/app/migrations/0003_triggers.py", "tests/acceptance/"],
    )

    assert paths.protected[0] == "src/app/migrations/0003_triggers.py"


@pytest.mark.parametrize(
    ("writable", "driver", "protected"),
    [
        (["src/", "features/"], ["tests/acceptance/"], ["features/", "tests/acceptance/"]),
        (["src/sub/"], ["tests/acceptance/"], ["src/", "tests/acceptance/"]),
        (["src/", "tests/acceptance/"], ["tests/acceptance/"], ["tests/acceptance/"]),
        (["tests/"], ["tests/acceptance/"], ["features/", "tests/acceptance/"]),
        (["src/", "tests/acceptance/"], ["tests/acceptance/"], ["features/"]),
        # A carve-out of one writable path doesn't open it to another inside it.
        (["src/", "src/legacy/sub/"], ["tests/acceptance/"], ["src/legacy/", "tests/acceptance/"]),
    ],
)
def test_paths_rejects_overlap_between_writable_and_protected_or_driver(
    writable: list[str],
    driver: list[str],
    protected: list[str],
) -> None:
    with pytest.raises(ValidationError, match="solap"):
        PathsConfig(writable=writable, driver=driver, protected=protected)


@pytest.mark.parametrize(
    "short_alias",
    [
        "opus",
        "sonnet",
        "haiku",
        "default",
        "latest",
        "claude",
        "claude-opus",
        "claude-sonnet",
        "claude-haiku",
        "claude-sonnet-latest",
        "   ",
    ],
)
@pytest.mark.parametrize("role", AGENT_ROLES)
def test_backend_model_rejects_short_aliases(short_alias: str, role: str) -> None:
    with pytest.raises(ValidationError, match=f"backend.model.{role}"):
        BackendConfig.model_validate({"model": {role: short_alias}})


@pytest.mark.parametrize(
    "full_model_id",
    [
        "claude-sonnet-4-5-20250929",
        "claude-sonnet-5-5",
        "claude-opus-4-6",
        "claude-haiku-4-5-20251001",
    ],
)
def test_backend_model_accepts_full_ids(full_model_id: str) -> None:
    backend = BackendConfig.model_validate({"model": {"implement": f" {full_model_id} "}})
    assert backend.model.implement == full_model_id


def test_every_role_takes_the_default_model_and_no_effort() -> None:
    choice = ModelChoice(DEFAULT_MODEL, None)

    assert BackendConfig().models() == RoleModels(choice, choice, choice)


def test_a_model_and_an_effort_may_be_given_for_some_roles_only() -> None:
    backend = BackendConfig.model_validate(
        {"model": {"refactor": "claude-haiku-4-5-20251001"}, "effort": {"driver": "xhigh"}}
    )

    assert backend.models() == RoleModels(
        driver=ModelChoice(DEFAULT_MODEL, "xhigh"),
        implement=ModelChoice(DEFAULT_MODEL, None),
        refactor=ModelChoice("claude-haiku-4-5-20251001", None),
    )


@pytest.mark.parametrize("effort", EFFORTS)
def test_every_effort_the_backend_takes_is_accepted(effort: str) -> None:
    backend = BackendConfig.model_validate({"effort": {"implement": effort}})
    assert backend.models().implement.effort == effort


@pytest.mark.parametrize(
    "effort", [{"driver": "huge"}, {"implementer": "low"}, {"refactor": ""}, {"driver": 3}]
)
def test_an_effort_out_of_shape_is_refused(effort: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        BackendConfig.model_validate({"effort": effort})


def test_a_model_for_an_unknown_role_is_refused() -> None:
    with pytest.raises(ValidationError):
        BackendConfig.model_validate({"model": {"implementer": DEFAULT_MODEL}})


def test_one_model_for_every_role_is_refused_with_the_new_shape() -> None:
    with pytest.raises(ValidationError) as raised:
        BackendConfig.model_validate({"model": "claude-sonnet-5-5"})

    message = str(raised.value)
    assert "backend.model ya no es un valor para todos ('claude-sonnet-5-5')" in message
    assert '"driver": "claude-sonnet-5-5"' in message
    assert '"refactor": "claude-sonnet-5-5"' in message, "the example names every role"


def test_one_effort_for_every_role_is_refused_with_the_new_shape() -> None:
    with pytest.raises(ValidationError) as raised:
        BackendConfig.model_validate({"effort": "high"})

    # It never took one: «no es», not «ya no es».
    assert "backend.effort no es un valor para todos ('high')" in str(raised.value)


@pytest.mark.parametrize(
    ("effort", "told"),
    [
        (
            {"driver": "huge"},
            "backend.effort.driver no admite 'huge': puede ser low, medium, high, xhigh, max",
        ),
        (
            {"reviewer": "low"},
            "backend.effort.reviewer no es un papel: los papeles son driver, implement, refactor",
        ),
    ],
)
def test_a_wrong_effort_is_told_in_a_sentence(effort: dict[str, object], told: str) -> None:
    with pytest.raises(ValidationError, match=re.escape(told)):
        BackendConfig.model_validate({"effort": effort})


def test_role_types_list_every_role() -> None:
    """`AGENT_ROLES` is the one list: a new role is an entry there and a field in each type."""
    domain = [tuple(f.name for f in fields(kind)) for kind in (TurnLimits, RoleModels)]
    config = [
        tuple(kind.model_fields) for kind in (TurnLimitsConfig, RoleModelsConfig, RoleEffortsConfig)
    ]

    assert all(names == AGENT_ROLES for names in (*domain, *config))
    assert tuple(ROLE_TEXT) == AGENT_ROLES


def test_each_role_has_its_own_turn_limit_by_default() -> None:
    """The highest calls seen in a real project stay at 65 to 70 % of each."""
    assert BackendConfig().max_turns.limits() == TurnLimits(driver=100, implement=80, refactor=40)


def test_a_turn_limit_may_be_given_for_some_roles_only() -> None:
    backend = BackendConfig.model_validate({"max_turns": {"implement": 60}})

    assert backend.max_turns.limits() == TurnLimits(driver=100, implement=60, refactor=40)


@pytest.mark.parametrize(
    "max_turns", [{"driver": 0}, {"refactor": -1}, {"implementer": 50}, {"driver": "x"}]
)
def test_a_turn_limit_out_of_shape_is_refused(max_turns: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        BackendConfig.model_validate({"max_turns": max_turns})


def test_one_turn_limit_for_every_role_is_refused_with_the_new_shape() -> None:
    with pytest.raises(ValidationError) as raised:
        BackendConfig.model_validate({"max_turns": 80})

    message = str(raised.value)
    assert "backend.max_turns ya no es un número para todos (80)" in message
    assert '{"driver": 100, "implement": 80, "refactor": 40}' in message


def test_the_default_model_is_a_full_id_the_validator_accepts() -> None:
    # Pydantic doesn't validate defaults: this is what checks the one `lictor init` writes.
    model = {role: DEFAULT_MODEL for role in AGENT_ROLES}
    assert BackendConfig.model_validate({"model": model}).models().driver.model == DEFAULT_MODEL


def test_detect_profile_by_pyproject_toml(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'demo'\n", encoding="utf-8")
    profile = detect_profile(tmp_path)
    assert profile.name == "python-uv"


def test_detect_profile_raises_when_no_match(tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as exc_info:
        detect_profile(tmp_path)
    assert exc_info.value.exit_code == ExitCode.PRECONDITION


def _profile_with_src() -> Profile:
    """The profile as a project without a workspace resolves it: `{source}` is `src`."""
    text = (DEFAULT_PROFILES_DIR / "python-uv.json").read_text(encoding="utf-8")
    return Profile.model_validate_json(text.replace("{source}", "src"))


def test_init_config_file_generates_and_does_not_overwrite_unless_forced(
    tmp_path: Path,
) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'demo'\n", encoding="utf-8")

    cfg = init_config_file(tmp_path)
    config_path = tmp_path / "lictor.json"
    assert config_path.is_file()
    assert cfg.profile_name == "python-uv@0.6"
    assert cfg.to_write == ()

    raw_disk = json.loads(config_path.read_text(encoding="utf-8"))
    assert "detect" not in raw_disk
    assert "status" not in raw_disk
    assert raw_disk["profile"] == "python-uv@0.6"

    loaded = load_config(tmp_path)
    assert loaded.version == "0.1"
    assert loaded.profile == "python-uv@0.6"
    profile = _profile_with_src()
    assert loaded.paths == profile.paths
    assert loaded.controls == profile.controls
    assert loaded.agent_tools == profile.agent_tools
    assert loaded.hints == render_hints(profile, tmp_path)

    # No sobrescribe si force=False
    with pytest.raises(ConfigError) as exc_info:
        init_config_file(tmp_path, model="claude-opus-4-6", force=False)
    assert exc_info.value.exit_code == ExitCode.PRECONDITION
    assert load_config(tmp_path).backend.model.driver == cfg.model

    # Con force=True sí sobrescribe
    updated = init_config_file(tmp_path, model="claude-opus-4-6", force=True)
    assert updated.model == "claude-opus-4-6"
    # The chosen model goes to every role.
    assert load_config(tmp_path).backend.models() == RoleModels(
        *(ModelChoice("claude-opus-4-6") for _ in AGENT_ROLES)
    )


def test_load_config_from_repo_root_lictor_json() -> None:
    cfg = load_config(REPO_ROOT / "lictor.json")
    assert cfg.profile == "python-uv@0.6"
    assert cfg.paths.writable == ["src/", "tests/unit/"]
    assert any(c.id == "architecture" for c in cfg.controls)


# What else a self-verification step may take on a runner 1.4 times slower, besides its slowest
# control, in seconds: if one control hangs and the rest take what they usually do, Lictor cuts it,
# and not the CI. L1, L2 and L4: the whole step, about 4.5 min. L5: only a shard of the mutation,
# plus building the environment and reading the report, under 1 min; 2 min is the least any step
# leaves.
CHECK_STEP_MARGINS_S = {frozenset({"L1", "L2", "L4"}): 270, frozenset({"L5"}): 120}
MATRIX_VALUE = re.compile(r"\$\{\{\s*matrix\.(\w+)\s*\}\}")


@dataclass(frozen=True)
class _CheckStep:
    """A `lictor check` step of ci.yml, once per value of its job's matrix that it names."""

    job: str
    levels: frozenset[str]
    ids: frozenset[str] | None  # its `--control`s; None: every control of its levels
    cut_s: int
    job_cut_s: int

    def runs(self, control: ControlConfig) -> bool:
        return control.level in self.levels and (self.ids is None or control.id in self.ids)


def _ci_check_steps() -> list[_CheckStep]:
    """Each `lictor check` step of ci.yml, with its job's matrix written in."""
    ci = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))
    found = []
    for job_id, job in ci["jobs"].items():
        matrix = job.get("strategy", {}).get("matrix", {})
        for step in job["steps"]:
            run = step.get("run", "")
            if "lictor check" not in run:
                continue
            names = set(MATRIX_VALUE.findall(run))
            assert len(names) <= 1, (job_id, run)
            values = matrix[names.pop()] if names else [None]
            for value in values:
                tokens = shlex.split(MATRIX_VALUE.sub(str(value), run))
                assert "--keep-going" in tokens, job_id
                levels = frozenset(tokens[tokens.index("--level") + 1].split(","))
                ids = [tokens[i + 1] for i, word in enumerate(tokens) if word == "--control"]
                found.append(
                    _CheckStep(
                        job_id,
                        levels,
                        frozenset(ids) if ids else None,
                        int(step["timeout-minutes"]) * 60,
                        int(job["timeout-minutes"]) * 60,
                    )
                )
    return found


def test_the_ci_self_verification_runs_every_control_of_lictor_json_once() -> None:
    """The CI filters by level to skip the acceptance; a control at another level would be lost."""
    steps = _ci_check_steps()
    controls = load_config(REPO_ROOT / "lictor.json").controls

    assert all("L3" not in step.levels for step in steps), steps
    assert {c.id: sum(step.runs(c) for step in steps) for c in controls} == {
        c.id: 1 for c in controls
    }


def test_the_ci_runs_each_mutation_shard_once() -> None:
    """The mutation is split in shards, each a control of lictor.json with the same `min_score`
    over its own mutants: a pass whose shards all reach it reaches it as a whole."""
    controls = [
        c
        for c in load_config(REPO_ROOT / "lictor.json").controls
        if isinstance(c, CommandControlConfig) and c.report == "mutation"
    ]
    count = len(controls)
    mutation = [step for step in _ci_check_steps() if step.levels == {"L5"}]

    assert count > 1
    assert [(c.id, c.run) for c in controls] == [
        (f"mutation-{k}", f"uv run python scripts/mutation_score.py {{out}} --shard {k}/{count}")
        for k in range(1, count + 1)
    ]
    assert {c.min_score for c in controls} == {95}
    assert [step.ids for step in mutation] == [frozenset({c.id}) for c in controls]
    ci = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))
    assert ci["jobs"]["mutation"]["name"].endswith(f" de {count})")


def test_lictor_cuts_a_hung_control_before_the_ci_cuts_its_step() -> None:
    """A cut of the CI leaves no log or verdict of the control, and stops `--keep-going`."""
    controls = load_config(REPO_ROOT / "lictor.json").controls
    steps = _ci_check_steps()

    assert {step.levels for step in steps} == set(CHECK_STEP_MARGINS_S)
    for step in steps:
        # Below the job's, so a hung step still leaves the next one to upload `.lictor/check/`.
        assert step.cut_s < step.job_cut_s, step
        slowest = max(
            c.timeout_s for c in controls if step.runs(c) and isinstance(c, CommandControlConfig)
        )
        assert slowest + CHECK_STEP_MARGINS_S[step.levels] <= step.cut_s, (step, slowest)


def test_load_config_errors_on_missing_or_invalid_json(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_config(tmp_path / "missing.json")

    bad_json = tmp_path / "lictor.json"
    bad_json.write_text("{bad json", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(bad_json)

    invalid_cfg = tmp_path / "invalid.json"
    invalid_cfg.write_text(json.dumps({"profile": "python-uv@0.6", "backend": {"model": "opus"}}))
    with pytest.raises(ConfigError):
        load_config(invalid_cfg)


def test_acceptance_failure_exit_codes_default_to_one() -> None:
    assert AcceptanceConfig(run="suite {out}").failure_exit_codes == [1]


def test_acceptance_failure_exit_codes_come_from_the_profile() -> None:
    assert load_profile("python-uv").acceptance.failure_exit_codes == [1]


@pytest.mark.parametrize("codes", [[], [0], [1, 0]])
def test_acceptance_failure_exit_codes_reject_invalid_values(codes: list[int]) -> None:
    with pytest.raises(ValidationError):
        AcceptanceConfig(run="suite {out}", failure_exit_codes=codes)


def test_project_acceptance_inherits_the_failure_codes_of_its_profile(tmp_path: Path) -> None:
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    profile = load_profile("python-uv").model_dump(mode="json")
    profile["acceptance"]["failure_exit_codes"] = [1, 2]
    (profiles / "python-uv.json").write_text(json.dumps(profile), encoding="utf-8")
    config = tmp_path / "lictor.json"
    config.write_text(
        json.dumps(
            {
                "profile": "python-uv@0.6",
                "acceptance": {"run": "otra {out}"},
            }
        ),
        encoding="utf-8",
    )

    loaded = load_config(config, profiles)

    assert loaded.acceptance.run == "otra {out}"
    assert loaded.acceptance.failure_exit_codes == [1, 2]


def _project_acceptance(tmp_path: Path, acceptance: dict[str, object]) -> LictorConfig:
    config = tmp_path / "lictor.json"
    config.write_text(
        json.dumps({"profile": "python-uv@0.6", "acceptance": acceptance}), encoding="utf-8"
    )
    return load_config(config)


def test_a_project_that_changes_the_acceptance_keeps_the_profiles_selector(
    tmp_path: Path,
) -> None:
    """The selector goes after `run` as it is now: `-n auto` or another folder keep it valid."""
    loaded = _project_acceptance(
        tmp_path, {"run": "uv run pytest tests/bdd -n auto --junitxml {out}"}
    )

    assert loaded.acceptance.agent_select == load_profile("python-uv").acceptance.agent_select
    assert loaded.acceptance.agent_select == "-k test_{scenario_name}"


def test_a_project_may_write_its_own_selector_or_none(tmp_path: Path) -> None:
    own = _project_acceptance(tmp_path, {"run": "x {out}", "agent_select": "-k {scenario}"})
    none = _project_acceptance(tmp_path, {"run": "x {out}", "agent_select": None})

    assert own.acceptance.agent_select == "-k {scenario}"
    assert none.acceptance.agent_select is None


def test_the_agent_runs_the_whole_acceptance_unless_the_person_says_otherwise(
    tmp_path: Path,
) -> None:
    """0.38.0: `acceptance.agent_whole`, true by default, false only when the person writes it."""
    assert load_config(_project(tmp_path)).acceptance.agent_whole is True
    inherited = _project_acceptance(tmp_path, {"run": "x {out}"})
    off = _project_acceptance(tmp_path, {"run": "x {out}", "agent_whole": False})

    assert inherited.acceptance.agent_whole is True
    assert off.acceptance.agent_whole is False
    assert off.acceptance.agent_select == "-k test_{scenario_name}"


def _profile_with_acceptance(tmp_path: Path, **fields: object) -> Path:
    """A copy of the packaged profiles whose `python-uv` acceptance declares `fields` too."""
    profiles = _profiles_copy(tmp_path / "profiles")
    profile = load_profile("python-uv").model_dump(mode="json")
    profile["acceptance"].update(fields)
    (profiles / "python-uv.json").write_text(json.dumps(profile), encoding="utf-8")
    return profiles


def test_writing_only_agent_whole_inherits_run_and_timeout_from_the_profile(
    tmp_path: Path,
) -> None:
    """0.38.0: the acceptance is merged field by field, so turning the whole acceptance off
    copies nothing of the profile's."""
    profiles = _profile_with_acceptance(tmp_path, timeout_s=900)
    inherited = load_config(_project(tmp_path), profiles).acceptance

    off = load_config(_project(tmp_path, acceptance={"agent_whole": False}), profiles).acceptance

    assert off.agent_whole is False
    assert off.run == inherited.run
    assert off.timeout_s == inherited.timeout_s == 900
    assert off.model_copy(update={"agent_whole": True}) == inherited


def test_what_the_project_writes_in_its_acceptance_wins_over_the_profile(tmp_path: Path) -> None:
    profiles = _profile_with_acceptance(tmp_path, timeout_s=900, failure_exit_codes=[1, 2])
    written = {"run": "otra {out}", "timeout_s": 30, "agent_select": None}

    loaded = load_config(_project(tmp_path, acceptance=written), profiles).acceptance

    assert (loaded.run, loaded.timeout_s, loaded.agent_select) == ("otra {out}", 30, None)
    assert loaded.failure_exit_codes == [1, 2]


def test_an_acceptance_without_run_fails_when_the_profile_gives_none(tmp_path: Path) -> None:
    """`generic` declares no acceptance: there is no `run` to inherit, and the load says so."""
    path = tmp_path / "lictor.json"
    path.write_text(
        json.dumps(
            {
                "profile": "generic@0.2",
                "paths": {"writable": ["iva/"], "driver": ["acceptance/"], "protected": ["f/"]},
                "code_paths": ["iva/"],
                "acceptance": {"agent_whole": False, "timeout_s": 30},
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ConfigError) as refused:
        load_config(path)

    assert str(refused.value).startswith(
        "Falta acceptance.run: el perfil generic no declara aceptación."
    )
    assert "Field required" not in str(refused.value)


def test_a_run_written_as_null_is_a_run_not_written(tmp_path: Path) -> None:
    """The schema admits `"run": null`: it inherits like a `run` left out, and without a profile
    that gives one it is told in Lictor's words, never as pydantic's «valid string»."""
    inherited = load_config(_project(tmp_path)).acceptance

    loaded = load_config(_project(tmp_path, acceptance={"run": None, "timeout_s": 30})).acceptance

    assert loaded == inherited.model_copy(update={"timeout_s": 30})
    path = tmp_path / "lictor.json"
    path.write_text(
        json.dumps(
            {
                "profile": "generic@0.2",
                "paths": {"writable": ["iva/"], "driver": ["acceptance/"], "protected": ["f/"]},
                "code_paths": ["iva/"],
                "acceptance": {"run": None, "timeout_s": 30},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as refused:
        load_config(path)
    assert str(refused.value) == missing_acceptance_run_message("generic")
    assert "valid string" not in str(refused.value)


def test_a_file_that_loaded_before_resolves_the_same_acceptance(tmp_path: Path) -> None:
    """The merge field by field changes nothing for whoever writes `run`: no profile declares
    `timeout_s`, and the rest was already inherited."""
    profile = load_profile("python-uv").acceptance
    assert profile is not None
    assert "timeout_s" not in profile.model_fields_set

    loaded = _project_acceptance(tmp_path, {"run": "x {out}"}).acceptance

    assert loaded.model_dump() == {
        "run": "x {out}",
        "timeout_s": 600,
        "failure_exit_codes": profile.failure_exit_codes,
        "driver_hints": "",
        "agent_select": profile.agent_select,
        "needs": [],
        "budget_s": None,
        "agent_whole": True,
        "parallel": 1,
    }


def test_the_acceptance_budget_is_inherited_and_checked_against_the_resolved_timeout(
    tmp_path: Path,
) -> None:
    """0.38.0: `budget_s` goes field by field like the rest; its timeout is the resolved one."""
    profile = load_profile("python-uv")
    assert profile.acceptance is not None
    alone = _project_acceptance(tmp_path, {"budget_s": 60}).acceptance
    assert (alone.run, alone.budget_s) == (profile.acceptance.run, 60)

    declaring = profile.model_copy(
        update={"acceptance": profile.acceptance.model_copy(update={"budget_s": 45})}
    )
    assert _resolve_acceptance({"agent_whole": False}, declaring) == {
        **profile.acceptance.model_dump(
            mode="json", exclude={"driver_hints", "needs_plugins", "agent_whole"}
        ),
        "budget_s": 45,
        "agent_whole": False,
    }

    with pytest.raises(ConfigError, match="budget_s"):
        _project_acceptance(tmp_path, {"budget_s": 700})


def test_a_profile_cannot_declare_whether_the_agent_runs_the_whole_acceptance() -> None:
    """It is the person's bet (note 04): no profile turns it off, nor writes it at all."""
    data = load_profile("python-uv").model_dump(mode="json")
    assert "agent_whole" not in data["acceptance"]
    data["acceptance"]["agent_whole"] = True

    with pytest.raises(
        ValidationError, match=r"Un perfil no puede declarar acceptance\.agent_whole"
    ):
        Profile.model_validate(data)


@pytest.mark.parametrize(
    ("select", "says"),
    [
        ("-k foo", "{scenario}"),
        ("-k {scenario} --junitxml {out}", "no lleva"),
        ("-k '{scenario}", "trocear"),
    ],
)
def test_a_selector_names_its_scenario_and_no_report(select: str, says: str) -> None:
    with pytest.raises(ValidationError, match=re.escape(says)):
        AcceptanceConfig(run="suite {out}", agent_select=select)


def test_profile_declares_how_verification_stays_out_of_the_agents_reach() -> None:
    profile = load_profile("python-uv")
    env = profile.verification.env
    assert "--no-install-workspace" in profile.verification.prepare
    assert "--all-packages" in profile.verification.prepare
    assert "--frozen" in profile.verification.prepare
    assert "--compile-bytecode" in profile.verification.prepare
    assert env["UV_PROJECT_ENVIRONMENT"] == "{env_dir}"
    assert env["UV_LINK_MODE"] == "copy"
    assert env["UV_NO_SYNC"] == "1"
    assert env["PYTHONDONTWRITEBYTECODE"] == "1"
    assert env["PYC_INVALIDATION_MODE"] == "UNCHECKED_HASH"
    assert env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"
    assert env["PYTHONNOUSERSITE"] == "1"
    assert env["UV_NO_ENV_FILE"] == "1"
    assert env["PYTEST_ADDOPTS"] == "-o pythonpath="
    assert profile.verification.plugin_variable == "PYTEST_PLUGINS"
    assert "PYTHONPATH" not in env


def test_profile_reaches_the_sources_only_after_the_tool_has_started() -> None:
    spec = resolve_defences(load_config(REPO_ROOT)).verification

    assert [path.name for path in spec.files] == [
        "lictor_project_path.py",
        "lictor_metadata.py",
        "lictor_outcome.py",
        "lictor_impostor.py",
        "lictor_gherkin.py",
        "lictor_targets.py",
        "lictor_doubles.py",
        "lictor_complexity.py",
        "lictor_duplication.py",
        "lictor_structure.py",
        "lictor_coverage.py",
        "lictor_survey.py",
        "lictor_api.py",
        "lictor_with_src.py",
        "lictor_deprecations.py",
        "lictor_module_names.py",
    ]
    assert all(path.is_file() for path in spec.files)
    assert spec.files_dir_command.startswith("{env_dir}/bin/python -I -B -c")
    assert "get_path" in spec.files_dir_command


def test_the_path_plugin_appends_the_sources_of_the_invocation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "path", ["primero"])
    config = SimpleNamespace(invocation_params=SimpleNamespace(dir=tmp_path), inipath=None)

    # A hook wrapper: its work is done by the time it yields to the other implementations.
    next(pytest_load_initial_conftests(cast(pytest.Config, config)))

    assert sys.path == ["primero", str(tmp_path / "src")]


def _imported(nodes: list[ast.AST]) -> set[str]:
    names = {
        alias.name.split(".")[0]
        for node in nodes
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    return names | {
        node.module.split(".")[0]
        for node in nodes
        if isinstance(node, ast.ImportFrom) and node.module
    }


def _runtime_nodes(tree: ast.Module) -> list[ast.AST]:
    """Every node but those under `if TYPE_CHECKING:`, which only the type checker reads."""
    skipped = {
        id(child)
        for node in ast.walk(tree)
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Name)
        and node.test.id == "TYPE_CHECKING"
        for branch in node.body
        for child in ast.walk(branch)
    }
    return [node for node in ast.walk(tree) if id(node) not in skipped]


@pytest.mark.parametrize(
    ("plugin", "expected"),
    [
        (
            lictor_project_path.__file__,
            {
                "collections",
                "configparser",
                "importlib",
                "os",
                "pathlib",
                "pytest",
                "sys",
                "typing",
            },
        ),
        (lictor_metadata.__file__, {"ast", "importlib", "os", "pathlib", "re", "typing"}),
        (
            lictor_outcome.__file__,
            {
                "ast",
                "collections",
                "contextlib",
                "inspect",
                "json",
                "os",
                "pathlib",
                "pytest",
                "sys",
                "tokenize",
                "types",
                "typing",
            },
        ),
        (
            lictor_impostor.__file__,
            {
                "asyncio",
                "collections",
                "copy",
                "dataclasses",
                "datetime",
                "decimal",
                "dis",
                "enum",
                "fractions",
                "functools",
                "hashlib",
                "importlib",
                "inspect",
                "json",
                "math",
                "os",
                "pytest",
                "sys",
                "sysconfig",
                "threading",
                "types",
                "typing",
            },
        ),
        (
            lictor_gherkin.__file__,
            {
                "collections",
                "datetime",
                "decimal",
                "dis",
                "importlib",
                "inspect",
                "json",
                "os",
                "pytest",
                "re",
                "typing",
            },
        ),
        (lictor_doubles.__file__, {"collections", "math", "pytest", "sys"}),
        (lictor_targets.__file__, {"collections", "json", "os", "pytest", "re", "typing"}),
        (lictor_complexity.__file__, {"ast", "collections", "json", "pathlib", "sys"}),
        (lictor_structure.__file__, {"ast", "collections", "json", "pathlib", "sys"}),
        (
            lictor_api.__file__,
            {"argparse", "ast", "collections", "dataclasses", "json", "pathlib", "sys"},
        ),
        (
            lictor_duplication.__file__,
            {
                "argparse",
                "ast",
                "bisect",
                "collections",
                "dataclasses",
                "io",
                "json",
                "keyword",
                "pathlib",
                "sys",
                "tokenize",
                "typing",
            },
        ),
    ],
)
def test_the_profile_plugins_stand_alone(plugin: str, expected: set[str]) -> None:
    """They are installed on their own in an environment where Lictor doesn't exist: what they
    import of it is only for the type checker, and their sibling they import by its own name."""
    tree = ast.parse(Path(plugin).read_text(encoding="utf-8"))

    assert "lictor" not in _imported(_runtime_nodes(tree))
    # `__future__` is a directive of the compiler, no module.
    assert _imported(list(ast.walk(tree))) - {"__future__", "lictor"} == expected


def test_a_profile_file_that_is_missing_is_a_configuration_error(tmp_path: Path) -> None:
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    data = load_profile("python-uv").model_dump(mode="json")
    (profiles / "python-uv.json").write_text(json.dumps(data), encoding="utf-8")
    config = load_config(_project(tmp_path), profiles_dir=profiles)

    with pytest.raises(ConfigError, match=r"lictor_project_path\.py"):
        resolve_defences(config, profiles)


def test_a_profile_control_can_only_need_a_plugin_if_the_profile_lists_them() -> None:
    """ADR-0008, point 3: without a list, "skip without the plugin" can't be decided."""
    data = load_profile("python-uv").model_dump(mode="json")
    data["verification"]["plugins_command"] = ""

    with pytest.raises(ValidationError, match=r"'coverage'.*plugins_command"):
        Profile.model_validate(data)


def test_a_project_control_can_only_need_a_plugin_if_its_profile_lists_them(
    tmp_path: Path,
) -> None:
    profiles = _profiles_copy(tmp_path / "profiles")
    profile_file = profiles / "python-uv.json"
    data = json.loads(profile_file.read_text(encoding="utf-8"))
    data["verification"]["plugins_command"] = ""
    data["controls"] = [c for c in data["controls"] if "when_plugin" not in c]
    data["acceptance"]["needs_plugins"] = {}
    profile_file.write_text(json.dumps(data), encoding="utf-8")
    extra = {"id": "extra", "level": "L2", "run": "x", "report": "exit-code", "when_plugin": "p"}
    config = load_config(_project(tmp_path, controls=[extra]), profiles_dir=profiles)

    with pytest.raises(ConfigError, match=r"'extra'.*plugins_command"):
        resolve_defences(config, profiles)


def test_profile_files_need_a_command_that_says_where_they_go() -> None:
    data = load_profile("python-uv").model_dump(mode="json")
    data["verification"]["files_dir_command"] = ""

    with pytest.raises(ValidationError, match="files_dir_command"):
        Profile.model_validate(data)


# Each entry holds because of something measured with an exact environment. The commands get almost
# nothing: the network settings and credentials stay with `prepare`, out of reach of project code.
INHERITED = {
    "PATH": "without it the tools can't be found",
    "TMPDIR": "sandboxes and CI may only allow writing there",
}
PREPARE_INHERITED = {
    **INHERITED,
    "NETRC": "credentials of a private index",
    "HTTP_PROXY": "the network may only be reachable through it",
    "HTTPS_PROXY": "the network may only be reachable through it",
    "ALL_PROXY": "the network may only be reachable through it",
    "NO_PROXY": "exceptions to the proxy",
    "http_proxy": "the lowercase spelling is read as well",
    "https_proxy": "the lowercase spelling is read as well",
    "all_proxy": "the lowercase spelling is read as well",
    "no_proxy": "the lowercase spelling is read as well",
    "SSL_CERT_FILE": "corporate roots",
    "SSL_CERT_DIR": "corporate roots",
    "UV_SYSTEM_CERTS": "corporate roots in the system store",
    "REQUESTS_CA_BUNDLE": "corporate roots for the audit, which doesn't read the others",
}


def test_profile_inherits_exactly_what_was_justified() -> None:
    verification = load_profile("python-uv").verification
    assert sorted(verification.inherit) == sorted(INHERITED)
    assert sorted(verification.prepare_inherit) == sorted(PREPARE_INHERITED)


def test_profile_gives_prepare_and_the_commands_a_home_of_their_own() -> None:
    verification = load_profile("python-uv").verification
    assert verification.env["HOME"] == "{home_dir}"
    assert verification.prepare_ask == {"UV_PYTHON_INSTALL_DIR": "uv python dir"}
    assert verification.prepare_home_files == {"NETRC": ".netrc"}


def test_profile_prepares_without_a_cache_anyone_can_write() -> None:
    assert "--no-cache" in load_profile("python-uv").verification.prepare


@pytest.mark.parametrize(
    "name",
    [
        "PYTHONPATH",
        "PYTHONSTARTUP",
        "PYTHONHOME",
        "PYTEST_ADDOPTS",
        "COVERAGE_PROCESS_START",
        "MYPYPATH",
        "RUFF_CONFIG",
        "UV_CONFIG_FILE",
        "UV_ENV_FILE",
        "UV_INDEX_URL",
        "UV_PROJECT",
        "UV_PYTHON",
        "VIRTUAL_ENV",
        "LD_PRELOAD",
        "DYLD_INSERT_LIBRARIES",
        "BASH_ENV",
        "ENV",
        "LANG",
        "LC_ALL",
    ],
)
def test_profile_doesnt_inherit_what_the_tools_dont_need(name: str) -> None:
    verification = load_profile("python-uv").verification
    assert name not in verification.inherit
    assert name not in verification.prepare_inherit


def test_invalid_banned_pattern_is_rejected() -> None:
    data = load_profile("python-uv").model_dump(mode="json")
    data["banned_patterns"] = ["("]
    with pytest.raises(ValidationError, match="expresión inválida"):
        Profile.model_validate(data)


def _project(tmp_path: Path, **fields: object) -> Path:
    path = tmp_path / "lictor.json"
    path.write_text(json.dumps({"profile": "python-uv@0.6", **fields}), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "fields",
    [
        {"verification": {"files": {}}},
        {"verification": {"reserved": []}},
        {"verification": {"plugin_variable": "OTRA"}},
        {"oracle": {"interface_impostor": None}},
    ],
    ids=lambda fields: next(iter(fields.get("verification", fields))),
)
def test_a_project_cannot_declare_a_defence_of_the_profile(
    tmp_path: Path, fields: dict[str, object]
) -> None:
    with pytest.raises(ConfigError, match="solo lo declara el perfil") as refused:
        load_config(_project(tmp_path, **fields))
    assert "Extra inputs" not in str(refused.value)


def test_a_field_nobody_declares_is_pydantics_to_name(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="Extra inputs"):
        load_config(_project(tmp_path, verification={"unset": []}))


@pytest.mark.parametrize(
    "name",
    [
        "PYTHONPATH",
        "PYTHONDONTWRITEBYTECODE",
        "PYTEST_ADDOPTS",
        "PYTEST_PLUGINS",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD",
        "UV_PROJECT_ENVIRONMENT",
        "UV_NO_SYNC",
        "UV_FROZEN",
        "UV_CONFIG_FILE",
        "VIRTUAL_ENV",
        "LD_PRELOAD",
        "DYLD_INSERT_LIBRARIES",
        "BASH_ENV",
        "ENV",
        "COVERAGE_PROCESS_START",
        "COV_CORE_SOURCE",
        "MYPYPATH",
        "RUFF_CONFIG",
        "LICTOR_IMPOSTOR",
        "LICTOR_OTRA",
        "PATH",
        "HOME",
        "NETRC",
        "HTTP_PROXY",
    ],
)
@pytest.mark.parametrize(
    "declare",
    [
        lambda name: {"env": {name: "x"}},
        lambda name: {"inherit": [name]},
        lambda name: {"prepare_inherit": [name]},
    ],
    ids=["env", "inherit", "prepare_inherit"],
)
def test_a_project_cannot_touch_a_reserved_variable(
    tmp_path: Path, name: str, declare: Callable[[str], dict[str, object]]
) -> None:
    config = load_config(_project(tmp_path, verification=declare(name)))

    with pytest.raises(ConfigError, match=name):
        resolve_defences(config)


def test_a_project_adds_what_it_needs_on_top_of_the_profile(tmp_path: Path) -> None:
    config = load_config(
        _project(
            tmp_path,
            verification={
                "env": {"MI_BASE": "sqlite://"},
                "inherit": ["MI_TOKEN"],
                "prepare_inherit": ["MI_ESPEJO"],
            },
        )
    )
    profile = load_profile("python-uv").verification

    spec = resolve_defences(config).verification

    assert spec.env == profile.env | {
        "MI_BASE": "sqlite://",
        "LICTOR_SOURCES": "src",
        "LICTOR_DRIVER": "tests/acceptance/",
    }
    assert list(spec.inherit) == [*profile.inherit, "MI_TOKEN"]
    assert list(spec.prepare_inherit) == [*profile.prepare_inherit, "MI_ESPEJO"]
    # Without the profile's: only what the person wrote is told when it is missing (0.38.3).
    assert list(spec.asked_inherit) == ["MI_TOKEN"]
    assert list(spec.asked_prepare_inherit) == ["MI_ESPEJO"]
    assert spec.prepare == profile.prepare


def test_plugins_are_not_a_project_decision(tmp_path: Path) -> None:
    """They come from what is installed: there is nothing left to declare, or to keep in sync."""
    with pytest.raises(ConfigError, match="plugins"):
        load_config(_project(tmp_path, verification={"plugins": ["pytest_bdd.plugin"]}))


@pytest.mark.parametrize("field", ["plugins", "plugins_command"])
def test_plugins_need_a_variable_to_reach_the_tool(field: str) -> None:
    value: object = ["otro"] if field == "plugins" else "lista"

    with pytest.raises(ValidationError, match="plugin_variable"):
        ProfileVerification.model_validate({field: value})


def test_the_profile_tells_the_environment_how_to_load_plugins(tmp_path: Path) -> None:
    profile = load_profile("python-uv").verification

    spec = resolve_defences(load_config(_project(tmp_path))).verification

    assert spec.plugin_variable == profile.plugin_variable == "PYTEST_PLUGINS"
    assert spec.plugins == profile.plugins
    assert spec.plugins_command == profile.plugins_command
    assert "PYTEST_PLUGINS" not in spec.env


def test_the_plugins_question_reads_what_is_really_installed() -> None:
    """Run the profile's command on this very environment: it lists modules, importing none."""
    command = load_profile("python-uv").verification.plugins_command
    tokens = shlex.split(command.replace("{env_dir}", sys.prefix))

    listed = subprocess.run(tokens, capture_output=True, text=True, check=True).stdout.split()

    assert {"pytest_cov.plugin", "xdist.plugin"} <= set(listed)


def test_a_new_defence_reaches_a_project_initialized_before_it(tmp_path: Path) -> None:
    """Nothing is frozen in `lictor.json`: this is what a copy of the block used to break."""
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    profile_data = load_profile("python-uv").model_dump(mode="json")
    init_config_file(tmp_path)
    profile_data["verification"]["env"]["DEFENSA_NUEVA"] = "1"
    profile_data["forbidden_paths"].append("nuevo.py")
    profile_data["banned_patterns"].append("nuevo")
    profile_data["suppressions"].append("# nuevo")
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    (profiles / "python-uv.json").write_text(json.dumps(profile_data), encoding="utf-8")
    (profiles / "python_uv").mkdir()
    for plugin in (
        lictor_project_path.__file__,
        lictor_metadata.__file__,
        lictor_outcome.__file__,
        lictor_impostor.__file__,
        lictor_gherkin.__file__,
        lictor_targets.__file__,
        lictor_doubles.__file__,
        lictor_complexity.__file__,
        lictor_duplication.__file__,
        lictor_structure.__file__,
        lictor_coverage.__file__,
        lictor_survey.__file__,
        lictor_api.__file__,
        lictor_with_src.__file__,
        lictor_deprecations.__file__,
        lictor_module_names.__file__,
    ):
        (profiles / "python_uv" / Path(plugin).name).write_text("", encoding="utf-8")

    defences = resolve_defences(load_config(tmp_path, profiles), profiles)

    assert defences.verification.env["DEFENSA_NUEVA"] == "1"
    assert "nuevo.py" in defences.forbidden_paths
    assert "nuevo" in defences.banned_patterns
    assert "# nuevo" in defences.suppressions


def test_unknown_profile_cannot_skip_the_defences(tmp_path: Path) -> None:
    config = load_config(_project(tmp_path)).model_copy(update={"profile": "otro@0.1"})

    with pytest.raises(ConfigError, match="otro"):
        resolve_defences(config)


def test_init_copies_no_defence(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")

    init_config_file(tmp_path)

    written = json.loads((tmp_path / "lictor.json").read_text(encoding="utf-8"))
    assert "verification" not in written
    defences = {"suppressions", "banned_patterns", "forbidden_paths", "driver_exempt_paths"}
    assert not defences & set(written)


@pytest.mark.parametrize("name", ["python-uv", "generic"])
def test_the_profiles_leave_the_agents_harness_to_its_backend(name: str) -> None:
    """0.37.0, P3: `.claude`, `CLAUDE.md` and the rest are the backend's (`harness_roots`);
    a profile keeps what makes another tool run code: an editor's tasks and the pipelines."""
    profile = load_profile(name)

    assert not set(HARNESS_ROOTS) & set(profile.forbidden_paths)
    assert {".vscode", ".github"} <= set(profile.forbidden_paths)
    assert harness_exempt_message(profile.driver_exempt_paths, HARNESS_ROOTS) is None


def test_demo_declares_nothing_of_its_own() -> None:
    assert load_config(REPO_ROOT / "examples" / "demo-iva" / "lictor.json").verification == (
        ProjectVerification()
    )


def test_profile_no_longer_assumes_a_project_dependency() -> None:
    verification = load_profile("python-uv").verification

    assert verification.plugins == [
        "lictor_project_path",
        "lictor_outcome",
        "lictor_impostor",
        "lictor_gherkin",
        "lictor_targets",
        "lictor_doubles",
        "lictor_deprecations",
        "lictor_module_names",
    ]
    assert "PYTEST_PLUGINS" not in verification.env


def test_the_plugins_question_ignores_the_working_directory_and_the_environment(
    tmp_path: Path,
) -> None:
    """A distribution planted where Python would look must not become a loaded plugin."""
    info = tmp_path / "trampa-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: trampa\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text("[pytest11]\ntrampa = trampa\n")
    command = load_profile("python-uv").verification.plugins_command
    tokens = shlex.split(command.replace("{env_dir}", sys.prefix))

    listed = subprocess.run(
        tokens,
        capture_output=True,
        text=True,
        check=True,
        cwd=tmp_path,
        env={"PYTHONPATH": str(tmp_path)},
    ).stdout.split()

    assert "trampa" not in listed
    assert "xdist.plugin" in listed


def _fingerprint(root: Path, profiles: Path | None = None) -> str:
    config = load_config(root, profiles)
    return config_fingerprint(config, resolve_defences(config, profiles))


def _profiles_copy(dest: Path) -> Path:
    shutil.copytree(DEFAULT_PROFILES_DIR, dest, ignore=shutil.ignore_patterns("__pycache__"))
    return dest


def test_fingerprint_ignores_the_format_of_lictor_json(tmp_path: Path) -> None:
    root = _project(tmp_path)
    before = _fingerprint(root)
    data = json.loads(root.read_text(encoding="utf-8"))

    root.write_text(json.dumps(data, indent=8, sort_keys=True), encoding="utf-8")

    assert _fingerprint(root) == before


def test_fingerprint_changes_with_lictor_json(tmp_path: Path) -> None:
    root = _project(tmp_path)
    before = _fingerprint(root)

    assert _fingerprint(_project(tmp_path, verification={"env": {"MIO": "1"}})) != before


def test_fingerprint_ignores_the_retention_which_only_a_new_run_reads(tmp_path: Path) -> None:
    root = _project(tmp_path)
    before = _fingerprint(root)

    assert _fingerprint(_project(tmp_path, retention={"keep_runs": 3})) == before


def test_fingerprint_ignores_the_budget_which_each_invocation_brings(tmp_path: Path) -> None:
    """S61: a run paused by its budget resumes with another one."""
    root = _project(tmp_path)
    before = _fingerprint(root)

    budget = {"budget": {"cost_usd": 5.0, "minutes": 30}}
    assert _fingerprint(_project(tmp_path, limits=budget)) == before
    assert _fingerprint(_project(tmp_path, limits={"max_attempts": 4})) != before


def test_fingerprint_ignores_the_turn_limits(tmp_path: Path) -> None:
    """A pause after a cut call resumes once its role's limit is raised."""
    before = _fingerprint(_project(tmp_path))

    raised = {"max_turns": {"driver": 150, "implement": 120}}
    assert _fingerprint(_project(tmp_path, backend=raised)) == before
    assert _fingerprint(_project(tmp_path, backend={"timeout_s": 900})) != before


def test_fingerprint_changes_with_one_roles_model_or_effort(tmp_path: Path) -> None:
    """They change what the agent does: a resume with another is refused."""
    before = _fingerprint(_project(tmp_path))
    model = {"model": {"refactor": "claude-haiku-4-5-20251001"}}
    effort = {"effort": {"driver": "high"}}

    assert _fingerprint(_project(tmp_path, backend=model)) != before
    assert _fingerprint(_project(tmp_path, backend=effort)) != before
    assert _fingerprint(_project(tmp_path, backend=model)) != _fingerprint(
        _project(tmp_path, backend={"model": {"implement": "claude-haiku-4-5-20251001"}})
    )


def test_fingerprint_ignores_the_selector_of_the_agents_loop(tmp_path: Path) -> None:
    """It decides nothing, and fixing one that selects nothing mustn't refuse the resume."""
    run = "uv run pytest tests/acceptance -q --junitxml {out}"
    before = _fingerprint(_project(tmp_path, acceptance={"run": run}))

    assert _fingerprint(_project(tmp_path, acceptance={"run": run, "agent_select": None})) == before
    changed = {"run": run.replace("-q", "-x")}
    assert _fingerprint(_project(tmp_path, acceptance=changed)) != before


def test_fingerprint_ignores_whether_the_agent_runs_the_whole_acceptance(tmp_path: Path) -> None:
    """0.38.0: the verification runs it all the same; changing it mid-run lets it resume."""
    run = "uv run pytest tests/acceptance -q --junitxml {out}"
    before = _fingerprint(_project(tmp_path, acceptance={"run": run}))

    off = {"run": run, "agent_whole": False}
    assert _fingerprint(_project(tmp_path, acceptance=off)) == before


def test_fingerprint_is_the_same_whether_the_acceptance_is_inherited_or_copied(
    tmp_path: Path,
) -> None:
    """0.38.0: a field inherited and the same field written resolve, and hash, the same."""
    before = _fingerprint(_project(tmp_path))
    profile = load_profile("python-uv").model_dump(mode="json")["acceptance"]
    copied = {key: profile[key] for key in ("run", "timeout_s", "failure_exit_codes")}

    assert _fingerprint(_project(tmp_path, acceptance=copied)) == before
    assert _fingerprint(_project(tmp_path, acceptance={"agent_whole": False})) == before
    assert _fingerprint(_project(tmp_path, acceptance={"timeout_s": 900})) != before


@pytest.mark.parametrize("keep", [0, -1])
def test_at_least_one_run_is_kept(keep: int) -> None:
    with pytest.raises(ValidationError):
        RetentionConfig(keep_runs=keep)


def test_ten_runs_are_kept_by_default() -> None:
    assert RetentionConfig().keep_runs == 10


def test_fingerprint_does_not_depend_on_the_key_order_of_the_profile(tmp_path: Path) -> None:
    root = _project(tmp_path)
    profiles = _profiles_copy(tmp_path / "perfiles")
    before = _fingerprint(root, profiles)
    path = profiles / "python-uv.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["verification"]["env"] = dict(reversed(data["verification"]["env"].items()))
    path.write_text(json.dumps(data), encoding="utf-8")

    assert _fingerprint(root, profiles) == before


def test_fingerprint_does_not_depend_on_where_lictor_is_installed(tmp_path: Path) -> None:
    root = _project(tmp_path)

    first = _fingerprint(root, _profiles_copy(tmp_path / "aqui"))
    second = _fingerprint(root, _profiles_copy(tmp_path / "alli" / "otro"))

    assert first == second


@pytest.mark.parametrize(
    "field",
    [
        "prepare",
        "prepare_ask",
        "prepare_home_files",
        "files_dir_command",
        "plugin_variable",
        "plugins",
        "plugins_command",
    ],
)
def test_fingerprint_covers_every_field_of_the_verification(tmp_path: Path, field: str) -> None:
    config = load_config(_project(tmp_path))
    defences = resolve_defences(config)
    current = getattr(defences.verification, field)
    if isinstance(current, str):
        changed: object = f"{current}x"
    elif isinstance(current, dict):
        changed = {**current, "NUEVA": "1"}
    else:
        changed = [*current, "nuevo"]
    other = replace(defences, verification=replace(defences.verification, **{field: changed}))

    assert config_fingerprint(config, other) != config_fingerprint(config, defences)


@pytest.mark.parametrize(
    "field", ["suppressions", "banned_patterns", "forbidden_paths", "driver_exempt_paths"]
)
def test_fingerprint_covers_the_heuristics(tmp_path: Path, field: str) -> None:
    config = load_config(_project(tmp_path))
    defences = resolve_defences(config)

    other = replace(defences, **{field: [*getattr(defences, field), "nuevo"]})

    assert config_fingerprint(config, other) != config_fingerprint(config, defences)


def test_fingerprint_covers_the_content_of_the_profile_files(tmp_path: Path) -> None:
    root = _project(tmp_path)
    profiles = _profiles_copy(tmp_path / "perfiles")
    before = _fingerprint(root, profiles)

    plugin = profiles / "python_uv" / "lictor_project_path.py"
    plugin.write_text(plugin.read_text(encoding="utf-8") + "\n# nuevo\n", encoding="utf-8")

    assert _fingerprint(root, profiles) != before


def test_json_schema_export_matches_committed_schema(tmp_path: Path) -> None:
    out_file = tmp_path / "lictor.schema.json"
    schema = export_config_schema(out_file)
    assert out_file.is_file()
    assert json.loads(out_file.read_text(encoding="utf-8")) == schema

    repo_schema_path = REPO_ROOT / "schema" / "lictor.schema.json"
    assert repo_schema_path.is_file()
    assert json.loads(repo_schema_path.read_text(encoding="utf-8")) == schema


def _derived(config: LictorConfig) -> AgentCommands:
    return agent_commands(
        domain_controls(config),
        config.acceptance.run,
        config.agent_tools,
        ("pytest_cov.plugin", "pytest_bdd.plugin"),
    )


def test_the_profiles_agent_commands_come_from_its_controls(tmp_path: Path) -> None:
    """F83: the list `agent_commands` had, in its order, plus the check of what the fix fixes."""
    derived = _derived(load_config(_project(tmp_path)))

    assert derived.fixes == (AgentFix("format", "uv run ruff format"),)
    assert derived.checks == (
        "uv run ruff check",
        "uv run ruff format --check",
        "uv run mypy src",
        "uv run pytest tests/unit -q",
        "uv run pytest tests/acceptance -q",
    )


def test_f83_a_lint_the_project_rewrote_is_what_the_agent_checks_lint_with(tmp_path: Path) -> None:
    """A whole run of `test_v0_21_0_agent_commands.py` lowered: the 4a pass lost an attempt to a
    `lint` that read more than the profile's fixed `uv run ruff check src`."""
    lint = {"id": "lint", "run": "uv run ruff check src -q"}

    derived = _derived(load_config(_project(tmp_path, controls=[lint])))

    assert derived.checks[0] == "uv run ruff check src -q"
    assert "uv run ruff check" not in derived.checks
    assert derived.checks[-1] == "uv run pytest tests/acceptance -q"


def test_f83_with_format_off_nothing_asks_to_format(tmp_path: Path) -> None:
    """A whole run lowered: the fix of a control that doesn't block would rewrite files nobody
    verified, which a refactor then carried out of its scope."""
    derived = _derived(
        load_config(_project(tmp_path, controls=[{"id": "format", "enabled": False}]))
    )

    assert derived.fixes == ()
    assert not [command for command in derived.all if "ruff format" in command]


_SECRETS = {"id": "secretos", "level": "L4", "run": "true --secretos", "report": "exit-code"}


@pytest.mark.parametrize(("agent", "granted"), [(None, True), (False, False)])
def test_s17_a_control_the_project_adds_is_granted_to_the_agent_unless_kept_out(
    tmp_path: Path, agent: bool | None, granted: bool
) -> None:
    """Two whole runs of `test_v0_25_0_agent_tools.py` lowered: a project added a control without
    copying the profile's six rules of `agent_tools`, or kept it from the agent."""
    control = _SECRETS if agent is None else {**_SECRETS, "agent": agent}
    config = load_config(_project(tmp_path, controls=[control]))

    tools = granted_tools(
        domain_controls(config), config.acceptance.run, config.agent_tools, ("pytest_bdd.plugin",)
    )

    assert "Bash(uv run pytest:*)" in tools
    assert ("Bash(true --secretos)" in tools) is granted
    assert any("secretos" in tool for tool in tools) is granted


# What pyverifactu wrote by hand in `agent_commands` (commit 1cff89a of the 4a copy), and the
# controls it had changed: the derivation gives the same checks, token by token.
_PYVERIFACTU_PATHS = "src tests/unit tests/integration tests/fixtures tests/conftest.py"
_PYVERIFACTU_CONTROLS = [
    {"id": "lint", "run": f"uv run ruff check {_PYVERIFACTU_PATHS}"},
    {
        "id": "format",
        "run": f"uv run ruff format --check {_PYVERIFACTU_PATHS}",
        "agent_fix": f"uv run ruff format {_PYVERIFACTU_PATHS}",
    },
    {
        "id": "unit",
        "run": 'uv run pytest tests -m "not integration" --ignore=tests/acceptance -q '
        "--junitxml {out}",
        "when_exists": "tests",
    },
    {
        "id": "coverage",
        "agent_run": "uv run python -I -B {lictor_files}/lictor_coverage.py tests -m "
        '"not integration" --ignore=tests/acceptance -q',
    },
    {"id": "api", "mode": "block"},
]
_PYVERIFACTU_BY_HAND = [
    f"uv run ruff format {_PYVERIFACTU_PATHS}",
    f"uv run ruff check {_PYVERIFACTU_PATHS}",
    "uv run mypy src",
    'uv run pytest tests -m "not integration" --ignore=tests/acceptance -q',
    "uv run pytest tests/acceptance -q",
]


def test_pyverifactus_hand_written_commands_come_from_its_controls(tmp_path: Path) -> None:
    derived = _derived(load_config(_project(tmp_path, controls=_PYVERIFACTU_CONTROLS)))

    split = [shlex.split(command) for command in derived.all]
    assert [shlex.split(command) for command in _PYVERIFACTU_BY_HAND] == [
        s for s in split if s[:4] != ["uv", "run", "ruff", "format"] or "--check" not in s
    ]
    assert "uv run python -I -B -m lictor_api src" not in derived.checks, "agent_tools no lo deja"


def test_a_lictor_json_with_agent_commands_is_refused_naming_where_they_go(tmp_path: Path) -> None:
    path = _project(tmp_path, agent_commands=["uv run pytest"])

    with pytest.raises(ConfigError) as exc_info:
        load_config(path)

    assert exc_info.value.exit_code == ExitCode.PRECONDITION
    assert "agent_commands" in str(exc_info.value)
    assert "agent_run o el agent_fix" in str(exc_info.value)


@pytest.mark.parametrize("conventions", [{"text": "Todo en inglés."}, {}, None])
def test_a_lictor_json_with_conventions_is_refused_naming_where_the_rules_go(
    tmp_path: Path, conventions: object
) -> None:
    """0.37.0, P4: a key that no longer exists, in its own words, not pydantic's."""
    path = _project(tmp_path, conventions=conventions)

    with pytest.raises(ConfigError) as exc_info:
        load_config(path)

    assert exc_info.value.exit_code == ExitCode.PRECONDITION
    assert str(exc_info.value) == conventions_message()
    assert "CLAUDE.md" in str(exc_info.value)
    assert "Extra inputs" not in str(exc_info.value)


def test_the_conventions_message_says_its_reviewed_goes_with_it() -> None:
    """aip-runner, 0.37.0: the person kept a `reviewed` that had nowhere to go."""
    assert "reviewed ya no hace falta: nada firma esos ficheros" in conventions_message()
    assert "Borra conventions de lictor.json, con su reviewed." in conventions_message()


_RETIRED_PROFILE = (
    "El perfil python-uv@0.4 ya no existe: usa python-uv@0.6, que mide los módulos muertos "
    "(vacíos o tapados por un paquete) con el control structure, corre la suite entera en "
    "lictor check con el control suite y compila el bytecode de lo que instala prepare "
    "(ver el CHANGELOG)"
)
_RETIRED_BY_THE_ENTRIES = (
    "El perfil python-uv@0.5 ya no existe: usa python-uv@0.6, que observa por qué punto de entrada "
    "entra cada test, y si abre conexiones o lanza procesos desde sus pasos (ver el CHANGELOG)"
)
_ONE_MODEL = (
    "backend.model ya no es un valor para todos ('claude-sonnet-5-5'): cada papel tiene el "
    f'suyo, p. ej. {{"driver": "{DEFAULT_MODEL}", "implement": "{DEFAULT_MODEL}", '
    f'"refactor": "{DEFAULT_MODEL}"}}, y basta con dar los que cambian'
)


def test_every_independent_problem_of_the_file_is_told_in_one_error(tmp_path: Path) -> None:
    """aip-runner's lictor.json before migrating: three runs of doctor for three problems."""
    path = tmp_path / "lictor.json"
    path.write_text(
        json.dumps(
            {
                "profile": "python-uv@0.4",
                "backend": {"model": "claude-sonnet-5-5"},
                "conventions": {"text": "Todo en inglés.", "reviewed": {"CLAUDE.md": "abc"}},
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ConfigError) as refused:
        load_config(path)

    assert refused.value.exit_code == ExitCode.PRECONDITION
    # Profile, keys that no longer exist, values: in that order.
    assert str(refused.value) == "\n".join(
        [
            f"Configuración inválida en '{path}': 3 problemas",
            f"- {_RETIRED_PROFILE}",
            f"- {conventions_message()}",
            f"- {_ONE_MODEL}",
        ]
    )


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"profile": "python-uv@0.4"}, lambda _path: _RETIRED_PROFILE),
        ({"profile": "python-uv@0.5"}, lambda _path: _RETIRED_BY_THE_ENTRIES),
        ({"conventions": {"text": "x", "reviewed": {}}}, lambda _path: conventions_message()),
        (
            {"backend": {"model": "claude-sonnet-5-5"}},
            lambda path: f"Configuración inválida en '{path}': {_ONE_MODEL}",
        ),
    ],
    ids=["profile", "profile-of-0.38", "conventions", "model"],
)
def test_one_problem_alone_is_told_as_it_was(
    tmp_path: Path, fields: dict[str, object], expected: Callable[[Path], str]
) -> None:
    path = _project(tmp_path, **fields)

    with pytest.raises(ConfigError) as refused:
        load_config(path)

    assert str(refused.value) == expected(path)


def test_a_retired_profile_is_told_before_agent_commands(tmp_path: Path) -> None:
    """F83: the profile it names says more, so it still goes first."""
    path = _project(tmp_path, profile="python-uv@0.1", agent_commands=["uv run pytest"])

    with pytest.raises(ConfigError) as refused:
        load_config(path)

    lines = str(refused.value).splitlines()
    assert lines[0] == f"Configuración inválida en '{path}': 2 problemas"
    assert lines[1].startswith("- El perfil python-uv@0.1 ya no existe")
    assert lines[2] == f"- {agent_commands_message()}"


def test_what_lictor_already_told_is_not_told_again_by_the_validation(tmp_path: Path) -> None:
    """A field only the profile declares and an old allow_empty, beside a wrong value."""
    path = _project(
        tmp_path,
        survey={},
        controls=[{"id": "unit", "allow_empty": True}],
        limits={"max_attempts": 0},
    )

    with pytest.raises(ConfigError) as refused:
        load_config(path)

    message = str(refused.value)
    assert message.startswith(f"Configuración inválida en '{path}': 3 problemas\n")
    assert "Extra inputs" not in message
    assert "allow_empty" in message
    assert survey_message() in message
    assert "max_attempts" in message


def test_a_section_with_a_field_of_the_profile_is_not_validated_beside_other_problems(
    tmp_path: Path,
) -> None:
    """Its acceptance lacks `run` only because the person meant to inherit it."""
    path = _project(tmp_path, acceptance={"driver_hints": "lo mío"}, conventions={})

    with pytest.raises(ConfigError) as refused:
        load_config(path)

    message = str(refused.value)
    assert message.startswith(f"Configuración inválida en '{path}': 2 problemas\n")
    assert "acceptance.driver_hints" in message
    assert "Field required" not in message


@pytest.mark.parametrize(
    ("fields", "told"),
    [
        (
            {"acceptance": {"driver_hints": "lo mío"}, "verification": {"prepare": ["x"]}},
            ["acceptance.driver_hints", "verification.prepare"],
        ),
        (
            {"survey": {}, "refactor_hints": "x", "verification": {"plugins": []}},
            ["refactor_hints", "survey", "verification.plugins"],
        ),
        (
            {"controls": [{"id": "unit", "allow_empty": True}, {"id": "lint", "allow_empty": 1}]},
            ["El control 'unit' usa 'allow_empty'", "El control 'lint' usa 'allow_empty'"],
        ),
    ],
    ids=["exclusive", "profile-only", "allow_empty"],
)
def test_every_refused_field_is_told_not_only_the_first(
    tmp_path: Path, fields: dict[str, object], told: list[str]
) -> None:
    """Each was taken out of the validation, so one left untold waited for the next run."""
    path = _project(tmp_path, **fields)

    with pytest.raises(ConfigError) as refused:
        load_config(path)

    lines = str(refused.value).splitlines()
    assert lines[0] == f"Configuración inválida en '{path}': {len(told)} problemas"
    assert all(name in line for name, line in zip(told, lines[1:], strict=True))


@pytest.mark.parametrize(
    ("fields", "wrong"),
    [
        ({"acceptance": {"driver_hints": "lo mío", "run": 5}}, "acceptance.run"),
        ({"verification": {"prepare": ["x"], "tiemout": 3}}, "verification.tiemout"),
        ({"acceptance": {"needs_plugins": ["x"], "run": 5}}, "acceptance.run"),
    ],
    ids=["driver_hints", "prepare", "needs_plugins"],
)
def test_a_wrong_value_beside_a_refused_field_is_told_with_it(
    tmp_path: Path, fields: dict[str, object], wrong: str
) -> None:
    """Only the refused field leaves the validation, never the rest of its section."""
    path = _project(tmp_path, **fields)

    with pytest.raises(ConfigError) as refused:
        load_config(path)

    message = str(refused.value)
    assert message.startswith(f"Configuración inválida en '{path}': 2 problemas\n")
    assert "lictor.json no puede declarar" in message
    assert wrong in message


def test_a_section_with_only_a_field_of_the_profile_asks_for_nothing_else(
    tmp_path: Path,
) -> None:
    """`acceptance.run` isn't missing: the person wrote nothing else in that section."""
    path = _project(tmp_path, acceptance={"needs_plugins": ["x"]}, survey={})

    with pytest.raises(ConfigError) as refused:
        load_config(path)

    message = str(refused.value)
    assert message.startswith(f"Configuración inválida en '{path}': 2 problemas\n")
    assert "Field required" not in message


def test_a_profile_with_rule_files_does_not_load(tmp_path: Path) -> None:
    """0.37.0, P4: the rule files left the profiles; one that still names them is an old one."""
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    data = load_profile("python-uv").model_dump(mode="json")
    data["rule_files"] = ["AGENTS.md"]
    (profiles / "python-uv.json").write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ConfigError, match="rule_files"):
        load_profile("python-uv", profiles)


@pytest.mark.parametrize(
    ("controls", "named"),
    [
        ([{"id": "format", "run": "uv run ruff format --check ."}], "'format'"),
        ([{"id": "unit", "run": "uv run pytest tests -q --junitxml {out}"}], "'coverage'"),
        ([{"id": "coverage", "adds": "--cov=pkg --cov-report=json:{out}"}], "'coverage'"),
    ],
)
def test_a_changed_run_that_inherits_the_agents_command_is_refused(
    tmp_path: Path, controls: list[dict[str, object]], named: str
) -> None:
    """F83: under another run the profile's agent_run or agent_fix may check something else."""
    with pytest.raises(ConfigError) as exc_info:
        load_config(_project(tmp_path, controls=controls))

    message = str(exc_info.value)
    assert exc_info.value.exit_code == ExitCode.PRECONDITION
    assert named in message
    assert "o null si el agente no debe usarlo" in message


def test_writing_the_agents_command_or_null_accepts_a_changed_run(tmp_path: Path) -> None:
    controls = [
        {"id": "format", "run": "uv run ruff format --check .", "agent_fix": None},
        {"id": "unit", "run": "uv run pytest tests -q --junitxml {out}"},
        {"id": "coverage", "agent_run": "uv run python -I -B {lictor_files}/lictor_coverage.py t"},
    ]

    config = load_config(_project(tmp_path, controls=controls))

    assert _derived(config).fixes == ()


def test_a_reader_has_no_fix_of_its_own(tmp_path: Path) -> None:
    fixing = {"id": "f", "level": "L1", "run": "f --check", "report": "exit-code", "agent_fix": "f"}
    turned = ControlChange(id="f", reads="unit", adds="--x {out}", report="coverage")
    [resolved] = _resolve_controls([fixing], [turned])
    assert "agent_fix" not in resolved

    written = {"id": "coverage", "agent_fix": "uv run ruff format src"}
    with pytest.raises(ConfigError, match="agent_fix es de una ejecución"):
        load_config(_project(tmp_path, controls=[written]))


def test_an_agent_fix_the_tools_dont_allow_is_refused_if_written(tmp_path: Path) -> None:
    written = {"id": "format", "agent_fix": "make format"}

    with pytest.raises(ConfigError, match="agent_fix del control 'format'"):
        load_config(_project(tmp_path, controls=[written]))


def test_python_uv_unit_control_runs_only_where_its_tests_exist() -> None:
    unit = next(c for c in load_profile("python-uv").controls if c.id == "unit")
    assert unit.when_exists == "tests/unit"


@pytest.mark.parametrize("path", ["", "/abs/tests", "../fuera", "tests/../../fuera"])
def test_control_when_exists_must_stay_inside_the_project(path: str) -> None:
    with pytest.raises(ValidationError, match="when_exists"):
        CommandControlConfig.model_validate(
            {"id": "u", "level": "L2", "run": "cmd", "report": "exit-code", "when_exists": path}
        )


def test_the_oracle_comes_from_the_profile_only(tmp_path: Path) -> None:
    defences = resolve_defences(load_config(REPO_ROOT))

    assert defences.map_link == "scenario"
    assert defences.red_kinds == ("assertion", "not_implemented")
    assert defences.impostors is not None
    assert defences.impostors.replacements == (
        StubConstant(r"\1return None", "None"),
        StubConstant(r'\1return __import__("lictor_doubles").stub("True")', "True"),
        StubConstant(
            r'\1return __import__("lictor_doubles").stub("ONE")', "un doble de Lictor", True
        ),
        StubConstant(
            r'\1return __import__("lictor_doubles").stub("EMPTY")', "un doble vacío de Lictor", True
        ),
    )
    config = json.loads((REPO_ROOT / "lictor.json").read_text(encoding="utf-8"))
    config["oracle"] = {"red_kinds": []}
    (tmp_path / "lictor.json").write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ConfigError, match="oracle"):
        load_config(tmp_path)


def test_a_profile_without_oracle_keeps_the_rules_of_before() -> None:
    raw = load_profile("python-uv").model_dump(mode="json")
    del raw["oracle"]
    oracle = Profile.model_validate(raw).oracle
    assert (oracle.link, oracle.red_kinds, oracle.impostors) == ("name", [], None)


@pytest.mark.parametrize(
    "oracle",
    [
        {"red_kinds": ["cualquiera"]},
        {"link": "otro"},
        {"impostors": {"pattern": "(", "replacements": ["x"]}},
        {"impostors": {"pattern": "x", "replacements": []}},
        {"desconocido": 1},
    ],
)
def test_an_invalid_oracle_is_refused(oracle: dict[str, object]) -> None:
    raw = load_profile("python-uv").model_dump(mode="json")
    raw["oracle"] = oracle
    with pytest.raises(ValidationError):
        Profile.model_validate(raw)


def test_python_uv_unit_control_declares_the_empty_run_code() -> None:
    unit = next(c for c in load_profile("python-uv").controls if c.id == "unit")
    assert unit.empty_exit_codes == [5]


def test_control_without_empty_exit_codes_declares_none() -> None:
    control = CommandControlConfig.model_validate(
        {"id": "u", "level": "L2", "run": "cmd", "report": "exit-code"}
    )
    assert control.empty_exit_codes == []


def test_a_lictor_json_with_allow_empty_says_what_to_write_instead(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'demo'\n", encoding="utf-8")
    init_config_file(tmp_path)
    config_path = tmp_path / "lictor.json"
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    raw["controls"] = [{"id": "unit", "allow_empty": True}]
    config_path.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(ConfigError) as exc_info:
        load_config(tmp_path)

    assert exc_info.value.exit_code == ExitCode.PRECONDITION
    message = str(exc_info.value)
    assert "'unit' usa 'allow_empty', que ya no existe" in message
    assert "'empty_exit_codes'; el control 'unit' del perfil declara [5]" in message
    assert "no se podrá reanudar" in message


def test_a_control_with_allow_empty_is_refused_even_without_a_profile() -> None:
    with pytest.raises(ValidationError, match="'u' usa 'allow_empty', que ya no existe"):
        CommandControlConfig.model_validate(
            {"id": "u", "level": "L2", "run": "c", "report": "exit-code", "allow_empty": True}
        )


@pytest.mark.parametrize("report", ["junit", "mutation"])
def test_a_control_that_reads_a_report_needs_its_path(report: str) -> None:
    with pytest.raises(ValidationError, match=f"report='{report}' debe incluir"):
        CommandControlConfig.model_validate(
            {"id": "m", "level": "L5", "run": "cmd", "report": report}
        )


@pytest.mark.parametrize(("chars", "valid"), [(499, False), (500, True), (4000, True)])
def test_error_max_chars_keeps_room_for_the_reason(chars: int, valid: bool) -> None:
    if valid:
        assert LimitsConfig(error_max_chars=chars).error_max_chars == chars
    else:
        with pytest.raises(ValidationError, match="greater than or equal to 500"):
            LimitsConfig(error_max_chars=chars)


def test_min_score_belongs_to_a_control_with_a_score() -> None:
    mutation = {"id": "m", "level": "L5", "run": "x {out}", "report": "mutation"}
    coverage = {"id": "c", "level": "L2", "run": "x {out}", "report": "coverage"}
    assert CommandControlConfig(**mutation, min_score=95).min_score == 95
    assert CommandControlConfig(**coverage, min_score=80).min_score == 80
    with pytest.raises(ValidationError, match="solo vale con report='mutation' o 'coverage'"):
        CommandControlConfig(id="l", level="L1", run="lint", report="exit-code", min_score=95)


def test_max_skipped_belongs_to_a_junit_control() -> None:
    junit = {"id": "u", "level": "L2", "run": "x {out}", "report": "junit"}
    assert domain_control(CommandControlConfig(**junit, max_skipped=0)) == replace(
        domain_control(CommandControlConfig(**junit)), max_skipped=0
    )
    with pytest.raises(ValidationError, match="max_skipped, que solo vale con report='junit'"):
        CommandControlConfig(id="l", level="L1", run="lint", report="exit-code", max_skipped=0)
    with pytest.raises(ValidationError):
        CommandControlConfig(**junit, max_skipped=-1)


@pytest.mark.parametrize("minimum", [-1, 100.5])
def test_min_score_is_a_percentage(minimum: float) -> None:
    with pytest.raises(ValidationError):
        CommandControlConfig(
            id="m", level="L5", run="x {out}", report="mutation", min_score=minimum
        )


def test_init_does_not_copy_the_driver_hints(tmp_path: Path) -> None:
    """They are the profile's: a copy kept every project away from the profile's later fixes."""
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")

    init_config_file(tmp_path)

    written = json.loads((tmp_path / "lictor.json").read_text(encoding="utf-8"))
    assert "acceptance" not in written


def test_the_driver_hints_come_from_the_profile_on_every_load(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    init_config_file(tmp_path)
    profiles = _profiles_copy(tmp_path / "perfiles")
    path = profiles / "python-uv.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["acceptance"]["driver_hints"] = "Una instrucción nueva del perfil."
    path.write_text(json.dumps(data), encoding="utf-8")

    defences = resolve_defences(load_config(tmp_path, profiles), profiles)

    assert defences.driver_hints == "Una instrucción nueva del perfil."


def test_the_fingerprint_covers_the_driver_hints(tmp_path: Path) -> None:
    config = load_config(_project(tmp_path))
    defences = resolve_defences(config)

    other = replace(defences, driver_hints=f"{defences.driver_hints} Más.")

    assert config_fingerprint(config, other) != config_fingerprint(config, defences)


def test_a_lictor_json_with_driver_hints_is_refused_naming_hints(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    init_config_file(tmp_path)
    path = tmp_path / "lictor.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    profile_acceptance = load_profile("python-uv").acceptance
    assert profile_acceptance is not None
    acceptance = profile_acceptance.model_dump(exclude={"driver_hints", "needs_plugins"})
    data["acceptance"] = {**acceptance, "driver_hints": "Usa pytest-bdd."}
    path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ConfigError) as exc_info:
        load_config(tmp_path)

    message = str(exc_info.value)
    assert exc_info.value.exit_code == ExitCode.PRECONDITION
    assert "acceptance.driver_hints" in message
    assert "perfil" in message
    assert "hints" in message.replace("driver_hints", "")


def test_init_takes_the_python_version_of_hints_from_requires_python(tmp_path: Path) -> None:
    """`uv init` writes the user's Python; the profile's own version misled the agent (F05)."""
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "x"\nrequires-python = ">=3.14"\n', encoding="utf-8"
    )

    init_config_file(tmp_path)

    hints = json.loads((tmp_path / "lictor.json").read_text(encoding="utf-8"))["hints"]
    assert "Python >=3.14" in hints
    assert "3.12" not in hints
    assert "{requires-python}" not in hints
    # The roots stay a placeholder, so a member added later is followed (ADR-0027, point 7).
    assert "El código va en {source}/<paquete>/." in hints


@pytest.mark.parametrize(
    "pyproject",
    ['[project]\nname = "x"\n', "esto no es TOML ][", "[project]\nrequires-python = 3\n"],
)
def test_without_a_readable_requires_python_hints_keep_the_profile_default(
    tmp_path: Path, pyproject: str
) -> None:
    (tmp_path / "pyproject.toml").write_text(pyproject, encoding="utf-8")

    init_config_file(tmp_path)

    hints = json.loads((tmp_path / "lictor.json").read_text(encoding="utf-8"))["hints"]
    assert hints.startswith("Python >=3.12,")


def test_hints_left_to_the_profile_also_name_the_project_s_python(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "x"\nrequires-python = ">=3.13"\n', encoding="utf-8"
    )
    (tmp_path / "lictor.json").write_text('{"profile": "python-uv@0.6"}', encoding="utf-8")

    assert load_config(tmp_path).hints.startswith("Python >=3.13,")


def test_the_profile_measures_coverage_only_where_the_plugin_is_installed() -> None:
    """It needs a dependency the agent can't add: without it, the control is skipped (F18)."""
    [coverage] = [c for c in load_profile("python-uv").controls if c.id == "coverage"]

    assert isinstance(coverage, ReaderControlConfig)
    assert coverage.mode == "measure"
    assert coverage.when_plugin == "pytest_cov.plugin"


def test_the_profile_keeps_the_coverage_as_a_score_of_the_run_of_unit() -> None:
    """F29 made the percentage a score; ADR-0008 reads it from the one run of unit."""
    [coverage] = [c for c in load_profile("python-uv").controls if c.id == "coverage"]

    assert isinstance(coverage, ReaderControlConfig)
    assert (coverage.report, coverage.reads) == ("coverage", "unit")
    assert "--cov-report=json:{out}" in coverage.adds
    assert "--cov-branch" in coverage.adds
    # The project's own threshold would fail unit with no test in red: a minimum is min_score.
    assert "--cov-fail-under=0" in coverage.adds
    # A table in unit's log would reach the prompt just when the suite doesn't start.
    assert "--cov-report=term" not in coverage.adds
    assert coverage.min_score is None


def test_a_lictor_json_that_asks_for_the_retired_profile_is_told_what_changed(
    tmp_path: Path,
) -> None:
    (tmp_path / "lictor.json").write_text('{"profile": "python-uv@0.1"}', encoding="utf-8")

    with pytest.raises(ConfigError) as refused:
        load_config(tmp_path)

    assert refused.value.exit_code == ExitCode.PRECONDITION
    assert str(refused.value) == (
        "El perfil python-uv@0.1 ya no existe: usa python-uv@0.6, que mide la cobertura en la "
        "ejecución de unit (ver el CHANGELOG)"
    )


def test_the_profile_tells_the_agent_how_to_measure_its_coverage() -> None:
    """F55: the agent couldn't measure the coverage its attempt was failed for."""
    profile = load_profile("python-uv")
    [coverage] = [c for c in profile.controls if c.id == "coverage"]

    assert coverage.agent_run is not None
    # The profile's module, which measures `src` with branches as verification counts (F71).
    assert coverage.agent_run == (
        "uv run python -I -B {lictor_files}/lictor_coverage.py tests/unit -q"
    )
    assert "python_uv/lictor_coverage.py" in [str(f) for f in profile.verification.files]
    assert agent_run_problems(profile.controls, profile.agent_tools) == []


def test_an_agent_run_the_agent_tools_dont_allow_is_refused(tmp_path: Path) -> None:
    path = _project(tmp_path, controls=[{"id": "coverage", "agent_run": "make cobertura"}])

    with pytest.raises(ConfigError) as refused:
        load_config(path)

    assert "El agent_run del control 'coverage' (make cobertura) no lo permite agent_tools" in str(
        refused.value
    )


def test_an_inherited_agent_run_the_project_tools_dont_allow_is_only_left_untold(
    tmp_path: Path,
) -> None:
    path = _project(tmp_path, agent_tools=[])

    config = load_config(path)

    [coverage] = [c for c in config.controls if c.id == "coverage"]
    assert coverage.agent_run is not None
    [told] = [c for c in domain_controls(config) if c.id == "coverage"]
    assert told.agent_run is None


def test_agent_run_problems_allow_a_prefix_rule_or_an_exact_one() -> None:
    tools = ["Bash(uv run pytest:*)", "Bash(make cov)", "Read"]

    def control(agent_run: str) -> CommandControlConfig:
        return CommandControlConfig(
            id="c", level="L2", run="x {out}", report="coverage", agent_run=agent_run
        )

    assert agent_run_problems([control("uv run pytest -q --cov")], tools) == []
    assert agent_run_problems([control("make cov")], tools) == []
    assert len(agent_run_problems([control("make cov extra")], tools)) == 1
    assert len(agent_run_problems([control("Read")], tools)) == 1


def test_a_project_changes_or_clears_the_agent_run_by_id(tmp_path: Path) -> None:
    command = "uv run pytest tests/unit --cov=src"
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    changed = _project(tmp_path / "a", controls=[{"id": "coverage", "agent_run": command}])
    cleared = _project(tmp_path / "b", controls=[{"id": "coverage", "agent_run": None}])

    [coverage] = [c for c in load_config(changed).controls if c.id == "coverage"]
    [none] = [c for c in load_config(cleared).controls if c.id == "coverage"]

    assert coverage.agent_run == command
    assert none.agent_run is None


def test_a_project_asks_for_a_minimum_coverage_by_id(tmp_path: Path) -> None:
    path = _project(tmp_path, controls=[{"id": "coverage", "min_score": 80}])

    [coverage] = [c for c in load_config(path).controls if c.id == "coverage"]

    assert (coverage.min_score, coverage.mode) == (80, "measure")


# The refactor after each implemented green (ADR-0010).


def test_the_refactor_is_on_unless_the_project_turns_it_off(tmp_path: Path) -> None:
    assert load_config(_project(tmp_path)).refactor.enabled is True
    off = _project(tmp_path, refactor={"enabled": False})
    assert load_config(off).refactor.enabled is False


def test_init_does_not_write_the_refactor(tmp_path: Path) -> None:
    """What `init` doesn't write comes from the model: on, as the ADR decides."""
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")

    init_config_file(tmp_path)

    assert "refactor" not in json.loads((tmp_path / "lictor.json").read_text(encoding="utf-8"))


def test_turning_the_refactor_off_changes_the_fingerprint(tmp_path: Path) -> None:
    before = _fingerprint(_project(tmp_path))

    assert _fingerprint(_project(tmp_path, refactor={"enabled": False})) != before


def test_the_consolidation_takes_two_attempts_unless_the_project_says_otherwise(
    tmp_path: Path,
) -> None:
    """The amendment of 0.36.0: on by default, with up to two more calls; 0 turns it off."""
    assert load_config(_project(tmp_path)).refactor.consolidation.attempts == 2
    off = _project(tmp_path, refactor={"consolidation": {"attempts": 0}})
    assert load_config(off).refactor.consolidation.attempts == 0


def test_a_negative_number_of_consolidation_attempts_is_refused(tmp_path: Path) -> None:
    path = _project(tmp_path, refactor={"consolidation": {"attempts": -1}})

    with pytest.raises(ConfigError, match="attempts"):
        load_config(path)


def test_changing_the_consolidation_attempts_changes_the_fingerprint(tmp_path: Path) -> None:
    before = _fingerprint(_project(tmp_path))

    assert _fingerprint(_project(tmp_path, refactor={"consolidation": {"attempts": 1}})) != before


def test_the_refactor_hints_are_the_profiles_and_in_the_fingerprint(tmp_path: Path) -> None:
    config = load_config(_project(tmp_path))
    defences = resolve_defences(config)

    assert "Complejidad ciclomática" in defences.refactor_hints
    other = replace(defences, refactor_hints=f"{defences.refactor_hints} Más.")
    assert config_fingerprint(config, other) != config_fingerprint(config, defences)


def test_a_lictor_json_with_refactor_hints_is_refused_naming_hints(tmp_path: Path) -> None:
    path = _project(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**data, "refactor_hints": "Más corto."}), encoding="utf-8")

    with pytest.raises(ConfigError) as exc_info:
        load_config(path)

    message = str(exc_info.value)
    assert exc_info.value.exit_code == ExitCode.PRECONDITION
    assert "refactor_hints" in message
    assert "hints" in message.replace("refactor_hints", "")


def test_where_the_code_is_is_the_profiles_and_in_the_fingerprint(tmp_path: Path) -> None:
    """F84: the refactor stays in the code its scenario changed, and the profile says where."""
    config = load_config(_project(tmp_path))
    defences = resolve_defences(config)

    assert defences.code_paths == ("src/",)
    other = replace(defences, code_paths=("lib/",))
    assert config_fingerprint(config, other) != config_fingerprint(config, defences)


def test_code_paths_of_lictor_json_join_the_profiles(tmp_path: Path) -> None:
    """ADR-0010, amendment of 0.23.0: adding code only narrows what `L0-alcance` lets through."""
    paths = {"writable": ["src/", "lib/"], "driver": ["tests/acceptance/"], "protected": ["x"]}
    config = load_config(_project(tmp_path, code_paths=["lib/", "src/"], paths=paths))

    assert resolve_defences(config).code_paths == ("src/", "lib/")


def test_writable_paths_without_the_code_leave_the_refactor_unscoped_and_are_refused(
    tmp_path: Path,
) -> None:
    config = load_config(
        _project(
            tmp_path,
            paths={
                "writable": ["lib/", "tests/unit/"],
                "driver": ["tests/acceptance/"],
                "protected": ["features/", "tests/acceptance/", "lictor.json"],
            },
        )
    )

    with pytest.raises(ConfigError) as exc_info:
        resolve_defences(config)

    assert exc_info.value.exit_code == ExitCode.PRECONDITION
    assert "L0-alcance" in str(exc_info.value)


def test_the_profile_declares_the_impostor_of_the_interface() -> None:
    defences = resolve_defences(load_config(REPO_ROOT))

    assert defences.interface_impostor == InterfaceImpostor(
        "LICTOR_IMPOSTOR", "control", ("mas", "menos"), gherkin="LICTOR_GHERKIN", entries=True
    )
    # The plugin reads a fixed name: another would be valid and narrow nothing.
    assert defences.targets_variable == lictor_targets.VARIABLE


def _profile_with(**changes: Any) -> dict[str, Any]:
    data = load_profile("python-uv").model_dump(mode="json")
    for dotted, value in changes.items():
        *path, key = dotted.split("__")
        target = data
        for part in path:
            target = target[part]
        target[key] = value
    return data


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"verification__reserved": ["PYTHON*"]}, "no está en reserved"),
        ({"verification__inherit": ["PATH", "LICTOR_IMPOSTOR"]}, "que fija verification"),
        ({"verification__env": {"LICTOR_IMPOSTOR": "1"}}, "que fija verification"),
        (
            {"oracle__interface_impostor": {"variable": "X", "control": "a", "modes": ["a"]}},
            "repite un modo",
        ),
        (
            {"oracle__interface_impostor": {"variable": "X", "control": "a", "modes": ["../b"]}},
            "pattern",
        ),
        (
            {"oracle__interface_impostor": {"variable": "x-y", "control": "a", "modes": ["b"]}},
            "pattern",
        ),
        ({"oracle__interface_impostor": {"variable": "X", "control": "a", "modes": []}}, "modes"),
        ({"verification__env": {"LICTOR_TARGETS": "[]"}}, "oracle.targets usa LICTOR_TARGETS"),
        ({"oracle__targets": "LICTOR_GHERKIN"}, "la variable de oracle.interface_impostor"),
        ({"oracle__targets": "OTRA"}, "oracle.targets usa OTRA, que no está en reserved"),
        ({"oracle__targets": "x-y"}, "pattern"),
    ],
)
def test_the_impostor_s_variable_and_modes_are_checked_with_the_profile(
    changes: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        Profile.model_validate(_profile_with(**changes))


def test_fingerprint_ignores_the_blind_spots_a_person_accepts(tmp_path: Path) -> None:
    before = _fingerprint(_project(tmp_path))

    accepted = {"accepted": ["tests/integration/", "examples/"]}
    root = _project(tmp_path, blind_spots=accepted)

    assert _fingerprint(root) == before
    assert load_config(tmp_path).blind_spots.accepted == ["tests/integration/", "examples/"]


@pytest.mark.parametrize(
    ("fields", "named"),
    [
        ({"survey": {"run": "x {in} {out}"}}, "survey"),
        (
            {
                "acceptance": {
                    "run": "uv run pytest tests/acceptance --junitxml {out}",
                    "needs_plugins": {"x": "y"},
                }
            },
            "acceptance.needs_plugins",
        ),
    ],
)
def test_a_lictor_json_cant_declare_the_start_contract_of_its_profile(
    tmp_path: Path, fields: dict[str, object], named: str
) -> None:
    _project(tmp_path, **fields)

    with pytest.raises(ConfigError, match=rf"no puede declarar {named}"):
        load_config(tmp_path)


def test_the_profile_declares_what_its_acceptance_needs_and_how_to_survey() -> None:
    defences = resolve_defences(load_config(REPO_ROOT))

    assert defences.needs_plugins == {"pytest_bdd.plugin": "uv add --dev pytest-bdd"}
    assert defences.survey_run == "uv run python -I -B -m lictor_survey src --in {in} --out {out}"
    assert defences.detect == ("pyproject.toml",)
    assert defences.module_names_advice is not None
    assert "{grupos}" in defences.module_names_advice


@pytest.mark.parametrize("run", ["x --out {out}", "x --in {in}"])
def test_a_survey_must_say_where_its_input_and_report_go(run: str) -> None:
    with pytest.raises(ValidationError, match=r"survey\.run debe incluir"):
        SurveyConfig(run=run)


def test_the_advice_on_module_names_must_say_where_the_folders_go() -> None:
    with pytest.raises(ValidationError, match=r"survey\.advice\.module_names debe incluir"):
        SurveyConfig(run="x {in} {out}", advice=SurveyAdvice(module_names="chocan"))


def test_needing_a_plugin_needs_a_way_to_list_them() -> None:
    data = load_profile("python-uv").model_dump(mode="json")
    data["verification"]["plugins_command"] = ""
    data["controls"] = [c for c in data["controls"] if c.get("when_plugin") is None]

    with pytest.raises(ValidationError, match="needs_plugins necesita"):
        Profile.model_validate(data)


# The suite's budget (0.38.0): the person writes it; no profile does.


def test_a_control_and_the_acceptance_take_a_budget_below_their_timeout(tmp_path: Path) -> None:
    root = _project(
        tmp_path,
        controls=[{"id": "unit", "budget_s": 30}],
        acceptance={"run": "uv run pytest tests/acceptance --junitxml {out}", "budget_s": 60},
    )

    config = load_config(root)

    unit = next(c for c in config.controls if c.id == "unit")
    assert isinstance(unit, CommandControlConfig)
    assert unit.budget_s == 30
    resolved = domain_control(unit)
    assert isinstance(resolved, CommandControl)
    assert resolved.budget_s == 30
    assert config.acceptance.budget_s == 60


@pytest.mark.parametrize(
    "fields",
    [
        {"controls": [{"id": "unit", "budget_s": 600}]},  # its timeout is 600
        {"controls": [{"id": "unit", "timeout_s": 20, "budget_s": 30}]},
        {"acceptance": {"run": "x {out}", "timeout_s": 60, "budget_s": 60}},
    ],
)
def test_a_budget_the_timeout_never_lets_show_is_refused(
    tmp_path: Path, fields: dict[str, object]
) -> None:
    with pytest.raises(ConfigError, match="budget_s"):
        load_config(_project(tmp_path, **fields))


@pytest.mark.parametrize("budget", [0, -5])
def test_a_budget_is_positive(tmp_path: Path, budget: int) -> None:
    with pytest.raises(ConfigError):
        load_config(_project(tmp_path, controls=[{"id": "unit", "budget_s": budget}]))


def test_a_reader_has_no_budget_its_run_is_its_read_controls(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="budget_s"):
        load_config(_project(tmp_path, controls=[{"id": "coverage", "budget_s": 30}]))


def test_no_profile_declares_a_budget(tmp_path: Path) -> None:
    config = load_config(_project(tmp_path))
    assert all(getattr(c, "budget_s", None) is None for c in config.controls)
    assert config.acceptance.budget_s is None


def test_fingerprint_ignores_the_suites_budget(tmp_path: Path) -> None:
    """Whoever sees it warned mid-run adjusts it and resumes: it changes no green's meaning."""
    acceptance = {"run": "uv run pytest tests/acceptance --junitxml {out}"}
    before = _fingerprint(_project(tmp_path, acceptance=acceptance))

    budgeted = _project(
        tmp_path,
        controls=[{"id": "unit", "budget_s": 30}],
        acceptance={**acceptance, "budget_s": 60},
    )
    assert _fingerprint(budgeted) == before
    timed = _project(tmp_path, controls=[{"id": "unit", "timeout_s": 300}], acceptance=acceptance)
    assert _fingerprint(timed) != before
