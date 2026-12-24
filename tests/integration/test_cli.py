import json
import subprocess
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import pytest
from typer.testing import CliRunner

import lictor
from lictor.adapters.agents.fake import FakeExecutor
from lictor.application.run_files import exclusive_run
from lictor.application.skill import SKILL_FILE, SKILLS, skill_stub
from lictor.cli import app, version_line
from lictor.domain.model import Health

runner = CliRunner()


def _init_git_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-b", "master"], cwd=path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test User"], cwd=path, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=path,
        check=True,
        capture_output=True,
    )


def test_cli_init_existing_without_force_fails(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    (tmp_path / "lictor.json").write_text("{}", encoding="utf-8")
    result = runner.invoke(app, ["init", "--cwd", str(tmp_path)])
    assert result.exit_code == 10


def test_cli_doctor_on_dirty_tree_fails_with_10(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    (tmp_path / "pyproject.toml").write_text("[project]\nname='test'\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "chore: initial"], cwd=tmp_path, check=True, capture_output=True
    )
    runner.invoke(app, ["init", "--cwd", str(tmp_path)])
    # Tree is dirty because lictor.json and .lictor/ are uncommitted
    result = runner.invoke(app, ["doctor", "--cwd", str(tmp_path)])
    assert result.exit_code == 10


def test_cli_status_and_report(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    lictor_dir = tmp_path / ".lictor"
    lictor_dir.mkdir(parents=True)
    (lictor_dir / "current_run").write_text("run-test-123\n", encoding="utf-8")
    (lictor_dir / "journal.jsonl").write_text(
        '{"specversion":"1.0","id":"1","source":"lictor/0.1.0","type":"lictor.run.finished.v1","time":"2026-10-30T10:00:00Z","runid":"run-test-123","data":{"exit_code":0,"totals":{}}}\n',
        encoding="utf-8",
    )
    lictor_json = {
        "profile": "python-uv@0.6",
        "backend": {"kind": "fake", "model": {"implement": "fake-model-1"}},
        "paths": {"writable": ["src/"], "driver": ["tests/"], "protected": ["lictor.json"]},
        "acceptance": {"run": "echo test {out}"},
        "controls": [
            {"id": c, "enabled": False} for c in ("lint", "format", "types", "unit", "coverage")
        ],
        "agent_tools": [],
        "hints": "",
        "gitignore": [],
    }
    (tmp_path / "lictor.json").write_text(json.dumps(lictor_json), encoding="utf-8")

    res_stat = runner.invoke(app, ["status", "--json", "--cwd", str(tmp_path)])
    assert res_stat.exit_code == 0
    parsed = json.loads(res_stat.output)
    assert parsed["run_id"] == "run-test-123"

    res_rep = runner.invoke(app, ["report", "--cwd", str(tmp_path)])
    assert res_rep.exit_code == 0
    assert (lictor_dir / "report.md").is_file()


def test_cli_doctor_exits_40_when_the_executor_is_not_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_git_repo(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    assert runner.invoke(app, ["init", "--cwd", str(tmp_path)]).exit_code == 0
    config = json.loads((tmp_path / "lictor.json").read_text(encoding="utf-8"))
    config["backend"]["kind"] = "fake"
    config["controls"] = [{"id": "unit", "stage": "check"}, {"id": "coverage", "stage": "check"}]
    (tmp_path / "lictor.json").write_text(json.dumps(config), encoding="utf-8")
    (tmp_path / "features").mkdir()
    (tmp_path / "features" / "x.feature").write_text(
        "Feature: X\n  @X-001\n  Scenario: Uno\n    Given algo\n", encoding="utf-8"
    )
    (tmp_path / SKILL_FILE).write_text("---\nname: lictor\n---\nde otra versión\n")
    (tmp_path / "AGENTS.md").write_text("Todo en inglés.\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "x"], cwd=tmp_path, check=True, capture_output=True)
    broken = Health(ok=False, cli_version="", auth_status="none", message="sin sesión")
    monkeypatch.setattr(FakeExecutor, "health", lambda _self: broken)

    result = runner.invoke(app, ["doctor", "--cwd", str(tmp_path)])

    assert result.exit_code == 40
    assert "✗ Ejecutor: el ejecutor no está disponible: sin sesión" in result.output
    # The stub isn't this version's: worth telling, but not what stops the run.
    assert "⚠ Skill de Lictor:" in result.output
    assert "ejecuta `lictor skill`" in result.output
    assert (
        "✓ Momento de los controles: suite solo corre en `lictor check`, como lo declara el "
        "perfil" in result.output
    )
    assert (
        "unit y coverage solo corren en `lictor check`, como dice tu lictor.json" in result.output
    )
    # 0.37.0: the project's instructions are its harness's; no review of them is asked for.
    assert "Reglas del proyecto" not in result.output


@pytest.mark.parametrize("command", [["run"], ["init", "--force"]])
def test_cli_refuses_while_another_run_holds_the_project(
    tmp_path: Path, command: list[str]
) -> None:
    (tmp_path / "lictor.json").write_text("{}", encoding="utf-8")

    with exclusive_run(tmp_path, "lictor run"):
        result = runner.invoke(app, [*command, "--cwd", str(tmp_path)])

    assert result.exit_code == 10, result.output
    assert "otra ejecución" in result.output
    assert (tmp_path / "lictor.json").read_text(encoding="utf-8") == "{}"
    assert sorted(p.name for p in (tmp_path / ".lictor").iterdir()) == [".gitignore", "run.lock"]


def _installed_version() -> str:
    """The version of the installed package, or the marker of a tree that was never installed.

    Lictor verifies itself in an environment where the project isn't installed but its metadata is
    registered (F82, ADR-0019); the marker is what a source tree outside pytest still gives.
    """
    try:
        return version("lictor")
    except PackageNotFoundError:
        return "0+desconocida"


def test_cli_version_is_the_installed_package_version() -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.output.startswith(f"lictor {_installed_version()}")
    assert lictor.__version__ == _installed_version()


@pytest.mark.parametrize(
    ("direct_url", "expected"),
    [
        (None, "lictor 0.2.0"),
        ('{"url": "https://example.org/lictor.whl", "archive_info": {}}', "lictor 0.2.0"),
        ('{"url": "file:///tmp/x.whl", "archive_info": {}}', "lictor 0.2.0"),
        ('{"url": "file:///home/ana/lictor", "dir_info": {}}', "lictor 0.2.0"),
        (
            '{"url": "file:///home/ana/lictor", "dir_info": {"editable": true}}',
            "lictor 0.2.0 (editable, desde /home/ana/lictor)",
        ),
        ('{"dir_info": {"editable": true}}', "lictor 0.2.0 (editable)"),
        ("no es JSON", "lictor 0.2.0"),
        ("[1]", "lictor 0.2.0"),
    ],
)
def test_cli_version_says_when_the_installation_is_editable(
    direct_url: str | None, expected: str
) -> None:
    """A venv with an editable Lictor first on the PATH looks like the released one (F01)."""
    assert version_line("0.2.0", direct_url) == expected


def _python_project(path: Path) -> None:
    _init_git_repo(path)
    (path / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")


def test_cli_init_installs_the_skill_stub_and_says_so(tmp_path: Path) -> None:
    _python_project(tmp_path)

    result = runner.invoke(app, ["init", "--cwd", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert (tmp_path / SKILL_FILE).read_text(encoding="utf-8") == skill_stub(SKILLS[0])
    assert ".claude/skills/lictor/SKILL.md" in result.output


def test_cli_init_summarizes_what_it_wrote_and_says_the_next_step(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "x"\nrequires-python = ">=3.14"\n', encoding="utf-8"
    )

    result = runner.invoke(app, ["init", "--cwd", str(tmp_path)])

    assert result.exit_code == 0, result.output
    out = result.output
    assert "Perfil: python-uv@0.6" in out
    assert "Modelo: claude-sonnet-5-5" in out
    assert "Python >=3.14" in out
    assert ".gitignore: añadidas __pycache__/" in out
    assert ".lictor" not in (tmp_path / ".gitignore").read_text(encoding="utf-8")
    assert "Siguiente paso:" in out
    assert out.index("commit") < out.index("lictor doctor")


def test_cli_init_without_the_skill_leaves_no_stub(tmp_path: Path) -> None:
    _python_project(tmp_path)

    result = runner.invoke(app, ["init", "--no-skill", "--cwd", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert not (tmp_path / ".claude").exists()


def test_cli_skill_restores_the_stub_without_touching_the_configuration(tmp_path: Path) -> None:
    (tmp_path / "lictor.json").write_text("{}", encoding="utf-8")
    (tmp_path / SKILL_FILE).parent.mkdir(parents=True)
    (tmp_path / SKILL_FILE).write_text("editado\n", encoding="utf-8")

    result = runner.invoke(app, ["skill", "--cwd", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert (tmp_path / SKILL_FILE).read_text(encoding="utf-8") == skill_stub(SKILLS[0])
    assert (tmp_path / "lictor.json").read_text(encoding="utf-8") == "{}"


def test_cli_skill_show_prints_the_content_anywhere_and_writes_nothing(tmp_path: Path) -> None:
    result = runner.invoke(app, ["skill", "--show", "--cwd", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert f"Lictor {lictor.__version__}" in result.output.splitlines()[0]
    assert "No lances `lictor run`" in result.output
    # An empty directory has no profile yet: the person chooses one.
    assert "## Perfil del proyecto" in result.output
    assert "`lictor skill --show --profile <nombre>`" in result.output
    assert list(tmp_path.iterdir()) == []


def test_cli_skill_show_speaks_of_the_profile_lictor_json_names(tmp_path: Path) -> None:
    (tmp_path / "lictor.json").write_text('{"profile": "python-uv@0.1"}', encoding="utf-8")

    result = runner.invoke(app, ["skill", "--show", "--cwd", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "## Perfil python-uv: lo esencial" in result.output
    assert "## Perfil python-uv: el detalle" in result.output
    assert "## Perfil del proyecto" not in result.output


def test_cli_skill_show_takes_the_profile_asked_for(tmp_path: Path) -> None:
    result = runner.invoke(
        app, ["skill", "--show", "--profile", "python-uv", "--cwd", str(tmp_path)]
    )

    assert result.exit_code == 0, result.output
    assert "## Perfil python-uv: lo esencial" in result.output


def test_cli_skill_show_from_a_subdirectory_speaks_of_the_project(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    (tmp_path / "src").mkdir()

    result = runner.invoke(app, ["skill", "--show", "--cwd", str(tmp_path / "src")])

    assert result.exit_code == 0, result.output
    assert "## Perfil python-uv: lo esencial" in result.output
    assert f"El proyecto es `{tmp_path.resolve()}`" in result.output
    assert "Aún no hay `lictor.json`: este es el perfil que `lictor init` detecta" in result.output


def test_cli_skill_show_prints_the_bootstrap_skill_and_one_of_its_parts(tmp_path: Path) -> None:
    show = ["skill", "--show", "--name", "bootstrap", "--cwd", str(tmp_path)]
    whole = runner.invoke(app, show)
    part = runner.invoke(app, [*show, "--part", "entradas"])

    assert whole.exit_code == part.exit_code == 0
    assert "`lictor skill --show --name bootstrap --part entradas`" in whole.output
    assert "`lictor skill --show --name bootstrap --profile <nombre>`" in whole.output
    assert part.output.startswith("# Puntos de entrada")
    assert list(tmp_path.iterdir()) == []


def test_cli_skill_show_by_name_prints_what_it_prints_without_one(tmp_path: Path) -> None:
    default = runner.invoke(app, ["skill", "--show", "--cwd", str(tmp_path)])
    named = runner.invoke(app, ["skill", "--show", "--name", "lictor", "--cwd", str(tmp_path)])

    assert named.exit_code == 0, named.output
    assert named.output == default.output


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["skill", "--show", "--profile", "cobol"], "Perfil desconocido: 'cobol'"),
        (["skill", "--show", "--profile", "python-uv@0.1"], "ya no existe"),
        (["skill", "--show", "--profile", ""], "--profile necesita el nombre de un perfil"),
        (["skill", "--profile", "python-uv"], "--profile solo vale con --show"),
        (["skill", "--name", "lictor"], "--name solo vale con --show"),
        (["skill", "--part", "pasos"], "--part solo vale con --show"),
        (["skill", "--show", "--name", "cobol"], "No hay ninguna skill 'cobol'"),
        (["skill", "--show", "--part", "pasos"], "no tiene la parte 'pasos'. Tiene: ninguna"),
    ],
)
def test_cli_skill_refuses_what_it_cant_show(tmp_path: Path, args: list[str], message: str) -> None:
    result = runner.invoke(app, [*args, "--cwd", str(tmp_path)])

    assert result.exit_code == 10
    assert message in result.output
    assert list(tmp_path.iterdir()) == []


def test_cli_doctor_with_a_config_that_doesnt_load_checks_everything_else(tmp_path: Path) -> None:
    """F30: a refused `lictor.json` stopped `doctor` at the first error, without the rest."""
    _init_git_repo(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    assert runner.invoke(app, ["init", "--cwd", str(tmp_path)]).exit_code == 0
    config = json.loads((tmp_path / "lictor.json").read_text(encoding="utf-8"))
    config["acceptance"] = {"driver_hints": "lo del proyecto"}
    (tmp_path / "lictor.json").write_text(json.dumps(config), encoding="utf-8")
    (tmp_path / "features").mkdir()
    (tmp_path / "features" / "x.feature").write_text(
        "Feature: X\n  @X-001 @X-002\n  Scenario: Uno\n    Given algo\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "x"], cwd=tmp_path, check=True, capture_output=True)

    result = runner.invoke(app, ["doctor", "--cwd", str(tmp_path)])

    assert result.exit_code == 10
    assert "✗ Configuración: lictor.json no puede declarar acceptance.driver_hints" in result.output
    assert "✓ Repositorio con commits" in result.output
    assert "✓ Identidad git" in result.output
    assert "✗ Escenarios:" in result.output
    assert "- Ejecutor: no comprobado: la configuración no carga" in result.output
    assert "- Entorno de verificación: no comprobado: la configuración no carga" in result.output
    assert "Error (10)" not in result.output

    # `--json` is still one document, and each problem says who has to fix it.
    as_json = runner.invoke(app, ["doctor", "--json", "--cwd", str(tmp_path)])
    payload = json.loads(as_json.stdout)
    assert payload["exit_code"] == as_json.exit_code == 10
    assert payload["start_context"] is None
    [config_check] = [c for c in payload["checks"] if c["name"] == "Configuración"]
    assert set(config_check) == {"name", "problems", "warnings", "skipped", "detail"}
    [problem] = config_check["problems"]
    assert problem["kind"] == "config"
    assert problem["message"].startswith("lictor.json no puede declarar acceptance.driver_hints")


def test_cli_doctor_gives_the_last_runs_start_context_as_data(tmp_path: Path) -> None:
    """0.39.0, D2: `--json` is one document, with the measure of the last run or null."""
    _init_git_repo(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    assert runner.invoke(app, ["init", "--cwd", str(tmp_path)]).exit_code == 0
    config = json.loads((tmp_path / "lictor.json").read_text(encoding="utf-8"))
    config["backend"]["kind"] = "fake"
    (tmp_path / "lictor.json").write_text(json.dumps(config), encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "x"], cwd=tmp_path, check=True, capture_output=True)
    ask = ["doctor", "--json", "--cwd", str(tmp_path)]

    # A run in progress: `doctor` leaves the environment unbuilt, which this doesn't need.
    with exclusive_run(tmp_path, "lictor run"):
        before = runner.invoke(app, ask)
        run_id = "20261223-164330-b97c"
        kept = tmp_path / ".lictor" / "retired" / f"hito-{run_id}"
        kept.mkdir(parents=True)
        event = {
            "specversion": "1.0",
            "id": "1",
            "source": "lictor/0.39.0",
            "type": "lictor.agent.finished.v1",
            "time": "2026-12-23T16:43:30Z",
            "runid": run_id,
            "data": {
                "role": "driver",
                "context_at_start": 44_340,
                "prompt": {"bytes": 20_779},
                "harness": {"skills": ["demo"]},
            },
        }
        (kept / "journal.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")
        after = runner.invoke(app, ask)
        told = runner.invoke(app, ["doctor", "--cwd", str(tmp_path)])

    unmeasured, measured = json.loads(before.stdout), json.loads(after.stdout)
    assert unmeasured["start_context"] is None
    assert measured["exit_code"] == after.exit_code == told.exit_code
    assert measured["start_context"]["run"] == run_id
    assert measured["start_context"]["outside_prompt_min"] == 37_413
    [check] = [c for c in measured["checks"] if c["name"] == "Contexto de partida"]
    assert f"✓ Contexto de partida: {check['detail']}" in told.stdout
    assert "Lictor no elige qué se carga" in check["detail"]


def test_cli_init_sends_to_the_scenarios_and_to_the_skill_before_the_commit(
    tmp_path: Path,
) -> None:
    """F32: the skill that helps write the scenarios arrives with `init`, so they come after it."""
    _init_git_repo(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")

    with_skill = runner.invoke(app, ["init", "--cwd", str(tmp_path)]).output
    (tmp_path / "lictor.json").unlink()
    without = runner.invoke(app, ["init", "--cwd", str(tmp_path), "--no-skill"]).output

    step = with_skill[with_skill.index("Siguiente paso:") :]
    assert step.index("features/") < step.index("commit") < step.index("lictor doctor")
    assert "la skill de Lictor" in step
    assert "skill" not in without[without.index("Siguiente paso:") :]
