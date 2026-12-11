"""`hints` and `scoped_hints` in `lictor.json` (0.34.0): what loads, what is refused, the cap and
the fingerprint."""

import json
from pathlib import Path

import pytest

from lictor.adapters.config.loader import config_fingerprint, load_config, resolve_defences
from lictor.adapters.config.models import domain_scoped_hints
from lictor.domain.errors import ConfigError
from lictor.domain.hints import MAX_HINTS_CHARS, ScopedHint


def _project(root: Path, extra: dict[str, object] | None = None) -> Path:
    payload = {"version": "0.1", "profile": "python-uv@0.4", "hints": "H", **(extra or {})}
    (root / "lictor.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return root


def test_without_scoped_hints_there_are_none(tmp_path: Path) -> None:
    assert load_config(_project(tmp_path)).scoped_hints == []


def test_scoped_hints_load_in_order_and_without_roles_reach_every_role(tmp_path: Path) -> None:
    entries = [
        {"paths": ["features/fase2", "features/fase7"], "text": "Fases 2 y 7."},
        {"paths": ["features/fase2"], "text": "Notas.", "roles": ["driver"]},
    ]

    config = load_config(_project(tmp_path, {"scoped_hints": entries}))

    assert domain_scoped_hints(config) == (
        ScopedHint(("features/fase2", "features/fase7"), "Fases 2 y 7."),
        ScopedHint(("features/fase2",), "Notas.", ("driver",)),
    )


@pytest.mark.parametrize(
    ("entry", "said"),
    [
        ({"paths": ["src/fase2"], "text": "x"}, "no está en features/"),
        ({"paths": ["features/../src"], "text": "x"}, "no está en features/"),
        ({"paths": ["features/*.feature"], "text": "x"}, "comodín"),
        ({"paths": [], "text": "x"}, "scoped_hints"),
        ({"paths": ["features/a"], "text": "  "}, "scoped_hints"),
        ({"paths": ["features/a"], "text": "x", "roles": ["revisor"]}, "revisor"),
        ({"paths": ["features/a"], "text": "x", "roles": []}, "scoped_hints"),
        ({"paths": ["features/a"], "text": "x", "glob": True}, "glob"),
    ],
)
def test_an_entry_that_scopes_nothing_or_no_role_is_refused_at_load(
    tmp_path: Path, entry: dict[str, object], said: str
) -> None:
    with pytest.raises(ConfigError, match=said):
        load_config(_project(tmp_path, {"scoped_hints": [entry]}))


def test_the_common_hints_over_the_cap_are_refused_with_how_to_split(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=f"hints tiene {MAX_HINTS_CHARS + 1} caracteres"):
        load_config(_project(tmp_path, {"hints": "x" * (MAX_HINTS_CHARS + 1)}))
    fits = "x" * MAX_HINTS_CHARS
    assert load_config(_project(tmp_path, {"hints": fits})).hints == fits


def test_an_entry_over_the_cap_is_refused(tmp_path: Path) -> None:
    long_entry = {"paths": ["features/a"], "text": "x" * (MAX_HINTS_CHARS + 1)}
    with pytest.raises(ConfigError, match="Un texto de scoped_hints tiene 10001 caracteres"):
        load_config(_project(tmp_path, {"scoped_hints": [long_entry]}))
    fits = {"paths": ["features/a"], "text": "x" * MAX_HINTS_CHARS}
    assert load_config(_project(tmp_path, {"scoped_hints": [fits]})).scoped_hints


def test_scoped_hints_enter_the_fingerprint(tmp_path: Path) -> None:
    def fingerprint(entries: list[dict[str, object]]) -> str:
        config = load_config(_project(tmp_path, {"scoped_hints": entries}))
        return config_fingerprint(config, resolve_defences(config))

    base = fingerprint([{"paths": ["features/a"], "text": "x"}])
    assert fingerprint([]) != base
    assert fingerprint([{"paths": ["features/a"], "text": "y"}]) != base
    assert fingerprint([{"paths": ["features/a"], "text": "x", "roles": ["driver"]}]) != base
