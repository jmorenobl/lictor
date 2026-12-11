"""The code roots of a workspace reach every command, path, text and check (ADR-0027)."""

import json
import shutil
from pathlib import Path
from unittest.mock import Mock

import pytest

from lictor.adapters.agents.claude_cli import ClaudeCLI
from lictor.adapters.config.loader import (
    DEFAULT_PROFILES_DIR,
    ProfileConfigInitializer,
    config_fingerprint,
    load_config,
    load_profile,
    resolve_defences,
)
from lictor.adapters.config.models import CommandControlConfig, LictorConfig, ReaderControlConfig
from lictor.adapters.config.profiles.python_uv import lictor_survey
from lictor.adapters.config.sources import source_facts
from lictor.application.usecases.preconditions import CheckPreconditions
from lictor.bootstrap import agent_env
from lictor.domain.errors import ConfigError
from lictor.domain.sources import SOURCES_CHECK, TopModule

MEMBER = """\
[project]
name = "{name}"
version = "0.1.0"
dependencies = [{requires}]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
"""
VIRTUAL = '[tool.uv.workspace]\nmembers = ["portal", "cli"]\n'


def _workspace(root: Path, pyproject: str = VIRTUAL, **lictor: object) -> Path:
    """Encina's shape: a virtual root, a portal that uses the CLI, and the CLI."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    for folder, name, requires in (
        ("portal", "encina-portal", '"encina-cli"'),
        ("cli", "encina-cli", ""),
    ):
        package = root / folder / "src" / name.replace("-", "_")
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("", encoding="utf-8")
        (root / folder / "pyproject.toml").write_text(
            MEMBER.format(name=name, requires=requires), encoding="utf-8"
        )
    (root / "lictor.json").write_text(
        json.dumps({"profile": "python-uv@0.4", **lictor}), encoding="utf-8"
    )
    return root


def _control(config: LictorConfig, cid: str) -> CommandControlConfig | ReaderControlConfig:
    return next(c for c in config.controls if c.id == cid)


def test_the_commands_name_every_root(tmp_path: Path) -> None:
    config = load_config(_workspace(tmp_path))

    types = _control(config, "types")
    coverage = _control(config, "coverage")
    complexity = _control(config, "complexity")
    assert isinstance(types, CommandControlConfig)
    assert isinstance(coverage, ReaderControlConfig)
    assert isinstance(complexity, CommandControlConfig)
    assert types.run == "uv run mypy cli/src portal/src"
    assert coverage.adds.startswith("--cov=cli/src --cov=portal/src --cov-branch")
    assert complexity.run == (
        "uv run python -I -B -m lictor_complexity cli/src portal/src --out {out}"
    )
    assert complexity.agent_run == (
        "uv run python -I -B {lictor_files}/lictor_complexity.py cli/src portal/src"
    )


def test_the_paths_hold_every_root_and_protect_each_members_file(tmp_path: Path) -> None:
    config = load_config(_workspace(tmp_path))
    defences = resolve_defences(config)

    assert config.paths.writable == ["cli/src/", "portal/src/", "tests/unit/"]
    assert list(defences.code_paths) == ["cli/src/", "portal/src/"]
    assert config.paths.protected[-2:] == ["cli/pyproject.toml", "portal/pyproject.toml"]
    assert "pyproject.toml" in config.paths.protected


def test_the_texts_name_every_root(tmp_path: Path) -> None:
    config = load_config(_workspace(tmp_path))
    defences = resolve_defences(config)

    assert "El código va en cli/src/<paquete>/, portal/src/<paquete>/." in config.hints
    assert "dentro de cli/src/, portal/src/, con funciones" in defences.driver_hints
    assert "{source}" not in defences.driver_hints


def test_the_environment_tells_the_modules_the_roots(tmp_path: Path) -> None:
    defences = resolve_defences(load_config(_workspace(tmp_path)))

    assert defences.verification.env["LICTOR_SOURCES"] == "cli/src:portal/src"
    assert "--all-packages --no-install-workspace" in defences.verification.prepare
    assert defences.survey_run is not None
    assert "lictor_survey cli/src portal/src --in" in defences.survey_run


def test_the_person_may_use_the_roots_in_paths_and_scoped_hints(tmp_path: Path) -> None:
    root = _workspace(
        tmp_path,
        paths={"generated": ["{source}/*/migrations"]},
        scoped_hints=[{"paths": ["features/"], "text": "Mira {source}/."}],
    )

    config = load_config(root)

    assert config.paths.generated == ["cli/src/*/migrations", "portal/src/*/migrations"]
    assert config.scoped_hints[0].text == "Mira cli/src/, portal/src/."


@pytest.mark.parametrize(
    "written",
    [
        {"agent_tools": ["Bash(uv run mypy {source}:*)"]},
        {"api": {"base": "{source}"}},
        {"paths": {"driver": ["{source}/"]}},
    ],
)
def test_the_roots_elsewhere_are_refused_naming_the_field(
    tmp_path: Path, written: dict[str, object]
) -> None:
    with pytest.raises(ConfigError, match=r"usa \{source\}, que solo se expande"):
        load_config(_workspace(tmp_path, **written))


def test_a_profile_without_roots_refuses_the_placeholder(tmp_path: Path) -> None:
    profiles = tmp_path / "profiles"
    shutil.copytree(DEFAULT_PROFILES_DIR, profiles)
    root = tmp_path / "go"
    root.mkdir()
    (root / "lictor.json").write_text(
        json.dumps(
            {
                "profile": "generic@0.2",
                "paths": {"writable": ["iva/"], "driver": ["acc/"], "protected": ["features/"]},
                "acceptance": {"run": "gotestsum --junitfile {out}"},
                "code_paths": ["iva/"],
                "hints": "El código va en {source}/.",
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match="el perfil no resuelve raíces del código"):
        load_config(root, profiles)


def test_adding_a_member_changes_the_fingerprint(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    before = load_config(root)
    (root / "pyproject.toml").write_text(
        '[tool.uv.workspace]\nmembers = ["portal", "cli", "worker"]\n', encoding="utf-8"
    )
    (root / "worker" / "src" / "w").mkdir(parents=True)
    (root / "worker" / "src" / "w" / "__init__.py").write_text("", encoding="utf-8")
    (root / "worker" / "pyproject.toml").write_text(
        MEMBER.format(name="w", requires=""), encoding="utf-8"
    )
    after = load_config(root)

    assert config_fingerprint(before, resolve_defences(before)) != config_fingerprint(
        after, resolve_defences(after)
    )


# The agent gets the roots as Lictor's own variable, never the caller's.


def test_the_agent_gets_the_roots_and_never_the_callers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LICTOR_SOURCES", "del/llamador")
    env = agent_env(load_config(_workspace(tmp_path)))

    assert env == {"LICTOR_SOURCES": "cli/src:portal/src"}
    assert ClaudeCLI(Mock(), lictor_env=env)._prepare_env()["LICTOR_SOURCES"] == (
        "cli/src:portal/src"
    )
    assert "LICTOR_SOURCES" not in ClaudeCLI(Mock())._prepare_env()


# What `doctor` reads of the disk, and says.


def test_the_facts_read_modules_namespaces_and_flat_members(tmp_path: Path) -> None:
    root = _workspace(tmp_path, '[tool.uv.workspace]\nmembers = ["portal", "cli", "tools"]\n')
    (root / "cli" / "src" / "acme" / "core").mkdir(parents=True)
    (root / "cli" / "src" / "acme" / "core" / "x.py").write_text("", encoding="utf-8")
    (root / "tools").mkdir()
    (root / "tools" / "pyproject.toml").write_text(
        MEMBER.format(name="tools", requires=""), encoding="utf-8"
    )
    (root / "tools" / "run.py").write_text("", encoding="utf-8")
    config = load_config(root)
    spec = load_profile("python-uv").sources
    assert config.sources is not None
    assert spec is not None

    facts = source_facts(config.sources.domain(), spec, root)

    assert facts.modules["cli/src"] == (TopModule("acme", namespace=True), TopModule("encina_cli"))
    assert facts.flat == ("tools",)
    assert facts.root_requires is None


def test_a_project_root_reads_what_it_depends_on(tmp_path: Path) -> None:
    pyproject = (
        '[project]\nname = "encina"\ndependencies = ["encina-portal"]\n'
        '[dependency-groups]\ndev = ["pytest", {include-group = "x"}]\n' + VIRTUAL
    )
    root = _workspace(tmp_path, pyproject)
    config = load_config(root)
    spec = load_profile("python-uv").sources
    assert config.sources is not None
    assert spec is not None

    facts = source_facts(config.sources.domain(), spec, root)

    assert facts.root_requires == ("encina-portal", "pytest")
    assert [(m.folder, m.name, m.requires) for m in facts.members] == [
        ("cli", "encina-cli", ()),
        ("portal", "encina-portal", ("encina-cli",)),
    ]


def test_doctor_names_the_roots_and_stops_on_what_would_lie(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    (root / "portal" / "src" / "encina_cli").mkdir()
    (root / "portal" / "src" / "encina_cli" / "__init__.py").write_text("", encoding="utf-8")
    config = load_config(root)
    spec = load_profile("python-uv").sources
    assert config.sources is not None
    assert spec is not None
    facts = source_facts(config.sources.domain(), spec, root)
    checks = CheckPreconditions(Mock(), None, None, root, sources=facts)

    [check] = checks._code_roots()

    assert check.name == SOURCES_CHECK
    assert check.detail == "cli/src, portal/src (del workspace de pyproject.toml)"
    assert [p.message[:40] for p in check.problems] == ["encina_cli está en varias raíces (cli/sr"]


def test_doctor_says_nothing_of_a_project_without_a_workspace(tmp_path: Path) -> None:
    facts_free = CheckPreconditions(Mock(), None, None, tmp_path)

    assert facts_free._code_roots() == []


# The survey walks the members as part of the project.


def test_the_survey_walks_the_members_and_reports_each_distribution(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    (root / "portal" / "tests").mkdir()
    (root / "portal" / "tests" / "test_portal.py").write_text(
        "def test_x():\n    assert True\n", encoding="utf-8"
    )

    report = lictor_survey.survey(
        root,
        ["cli/src", "portal/src"],
        [{"id": "unit", "run": "uv run pytest tests/unit -q"}],
        ["pyproject.toml"],
    )

    assert report["code"] == {
        "dirs": ["cli/src", "portal/src"],
        "modules": ["encina_cli", "encina_portal"],
    }
    assert report["skipped"]["projects"] == []
    assert [t["path"] for t in report["tests"]] == ["portal/tests/test_portal.py"]
    assert [(m["owner"], m["name"]) for m in report["metadata"]] == [
        ("cli", "encina-cli"),
        ("portal", "encina-portal"),
    ]


def test_the_survey_takes_several_roots_from_its_arguments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _workspace(tmp_path)
    given = tmp_path / "in.json"
    given.write_text(json.dumps({"commands": [], "detect": ["pyproject.toml"]}), encoding="utf-8")
    out = tmp_path / "out.json"
    monkeypatch.chdir(root)

    code = lictor_survey.main(["cli/src", "portal/src", "--in", str(given), "--out", str(out)])

    assert code == 0
    assert json.loads(out.read_text(encoding="utf-8"))["code"]["dirs"] == ["cli/src", "portal/src"]


def test_init_writes_the_placeholder_and_shows_the_roots(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    (root / "lictor.json").unlink()

    shown = ProfileConfigInitializer().generate_config(root, "python-uv", None)

    assert "{source}" in json.loads(shown.config_json)["hints"]
    assert "El código va en cli/src/<paquete>/, portal/src/<paquete>/." in shown.hints
