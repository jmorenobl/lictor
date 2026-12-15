"""What a refactor declares when it ends with `LICTOR: OPEN`: why it left a finding open.

The line carries a JSON object from the ids the prompt listed (`C1`, `D2`…) to a reason. Lictor
reads its shape, never the sense of the words, and the reasons are the person's alone: no route,
outcome, gate or count reads them, and no later prompt carries them (0.36.0, ADR-0010). What is
open is measured, never declared: a reason only explains what the measures already left open.
"""

from collections.abc import Collection, Mapping
from typing import Final

from lictor.domain.marked_line import json_object, marked_text
from lictor.domain.model import OpenDeclaration

OPEN_MARK: Final[str] = "LICTOR: OPEN"
# How much of one reason is kept: one line, a sentence or two.
REASON_CHARS: Final[int] = 300


def open_declaration_in(answer: str) -> OpenDeclaration | None:
    """The last `LICTOR: OPEN` line of an answer, as its id-to-text pairs; None without one.

    A line without an object is a declaration with nothing in it; a value that isn't text is
    dropped alone.
    """
    text = marked_text(answer, OPEN_MARK)
    if text is None:
        return None
    raw = json_object(text) or {}
    return OpenDeclaration(
        tuple((key, value) for key, value in raw.items() if isinstance(value, str))
    )


def judged_open(declaration: OpenDeclaration | None, ids: Collection[str]) -> dict[str, str]:
    """The reasons of the ids the prompt listed, each one line cut at `REASON_CHARS`.

    An id the prompt didn't list is dropped alone, as is an empty reason.
    """
    if declaration is None:
        return {}
    found: dict[str, str] = {}
    for key, value in declaration.reasons:
        reason = " ".join(value.split())
        if key.strip() in ids and reason:
            found[key.strip()] = reason[:REASON_CHARS]
    return found


def reasons_by_key(declared: Mapping[str, str], keys: Mapping[str, str]) -> dict[str, str]:
    """The reasons by the key of the finding each id named (`keys`: id to key)."""
    return {keys[i]: reason for i, reason in declared.items() if i in keys}
