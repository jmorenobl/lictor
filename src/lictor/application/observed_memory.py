"""The observations of the entry points on HEAD, kept in the checkout by what they depend on.

They live in `.lictor/observed/<key>.json`, which no agent writes; only `CheckPreconditions`, for
`doctor` or for a new run, reads and writes them. What can't be read is as if it weren't there.
"""

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from lictor.application.entry_check import Observation
from lictor.domain.entry_points import Entered, EntryFacts

OBSERVED_DIR = "observed"


@dataclass(frozen=True)
class Stored:
    """An observation kept, and when it was made."""

    observation: Observation
    observed_at: str


class ObservedMemory:
    """Read and write the observations of a checkout."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def read(self, key: str) -> Stored | None:
        try:
            kept = json.loads((self.root / f"{key}.json").read_text(encoding="utf-8"))
            if kept["key"] != key:
                return None
            facts = {str(name): _facts(seen) for name, seen in kept["tests"].items()}
            states = {str(entry): str(state) for entry, state in kept["states"].items()}
            return Stored(Observation(facts, states), str(kept["observed_at"]))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def write(self, key: str, observation: Observation, when: str) -> None:
        """Keep it whole or not at all: another `doctor` may be reading."""
        kept = {
            "key": key,
            "observed_at": when,
            "tests": {
                name: {
                    "entered": [[e.index, e.kind, e.entry] for e in seen.entered],
                    "last_step": seen.last_step,
                }
                for name, seen in observation.facts.items()
            },
            "states": dict(observation.states),
        }
        self.root.mkdir(parents=True, exist_ok=True)
        handle, written = tempfile.mkstemp(dir=self.root, prefix=f"{key}.", suffix=".tmp")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(kept, out, ensure_ascii=False)
            Path(written).replace(self.root / f"{key}.json")
        except BaseException:
            Path(written).unlink(missing_ok=True)
            raise


def _facts(seen: dict[str, object]) -> EntryFacts:
    entered, last = seen["entered"], seen["last_step"]
    if not isinstance(entered, list) or not isinstance(last, int):
        raise TypeError
    return EntryFacts(tuple(Entered(int(i), str(k), str(e)) for i, k, e in entered), last)
