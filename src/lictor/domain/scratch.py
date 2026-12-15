"""Files whose name says they were meant to go: a probe, a scratch, a debug (0.36.0, ADR-0010).

An agent that tries something in a file of its own may leave it behind with a working name
(`tests/unit/test_tmp_probe.py`, aip §22.4). Whether a file is new is a fact of git, and the name
is a heuristic: a project may have a real `debug.py`. So a scratch name is only ever a finding the
refactor is asked to close or to leave open with a reason; it guards nothing.
"""

import re
from collections.abc import Iterable
from pathlib import PurePosixPath
from typing import Final

# The words that mark a working file, matched as whole tokens of its stem.
SCRATCH_TOKENS: Final[frozenset[str]] = frozenset({"tmp", "probe", "scratch", "debug"})
_SEPARATORS: Final = re.compile(r"[_\-.\s]+")
_CAMEL: Final = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def name_tokens(path: str) -> list[str]:
    """The words of a file's stem, split at `_`, `-`, `.` and camel-case boundaries, lowered."""
    stem = PurePosixPath(path).name.lstrip(".").split(".", 1)[0]
    words = [w for part in _SEPARATORS.split(stem) for w in _CAMEL.split(part)]
    return [word.lower() for word in words if word]


def is_scratch(path: str) -> bool:
    """Whether a file's name has a scratch word as one of its tokens (`test_tmp_probe.py`)."""
    return any(token in SCRATCH_TOKENS for token in name_tokens(path))


def scratch_paths(paths: Iterable[str]) -> tuple[str, ...]:
    """The paths among these with a scratch name, sorted, once each."""
    return tuple(sorted({path for path in paths if is_scratch(path)}))
