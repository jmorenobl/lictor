"""`acceptance.parallel` in `lictor.json` (0.38.2): the person's alone, out of the fingerprint,
and refused with a service whose port two runs would share."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from lictor.adapters.config.loader import (
    config_fingerprint,
    load_config,
    load_profile,
    resolve_defences,
)
from lictor.adapters.config.models import Profile
from lictor.domain.errors import ConfigError

RUN = "uv run pytest tests/acceptance -q --junitxml {out}"
PORTLESS = {"id": "cache", "start": "cache-server", "ready": "cache-ready"}
WITH_PORTS = {
    "id": "api",
    "start": "api --port {port.http}",
    "ready": "api-ready {port.http}",
    "ports": ["http"],
}


def _project(root: Path, **fields: object) -> Path:
    payload = {"version": "0.1", "profile": "python-uv@0.5", **fields}
    (root / "lictor.json").write_text(json.dumps(payload), encoding="utf-8")
    return root


def _fingerprint(root: Path, profiles: Path | None = None) -> str:
    config = load_config(root, profiles)
    return config_fingerprint(config, resolve_defences(config, profiles))


def test_parallel_is_one_unless_the_person_writes_it(tmp_path: Path) -> None:
    assert load_config(_project(tmp_path)).acceptance.parallel == 1

    written = load_config(_project(tmp_path, acceptance={"parallel": 4})).acceptance

    assert written.parallel == 4


def test_writing_only_parallel_inherits_the_rest_of_the_acceptance(tmp_path: Path) -> None:
    inherited = load_config(_project(tmp_path)).acceptance

    written = load_config(_project(tmp_path, acceptance={"parallel": 4})).acceptance

    assert written.model_copy(update={"parallel": 1}) == inherited


@pytest.mark.parametrize("parallel", [0, 17, -1])
def test_parallel_is_between_one_and_sixteen(tmp_path: Path, parallel: int) -> None:
    with pytest.raises(ConfigError, match="parallel"):
        load_config(_project(tmp_path, acceptance={"parallel": parallel}))


def test_a_profile_cannot_declare_parallel() -> None:
    """What the runs share is a fact of the project's tests: no profile knows it."""
    data = load_profile("python-uv").model_dump(mode="json")
    assert "parallel" not in data["acceptance"]
    data["acceptance"]["parallel"] = 2

    with pytest.raises(ValidationError, match=r"Un perfil no puede declarar acceptance\.parallel"):
        Profile.model_validate(data)


def test_fingerprint_ignores_parallel(tmp_path: Path) -> None:
    """If the person's word is true it changes no proof; going back to 1 lets a run resume."""
    before = _fingerprint(_project(tmp_path, acceptance={"run": RUN}))

    assert _fingerprint(_project(tmp_path, acceptance={"run": RUN, "parallel": 8})) == before


def test_a_service_without_ports_the_acceptance_needs_refuses_parallel(tmp_path: Path) -> None:
    acceptance = {"run": RUN, "needs": ["cache"], "parallel": 2}

    with pytest.raises(ConfigError, match="usarían el mismo puerto"):
        load_config(_project(tmp_path, services=[PORTLESS], acceptance=acceptance))


@pytest.mark.parametrize(
    "acceptance",
    [
        pytest.param({"run": RUN, "needs": ["cache"]}, id="serial"),
        pytest.param({"run": RUN, "needs": ["api"], "parallel": 4}, id="with-ports"),
        pytest.param({"run": RUN, "parallel": 4}, id="without-needs"),
    ],
)
def test_parallel_loads_where_no_port_is_shared(
    tmp_path: Path, acceptance: dict[str, object]
) -> None:
    config = load_config(_project(tmp_path, services=[PORTLESS, WITH_PORTS], acceptance=acceptance))

    assert config.acceptance.parallel == acceptance.get("parallel", 1)


def test_the_rule_reads_the_resolved_acceptance(tmp_path: Path) -> None:
    """P4: checked once the acceptance is resolved, its `run` inherited from the profile. A
    profile declares no service, so its `needs` can't name one: the person's are what count."""
    root = _project(tmp_path, services=[PORTLESS], acceptance={"needs": ["cache"], "parallel": 3})

    with pytest.raises(ConfigError, match="necesita cache, sin `ports`"):
        load_config(root)
