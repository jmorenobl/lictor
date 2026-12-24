"""`assertion.unattended` (0.38.2, ADR-0025): only the person allows an assertion without a
terminal, and only a commit's `lictor.json` counts.

One model reads the tree's at load and a commit's (`unattended_in`): a value that isn't a JSON
`true` neither loads nor allows. No profile can declare it. It stays out of the fingerprint.
"""

import json
from pathlib import Path

import pytest

from lictor.adapters.config.loader import (
    DEFAULT_PROFILES_DIR,
    config_fingerprint,
    fingerprint_payload,
    load_config,
    resolve_defences,
    unattended_in,
)
from lictor.adapters.config.models import Profile, assertion_message
from lictor.domain.errors import ConfigError, ExitCode

PROFILE = "python-uv@0.5"


def _project(root: Path, **fields: object) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / "lictor.json"
    path.write_text(json.dumps({"profile": PROFILE, **fields}), encoding="utf-8")
    return path


def test_the_key_is_false_unless_the_person_writes_it(tmp_path: Path) -> None:
    assert load_config(_project(tmp_path / "a")).assertion.unattended is False
    written = load_config(_project(tmp_path / "b", assertion={"unattended": True}))
    assert written.assertion.unattended is True


@pytest.mark.parametrize(
    "assertion",
    [
        "yes",
        1,
        "true",
        None,
        {"unattended": "yes"},
        {"unattended": 1},
        {"unattended": "true"},
        {"unattended": None},
        {"unattended": True, "otra": 1},
        ["unattended"],
    ],
)
def test_only_a_json_true_loads(tmp_path: Path, assertion: object) -> None:
    """O5: pydantic's lax mode would read `1` or `"yes"` as true; the model is strict."""
    with pytest.raises(ConfigError) as raised:
        load_config(_project(tmp_path, assertion=assertion))
    assert raised.value.exit_code == int(ExitCode.PRECONDITION)


@pytest.mark.parametrize(
    ("text", "allows"),
    [
        ('{"profile": "x", "assertion": {"unattended": true}}', True),
        ('{"assertion": {"unattended": true}, "otra": [1, 2]}', True),
        ('{"assertion": {"unattended": false}}', False),
        ('{"assertion": {}}', False),
        ('{"profile": "x"}', False),
        ('{"assertion": {"unattended": "yes"}}', False),
        ('{"assertion": {"unattended": 1}}', False),
        ('{"assertion": {"unattended": "true"}}', False),
        ('{"assertion": {"unattended": null}}', False),
        ('{"assertion": {"unattended": true, "otra": 1}}', False),
        ('{"assertion": true}', False),
        ('{"assertion": ["unattended"]}', False),
        ('{"assertion": null}', False),
        ('[{"assertion": {"unattended": true}}]', False),
        ('{"assertion": {"unattended": true}', False),
        ("", False),
    ],
)
def test_a_commits_lictor_json_allows_only_with_a_valid_true(text: str, allows: bool) -> None:
    """Mutants 9 and 11: anything but a valid `true` allows nothing; it fails closed."""
    assert unattended_in(text) is allows


def test_no_profile_can_declare_it() -> None:
    """Mutant 5: only the person allows an assertion without a terminal."""
    raw = json.loads((DEFAULT_PROFILES_DIR / "python-uv.json").read_text("utf-8"))
    raw["assertion"] = {"unattended": True}

    with pytest.raises(ValueError, match="Un perfil no puede declarar assertion") as raised:
        Profile.model_validate(raw)
    assert assertion_message() in str(raised.value)


def test_every_packaged_profile_leaves_it_false(tmp_path: Path) -> None:
    """Nothing of the merge with the profile gives `true` to a project that didn't write it."""
    for profile in sorted(DEFAULT_PROFILES_DIR.glob("*.json")):
        assert "assertion" not in json.loads(profile.read_text("utf-8")), profile.name


def _fingerprint(path: Path) -> str:
    config = load_config(path)
    return config_fingerprint(config, resolve_defences(config))


def test_the_key_stays_out_of_the_fingerprint(tmp_path: Path) -> None:
    """Mutant 13: it is never read from the tree a resume compares, and inside it would change
    every project's fingerprint."""
    without = _project(tmp_path / "a")
    allowing = _project(tmp_path / "b", assertion={"unattended": True})

    assert _fingerprint(without) == _fingerprint(allowing)
    config = load_config(without)
    project = fingerprint_payload(config, resolve_defences(config))["config"]
    assert isinstance(project, dict)
    assert "assertion" not in project
