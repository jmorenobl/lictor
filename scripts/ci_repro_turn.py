"""Say which third of `repro` each macOS cell of the nightly runs today.

macOS takes over twice as long as Linux with a `repro` case, and its cells stood at their budget. So
on the scheduled night each one runs everything but `repro`, and one third of `repro`
(`pytest --splits 3 --group <n>`); the three cells together run every case. The thirds rotate among
the Pythons, one place a day, so in three days in a row each Python runs all three.

It writes `groups=<json>` for `$GITHUB_OUTPUT`, the group of each Python of the matrix, as
`{"3.12": 1, "3.13": 2, "3.14": 3}`. A job of its own runs it once per run: computed in each cell,
one that waited for its runner past midnight would take another day's third, and a case would run in
no cell. A cell rerun alone keeps its third, since this job's output stays.

Usage: python3 scripts/ci_repro_turn.py >> "$GITHUB_OUTPUT"
"""

import json
from collections.abc import Sequence
from datetime import UTC, datetime

# The Pythons of the matrix of `suite-completa.yml`; there are as many parts as Pythons.
PYTHONS = ("3.12", "3.13", "3.14")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def groups(day: int, pythons: Sequence[str] = PYTHONS) -> dict[str, int]:
    """The part of `repro`, from 1, that each Python runs on this day."""
    return {python: (day + place) % len(pythons) + 1 for place, python in enumerate(pythons)}


def main() -> int:
    print(f"groups={json.dumps(groups((datetime.now(UTC) - EPOCH).days))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
