"""Whether a scenario's Then failed the same way as at the red, whatever the agent changed (S69).

A Then that reads what no step writes, or what the code never reaches, fails in the same place
and with the same message at the red and in every attempt: no implementation moves it. The
signature of a failure is what stays when nothing moved it: the kind of step, the frame and line
of the driver it was raised in, and the message without what changes from one clean clone to the
next (its root, the per-command directories under Lictor's temporary root, the numbered base a
test runner gives each run's temporary paths, the memory addresses of a `repr`). The red and each
attempt run in different clones: the application passes each one's root, and the temporary root,
as data. A path elsewhere that changes between runs still gives another signature: the signal
misses that failure, it never joins two different ones.

A run of the red's impostors with `acceptance.parallel` has a `TMPDIR` of its own (0.38.2): the
application passes it as pairs, each path it may appear by and the temporary root a run in serial
sees instead, so that the same failure signs the same in serial and side by side. A pair that
doesn't match what the report says only loses the signal, as any other path.

In a profile without the plugin's properties only the message is left: two
different failures with the same message look the same there, so the signal is weaker.

A red that fails at the stub says the code isn't written, not that the Then can't be met: a
failure of the not-implemented kind has no signature, in any step. Nor does one the plugin places
outside every step (a missing fixture, a setup error): it is no Then's either. With these
properties the signal only fires when the red already fails in the Then, over code that existed.

The state keeps only the hash of a signature, never its text.
"""

import hashlib
import re
from collections.abc import Mapping, Sequence

from lictor.domain.model import STEP_PROPERTY, TestCaseResult
from lictor.domain.rules import NOT_IMPLEMENTED

# A memory address as a `repr` gives it: it changes in every process.
_ADDRESS = re.compile(r"\b0x[0-9a-fA-F]+\b")
_ADDRESS_MARK = "0x…"
_CLONE_MARK = "<clon>"
_SCRATCH_MARK = "<temporal>"
# A test runner's numbered temporary base, `<name>-of-<user>/<name>-<n>`: `n` grows every run.
_NUMBERED_BASE = re.compile(r"\b(\w+)-of-([^/\s]+)/\1-\d+(?=/|\b)")
_FAILED = ("failure", "error")
_SIGN_CHARS = 16


def _paths(paths: Sequence[str]) -> list[str]:
    """The paths without their last slash, the longest first; a bare slash is none."""
    return sorted((p.rstrip("/") for p in paths if p.strip("/")), key=len, reverse=True)


def _at_boundary(path: str, tail: str = "") -> re.Pattern[str]:
    """`path` (and `tail` after it) where it is a whole path, not the start of a longer name."""
    return re.compile(rf"{re.escape(path)}{tail}(?![^/\s:'\"),\]])")


def normalized_message(
    message: str,
    roots: Sequence[str],
    scratch: Sequence[str] = (),
    moved: Sequence[tuple[str, str]] = (),
) -> str:
    """The message without the clone's root (any of `roots`), the per-command directories under
    any of `scratch`, a test runner's numbered temporary base, nor memory addresses; each own
    `TMPDIR` of `moved` is first given back as the root it stands for.

    The longest path goes first, so that one inside another is never left half removed, and a
    path is only replaced where it ends: with root `/c/a`, `/c/ab` stays as it is.
    """
    for root in _paths(roots):
        message = _at_boundary(root).sub(_CLONE_MARK, message)
    for own, serial in sorted(moved, key=lambda pair: len(pair[0]), reverse=True):
        if own.strip("/"):
            message = _at_boundary(own.rstrip("/")).sub(serial.rstrip("/"), message)
    for base in _paths(scratch):
        message = _at_boundary(base, r"/[^/\s:'\"),\]]+").sub(_SCRATCH_MARK, message)
    message = _NUMBERED_BASE.sub(r"\1-of-…/\1-…", message)
    return _ADDRESS.sub(_ADDRESS_MARK, message).strip()


def _signed_step(case: TestCaseResult) -> bool:
    """Whether the failure could be a Then's: the plugin placed it there, or nothing says where.

    Not at the stub, in any step: a red that fails there, and attempts that never get past it,
    say the code wasn't written, not that the Then can't be met. With the step property, a failure
    in another step or outside every step is no Then's; without it (no plugin) every one counts.
    """
    if case.failure_kind == NOT_IMPLEMENTED:
        return False
    if STEP_PROPERTY in case.properties:
        return case.failed_step == "then"
    return True


def failure_sign(
    case: TestCaseResult | None,
    roots: Sequence[str],
    scratch: Sequence[str] = (),
    moved: Sequence[tuple[str, str]] = (),
) -> str | None:
    """The hash of how a test's Then failed, or None if it didn't fail there or nothing says how.

    `roots` are the paths of the clean clone it ran in, as the application knows them, `scratch`
    the root of the per-command directories (its home among them), and `moved` the run's own
    `TMPDIR` with the root it stands for.
    """
    if case is None or case.status not in _FAILED or not _signed_step(case):
        return None
    message = normalized_message(case.message or "", roots, scratch, moved)
    line = case.frame_line
    if not (case.frame or message):
        return None
    parts = (case.failed_step or "", case.frame, "" if line is None else str(line), message)
    return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()[:_SIGN_CHARS]


def reached_sign(
    case: TestCaseResult | None, roots: Sequence[str], scratch: Sequence[str] = ()
) -> str:
    """What an attempt whose acceptance judged the scenario's test keeps of it: its signature,
    or "" if the test didn't fail or its failure has none."""
    return failure_sign(case, roots, scratch) or ""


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
