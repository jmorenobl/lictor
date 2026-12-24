"""`services` and `needs` in `lictor.json` (0.38.1): what loads, what is refused at load, and the
fingerprint."""

import json
import shutil
from pathlib import Path

import pytest

from lictor.adapters.config.loader import (
    DEFAULT_PROFILES_DIR,
    config_fingerprint,
    list_profiles,
    load_config,
    resolve_defences,
)
from lictor.adapters.config.models import domain_controls, domain_services
from lictor.domain.controls import CommandControl
from lictor.domain.errors import ConfigError
from lictor.domain.services import ExternalService, Service

API = {
    "id": "api",
    "start": "python scripts/api.py --port {port.http}",
    "ready": "python scripts/ready.py {port.http}",
    "reset": "python scripts/reset.py {port.http}",
    "ports": ["http"],
}
ACCEPTANCE = {"run": "uv run pytest tests/bdd --junitxml {out}", "needs": ["api"]}


def _project(root: Path, **fields: object) -> Path:
    payload = {"version": "0.1", "profile": "python-uv@0.6", **fields}
    (root / "lictor.json").write_text(json.dumps(payload), encoding="utf-8")
    return root


def test_without_services_nothing_needs_anything(tmp_path: Path) -> None:
    config = load_config(_project(tmp_path))

    assert config.services == []
    assert config.acceptance.needs == []
    assert all(
        not control.needs
        for control in domain_controls(config)
        if isinstance(control, CommandControl)
    )


def test_a_service_and_what_needs_it_load(tmp_path: Path) -> None:
    db = {"id": "db", "level": "L2", "report": "exit-code", "run": "sh db.sh", "needs": ["api"]}

    config = load_config(_project(tmp_path, services=[API], acceptance=ACCEPTANCE, controls=[db]))

    assert domain_services(config) == (
        Service(
            "api",
            "python scripts/api.py --port {port.http}",
            "python scripts/ready.py {port.http}",
            reset="python scripts/reset.py {port.http}",
            ports=("http",),
        ),
    )
    assert config.acceptance.needs == ["api"]
    (control,) = [c for c in domain_controls(config) if c.id == "db"]
    assert isinstance(control, CommandControl)
    assert control.needs == ("api",)


def test_the_acceptance_needs_are_written_alone_and_the_rest_stays_the_profiles(
    tmp_path: Path,
) -> None:
    """`needs` is inherited field by field like the rest of `acceptance` (0.38.0): writing it
    copies no `run`, and writing another field leaves the `needs` as they were."""
    profile = load_config(_project(tmp_path)).acceptance

    alone = load_config(_project(tmp_path, services=[API], acceptance={"needs": ["api"]}))

    assert alone.acceptance == profile.model_copy(update={"needs": ["api"]})
    assert alone.acceptance.run == profile.run


def test_a_control_of_the_profile_gets_its_needs_from_lictor_json(tmp_path: Path) -> None:
    config = load_config(
        _project(tmp_path, services=[API], controls=[{"id": "unit", "needs": ["api"]}])
    )

    (unit,) = [c for c in domain_controls(config) if c.id == "unit"]
    assert isinstance(unit, CommandControl)
    assert unit.needs == ("api",)


@pytest.mark.parametrize(
    ("fields", "said"),
    [
        pytest.param(
            {"acceptance": ACCEPTANCE},
            "'acceptance' necesita 'api', que services no",
            id="needs sin servicio",
        ),
        pytest.param({"services": [API, API]}, "'api' está dos veces en services", id="id doble"),
        pytest.param(
            {"services": [{**API, "stateless": True}]},
            "reset y stateless se excluyen",
            id="reset y stateless",
        ),
        pytest.param(
            {"services": [{**API, "detached": True}]},
            "es detached: sin stop",
            id="detached sin stop",
        ),
        pytest.param(
            {"services": [{**API, "ports": []}]},
            r"usa \{port.http\} en start",
            id="puerto sin declarar",
        ),
        pytest.param({"services": [{**API, "id": "Api"}]}, "id", id="id con mayúscula"),
        pytest.param(
            {"services": [{**API, "ready_timeout_s": 0}]}, "ready_timeout_s", id="cota nula"
        ),
        pytest.param(
            {
                "services": [API],
                "controls": [{"id": "unit", "run": "pytest {port.http} --junitxml {out}"}],
            },
            r"escribe un \{port.x\}",
            id="puerto en el texto de un control",
        ),
        pytest.param(
            {"services": [API], "controls": [{"id": "unit", "needs": ["api"], "agent_fix": "x"}]},
            "agent_fix",
            id="agent_fix con needs",
        ),
        pytest.param(
            {"services": [API], "controls": [{"id": "coverage", "needs": ["api"]}]},
            "needs",
            id="needs en un lector",
        ),
    ],
)
def test_what_a_declaration_cannot_say_stops_at_load(
    tmp_path: Path, fields: dict[str, object], said: str
) -> None:
    with pytest.raises(ConfigError, match=said):
        load_config(_project(tmp_path, **fields))


def test_a_new_reader_that_needs_a_service_is_told_where_needs_goes(tmp_path: Path) -> None:
    reader = {
        "id": "cov",
        "level": "L2",
        "report": "coverage",
        "reads": "unit",
        "adds": "--cov-report xml:{out}",
        "needs": ["api"],
    }
    with pytest.raises(ConfigError, match="needs es de una ejecución"):
        load_config(_project(tmp_path, services=[API], controls=[reader]))


def test_a_project_cannot_redeclare_a_service_of_its_profile(tmp_path: Path) -> None:
    profiles = tmp_path / "profiles"
    shutil.copytree(DEFAULT_PROFILES_DIR, profiles, ignore=shutil.ignore_patterns("__pycache__"))
    path = profiles / "python-uv.json"
    profile = json.loads(path.read_text(encoding="utf-8"))
    profile["services"] = [API]
    path.write_text(json.dumps(profile), encoding="utf-8")
    project = tmp_path / "project"
    project.mkdir()

    inherited = load_config(_project(project, acceptance=ACCEPTANCE), profiles)
    assert [s.id for s in inherited.services] == ["api"]
    added = {**API, "id": "cache"}
    both = load_config(_project(project, services=[added]), profiles)
    assert [s.id for s in both.services] == ["api", "cache"]
    with pytest.raises(ConfigError, match="'api' ya lo declara el perfil python-uv"):
        load_config(_project(project, services=[API]), profiles)


def test_no_packaged_profile_declares_a_service() -> None:
    assert all(profile.services == [] for profile in list_profiles())


def test_services_and_needs_enter_the_fingerprint(tmp_path: Path) -> None:
    def fingerprint(**fields: object) -> str:
        config = load_config(_project(tmp_path, **fields))
        return config_fingerprint(config, resolve_defences(config))

    base = fingerprint(services=[API])
    assert fingerprint(services=[{**API, "reset": "python scripts/other.py"}]) != base
    assert fingerprint(services=[API], acceptance=ACCEPTANCE) != base
    assert fingerprint(services=[API], controls=[{"id": "unit", "needs": ["api"]}]) != base


# --- 0.39.0 (ADR-0031): `external` ----------------------------------------------------------
OUTSIDE: dict[str, object] = {"id": "app", "external": True, "ready": "sh lista.sh"}
HEARD = {"inherit": ["APP_URL"]}


def test_a_service_from_outside_loads_with_its_variables(tmp_path: Path) -> None:
    config = load_config(
        _project(
            tmp_path,
            services=[{**OUTSIDE, "env": ["APP_URL"]}, API],
            verification=HEARD,
            acceptance={"needs": ["app"]},
        )
    )

    app, api = domain_services(config)
    assert app == ExternalService("app", "sh lista.sh", ("APP_URL",), 10)
    assert isinstance(api, Service)
    assert api.ready_timeout_s == 60


def test_the_time_a_service_from_outside_gets_can_be_written(tmp_path: Path) -> None:
    config = load_config(_project(tmp_path, services=[{**OUTSIDE, "ready_timeout_s": 45}]))

    assert domain_services(config) == (ExternalService("app", "sh lista.sh", (), 45),)


@pytest.mark.parametrize(
    ("service", "said"),
    [
        ({**OUTSIDE, "start": "x"}, "`start` no correría nunca"),
        ({**OUTSIDE, "stop": "x"}, "`stop` no tiene a quién parar"),
        ({**OUTSIDE, "reset": "x"}, "`reset` no tiene qué dejar"),
        ({**OUTSIDE, "stateless": True}, "`stateless` no cambia nada"),
        ({**OUTSIDE, "detached": True}, "`detached` no dice nada sin `start`"),
        ({**OUTSIDE, "ports": ["http"]}, "di en `env` con qué variables"),
        ({**OUTSIDE, "stop_timeout_s": 5}, "no acota ninguna parada"),
        ({**OUTSIDE, "reset_timeout_s": 5}, "no acota ninguna limpieza"),
        ({"id": "app", "ready": "x"}, "le falta `start`.*declara `external: true`"),
        ({**API, "env": ["APP_URL"]}, "`env` de 'api' solo vale con `external`"),
        ({**OUTSIDE, "env": ["OTRA"]}, "la variable OTRA, que no está en `verification.inherit`"),
        ({"id": "app", "external": True}, "ready"),
    ],
)
def test_what_a_service_from_outside_cannot_say_stops_at_load(
    tmp_path: Path, service: dict[str, object], said: str
) -> None:
    with pytest.raises(ConfigError, match=said):
        load_config(_project(tmp_path, services=[service], verification=HEARD))


def test_the_runs_at_once_may_share_a_service_from_outside(tmp_path: Path) -> None:
    acceptance = {"needs": ["app"], "parallel": 2}

    config = load_config(_project(tmp_path, services=[OUTSIDE], acceptance=acceptance))

    assert config.acceptance.parallel == 2
