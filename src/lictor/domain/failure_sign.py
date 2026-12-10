"""Whether a scenario's Then failed the same way as at the red, whatever the agent changed (S69).

A Then that reads what no step writes, or what the code never reaches, fails in the same place
and with the same message at the red and in every attempt: no implementation moves it. The
signature of a failure is what stays when nothing moved it: the kind of step, the frame and line
of the driver it was raised in, and the message without what changes from one clean clone to the
next (its root, the memory addresses of a `repr`). The red and each attempt run in different
clones: the application passes each one's root as data.

In a profile without the plugin's properties only the message is left: two
different failures with the same message look the same there, so the signal is weaker.

The state keeps only the hash of a signature, never its text.
"""

import hashlib
import re
from collections.abc import Mapping, Sequence

from lictor.domain.model import TestCaseResult

# A memory address as a `repr` gives it: it changes in every process.
_ADDRESS = re.compile(r"\b0x[0-9a-fA-F]+\b")
_ADDRESS_MARK = "0x…"
_CLONE_MARK = "<clon>"
_FAILED = ("failure", "error")
_SIGN_CHARS = 16


def normalized_message(message: str, roots: Sequence[str]) -> str:
    """The message without the clone's root (any of `roots`) nor memory addresses.

    The longest root goes first, so that a root inside another one is never left half removed.
    """
    for root in sorted((r.rstrip("/") for r in roots if r.strip("/")), key=len, reverse=True):
        message = message.replace(root, _CLONE_MARK)
    return _ADDRESS.sub(_ADDRESS_MARK, message).strip()


def failure_sign(case: TestCaseResult | None, roots: Sequence[str]) -> str | None:
    """The hash of how a test's Then failed, or None if it didn't fail there or nothing says how.

    `roots` are the paths of the clean clone it ran in, as the application knows them. A failure
    the report places in another step is no Then's: a red that fails in a When, at a stub, and
    attempts that never get past it say the code wasn't written, not that the Then can't be met.
    Without the step (no plugin) every failure counts.
    """
    if case is None or case.status not in _FAILED:
        return None
    if case.failed_step not in (None, "then"):
        return None
    message = normalized_message(case.message or "", roots)
    line = case.frame_line
    if not (case.frame or message):
        return None
    parts = (case.failed_step or "", case.frame, "" if line is None else str(line), message)
    return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()[:_SIGN_CHARS]


def reached_sign(case: TestCaseResult | None, roots: Sequence[str]) -> str:
    """What an attempt whose acceptance judged the scenario's test keeps of it: its signature,
    or "" if the test didn't fail or its failure has none."""
    return failure_sign(case, roots) or ""


def always_as_red(red: str | None, attempts: Sequence[str | None]) -> bool:
    """Whether every attempt that reached the acceptance failed with the red's signature.

    `attempts` holds one entry per attempt: None for one that stopped before the acceptance
    judged the scenario's test (a control, a crash, a report that doesn't map), which says
    nothing; a signature, or "" for a test that passed or failed without one. At least one has
    to have reached it.
    """
    reached = [sign for sign in attempts if sign is not None]
    return bool(red) and bool(reached) and all(sign == red for sign in reached)


def same_under_every_constant(
    red: Mapping[str, str], runs: Sequence[Mapping[str, str]]
) -> tuple[str, ...]:
    """The tests that failed with their red's signature under every constant of the stubs.

    `red` is each pending test's signature at the red, and `runs` each constant's run that told
    something, with the signature of each test that failed in it. With no run, none.
    """
    if not runs:
        return ()
    return tuple(
        sorted(sid for sid, sign in red.items() if all(run.get(sid) == sign for run in runs))
    )
