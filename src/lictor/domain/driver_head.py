"""A driver HEAD already holds is judged before any agent writes one (0.36.0, ADR-0025).

`run --new` starts in a worktree with no seal, so its driver is fresh whoever wrote it. When HEAD's
driver files already name every pending scenario, the first judgement is of that driver as it is,
with no agent call: attempt 0, outside `max_driver_attempts`. It is a fresh driver's judgement,
whole and from scratch; only whether an agent is called before it changes.

Whether HEAD's files name a scenario is read from their text, by its normalized ID: a hint that
picks the cheaper path and decides no verdict. A wrong hint costs one acceptance run (it names a
scenario whose test isn't there, and the mapping rejects attempt 0) or what a run cost before
(it misses a test that is there, and the agent is called), never a different judgement.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence

from lictor.domain.rules import ScenarioClass, id_pattern, normalized_text


def named_in(texts: Iterable[str], ids: Sequence[str]) -> frozenset[str]:
    """The IDs some text names whole, by their normalized form (`iva_001` for `IVA-001`)."""
    left = {sid: id_pattern(sid) for sid in ids}
    found: set[str] = set()
    for text in texts:
        normalized = normalized_text(text)
        for sid, pattern in list(left.items()):
            if pattern.search(normalized):
                found.add(sid)
                del left[sid]
        if not left:
            break
    return frozenset(found)


def may_judge_head_first(classes: Mapping[str, ScenarioClass], retired: Collection[str]) -> bool:
    """Whether HEAD's driver may be judged first at all, before reading what it names: never
    with a green reopened or retired (see `judges_head_first`)."""
    return not retired and all(cls != "reopened" for cls in classes.values())


def judges_head_first(
    classes: Mapping[str, ScenarioClass], retired: Collection[str], named: Collection[str]
) -> bool:
    """Whether the run judges HEAD's driver before calling the driver's agent.

    Only with something pending, every pending scenario named by HEAD's driver files (`named`,
    the hint), no green reopened, and nothing retired. A reopened green's test is existing code
    to rewrite. A retired green's test must leave the driver, and that is also correctness: the
    red check commits nothing for a driver taken from HEAD as it is, and the `Lictor-Retired`
    trailer that says those scenarios left goes on that commit only.
    """
    if not may_judge_head_first(classes, retired):
        return False
    pending = [sid for sid, cls in classes.items() if cls != "green"]
    return bool(pending) and all(sid in named for sid in pending)


# What stops a run whose green fails on HEAD's driver at attempt 0: no agent touched anything, so
# it is a fact of HEAD, as a green that fails with a sealed driver is. Its test is a green's, which
# no agent may rewrite: nothing would prove the rewritten one (ADR-0025, «Not decided here»).
HEAD_GREENS_BROKEN = (
    "Un escenario en verde no pasa en HEAD, con el driver de HEAD juzgado sin llamar a ningún "
    "agente: no es de este run. Corrige en el checkout el test o el código de ese verde y lanza "
    "`lictor run --new`."
)
