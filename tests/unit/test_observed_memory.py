"""What was observed of a commit is kept by all it depends on, and never a verdict (ADR-0030)."""

import hashlib
import json
from dataclasses import fields, replace
from pathlib import Path

import pytest

from lictor.application.entry_check import Observation, joined
from lictor.application.observed_memory import ObservedMemory, Stored
from lictor.domain.entry_points import Entered, EntryFacts
from lictor.domain.observed_memory import ObservedKey, memory_key, worth_keeping

KEY = ObservedKey(
    head="abc",
    entries=(("cli", "app:run"),),
    driver_roots=("tests/acceptance",),
    base_roots=("tests/base",),
    writable=("src/",),
    command="suite «ñ»",
    lictor_version="0.39.0",
    profile="python-uv",
    profile_version="0.4",
)
SEEN = Observation(
    {"A": EntryFacts((Entered(-1, "", "cli"), Entered(0, "when", "cli")), 2)}, {"cli": "envuelta"}
)
WHEN = "2026-12-24T10:02:00Z"


def test_the_key_is_the_hash_of_its_canonical_json() -> None:
    text = (
        '{"base_roots":["tests/base"],"command":"suite «ñ»","driver_roots":["tests/acceptance"],'
        '"entries":[["cli","app:run"]],"head":"abc","lictor_version":"0.39.0",'
        '"profile":"python-uv","profile_version":"0.4","writable":["src/"]}'
    )

    assert memory_key(KEY) == hashlib.sha256(text.encode("utf-8")).hexdigest()


@pytest.mark.parametrize("name", [field.name for field in fields(ObservedKey)])
def test_the_key_changes_with_anything_it_depends_on(name: str) -> None:
    other = (("x",),) if isinstance(getattr(KEY, name), tuple) else "x"

    assert memory_key(replace(KEY, **{name: other})) != memory_key(KEY)


def test_only_what_told_something_of_every_test_is_worth_keeping() -> None:
    facts = {"A": EntryFacts((), 0), "B": EntryFacts((), 0)}

    assert worth_keeping(facts, ["A", "B"])
    assert worth_keeping(facts, ["A"])
    assert not worth_keeping(facts, ["A", "C"])
    assert not worth_keeping(facts, [])


def test_what_is_kept_is_read_back_whole_and_holds_no_verdict(tmp_path: Path) -> None:
    memory = ObservedMemory(tmp_path / "observed")

    assert memory.read("k") is None
    memory.write("k", SEEN, WHEN)

    assert memory.read("k") == Stored(SEEN, WHEN)
    kept = json.loads((tmp_path / "observed" / "k.json").read_text(encoding="utf-8"))
    assert kept == {
        "key": "k",
        "observed_at": WHEN,
        "tests": {"A": {"entered": [[-1, "", "cli"], [0, "when", "cli"]], "last_step": 2}},
        "states": {"cli": "envuelta"},
    }
    assert [path.name for path in (tmp_path / "observed").iterdir()] == ["k.json"]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "[]",
        "{}",
        '{"key":"otra","observed_at":"x","tests":{},"states":{}}',
        '{"key":"k","observed_at":"x","tests":{"A":{"entered":1,"last_step":0}},"states":{}}',
        '{"key":"k","observed_at":"x","tests":{"A":{"entered":[[1]],"last_step":0}},"states":{}}',
        '{"key":"k","observed_at":"x","tests":[],"states":{}}',
    ],
)
def test_what_can_t_be_read_is_as_if_it_weren_t_there(tmp_path: Path, text: str) -> None:
    (tmp_path / "k.json").write_text(text, encoding="utf-8")

    assert ObservedMemory(tmp_path).read("k") is None


def test_a_write_that_fails_leaves_what_there_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    memory = ObservedMemory(tmp_path)
    memory.write("k", SEEN, WHEN)

    def refuse(*_: object, **__: object) -> None:
        raise OSError("disco lleno")

    monkeypatch.setattr(json, "dump", refuse)
    with pytest.raises(OSError, match="disco lleno"):
        memory.write("k", Observation(), "después")

    assert memory.read("k") == Stored(SEEN, WHEN)
    assert [path.name for path in tmp_path.iterdir()] == ["k.json"]


def test_two_observations_together_keep_the_best_state_of_each_point() -> None:
    other = Observation({"B": EntryFacts((), 0)}, {"cli": "sin_cargar", "api": "fija"})

    together = joined(SEEN, other)

    assert set(together.facts) == {"A", "B"}
    assert together.states == {"cli": "envuelta", "api": "fija"}
    assert joined(other, SEEN).states == together.states
