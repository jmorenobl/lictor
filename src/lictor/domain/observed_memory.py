"""What an observation of the entry points on HEAD depends on, and when it is kept (0.39.0).

What the tests of a commit entered by is a fact of that commit: `doctor` followed by a new run
pays for it once. The key holds everything the observation depends on, and no verdict is ever
kept: who names what is judged again each time (ADR-0030).
"""

import hashlib
import json
from collections.abc import Collection, Mapping
from dataclasses import asdict, dataclass

from lictor.domain.entry_points import EntryFacts


@dataclass(frozen=True)
class ObservedKey:
    """Everything an observation depends on: the commit, the calls it watches, whose frames count
    as the driver's, the base's and the project's, the command, and who watched."""

    head: str
    entries: tuple[tuple[str, str], ...]  # each point's id and the call that enters it
    driver_roots: tuple[str, ...]
    base_roots: tuple[str, ...]
    writable: tuple[str, ...]
    command: str
    lictor_version: str
    profile: str
    profile_version: str


def memory_key(key: ObservedKey) -> str:
    """The name an observation is kept by: the hash of its key's canonical JSON."""
    text = json.dumps(asdict(key), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def worth_keeping(facts: Mapping[str, EntryFacts], selected: Collection[str]) -> bool:
    """Whether an observation told something of every test it was asked for."""
    return bool(selected) and set(selected) <= set(facts)
