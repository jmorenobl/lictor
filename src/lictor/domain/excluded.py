"""The pending scenarios a run leaves out, and why (0.33.0).

Two reasons keep a scenario that isn't green out of what the run implements, and out of what a
passing tree turns green as a collateral:
- `held`: a person held it at the pause on the driver's sealed conflict (0.32.0);
- `to_assert`: its test passes, but Lictor couldn't prove the test checks the result; the driver
  was sealed without it, and only a person may decide it.

The state keeps one field for both, never derived from anything else: what rewrites `status` (the
red check, `load_spec`) can't drop it. A scenario with both reasons is held: what a person held is
never asked about at the end, and the run ends as a held one does.
"""

from collections.abc import Mapping, Sequence
from typing import Final, Literal

ExclusionReason = Literal["held", "to_assert"]

HELD: Final = "held"
TO_ASSERT: Final = "to_assert"


def merge_excluded(
    current: Mapping[str, ExclusionReason] | None, update: Mapping[str, ExclusionReason] | None
) -> dict[str, ExclusionReason]:
    """The graph's reducer: the union of both, `held` winning over `to_assert` (M3)."""
    merged: dict[str, ExclusionReason] = dict(current or {})
    for sid, reason in (update or {}).items():
        if merged.get(sid) != "held":
            merged[sid] = reason
    return merged


def excluded_for(excluded: Mapping[str, str] | None, reason: ExclusionReason) -> list[str]:
    """The scenarios left out for that reason, in the order the state keeps them."""
    return [sid for sid, why in (excluded or {}).items() if why == reason]


def to_assert_left(excluded: Mapping[str, str] | None, status: Mapping[str, str]) -> list[str]:
    """The scenarios a person still has to decide: left out to assert, and still not green."""
    return [sid for sid in excluded_for(excluded, "to_assert") if status.get(sid) != "green"]


# What a person does with a test nobody proved and nobody asserted (M4 of the third review): in a
# linked worktree the seal outlives the run, and only a fresh driver judges the test again. Since
# 0.36.0 a new run judges HEAD's driver as it is first: it rewrites no test HEAD already holds.
REMEDY: Final = (
    "Corrige el test a mano y relanza, o empieza con un driver fresco que lo juzgue de nuevo: "
    "`lictor run --new --branch <nombre> --replace` desde el checkout principal, que juzga tal "
    "como esté el test que HEAD ya tenga, sin reescribirlo."
)


def to_assert_outcome(ids: Sequence[str]) -> str:
    """What a run that ends with tests a person didn't assert says of them.

    They stay pending: the run that follows in this worktree asks again, since the seal names
    them; nothing turns them green without a person.
    """
    one = len(ids) == 1
    return (
        f"Sin afirmar: {', '.join(ids)}. {'Su test pasa' if one else 'Sus tests pasan'}, Lictor "
        f"no pudo probar que {'compruebe' if one else 'comprueben'} el resultado y la persona no "
        f"{'lo afirmó: queda pendiente' if one else 'los afirmó: quedan pendientes'}. El run "
        f"siguiente en este worktree te volverá a preguntar. {REMEDY}"
    )
