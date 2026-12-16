"""A project without a workspace resolves what `python-uv@0.3` resolved (ADR-0027, point 11).

`tests/fixtures/python_uv_0_3_resolved.json` was captured with 0.34.0, before the profile
learned its code roots. What may differ is listed in `_ALLOWED`, each with its point of the ADR
or the version that changed it.
"""

import json
from pathlib import Path

from lictor.adapters.agents.claude_cli import HARNESS_ROOTS
from lictor.adapters.config.loader import (
    fingerprint_payload,
    init_config_file,
    load_config,
    resolve_defences,
)

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "python_uv_0_3_resolved.json"
PYPROJECT = """\
[project]
name = "demo"
version = "0.1.0"
requires-python = ">=3.12"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
"""


def resolved_without_workspace(root: Path) -> dict[str, object]:
    """The resolved configuration and defences of a fresh project of `python-uv`, as JSON.

    The profile's files count by name only: their content is the profile's code, not its
    configuration.
    """
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (root / "src" / "demo").mkdir(parents=True)
    (root / "src" / "demo" / "__init__.py").write_text("", encoding="utf-8")
    init_config_file(root, profile_name="python-uv")
    config = load_config(root)
    payload = fingerprint_payload(config, resolve_defences(config))
    defences = payload["defences"]
    assert isinstance(defences, dict)
    defences["verification"]["files"] = sorted(defences["verification"]["files"])
    return json.loads(json.dumps(payload, sort_keys=True))


def _drop(payload: dict[str, object], dotted: str) -> None:
    *parents, last = dotted.split(".")
    node: object = payload
    for part in parents:
        assert isinstance(node, dict)
        node = node[part]
    assert isinstance(node, dict)
    node.pop(last, None)


# What ADR-0027 lets change for a project without a workspace, and what isn't the profile's.
_ALLOWED = (
    "config.backend",  # Lictor's default model, not the profile's
    "config.profile",  # point 11: python-uv@0.5
    "config.sources",  # point 1: the resolved roots
    "config.refactor.consolidation",  # 0.36.0: the consolidation at the end of the run
    "config.conventions",  # 0.37.0: the project's rules are its harness's, not lictor.json's
    "defences.driver_hints",  # point 7: reworded around the roots
    "defences.verification.prepare",  # point 5: one command for both shapes
    "defences.verification.env.LICTOR_SOURCES",  # point 3: the roots, for the modules
    "defences.verification.env.LICTOR_DRIVER",  # 0.36.0: the driver's tests, told by path
    "defences.verification.env.PYC_INVALIDATION_MODE",  # 0.36.0: prepare's bytecode, by hash
)


def _without_structure(payload: dict[str, object]) -> None:
    """What `python-uv@0.5` adds after the fixture: the `structure` control (0.36.0)."""
    config = payload["config"]
    defences = payload["defences"]
    assert isinstance(config, dict)
    assert isinstance(defences, dict)
    config["controls"] = [c for c in config["controls"] if c["id"] != "structure"]
    config["agent_tools"] = [t for t in config["agent_tools"] if "lictor_structure" not in t]
    verification = defences["verification"]
    verification["files"] = [f for f in verification["files"] if f != "lictor_structure.py"]


def _without_harness_roots(payload: dict[str, object]) -> None:
    """What 0.37.0 moved from the profile to the agent's backend: the harness roots (P3)."""
    defences = payload["defences"]
    assert isinstance(defences, dict)
    defences["forbidden_paths"] = [p for p in defences["forbidden_paths"] if p not in HARNESS_ROOTS]


def _without_services(payload: dict[str, object]) -> None:
    """What 0.38.1 adds, empty without a service: `services` and each command's `needs`."""
    config = payload["config"]
    defences = payload["defences"]
    assert isinstance(config, dict)
    assert isinstance(defences, dict)
    assert config.pop("services") == []
    assert config["acceptance"].pop("needs") == []
    for control in config["controls"]:
        assert control.pop("needs", []) == []
    assert defences["verification"].pop("services") == {"declared": [], "host": None}


def test_a_project_without_a_workspace_resolves_what_0_3_did(tmp_path: Path) -> None:
    now = resolved_without_workspace(tmp_path / "demo")
    _without_structure(now)
    _without_services(now)
    before = json.loads(FIXTURE.read_text(encoding="utf-8"))
    _without_harness_roots(before)
    for dotted in _ALLOWED:
        _drop(now, dotted)
        _drop(before, dotted)
    # 0.36.0 adds `suite`, which only `lictor check` runs: not about code roots.
    config = now["config"]
    assert isinstance(config, dict)
    config["controls"] = [c for c in config["controls"] if c["id"] != "suite"]

    assert now == before
