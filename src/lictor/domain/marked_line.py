"""The line an agent ends its answer with to declare something: a mark and a JSON object.

`LICTOR: SPEC_CONFLICT` (a conflict), `LICTOR: OPEN` (the reasons a refactor left something open)
and `LICTOR: DECIDED` (what an agent chose where the specification is silent) share how they are
found and read; what each object means is its own module's.
"""

import json


def marked_text(answer: str, mark: str) -> str | None:
    """What follows the mark on the last line of the answer that starts with it, or None.

    The line may be wrapped in backticks, as a model writes code.
    """
    found: str | None = None
    for line in answer.splitlines():
        stripped = line.strip().strip("`").strip()
        if stripped.startswith(mark):
            found = stripped[len(mark) :]
    return found


def unquoted(text: str) -> str:
    """The text without the backticks that wrap it, if they do."""
    if len(text) > 1 and text.startswith("`") and text.endswith("`"):
        return text.strip("`").strip()
    return text


def json_object(text: str) -> dict[str, object] | None:
    """The JSON object a marked line holds, maybe wrapped in backticks; None if it holds none."""
    try:
        raw = json.loads(unquoted(text.strip()))
    except (ValueError, RecursionError):  # an object nested past the parser's depth
        return None
    return raw if isinstance(raw, dict) else None
