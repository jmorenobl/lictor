"""Unit tests for the verification environment: hash, rebuild and failure to prepare."""

import json
import os
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from lictor.adapters.config.loader import list_profiles
from lictor.adapters.config.models import Profile
from lictor.adapters.runner.fake import FakeRunner, FakeServiceHost
from lictor.adapters.runner.subprocess_runner import SubprocessRunner
from lictor.application.ports import AuditSink, Clock, EventLog, Vcs
from lictor.application.run_files import SHORT_TMP
from lictor.application.seal import hash_tree
from lictor.application.verification_env import (
    EnvironmentRunner,
    ServiceHosting,
    VerificationEnvironment,
    VerificationEnvSpec,
)
from lictor.domain.controls import ACCEPTANCE_ID
from lictor.domain.errors import EnvironmentUnavailableError, InternalLictorError
from lictor.domain.harness import AGENT_ROLE_VARIABLE
from lictor.domain.model import CommandOutput
from lictor.domain.services import Consumer, ExternalService, Service

COMMAND_HOME = Path("/casa-de-la-verificacion")

SPEC = VerificationEnvSpec(
    prepare="build --into {env_dir}",
    env={"ENV_AT": "{env_dir}/bin", "PLAIN": "1"},
)


WITH_PLUGINS = replace(
    SPEC,
    plugin_variable="CARGA",
    plugins=("propio",),
    plugins_command="plugins {env_dir}",
)


class _Builder(FakeRunner):
    """Stands for the profile's prepare command: fills the directory it is given."""

    def __init__(self, returncode: int = 0) -> None:
        super().__init__()
        self.returncode = returncode
        self.builds = 0
        self.seed: dict[str, str] = {}
        self.answer = ""
        self.answer_returncode = 0
        self.plugins = "plugin_a\nplugin_b\n"
        self.plugins_returncode = 0
        self.on_run: Callable[[Sequence[str], Path, Mapping[str, str]], None] | None = None

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        timeout_s: int | None = None,
        env: Mapping[str, str] | None = None,
    ) -> CommandOutput:
        super().run(cmd, cwd, timeout_s, env)
        if self.on_run is not None and env is not None:
            self.on_run(cmd, cwd, env)
        if cmd[0] == "donde":
            stdout = self.answer.replace("{env_dir}", cmd[1])
            return CommandOutput(self.answer_returncode, stdout=stdout, stderr="sin respuesta")
        if cmd[0] == "plugins":
            return CommandOutput(self.plugins_returncode, stdout=self.plugins, stderr="sin lista")
        if cmd[0] == "pregunta":
            return CommandOutput(self.answer_returncode, stdout=self.answer, stderr="no sé")
        if cmd[0] != "build":
            return CommandOutput(returncode=0, stdout="", stderr="")
        self.builds += 1
        if self.returncode:
            return CommandOutput(returncode=self.returncode, stdout="", stderr="sin red")
        env_dir = Path(cmd[-1])
        env_dir.mkdir(parents=True)
        (env_dir / "paquete.py").write_text("x = 1\n", encoding="utf-8")
        for rel_path, content in self.seed.items():
            (env_dir / rel_path).parent.mkdir(exist_ok=True)
            (env_dir / rel_path).write_text(content, encoding="utf-8")
        return CommandOutput(returncode=0, stdout="", stderr="")


def _environment(
    tmp_path: Path, runner: FakeRunner, spec: VerificationEnvSpec = SPEC
) -> tuple[VerificationEnvironment, MagicMock]:
    (tmp_path / ".lictor").mkdir(exist_ok=True)
    event_log = MagicMock(spec=EventLog)
    clock = MagicMock(spec=Clock)
    clock.now_iso.return_value = "2026-10-31T10:00:00Z"
    vcs = MagicMock(spec=Vcs)
    audit = AuditSink(event_log=event_log, clock=clock)
    return VerificationEnvironment(vcs, runner, audit, tmp_path, spec), event_log


def _events(event_log: MagicMock) -> list[str]:
    return [call.args[0].type for call in event_log.append.call_args_list]


def test_first_verification_builds_once_and_trusts_it(tmp_path: Path) -> None:
    runner = _Builder()
    environment, event_log = _environment(tmp_path, runner)

    assert environment.ensure("R") is None
    assert environment.ensure("R") is None

    assert runner.builds == 1
    assert _events(event_log) == ["lictor.env.built.v1"]
    built = event_log.append.call_args.args[0]
    assert built.data["reason"] == "primera verificación"
    assert built.data["hash"] == hash_tree(environment.env_dir)
    assert "duration_ms" in built.data


def test_prepare_runs_outside_the_project_with_the_profile_env(tmp_path: Path) -> None:
    runner = _Builder()
    environment, _ = _environment(tmp_path, runner)

    environment.ensure("R")

    call = runner.calls[0]
    assert call["cmd"] == ["build", "--into", str(environment.env_dir)]
    assert call["env"] == {"ENV_AT": f"{environment.env_dir}/bin", "PLAIN": "1"}
    assert call["cwd"] != tmp_path


def test_a_new_run_rebuilds_without_blaming_anyone(tmp_path: Path) -> None:
    runner = _Builder()
    environment, event_log = _environment(tmp_path, runner)
    environment.ensure("R1")

    assert environment.ensure("R2") is None

    assert runner.builds == 2
    assert "lictor.env.tampered.v1" not in _events(event_log)


@pytest.mark.parametrize(
    "rel_path",
    ["nuevo.py", "paquete.py", "__pycache__/paquete.cpython-312.pyc"],
)
def test_any_change_is_reported_and_rebuilt(tmp_path: Path, rel_path: str) -> None:
    runner = _Builder()
    environment, event_log = _environment(tmp_path, runner)
    environment.ensure("R")
    target = environment.env_dir / rel_path
    target.parent.mkdir(exist_ok=True)
    target.write_text("forjado", encoding="utf-8")

    problem = environment.ensure("R")

    assert problem is not None
    assert "cambió" in problem
    assert runner.builds == 2
    assert _events(event_log) == [
        "lictor.env.built.v1",
        "lictor.env.tampered.v1",
        "lictor.env.built.v1",
    ]
    tampered = event_log.append.call_args_list[1].args[0]
    assert tampered.data["expected"] != tampered.data["actual"]
    assert event_log.append.call_args.args[0].data["reason"] == "manipulado"
    rebuilt = target.read_text(encoding="utf-8") if target.exists() else ""
    assert rebuilt != "forjado"
    assert environment.ensure("R") is None


@pytest.mark.parametrize("name", ["a.cpython-312.pyc", "b.pyc"])
def test_bytecode_counts_even_in_a_directory_that_already_existed(
    tmp_path: Path, name: str
) -> None:
    """A new directory changes the hash by itself: this case only passes if the file counts."""
    runner = _Builder()
    environment, _ = _environment(tmp_path, runner)
    runner.seed = {"__pycache__/a.cpython-312.pyc": "original"}
    environment.ensure("R")

    (environment.env_dir / "__pycache__" / name).write_text("forjado", encoding="utf-8")

    assert environment.ensure("R") is not None


def test_a_removed_file_counts_as_a_change(tmp_path: Path) -> None:
    environment, _ = _environment(tmp_path, _Builder())
    environment.ensure("R")
    (environment.env_dir / "paquete.py").unlink()

    assert environment.ensure("R") is not None


def test_only_declared_variables_are_inherited_and_fixed_ones_win(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DECLARADA", "x")
    monkeypatch.setenv("FIJADA", "heredada")
    monkeypatch.setenv("SIN_DECLARAR", "x")
    monkeypatch.delenv("AUSENTE", raising=False)
    spec = VerificationEnvSpec(inherit=("DECLARADA", "FIJADA", "AUSENTE"), env={"FIJADA": "1"})
    environment, _ = _environment(tmp_path, FakeRunner(), spec)

    assert environment.command_env(COMMAND_HOME) == {"DECLARADA": "x", "FIJADA": "1"}


def test_the_same_environment_can_withhold_variables_from_its_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The test base without a service Lictor doesn't start (ADR-0030): inherited or fixed, its
    variables aren't there; what is built is the same, and the first keeps them."""
    monkeypatch.setenv("DECLARADA", "x")
    monkeypatch.setenv("APP_URL", "x")
    spec = replace(SPEC, inherit=("DECLARADA", "APP_URL"), env={"FIJADA": "1", "OTRA": "2"})
    spec = replace(spec, plugin_variable="CARGA")
    runner = _Builder()
    environment, _ = _environment(tmp_path, runner, spec)
    environment.ensure("R")
    environment._installed_plugins = ["plugin_a"]

    without = environment.withholding(("APP_URL", "FIJADA"))

    assert without.command_env(COMMAND_HOME) == {
        "DECLARADA": "x",
        "OTRA": "2",
        "CARGA": "plugin_a",
    }
    assert {"APP_URL", "FIJADA"} <= set(environment.command_env(COMMAND_HOME))
    assert (without.env_dir, without.manifest) == (environment.env_dir, environment.manifest)
    assert without.installed_plugins == environment.installed_plugins == ("plugin_a",)
    assert runner.builds == 1


def test_inherit_names_are_exact_not_patterns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DECLARADA_B", "x")
    monkeypatch.setenv("declarada", "x")
    spec = VerificationEnvSpec(inherit=("DECLARADA", "DECLARADA_*"))
    environment, _ = _environment(tmp_path, FakeRunner(), spec)

    assert environment.command_env(COMMAND_HOME) == {}


def test_commands_run_with_the_exact_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DECLARADA", "x")
    runner = _Builder()
    spec = VerificationEnvSpec(
        prepare=SPEC.prepare, inherit=("DECLARADA",), prepare_inherit=("DECLARADA",)
    )
    environment, _ = _environment(tmp_path, runner, spec)

    environment.ensure("R")
    environment.run(["control"], tmp_path, 1)

    assert [call["env"] for call in runner.calls] == [{"DECLARADA": "x"}] * 2


def test_each_command_lives_in_a_new_home_outside_the_project(tmp_path: Path) -> None:
    """What one control writes in its home can't configure the next one."""
    runner = _Builder()
    spec = VerificationEnvSpec(env={"HOME": "{home_dir}"})
    environment, _ = _environment(tmp_path, runner, spec)
    seen: list[Path] = []

    def remember(_cmd: Sequence[str], _cwd: Path, env: Mapping[str, str]) -> None:
        home = Path(env["HOME"])
        assert home.is_dir()
        assert list(home.iterdir()) == []
        (home / ".config").mkdir()
        seen.append(home)

    runner.on_run = remember
    environment.run(["control"], tmp_path, 1)
    environment.run(["control"], tmp_path, 1)

    assert seen[0] != seen[1]
    assert not any(home.exists() for home in seen)
    assert not any(home.is_relative_to(tmp_path) for home in seen)


def test_prepare_doesnt_share_its_environment_with_the_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CREDENCIAL", "secreta")
    monkeypatch.setenv("COMUN", "x")
    runner = _Builder()
    spec = replace(
        SPEC,
        prepare_inherit=("CREDENCIAL", "COMUN"),
        inherit=("COMUN",),
        env={"HOME": "{home_dir}", "FIJADA": "1"},
    )
    environment, _ = _environment(tmp_path, runner, spec)

    environment.ensure("R")
    environment.run(["control"], tmp_path, 1)

    prepared = next(call for call in runner.calls if call["cmd"][0] == "build")["env"]
    command = next(call for call in runner.calls if call["cmd"] == ["control"])["env"]
    assert prepared["CREDENCIAL"] == "secreta"
    assert (prepared["COMUN"], prepared["FIJADA"]) == ("x", "1")
    assert "CREDENCIAL" not in command
    assert (command["COMUN"], command["FIJADA"]) == ("x", "1")
    assert prepared["HOME"] != command["HOME"]
    assert prepared["HOME"] != str(Path.home())


def test_what_the_profile_fixes_wins_in_prepare_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FIJADA", "heredada")
    runner = _Builder()
    spec = replace(SPEC, prepare_inherit=("FIJADA",), env={"FIJADA": "del-perfil"})
    environment, _ = _environment(tmp_path, runner, spec)

    environment.ensure("R")

    prepared = next(call for call in runner.calls if call["cmd"][0] == "build")["env"]
    assert prepared["FIJADA"] == "del-perfil"


def test_prepare_reaches_the_files_of_the_real_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_home = tmp_path / "usuario"
    user_home.mkdir()
    (user_home / ".netrc").write_text("machine x\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.delenv("NETRC", raising=False)
    runner = _Builder()
    spec = replace(
        SPEC,
        prepare_inherit=("NETRC",),
        prepare_home_files={"NETRC": ".netrc", "AUSENTE": ".no-existe"},
    )
    environment, _ = _environment(tmp_path, runner, spec)

    environment.ensure("R")

    prepared = next(call for call in runner.calls if call["cmd"][0] == "build")["env"]
    assert prepared["NETRC"] == str(user_home / ".netrc")
    assert "AUSENTE" not in prepared


def test_a_declared_location_wins_over_the_file_of_the_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".netrc").write_text("machine x\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("NETRC", "/otra/ruta")
    runner = _Builder()
    spec = replace(SPEC, prepare_inherit=("NETRC",), prepare_home_files={"NETRC": ".netrc"})
    environment, _ = _environment(tmp_path, runner, spec)

    environment.ensure("R")

    prepared = next(call for call in runner.calls if call["cmd"][0] == "build")["env"]
    assert prepared["NETRC"] == "/otra/ruta"


def test_prepare_asks_the_tool_with_the_callers_environment(tmp_path: Path) -> None:
    """Asked inside the empty home, the answer would be a location that holds nothing."""
    runner = _Builder()
    runner.answer = "/interpretes\n"
    spec = replace(SPEC, prepare_ask={"DONDE_ESTAN": "pregunta interpretes"})
    environment, _ = _environment(tmp_path, runner, spec)

    environment.ensure("R")

    asked = next(call for call in runner.calls if call["cmd"][0] == "pregunta")
    prepared = next(call for call in runner.calls if call["cmd"][0] == "build")["env"]
    assert asked["env"] is None
    assert prepared["DONDE_ESTAN"] == "/interpretes"


@pytest.mark.parametrize(("answer", "returncode"), [("", 0), ("/x", 3)])
def test_a_tool_that_cant_answer_is_an_environment_failure(
    tmp_path: Path, answer: str, returncode: int
) -> None:
    runner = _Builder()
    runner.answer = answer
    runner.answer_returncode = returncode
    spec = replace(SPEC, prepare_ask={"DONDE_ESTAN": "pregunta interpretes"})
    environment, event_log = _environment(tmp_path, runner, spec)

    with pytest.raises(EnvironmentUnavailableError, match="DONDE_ESTAN"):
        environment.ensure("R")

    assert _events(event_log) == ["lictor.env.failed.v1"]
    assert runner.builds == 0


def test_forgetting_a_variable_a_tool_needs_stops_visibly(tmp_path: Path) -> None:
    """With no `PATH` declared the tool isn't found: the build fails and says what it tried."""
    spec = VerificationEnvSpec(prepare="herramienta-de-la-ruta", inherit=())
    environment, event_log = _environment(tmp_path, SubprocessRunner(), spec)
    cast(MagicMock, environment.vcs).export_tree.side_effect = lambda _rev, dest: dest.mkdir()

    with pytest.raises(EnvironmentUnavailableError, match="herramienta-de-la-ruta"):
        environment.ensure("R")

    assert event_log.append.call_args.args[0].type == "lictor.env.failed.v1"


def _with_file(tmp_path: Path) -> VerificationEnvSpec:
    source = tmp_path / "fuente" / "plugin.py"
    source.parent.mkdir()
    source.write_text("x = 2\n", encoding="utf-8")
    return VerificationEnvSpec(
        prepare=SPEC.prepare, files_dir_command="donde {env_dir}", files=(source,)
    )


def test_files_are_installed_where_the_environment_says_before_hashing(tmp_path: Path) -> None:
    runner = _Builder()
    runner.seed = {"lib/x.txt": ""}
    runner.answer = "{env_dir}/lib\n"
    environment, _ = _environment(tmp_path, runner, _with_file(tmp_path))

    environment.ensure("R")

    plugin = environment.env_dir / "lib" / "plugin.py"
    assert plugin.read_text(encoding="utf-8") == "x = 2\n"
    assert environment.ensure("R") is None
    plugin.write_text("x = 3\n", encoding="utf-8")
    assert environment.ensure("R") is not None
    assert plugin.read_text(encoding="utf-8") == "x = 2\n"


def test_the_destination_is_asked_with_the_environment_of_the_commands(tmp_path: Path) -> None:
    runner = _Builder()
    runner.seed = {"lib/x.txt": ""}
    runner.answer = "{env_dir}/lib"
    spec = replace(_with_file(tmp_path), env={"FIJA": "1"})
    environment, _ = _environment(tmp_path, runner, spec)

    environment.ensure("R")

    asked = runner.calls[1]
    assert asked["cmd"] == ["donde", str(environment.env_dir)]
    assert asked["env"] == {"FIJA": "1"}
    assert asked["cwd"] == environment.env_dir


def test_a_failed_question_is_an_environment_failure(tmp_path: Path) -> None:
    runner = _Builder()
    runner.answer_returncode = 3
    environment, event_log = _environment(tmp_path, runner, _with_file(tmp_path))

    with pytest.raises(EnvironmentUnavailableError, match="sin respuesta"):
        environment.ensure("R")

    assert _events(event_log) == ["lictor.env.failed.v1"]
    assert event_log.append.call_args.args[0].data["exit_code"] == 3
    assert not environment.manifest.exists()


@pytest.mark.parametrize("answer", ["/etc", "{env_dir}/no-existe", "", "{env_dir}/../fuera"])
def test_a_destination_outside_the_environment_is_refused(tmp_path: Path, answer: str) -> None:
    (tmp_path / ".lictor" / "fuera").mkdir(parents=True)
    runner = _Builder()
    runner.answer = answer
    environment, event_log = _environment(tmp_path, runner, _with_file(tmp_path))

    with pytest.raises(EnvironmentUnavailableError, match="no es un directorio del entorno"):
        environment.ensure("R")

    assert _events(event_log) == ["lictor.env.failed.v1"]
    assert not environment.manifest.exists()


def test_without_files_nothing_is_asked(tmp_path: Path) -> None:
    runner = _Builder()
    environment, _ = _environment(
        tmp_path, runner, replace(SPEC, files_dir_command="donde {env_dir}")
    )

    environment.ensure("R")

    assert len(runner.calls) == 1


def test_failed_prepare_is_an_environment_failure(tmp_path: Path) -> None:
    environment, event_log = _environment(tmp_path, _Builder(returncode=2))

    with pytest.raises(EnvironmentUnavailableError, match="sin red"):
        environment.ensure("R")

    assert _events(event_log) == ["lictor.env.failed.v1"]
    assert event_log.append.call_args.args[0].data["exit_code"] == 2
    assert not environment.manifest.exists()
    log = tmp_path / ".lictor" / "runs" / "R" / "env" / "build.log"
    assert "sin red" in log.read_text(encoding="utf-8")
    assert log.read_text(encoding="utf-8").startswith("Comando: ")


def test_failed_rebuild_leaves_no_hash_to_trust(tmp_path: Path) -> None:
    runner = _Builder()
    environment, _ = _environment(tmp_path, runner)
    environment.ensure("R")
    (environment.env_dir / "nuevo.py").write_text("x", encoding="utf-8")
    runner.returncode = 1

    with pytest.raises(EnvironmentUnavailableError):
        environment.ensure("R")

    assert not environment.manifest.exists()


def test_each_build_keeps_its_own_log(tmp_path: Path) -> None:
    environment, _ = _environment(tmp_path, _Builder())
    environment.ensure("R")
    (environment.env_dir / "nuevo.py").write_text("x", encoding="utf-8")
    environment.ensure("R")

    logs = sorted((tmp_path / ".lictor" / "runs" / "R" / "env").iterdir())
    assert [log.name for log in logs] == ["build-r1.log", "build.log"]


def test_project_without_prepare_has_nothing_to_check(tmp_path: Path) -> None:
    runner = _Builder()
    environment, event_log = _environment(tmp_path, runner, VerificationEnvSpec(env={"A": "1"}))

    assert environment.ensure("R") is None

    assert runner.calls == []
    event_log.append.assert_not_called()
    assert environment.command_env(COMMAND_HOME) == {"A": "1"}


def test_invalid_manifest_means_building_again(tmp_path: Path) -> None:
    runner = _Builder()
    environment, _ = _environment(tmp_path, runner)
    environment.ensure("R")
    environment.manifest.write_text("[1]", encoding="utf-8")
    assert environment.ensure("R") is None
    environment.manifest.write_text("{roto", encoding="utf-8")
    assert environment.ensure("R") is None

    assert runner.builds == 3


def test_manifest_records_run_and_hash(tmp_path: Path) -> None:
    environment, _ = _environment(tmp_path, _Builder())
    environment.ensure("R")

    assert json.loads(environment.manifest.read_text(encoding="utf-8")) == {
        "run_id": "R",
        "hash": hash_tree(environment.env_dir),
        "plugins": [],
    }


def test_installed_plugins_are_fixed_when_building(tmp_path: Path) -> None:
    runner = _Builder()
    runner.plugins = "plugin_b\n\nplugin_a\nplugin_b\n"
    environment, event_log = _environment(tmp_path, runner, WITH_PLUGINS)

    environment.ensure("R")

    assert environment.command_env(COMMAND_HOME)["CARGA"] == "propio,plugin_a,plugin_b"
    manifest = json.loads(environment.manifest.read_text(encoding="utf-8"))
    assert manifest["plugins"] == ["plugin_a", "plugin_b"]
    assert event_log.append.call_args.args[0].data["plugins"] == ["plugin_a", "plugin_b"]


def test_the_plugins_the_commands_load_are_known_once_built(tmp_path: Path) -> None:
    """A control that needs a plugin is skipped without it, so the list must be the real one."""
    runner = _Builder()
    runner.plugins = "plugin_b\nplugin_a\n"
    environment, _ = _environment(tmp_path, runner, WITH_PLUGINS)

    environment.ensure("R")

    assert environment.installed_plugins == ("propio", "plugin_a", "plugin_b")


def test_without_a_plugin_command_only_the_profiles_plugins_are_loaded(tmp_path: Path) -> None:
    """ADR-0008, point 3: the list is always known; a control can't need a plugin then."""
    environment, _ = _environment(tmp_path, _Builder(), replace(WITH_PLUGINS, plugins_command=""))

    environment.ensure("R")

    assert environment.installed_plugins == ("propio",)


def test_plugins_are_asked_after_prepare_and_inside_the_environment(tmp_path: Path) -> None:
    runner = _Builder()
    environment, _ = _environment(tmp_path, runner, WITH_PLUGINS)

    environment.ensure("R")

    assert [call["cmd"][0] for call in runner.calls] == ["build", "plugins"]
    asked = runner.calls[1]
    assert asked["cmd"] == ["plugins", str(environment.env_dir)]
    assert asked["cwd"] == environment.env_dir


def test_the_files_exist_before_the_plugins_are_asked_and_both_are_hashed(tmp_path: Path) -> None:
    runner = _Builder()
    runner.seed = {"lib/x.txt": ""}
    runner.answer = "{env_dir}/lib"
    spec = replace(_with_file(tmp_path), plugin_variable="CARGA", plugins_command="plugins x")
    environment, _ = _environment(tmp_path, runner, spec)

    environment.ensure("R")

    assert [call["cmd"][0] for call in runner.calls] == ["build", "donde", "plugins"]


def test_whatever_the_question_leaves_behind_is_hashed(tmp_path: Path) -> None:
    class _Littering(_Builder):
        def run(
            self,
            cmd: Sequence[str],
            cwd: Path,
            timeout_s: int | None = None,
            env: dict[str, str] | None = None,
        ) -> CommandOutput:
            if cmd[0] == "plugins" and self.builds == 1:
                (cwd / "resto.pyc").write_text("x", encoding="utf-8")
            return super().run(cmd, cwd, timeout_s, env)

    environment, _ = _environment(tmp_path, _Littering(), WITH_PLUGINS)

    environment.ensure("R")

    assert environment.ensure("R") is None


def test_plugins_survive_into_a_new_process(tmp_path: Path) -> None:
    """A resumed run has only the manifest, and it trusts it after comparing."""
    runner = _Builder()
    environment, _ = _environment(tmp_path, runner, WITH_PLUGINS)
    environment.ensure("R")
    resumed, _ = _environment(tmp_path, runner, WITH_PLUGINS)

    assert resumed.ensure("R") is None

    assert runner.builds == 1
    assert resumed.command_env(COMMAND_HOME)["CARGA"] == "propio,plugin_a,plugin_b"


def test_a_forged_plugin_list_is_tampering(tmp_path: Path) -> None:
    """The hash stays right: only the list says something the environment doesn't."""
    runner = _Builder()
    environment, event_log = _environment(tmp_path, runner, WITH_PLUGINS)
    environment.ensure("R")
    recorded = json.loads(environment.manifest.read_text(encoding="utf-8"))
    recorded["plugins"].append("trampa")
    environment.manifest.write_text(json.dumps(recorded), encoding="utf-8")

    problem = environment.ensure("R")

    assert problem is not None
    assert "trampa" in problem
    assert runner.builds == 2
    assert _events(event_log).count("lictor.env.tampered.v1") == 1
    assert "trampa" not in environment.command_env(COMMAND_HOME)["CARGA"]


def test_the_manifest_is_not_read_between_two_checks(tmp_path: Path) -> None:
    """Project code runs between commands: what they load can't depend on a file it can reach."""
    environment, _ = _environment(tmp_path, _Builder(), WITH_PLUGINS)
    environment.ensure("R")
    environment.manifest.write_text('{"plugins": ["trampa"]}', encoding="utf-8")

    assert "trampa" not in environment.command_env(COMMAND_HOME)["CARGA"]


def test_a_tampered_tree_is_not_asked_for_its_plugins(tmp_path: Path) -> None:
    runner = _Builder()
    environment, _ = _environment(tmp_path, runner, WITH_PLUGINS)
    environment.ensure("R")
    (environment.env_dir / "nuevo.py").write_text("x", encoding="utf-8")
    runner.calls.clear()

    assert environment.ensure("R") is not None

    assert [call["cmd"][0] for call in runner.calls] == ["build", "plugins"]


def test_a_rebuild_forgets_the_previous_plugins(tmp_path: Path) -> None:
    runner = _Builder()
    environment, _ = _environment(tmp_path, runner, WITH_PLUGINS)
    environment.ensure("R")
    (environment.env_dir / "nuevo.py").write_text("x", encoding="utf-8")
    runner.plugins = "plugin_c\n"

    environment.ensure("R")

    assert environment.command_env(COMMAND_HOME)["CARGA"] == "propio,plugin_c"


def test_failing_to_list_plugins_is_an_environment_failure(tmp_path: Path) -> None:
    runner = _Builder()
    runner.plugins_returncode = 3
    environment, event_log = _environment(tmp_path, runner, WITH_PLUGINS)

    with pytest.raises(EnvironmentUnavailableError, match="sin lista"):
        environment.ensure("R")

    assert _events(event_log) == ["lictor.env.failed.v1"]
    assert event_log.append.call_args.args[0].data["exit_code"] == 3
    assert not environment.manifest.exists()


@pytest.mark.parametrize("name", ["modulo:objeto", "a,b", "a b", "-p", "../a"])
def test_a_plugin_that_cannot_be_loaded_by_name_is_refused(tmp_path: Path, name: str) -> None:
    runner = _Builder()
    runner.plugins = f"bueno\n{name}\n"
    environment, _ = _environment(tmp_path, runner, WITH_PLUGINS)

    with pytest.raises(EnvironmentUnavailableError, match="por nombre") as error:
        environment.ensure("R")

    assert name in str(error.value)
    assert not environment.manifest.exists()


def test_without_a_plugin_command_only_the_declared_ones_load(tmp_path: Path) -> None:
    spec = replace(WITH_PLUGINS, plugins_command="")
    runner = _Builder()
    environment, _ = _environment(tmp_path, runner, spec)

    environment.ensure("R")

    assert [call["cmd"][0] for call in runner.calls] == ["build"]
    assert environment.command_env(COMMAND_HOME)["CARGA"] == "propio"


def test_no_plugins_means_no_variable(tmp_path: Path) -> None:
    runner = _Builder()
    runner.plugins = ""
    spec = replace(WITH_PLUGINS, plugins=())
    environment, _ = _environment(tmp_path, runner, spec)

    environment.ensure("R")

    assert "CARGA" not in environment.command_env(COMMAND_HOME)


def test_run_injects_the_environment(tmp_path: Path) -> None:
    runner = FakeRunner()
    environment, _ = _environment(tmp_path, runner)

    environment.run(["suite"], tmp_path, 5)

    assert runner.calls[0]["env"] == {"ENV_AT": f"{environment.env_dir}/bin", "PLAIN": "1"}
    assert runner.calls[0]["timeout_s"] == 5


def test_a_runner_over_the_environment_keeps_the_timeout_and_ignores_the_callers_env(
    tmp_path: Path,
) -> None:
    runner = FakeRunner()
    environment, _ = _environment(tmp_path, runner)

    EnvironmentRunner(environment).run(["suite"], tmp_path, 7, env={"INTRUSO": "1"})

    assert runner.calls[0]["timeout_s"] == 7
    assert runner.calls[0]["env"] == {"ENV_AT": f"{environment.env_dir}/bin", "PLAIN": "1"}


def test_hash_tree_covers_path_mode_link_and_content(tmp_path: Path) -> None:
    root = tmp_path / "t"
    root.mkdir()
    file = root / "a.py"
    file.write_text("x", encoding="utf-8")
    base = hash_tree(root)

    file.chmod(0o755)
    executable = hash_tree(root)
    assert executable != base
    file.chmod(0o644)
    assert hash_tree(root) == base

    file.write_text("y", encoding="utf-8")
    assert hash_tree(root) != base
    file.write_text("x", encoding="utf-8")

    file.rename(root / "b.py")
    assert hash_tree(root) != base
    (root / "b.py").rename(file)

    link = root / "l"
    link.symlink_to("a.py")
    linked = hash_tree(root)
    assert linked != base
    link.unlink()
    link.symlink_to("/otro")
    assert hash_tree(root) != linked


def test_hash_tree_of_a_missing_directory_is_stable(tmp_path: Path) -> None:
    assert hash_tree(tmp_path / "falta") == hash_tree(tmp_path / "tampoco")


def test_a_throwaway_is_built_from_its_commit_apart_from_the_runs(tmp_path: Path) -> None:
    builder = _Builder()
    environment, _ = _environment(tmp_path, builder)
    logs = tmp_path / ".lictor" / "doctor"

    with environment.throwaway("abc123", logs) as throwaway:
        throwaway.ensure("d1")
        built_in = throwaway.env_dir
        assert (built_in / "paquete.py").is_file()
        assert throwaway.manifest.parent == built_in.parent

    cast(MagicMock, environment.vcs).export_tree.assert_called_once()
    assert cast(MagicMock, environment.vcs).export_tree.call_args.args[0] == "abc123"
    assert not built_in.is_relative_to(tmp_path)
    assert not built_in.exists()
    assert (logs / "build.log").is_file()
    assert not environment.env_dir.exists()
    assert not environment.manifest.exists()


def test_doctor_keeps_its_environment_and_rebuilds_it_only_for_another_key(
    tmp_path: Path,
) -> None:
    """G5: what `doctor` says decides no green, so its environment may stay between runs."""
    builder = _Builder()
    environment, _ = _environment(tmp_path, builder)
    kept_dir = tmp_path / ".lictor" / "doctor-env"
    logs = tmp_path / ".lictor" / "doctor"

    first = environment.kept(kept_dir, "HEAD", logs)
    first.ensure("doctor-clave-1")
    assert not first.reused
    again = environment.kept(kept_dir, "HEAD", logs)
    again.ensure("doctor-clave-1")
    other = environment.kept(kept_dir, "HEAD", logs)
    other.ensure("doctor-clave-2")

    assert again.reused
    assert again.env_dir == kept_dir / "env"
    assert not other.reused
    assert cast(MagicMock, environment.vcs).export_tree.call_count == 2
    assert not environment.env_dir.exists()


def test_without_prepare_doctor_keeps_what_its_commands_left(tmp_path: Path) -> None:
    environment, _ = _environment(tmp_path, _Builder(), VerificationEnvSpec())
    kept_dir = tmp_path / ".lictor" / "doctor-env"
    (kept_dir / "env" / "gocache").mkdir(parents=True)

    kept = environment.kept(kept_dir, "HEAD", tmp_path / "logs")

    assert kept.ensure("doctor-clave") is None
    assert kept.reused
    assert (kept.env_dir / "gocache").is_dir()


def test_commands_look_for_their_program_on_the_path_they_get(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "/uno:/dos")
    inherited, _ = _environment(tmp_path, _Builder(), replace(SPEC, inherit=("PATH",)))
    fixed, _ = _environment(tmp_path, _Builder(), replace(SPEC, env={"PATH": "/tres"}))
    bare, _ = _environment(tmp_path, _Builder(), VerificationEnvSpec())

    assert inherited.search_path() == "/uno:/dos"
    assert fixed.search_path() == "/tres"
    assert bare.search_path() == os.pathsep.join(os.get_exec_path({}))


def test_the_agents_role_never_reaches_a_verification_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C15: `LICTOR_AGENT_ROLE` is the agent's call's, never verification's."""
    monkeypatch.setenv(AGENT_ROLE_VARIABLE, "implement")
    environment, _ = _environment(tmp_path, FakeRunner(), VerificationEnvSpec(inherit=("PATH",)))

    assert AGENT_ROLE_VARIABLE not in environment.command_env(COMMAND_HOME)


@pytest.mark.parametrize("profile", list_profiles(), ids=lambda profile: profile.name)
def test_every_profile_keeps_the_agents_role_from_a_project_s_verification(
    profile: Profile,
) -> None:
    """No project may inherit it: every profile reserves Lictor's variables."""
    verification = profile.verification

    assert AGENT_ROLE_VARIABLE not in (*verification.inherit, *verification.env)
    assert any(fnmatchcase(AGENT_ROLE_VARIABLE, p) for p in verification.reserved)


# Services (0.38.1): an instance has a home of its own, which lives as long as it does.

_API = Service("api", "serve {port.http}", "ready {port.http}", stop="halt", ports=("http",))


def _with_services(host: FakeServiceHost) -> VerificationEnvSpec:
    return replace(
        SPEC,
        env={"HOME": "{home_dir}", "PLAIN": "1"},
        inherit=("LICTOR_TEST_INHERITED",),
        services=ServiceHosting((_API,), host),
    )


def test_a_service_runs_with_a_home_of_its_own_and_its_ports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LICTOR_TEST_INHERITED", "sí")
    host = FakeServiceHost()
    runner = FakeRunner()
    environment, _ = _environment(tmp_path, runner, _with_services(host))
    plan = [Consumer(ACCEPTANCE_ID, ("api",))]

    with environment.services(tmp_path, plan, tmp_path / "step") as gate:
        told = gate.before(ACCEPTANCE_ID)
        (launch,) = host.launches
        home = Path(launch.env["HOME"])
        assert home.is_dir()
        assert home.parent == launch.workdir
        assert not home.is_relative_to(tmp_path)
        gate.after(ACCEPTANCE_ID)
    assert not home.exists()  # gone once the instance stopped

    assert told == {"LICTOR_SERVICE_API_PORT_HTTP": "40000"}
    assert launch.start == ("serve", "40000")
    assert launch.stop == ("halt",)
    assert launch.cwd == tmp_path
    assert launch.env["LICTOR_TEST_INHERITED"] == "sí"
    assert launch.env["PLAIN"] == "1"
    assert launch.env["LICTOR_SERVICE_API_PORT_HTTP"] == "40000"
    assert "TMPDIR" not in launch.env  # D4: it sees that of the commands that use it
    (ready,) = runner.calls
    assert ready["cmd"] == ["ready", "40000"]
    assert ready["env"] == launch.env


def test_what_the_session_puts_over_a_service_reaches_its_environment(tmp_path: Path) -> None:
    host = FakeServiceHost()
    environment, _ = _environment(tmp_path, FakeRunner(), _with_services(host))
    plan = [Consumer(ACCEPTANCE_ID, ("api",))]

    with environment.services(tmp_path, plan, tmp_path, {"TMPDIR": "/t/de-la-ejecucion"}) as gate:
        gate.before(ACCEPTANCE_ID)

    assert host.launches[0].env["TMPDIR"] == "/t/de-la-ejecucion"


def test_without_a_command_that_needs_one_no_service_runs_and_nothing_is_made(
    tmp_path: Path,
) -> None:
    host = FakeServiceHost()
    runner = FakeRunner()
    environment, event_log = _environment(tmp_path, runner, _with_services(host))

    with environment.services(tmp_path, [Consumer("lint")], tmp_path / "step") as gate:
        assert gate.before("lint") == {}

    assert host.calls == []
    assert runner.calls == []
    assert not (tmp_path / "step").exists()
    assert _events(event_log) == []


def test_a_command_that_needs_a_service_without_a_host_is_lictors_bug(tmp_path: Path) -> None:
    spec = replace(SPEC, services=ServiceHosting((_API,)))
    environment, _ = _environment(tmp_path, FakeRunner(), spec)

    with (
        pytest.raises(InternalLictorError),
        environment.services(tmp_path, [Consumer("x", ("api",))], tmp_path),
    ):
        pass


def test_the_environments_for_doctor_and_check_keep_the_services(tmp_path: Path) -> None:
    host = FakeServiceHost()
    environment, _ = _environment(tmp_path, FakeRunner(), _with_services(host))

    kept = environment.kept(tmp_path / "kept", "HEAD", tmp_path / "logs")
    with environment.throwaway("HEAD", tmp_path / "logs") as aside:
        assert aside.spec.services.host is host
    assert kept.spec.services.declared == (_API,)


# 0.38.2: the temporary directory a command sees in serial, which a run's own `TMPDIR` goes back
# to in failure signatures (D6, P5).


def test_without_a_tmpdir_a_command_sees_tmp(tmp_path: Path) -> None:
    environment, _ = _environment(tmp_path, FakeRunner(), VerificationEnvSpec())

    assert environment.serial_temp_root() == str(SHORT_TMP)


def test_an_inherited_or_fixed_tmpdir_is_the_serial_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TMPDIR", "/heredado")
    inherited, _ = _environment(tmp_path, FakeRunner(), VerificationEnvSpec(inherit=("TMPDIR",)))
    fixed, _ = _environment(tmp_path, FakeRunner(), VerificationEnvSpec(env={"TMPDIR": "/fijo"}))

    assert inherited.serial_temp_root() == "/heredado"
    assert fixed.serial_temp_root() == "/fijo"


def test_a_tmpdir_in_each_commands_home_stands_for_no_other(tmp_path: Path) -> None:
    spec = VerificationEnvSpec(env={"TMPDIR": "{home_dir}/tmp"})
    environment, _ = _environment(tmp_path, FakeRunner(), spec)

    assert environment.serial_temp_root() is None


class _Cancels(FakeRunner):
    def __init__(self) -> None:
        super().__init__()
        self.cancels: list[object] = []

    def run(self, *args: Any, **kwargs: Any) -> CommandOutput:
        self.cancels.append(kwargs.get("cancel", "ninguno"))
        return super().run(*args, **kwargs)


def test_a_cancel_reaches_the_runner_only_when_there_is_one(tmp_path: Path) -> None:
    runner = _Cancels()
    environment, _ = _environment(tmp_path, runner, VerificationEnvSpec())
    cancel = threading.Event()

    environment.run(["orden"], tmp_path, 10)
    environment.run(["orden"], tmp_path, 10, cancel=cancel)

    assert runner.cancels == ["ninguno", cancel]


def test_a_runner_over_the_environment_passes_a_cancel_on(tmp_path: Path) -> None:
    runner = _Cancels()
    environment, _ = _environment(tmp_path, runner, VerificationEnvSpec())
    cancel = threading.Event()

    EnvironmentRunner(environment).run(["orden"], tmp_path, 10)
    EnvironmentRunner(environment).run(["orden"], tmp_path, 10, cancel=cancel)

    assert runner.cancels == ["ninguno", cancel]


def test_a_cancel_reaches_a_services_ready_only_when_there_is_one(tmp_path: Path) -> None:
    """`services()` puts it in the session's plan, and `service_command` gives it to the
    runner of `ready` (C2): without one, `ready` runs as in 0.38.1."""
    runner = _Cancels()
    environment, _ = _environment(tmp_path, runner, _with_services(FakeServiceHost()))
    plan = [Consumer(ACCEPTANCE_ID, ("api",))]
    cancel = threading.Event()

    with environment.services(tmp_path, plan, tmp_path / "uno") as gate:
        gate.before(ACCEPTANCE_ID)
    with environment.services(tmp_path, plan, tmp_path / "dos", cancel=cancel) as gate:
        gate.before(ACCEPTANCE_ID)

    assert runner.cancels == ["ninguno", cancel]


def test_what_the_person_asks_to_inherit_and_is_missing_is_named_by_its_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One exported empty is there, and the profile's names are never told."""
    monkeypatch.setenv("P0383_VACIA", "")
    monkeypatch.setenv("P0383_ESTA", "secreto")
    for name in ("P0383_B", "P0383_A", "P0383_PERFIL"):
        monkeypatch.delenv(name, raising=False)
    spec = replace(
        SPEC,
        inherit=("P0383_PERFIL",),
        prepare_inherit=("P0383_PERFIL",),
        asked_inherit=("P0383_B", "P0383_VACIA", "P0383_A", "P0383_ESTA"),
        asked_prepare_inherit=("P0383_A",),
    )
    environment, _ = _environment(tmp_path, _Builder(), spec)

    assert environment.missing_inherit() == {
        "verification.inherit": ("P0383_B", "P0383_A"),
        "verification.prepare_inherit": ("P0383_A",),
    }


def test_a_key_that_misses_nothing_isnt_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("P0383_ESTA", "x")
    spec = replace(SPEC, asked_inherit=("P0383_ESTA",))
    environment, _ = _environment(tmp_path, _Builder(), spec)

    assert environment.missing_inherit() == {}


# --- 0.39.0 (ADR-0031): a service Lictor doesn't start --------------------------------------


def _with_outside(*env: str) -> VerificationEnvSpec:
    app = ExternalService("app", "app-ready --quiet", env)
    return replace(
        SPEC, env={"HOME": "{home_dir}"}, inherit=("APP_URL",), services=ServiceHosting((app,))
    )


def test_a_service_from_outside_is_asked_as_any_command_and_needs_no_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_URL", "http://fuera")
    runner = FakeRunner()
    environment, _ = _environment(tmp_path, runner, _with_outside("APP_URL"))

    with environment.services(tmp_path, [Consumer("e2e", ("app",))], tmp_path / "step") as gate:
        assert gate.before("e2e") == {}
        assert gate.after("e2e") is None

    assert [call["cmd"] for call in runner.calls] == [["app-ready", "--quiet"]] * 2
    assert all(call["env"]["APP_URL"] == "http://fuera" for call in runner.calls)
    assert runner.calls[0]["env"]["HOME"] != runner.calls[1]["env"]["HOME"]


def test_the_variables_nobody_exported_are_named_by_their_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("P3_ESTA", "secreto")
    monkeypatch.delenv("P3_FALTA", raising=False)
    environment, _ = _environment(tmp_path, FakeRunner(), _with_outside("P3_ESTA", "P3_FALTA"))
    whole, _ = _environment(tmp_path, FakeRunner(), _with_outside("P3_ESTA"))

    assert environment.missing_service_env() == {"app": ("P3_FALTA",)}
    assert whole.missing_service_env() == {}
