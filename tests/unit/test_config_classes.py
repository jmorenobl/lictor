"""The three classes of defences (ADR-0020): what joins the profile's, what only a project whose
profile declares none may write, and what only the profile declares."""

import json
import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError

from lictor.adapters.config.loader import (
    _PROFILE_ONLY_ACCEPTANCE,
    DEFAULT_PROFILES_DIR,
    PackagedProfiles,
    ProfileConfigInitializer,
    config_fingerprint,
    detect_profile,
    load_config,
    resolve_defences,
)
from lictor.adapters.config.models import Profile, domain_controls
from lictor.application.usecases.init_project import InitProjectResult
from lictor.bootstrap import proof_defences
from lictor.cli import describe_init
from lictor.domain.controls import CommandControl, controls_of_stage
from lictor.domain.errors import ConfigError, ExitCode
from lictor.domain.proof_level import READ, proof_level
from lictor.domain.stages import ATTEMPT

BARE = {
    "name": "bare",
    "version": "0.1",
    "status": "alpha",
    "detect": [],
    "controls": [],
    "forbidden_paths": [".claude"],
    "verification": {"env": {"HOME": "{home_dir}"}, "inherit": ["PATH"]},
}
PATHS = {"writable": ["iva/"], "driver": ["acceptance/"], "protected": ["features/", "go.mod"]}
ACCEPTANCE = {"run": "gotestsum --junitfile {out} -- ./acceptance/..."}


@pytest.fixture
def profiles(tmp_path: Path) -> Path:
    directory = tmp_path / "profiles"
    shutil.copytree(DEFAULT_PROFILES_DIR, directory)
    (directory / "bare.json").write_text(json.dumps(BARE), encoding="utf-8")
    return directory


def _write(root: Path, **fields: object) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / "lictor.json"
    path.write_text(json.dumps(fields), encoding="utf-8")
    return path


def _bare(root: Path, **fields: object) -> Path:
    written = {"paths": PATHS, "acceptance": ACCEPTANCE, "code_paths": ["iva/"], **fields}
    return _write(root, profile="bare@0.1", **written)


def _refused(path: Path, profiles: Path | None = None) -> str:
    with pytest.raises(ConfigError) as exc_info:
        load_config(path, profiles)
    assert exc_info.value.exit_code == ExitCode.PRECONDITION
    return str(exc_info.value)


# What joins the profile's.


def test_the_lists_a_project_writes_join_the_profiles_in_order(tmp_path: Path) -> None:
    config = load_config(
        _write(
            tmp_path,
            profile="python-uv@0.5",
            suppressions=["# nolint", "# noqa"],
            banned_patterns=[r"\bt\.Skip\("],
            forbidden_paths=["go.mod", "uv.lock"],
        )
    )
    defences = resolve_defences(config)

    assert defences.suppressions == ("# noqa", "# type: ignore", "# pragma: no cover", "# nolint")
    assert defences.banned_patterns[-1] == r"\bt\.Skip\("
    assert defences.banned_patterns[0] == "#\\s*noqa"
    assert defences.forbidden_paths[-1] == "go.mod"
    assert defences.forbidden_paths.count("uv.lock") == 1


def test_what_a_project_adds_counts_in_the_fingerprint(tmp_path: Path) -> None:
    plain = load_config(_write(tmp_path / "a", profile="python-uv@0.5"))
    more = load_config(_write(tmp_path / "b", profile="python-uv@0.5", suppressions=["# x"]))

    assert config_fingerprint(plain, resolve_defences(plain)) != config_fingerprint(
        more, resolve_defences(more)
    )


def test_a_banned_pattern_of_the_project_must_be_a_regex(tmp_path: Path) -> None:
    message = _refused(_write(tmp_path, profile="python-uv@0.5", banned_patterns=["(("]))

    assert "banned_patterns contiene una expresión inválida '(('" in message


# What only a project whose profile declares none may write.


def test_a_profile_that_builds_its_environment_keeps_it(tmp_path: Path) -> None:
    message = _refused(
        _write(tmp_path, profile="python-uv@0.5", verification={"prepare": "uv sync"})
    )

    assert message.startswith("lictor.json no puede declarar verification.prepare: el perfil")
    assert "python-uv" in message


def test_a_profile_that_says_where_the_code_is_refuses_an_exclusion(tmp_path: Path) -> None:
    message = _refused(_write(tmp_path, profile="python-uv@0.5", code_exclude=["*_test.py"]))

    assert message.startswith("lictor.json no puede declarar code_exclude: el perfil python-uv")
    assert "L0-alcance" in message


def test_without_the_profiles_the_project_writes_them_and_they_are_its_defences(
    tmp_path: Path, profiles: Path
) -> None:
    config = load_config(
        _bare(
            tmp_path,
            acceptance={**ACCEPTANCE, "driver_hints": "Recoge el panic en cada test."},
            verification={"prepare": "sh -c 'npm ci'"},
            code_exclude=["*_test.go"],
            banned_patterns=[r"//\s*nolint"],
        ),
        profiles,
    )
    defences = resolve_defences(config, profiles)

    assert defences.driver_hints == "Recoge el panic en cada test."
    assert defences.verification.prepare == "sh -c 'npm ci'"
    assert defences.code_paths == ("iva/",)
    assert defences.code_exclude == ("*_test.go",)
    assert defences.banned_patterns == (r"//\s*nolint",)
    assert defences.forbidden_paths == (".claude",)


def test_the_profiles_driver_hints_are_the_ones_the_driver_gets(tmp_path: Path) -> None:
    defences = resolve_defences(load_config(_write(tmp_path, profile="python-uv@0.5")))

    assert defences.driver_hints.startswith("Usa pytest-bdd.")


# S27: protecting one more path no longer copies the profile's whole `paths`.


def test_protected_paths_a_project_writes_join_the_profiles(tmp_path: Path) -> None:
    config = load_config(
        _write(
            tmp_path,
            profile="python-uv@0.5",
            paths={"protected": ["tests/architecture/", "lictor.json"]},
        )
    )

    assert config.paths.writable == ["src/", "tests/unit/"]
    assert config.paths.driver == ["tests/acceptance/"]
    assert config.paths.protected == [
        "features/",
        "tests/acceptance/",
        "lictor.json",
        "pyproject.toml",
        "uv.lock",
        "tests/architecture/",
    ]


def test_a_full_copy_of_the_profiles_paths_resolves_the_same(tmp_path: Path) -> None:
    profile = load_config(_write(tmp_path / "perfil", profile="python-uv@0.5")).paths
    written = {
        "writable": ["src/", "tests/unit/"],
        "driver": ["tests/acceptance/"],
        "protected": ["features/", "tests/acceptance/", "lictor.json", "pyproject.toml", "uv.lock"],
    }

    config = load_config(_write(tmp_path / "copia", profile="python-uv@0.5", paths=written))

    assert config.paths == profile


# ADR-0024: the paths a generator writes, and the generators the agent may run.


def test_generated_paths_and_their_generators_are_the_projects(tmp_path: Path) -> None:
    generator = "uv run python manage.py makemigrations"
    config = load_config(
        _write(
            tmp_path,
            profile="python-uv@0.5",
            paths={"generated": ["src/*/migrations"]},
            generators=[generator],
        )
    )

    assert config.paths.generated == ["src/*/migrations"]
    assert config.paths.writable == ["src/", "tests/unit/"]
    assert config.generators == [generator]
    assert config.agent_tools[-1] == f"Bash({generator}:*)"
    assert load_config(_write(tmp_path / "sin", profile="python-uv@0.5")).paths.generated == []


def test_a_generated_path_outside_the_writable_ones_is_refused(tmp_path: Path) -> None:
    refused = _refused(
        _write(tmp_path, profile="python-uv@0.5", paths={"generated": ["migraciones/*"]})
    )

    assert "paths.generated incluye 'migraciones/*'" in refused


@pytest.mark.parametrize("generator", ["", " python manage.py makemigrations"])
def test_a_generator_that_would_grant_any_command_is_refused(
    tmp_path: Path, generator: str
) -> None:
    refused = _refused(_write(tmp_path, profile="python-uv@0.5", generators=[generator]))

    assert "generators" in refused


def test_writable_and_driver_a_project_writes_replace_the_profiles(tmp_path: Path) -> None:
    config = load_config(
        _write(
            tmp_path, profile="python-uv@0.5", paths={"writable": ["src/", "tests/unit/", "lib/"]}
        )
    )

    assert config.paths.writable == ["src/", "tests/unit/", "lib/"]
    assert config.paths.driver == ["tests/acceptance/"]


def test_a_path_the_profile_protects_cant_be_made_writable(tmp_path: Path) -> None:
    written = {
        "writable": ["src/", "tests/unit/", "uv.lock"],
        "protected": ["features/", "tests/acceptance/", "lictor.json", "pyproject.toml"],
    }

    message = _refused(_write(tmp_path, profile="python-uv@0.5", paths=written))

    assert "'uv.lock' lo protege el perfil python-uv:" in message
    assert "paths.protected solo añade rutas" in message
    assert "solaparse" not in message


def test_every_profile_protects_the_configuration_once(tmp_path: Path, profiles: Path) -> None:
    """0.39.0: whoever writes `paths`, the resolved `protected` names `lictor.json`, once."""
    generic = {"paths": PATHS, "acceptance": ACCEPTANCE, "code_paths": ["iva/"]}
    named = {**PATHS, "protected": ["./lictor.json", "features/"]}

    for path, protected in (
        (_write(tmp_path / "a", profile="generic@0.2", **generic), ["features/", "go.mod"]),
        (_bare(tmp_path / "b"), ["features/", "go.mod"]),
    ):
        config = load_config(path, profiles)
        assert config.paths.protected == [*protected, "lictor.json"]
    written = load_config(_bare(tmp_path / "c", paths=named), profiles)
    assert written.paths.protected == ["./lictor.json", "features/"]
    for fields in ({}, {"paths": {"protected": ["docs/"]}}):
        config = load_config(_write(tmp_path / "d", profile="python-uv@0.5", **fields), profiles)
        assert config.paths.protected.count("lictor.json") == 1


@pytest.mark.parametrize("profile", ["generic@0.2", "python-uv@0.5"])
@pytest.mark.parametrize("key", ["writable", "driver"])
@pytest.mark.parametrize("named", ["./lictor.json", "/lictor.json"])
def test_no_profile_lets_a_path_name_the_configuration(
    tmp_path: Path, profile: str, key: str, named: str
) -> None:
    paths = {**PATHS, key: [*PATHS[key], named]}

    message = _refused(
        _write(tmp_path, profile=profile, paths=paths, acceptance=ACCEPTANCE, code_paths=["iva/"])
    )

    assert message == (
        f"paths.{key} nombra 'lictor.json': ese fichero solo lo cambia una persona, en cualquier "
        "perfil. Quítalo."
    )


def test_a_profile_cant_exempt_the_driver_from_the_configuration(
    tmp_path: Path, profiles: Path
) -> None:
    exempting = {**BARE, "driver_exempt_paths": ["lictor.json"]}
    (profiles / "bare.json").write_text(json.dumps(exempting), encoding="utf-8")
    config = load_config(_bare(tmp_path), profiles)

    with pytest.raises(ConfigError, match="ese fichero solo lo cambia una persona"):
        resolve_defences(config, profiles)


def test_without_the_profiles_paths_every_key_is_needed(tmp_path: Path, profiles: Path) -> None:
    message = _refused(_bare(tmp_path, paths={"writable": ["iva/"]}), profiles)

    assert "paths.driver" in message
    assert "paths.protected" in message


# What a profile that knows no layout leaves to the project.


def test_everything_the_profile_leaves_is_named_at_once(tmp_path: Path, profiles: Path) -> None:
    message = _refused(_write(tmp_path, profile="bare@0.1"), profiles)

    assert message.startswith("El perfil bare no sabe cómo es tu proyecto: escribe en lictor.json")
    assert message.index("`paths`") < message.index("`acceptance`") < message.index("`code_paths`")
    assert message.endswith("La skill de Lictor te ayuda: /lictor en Claude Code.")


def test_only_what_is_missing_is_named(tmp_path: Path, profiles: Path) -> None:
    message = _refused(_write(tmp_path, profile="bare@0.1", paths=PATHS), profiles)

    assert "`paths`" not in message
    assert "`acceptance` (la orden que ejecuta la aceptación y deja un JUnit en {out}) y" in message


def test_code_paths_must_still_reach_what_the_agent_writes(tmp_path: Path, profiles: Path) -> None:
    load = load_config(_bare(tmp_path, code_paths=["lib/"]), profiles)

    with pytest.raises(ConfigError, match="no incluye ninguna ruta de código"):
        resolve_defences(load, profiles)


@pytest.mark.parametrize(
    ("fields", "says"),
    [
        ({"survey": {"run": "x {in} {out}"}}, "survey"),
        ({"refactor_hints": "- Corto."}, "refactor_hints"),
        ({"acceptance": {**ACCEPTANCE, "needs_plugins": {}}}, "needs_plugins"),
        ({"oracle": {}}, "lictor.json no puede declarar oracle: solo lo declara el perfil"),
        ({"driver_exempt_paths": []}, "declarar driver_exempt_paths: solo lo declara el perfil"),
        ({"verification": {"reserved": []}}, "declarar verification.reserved: solo lo declara"),
        (
            {"status": "stable"},
            "declarar status: solo lo declara el perfil, y ningún proyecto lo escribe",
        ),
    ],
)
def test_what_only_a_profile_declares_stays_refused_without_one(
    tmp_path: Path, profiles: Path, fields: dict[str, object], says: str
) -> None:
    assert says in _refused(_bare(tmp_path, **fields), profiles)


# Detecting and initialising.


def test_a_profile_without_markers_is_never_detected(tmp_path: Path, profiles: Path) -> None:
    (profiles / "python-uv.json").unlink()

    with pytest.raises(ConfigError, match="No se pudo detectar"):
        detect_profile(tmp_path, profiles)
    assert PackagedProfiles(profiles).detected(tmp_path) is None


def test_init_without_a_profile_in_an_empty_project_doesnt_choose_one(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="No se pudo detectar"):
        ProfileConfigInitializer().generate_config(tmp_path)


def test_init_with_a_bare_profile_writes_four_keys_and_says_what_is_left(
    tmp_path: Path, profiles: Path
) -> None:
    init = ProfileConfigInitializer(profiles).generate_config(tmp_path, "bare")

    assert init.to_write == ("paths", "acceptance", "code_paths")
    assert init.status == "alpha"
    assert sorted(json.loads(init.config_json)) == ["backend", "hints", "profile", "version"]
    assert init.profile_name == "bare@0.1"


def test_impostors_without_red_kinds_are_a_mistake_of_the_profile() -> None:
    impostors = {"pattern": "panic", "replacements": [{"code": "return", "name": "cero"}]}

    with pytest.raises(ValidationError, match=r"oracle\.impostors necesita oracle\.red_kinds"):
        Profile.model_validate({**BARE, "oracle": {"impostors": impostors}})


def test_init_tells_the_person_what_a_bare_profile_leaves_to_them() -> None:
    base = InitProjectResult(Path("lictor.json"), "bare@0.1", gitignore_updated=False)
    told = describe_init(
        InitProjectResult(
            Path("lictor.json"),
            "bare@0.1",
            gitignore_updated=False,
            to_write=("paths", "acceptance", "code_paths"),
            status="alpha",
        )
    )

    assert "Perfil: bare@0.1 (alpha: puede cambiar sin aviso)" in told
    assert "escribe en lictor.json `paths`, `acceptance` y `code_paths`, y en `agent_tools`" in told
    assert "no sabe cómo es tu proyecto" not in describe_init(base)
    assert "alpha" not in describe_init(base)


def test_the_packaged_generic_profile_loads_what_a_go_project_writes(tmp_path: Path) -> None:
    config = load_config(
        _write(
            tmp_path,
            profile="generic@0.2",
            paths=PATHS,
            acceptance=ACCEPTANCE,
            code_paths=["iva/"],
            code_exclude=["*_test.go"],
        )
    )
    defences = resolve_defences(config)
    controls = controls_of_stage(domain_controls(config), ATTEMPT)

    proof = proof_level(proof_defences(defences, controls), ())

    assert proof.level == READ
    assert defences.declared_impostors
    assert defences.impostors is None
    assert len(proof.gaps) == 7
    assert defences.forbidden_paths[0] == ".gitignore"
    assert defences.refactor_hints.startswith("- Sin código repetido")
    assert "30 líneas" not in defences.refactor_hints
    assert "src/<paquete>" not in defences.refactor_hints


def test_the_first_generic_profile_is_retired_saying_what_its_stubs_now_carry(
    tmp_path: Path,
) -> None:
    with pytest.raises(ConfigError) as raised:
        load_config(_write(tmp_path, profile="generic@0.1", paths=PATHS, acceptance=ACCEPTANCE))

    assert "El perfil generic@0.1 ya no existe: usa generic@0.2, que pide que cada stub" in str(
        raised.value
    )
    assert "«lictor-impostor:»" in str(raised.value)


def test_init_with_generic_names_what_the_person_writes(tmp_path: Path) -> None:
    init = ProfileConfigInitializer().generate_config(tmp_path, "generic")

    assert init.to_write == ("paths", "acceptance", "code_paths")
    assert init.status == "alpha"
    assert json.loads(init.config_json)["hints"] == ""


def test_an_empty_list_of_the_project_takes_nothing_from_the_profile(tmp_path: Path) -> None:
    plain = resolve_defences(load_config(_write(tmp_path / "a", profile="python-uv@0.5")))
    emptied = resolve_defences(
        load_config(
            _write(
                tmp_path / "b",
                profile="python-uv@0.5",
                suppressions=[],
                banned_patterns=[],
                forbidden_paths=[],
                code_paths=[],
            )
        )
    )

    assert emptied == plain


def test_every_field_only_a_profile_declares_has_the_common_sentence(tmp_path: Path) -> None:
    for key in ("name", "detect", "hint_values", "retired_versions"):
        message = _refused(_write(tmp_path / key, profile="python-uv@0.5", **{key: []}))
        assert message == (
            f"lictor.json no puede declarar {key}: solo lo declara el perfil, y ningún proyecto "
            "lo escribe. Bórralo."
        ), key


def test_a_field_only_the_profiles_acceptance_has_is_refused_the_same_way() -> None:
    assert _PROFILE_ONLY_ACCEPTANCE == ("needs_plugins",)


def test_a_control_the_person_exempts_from_the_driver_reaches_the_domain(tmp_path: Path) -> None:
    """G3: `"driver": false` on a control of the profile, changed by its `id`, and on one added."""
    added = {"id": "largo", "level": "L1", "run": "true", "report": "exit-code", "driver": False}
    config = load_config(
        _write(
            tmp_path,
            profile="python-uv@0.5",
            controls=[{"id": "lint", "driver": False}, added],
        )
    )

    checks = {control.id: control.checks_driver for control in domain_controls(config)}

    assert checks["lint"] is False
    assert checks["largo"] is False
    assert checks["types"] is True


def test_the_skipped_cases_a_profile_control_admits_reach_the_domain(tmp_path: Path) -> None:
    """S33: `max_skipped` on the profile's `unit`, changed by its `id`."""
    config = load_config(
        _write(tmp_path, profile="python-uv@0.5", controls=[{"id": "unit", "max_skipped": 0}])
    )

    admitted = {
        control.id: control.max_skipped
        for control in domain_controls(config)
        if isinstance(control, CommandControl)
    }

    assert admitted["unit"] == 0
    assert admitted["lint"] is None


def test_a_control_whose_check_the_person_keeps_from_the_agent_reaches_the_domain(
    tmp_path: Path,
) -> None:
    """S17: `"agent": false` on a control keeps its exact rule from the agent."""
    added = {"id": "secretos", "level": "L4", "run": "gitleaks dir", "report": "exit-code"}
    config = load_config(
        _write(
            tmp_path,
            profile="python-uv@0.5",
            controls=[{"id": "lint", "agent": False}, added],
        )
    )

    grants = {
        control.id: control.grants_agent
        for control in domain_controls(config)
        if isinstance(control, CommandControl)
    }

    assert grants["lint"] is False
    assert grants["secretos"] is True


def test_the_agent_run_of_a_granted_control_loads_without_agent_tools(tmp_path: Path) -> None:
    """S19 with S17: a control the agent checks through the profile's launcher needs no rule."""
    imports = {
        "id": "imports",
        "level": "L4",
        "run": "uv run python -I -B -m lictor_with_src lint-imports",
        "report": "exit-code",
        "agent_run": "uv run python -I -B {lictor_files}/lictor_with_src.py lint-imports",
    }
    config = load_config(_write(tmp_path, profile="python-uv@0.5", controls=[imports]))

    (control,) = [c for c in domain_controls(config) if c.id == "imports"]

    assert control.agent_run == imports["agent_run"]
    with pytest.raises(ConfigError, match="agent_run"):
        load_config(
            _write(
                tmp_path / "otro",
                profile="python-uv@0.5",
                controls=[{**imports, "agent": False}],
            )
        )


def test_executes_is_refused_where_no_survey_would_read_it(tmp_path: Path) -> None:
    """0.38.2: `executes` completes the profile's survey; generic has none, so it does nothing."""
    control = {"id": "unit", "level": "L2", "run": "go test ./...", "report": "exit-code"}
    path = _write(
        tmp_path,
        profile="generic@0.2",
        paths=PATHS,
        acceptance=ACCEPTANCE,
        code_paths=["iva/"],
        controls=[{**control, "executes": ["iva"]}],
    )

    with pytest.raises(ConfigError, match=r"executes en 'unit' no serviría: el perfil generic"):
        load_config(path)
