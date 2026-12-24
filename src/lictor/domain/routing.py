"""Pure routing functions for the Lictor execution cycle in domain layer."""

from collections.abc import Mapping
from typing import Any, Final

from lictor.domain.consolidation import is_stop
from lictor.domain.excluded import to_assert_left
from lictor.domain.external_service import EXTERNAL_SERVICE
from lictor.domain.idle import stops_idle
from lictor.domain.rules import keeps_attempt

END: Final[str] = "__end__"


def _is_judged(verify_obj: Any) -> bool:
    if hasattr(verify_obj, "judged"):
        return bool(verify_obj.judged)
    if isinstance(verify_obj, Mapping):
        return bool(verify_obj.get("judged", True))
    return True


def conflict_stands(state: Mapping[str, Any]) -> bool:
    """A conflict the implementer declared, and an attempt that judged it (F54)."""
    return state.get("agent_signal") == "spec_conflict" and _is_judged(state.get("last_verify"))


def _is_verify_ok(verify_obj: Any) -> bool:
    if verify_obj is None:
        return False
    if hasattr(verify_obj, "ok"):
        return bool(verify_obj.ok)
    if isinstance(verify_obj, Mapping) and "ok" in verify_obj:
        return bool(verify_obj["ok"])
    return False


def route_load_spec(state: Mapping[str, Any]) -> str:
    """Route after load_spec node."""
    if state.get("exit_code") is not None:
        return END
    # One rule for every entry to the red check without an agent (0.36.0): a driver sealed in
    # this worktree, HEAD's run as a sealed one with nothing pending, and HEAD's fresh driver
    # judged first (attempt 0). Only a fresh driver HEAD doesn't hold yet calls the agent.
    writes_first = state.get("driver_fresh", True) and not state.get("head_first")
    return "build_driver" if writes_first else "red_check"


def route_build_driver(state: Mapping[str, Any]) -> str:
    """Route after build_driver node.

    A call that failed without spending the attempt is tried again before anything judges it: its
    copy is gone, and the next call starts from what this one did (the tree of the attempt it
    repairs, or HEAD). A call rejected before any red check spent its attempt and starts from HEAD.
    A budget already spent pauses before the call (aip §9.1, 0.36.0).
    """
    if state.get("exit_code") is not None:
        return END
    signal = state.get("agent_signal")
    if signal in ("rate_limited", "unavailable", "budget"):
        return "pause"
    if signal == "rejected":
        return "build_driver"
    if signal == "error" and keeps_attempt(signal, state.get("agent_failures", 0)):
        return "build_driver"
    return "red_check"


def route_red_check(state: Mapping[str, Any], max_attempts: int | None = None) -> str:
    """Route after red_check node."""
    if state.get("exit_code") is not None:
        return END

    # A blocked branch, a seal with a conflict a person decides (0.32.0), or a service Lictor
    # doesn't start that didn't answer (0.39.0), pauses.
    if state.get("agent_signal") in ("blocked", "sealed_conflict", EXTERNAL_SERVICE):
        return "pause"

    last_verify = state.get("last_verify")
    if last_verify is not None and not _is_verify_ok(last_verify):
        return "build_driver"

    return "pick_next"


def route_implement(state: Mapping[str, Any], max_attempts: int | None = None) -> str:
    """Route after implement node."""
    if state.get("exit_code") is not None:
        return END

    signal = state.get("agent_signal")
    if signal in ("rate_limited", "unavailable"):
        return "pause"
    if signal == "spec_conflict":
        # A declared conflict is judged by what the attempt left, never by its text (F54): with
        # a tree to verify it goes to verify, which quarantines it only if the tree fails.
        return "verify" if state.get("attempt_tree") else "quarantine"
    if signal == "rejected":
        return _retry_or_quarantine(state, max_attempts)
    return "verify"


def route_verify(state: Mapping[str, Any], max_attempts: int | None = None) -> str:
    """Route after verify node; verify itself may end the run (a path only a person may change)."""
    if state.get("exit_code") is not None:
        return END
    if state.get("agent_signal") == EXTERNAL_SERVICE:
        return "pause"
    last_verify = state.get("last_verify")
    if _is_verify_ok(last_verify):
        return "commit"
    if conflict_stands(state):
        return "quarantine"
    return _retry_or_quarantine(state, max_attempts)


def _retry_or_quarantine(state: Mapping[str, Any], max_attempts: int | None) -> str:
    limit: int
    if max_attempts is not None:
        limit = max_attempts
    elif "max_attempts" in state and isinstance(state["max_attempts"], int):
        limit = state["max_attempts"]
    elif hasattr(state.get("config"), "limits") and hasattr(state["config"].limits, "max_attempts"):
        limit = int(state["config"].limits.max_attempts)
    else:
        limit = 3

    if stops_idle(int(state.get("idle_attempts") or 0)):
        return "quarantine"  # idle attempts in a row: a stop, not a failure to retry (0.36.0)
    attempt = int(state.get("attempt") or 0)
    if attempt < limit:
        return "implement"
    return "quarantine"


def route_commit(state: Mapping[str, Any], refactor: bool = False) -> str:
    """Route after commit node: a branch that can't advance waits for the user.

    With the refactor on (ADR-0010), every implemented green goes through one before the next
    scenario: `commit` only follows a verified implementation, never a collateral or a register.
    """
    if state.get("agent_signal") == "blocked":
        return "pause"
    return "refactor" if refactor else "pick_next"


def route_refactor(state: Mapping[str, Any]) -> str:
    """Route after refactor node: its tree is verified, unless the call already settled it.

    A failed call that keeps its attempt is made again, as for the driver: a refactor has a single
    attempt, so there is nothing to spend. One the node settled (`refactor_outcome`) goes on.
    """
    if state.get("exit_code") is not None:
        return END
    signal = state.get("agent_signal")
    if signal in ("rate_limited", "unavailable"):
        return "pause"
    if signal == "error" and keeps_attempt(signal, state.get("agent_failures", 0)):
        return "refactor"
    if state.get("refactor_outcome"):
        return "pick_next"
    return "verify_refactor"


def route_verify_refactor(state: Mapping[str, Any]) -> str:
    """Route after verify_refactor: one that passes is committed, one that fails is dropped."""
    if state.get("exit_code") is not None:
        return END
    if state.get("agent_signal") == EXTERNAL_SERVICE:
        return "pause"
    return "commit_refactor" if _is_verify_ok(state.get("last_verify")) else "pick_next"


def route_commit_refactor(state: Mapping[str, Any]) -> str:
    """Route after commit_refactor: a branch that can't advance waits for the user, as in commit."""
    return "pause" if state.get("agent_signal") == "blocked" else "pick_next"


def route_after_scenarios(state: Mapping[str, Any], consolidate: bool = False) -> str:
    """Where the run goes when nothing is left to implement (0.36.0).

    With the consolidation on, it consolidates the work's design until it stops; then the
    controls of the run's end run once over its HEAD (0.38.0), which does nothing without them.
    """
    if consolidate and not is_stop(state.get("consolidation_outcome")):
        return "consolidate"
    return "verify_run"


def route_verify_run(state: Mapping[str, Any]) -> str:
    """Route after the check at the run's end (0.38.0): a person asserts what passes unproved,
    at a pause, or the run ends. Nothing comes back to it after the assertion."""
    if state.get("exit_code") is not None:
        return END
    left = to_assert_left(state.get("excluded", {}), state.get("status", {}))
    return "assert_scenarios" if left and not state.get("assertion_decision") else "report"


def route_consolidate(state: Mapping[str, Any]) -> str:
    """Route after consolidate: its tree is verified, unless the call settled it or it stopped.

    A failed call that keeps its attempt is made again; one discarded before any verification
    starts the next attempt from HEAD; once it stops, the run goes on to its end.
    """
    if state.get("exit_code") is not None:
        return END
    signal = state.get("agent_signal")
    if signal in ("rate_limited", "unavailable"):
        return "pause"
    if is_stop(state.get("consolidation_outcome")):
        return route_after_scenarios(state)
    # A backend's first failure leaves a tree no one finished: the call is made again (0.36.0).
    # After the second in a row (`agent_failures` back to 0) the attempt is spent, and whatever
    # tree it left is verified like any other.
    if signal == "error" and keeps_attempt(signal, state.get("agent_failures", 0)):
        return "consolidate"
    if state.get("attempt_tree"):
        return "verify_consolidation"
    return "consolidate"


def route_verify_consolidation(state: Mapping[str, Any]) -> str:
    """Route after verify_consolidation: one that passes is committed, one that fails is dropped
    and the next attempt, if any, starts from HEAD."""
    if state.get("exit_code") is not None:
        return END
    if state.get("agent_signal") == EXTERNAL_SERVICE:
        return "pause"
    if is_stop(state.get("consolidation_outcome")):
        return route_after_scenarios(state)
    return "commit_consolidation" if _is_verify_ok(state.get("last_verify")) else "consolidate"


def route_commit_consolidation(state: Mapping[str, Any]) -> str:
    """Route after commit_consolidation: a branch that can't advance waits for the user; an
    attempt that closed nothing ends the consolidation, any other tries again from the new HEAD."""
    if state.get("agent_signal") == "blocked":
        return "pause"
    if is_stop(state.get("consolidation_outcome")):
        return route_after_scenarios(state)
    return "consolidate"


def route_pause(state: Mapping[str, Any]) -> str:
    """Route after pause node when resumed.

    A pause for a sealed conflict or for a person's assertion that got no valid decision keeps its
    signal, and pauses again (0.32.0, 0.33.0): only a person's decision lets the run go on.
    """
    if state.get("agent_signal") in ("sealed_conflict", "awaiting_assertion"):
        return "pause"
    resume_target = state.get("resume_to")
    if isinstance(resume_target, str) and resume_target:
        return resume_target
    return "implement"


def route_assert_scenarios(state: Mapping[str, Any]) -> str:
    """Route after the probe at the end (0.33.0): a person asserts what it couldn't prove, at a
    pause; a branch that can't advance waits for the user; with nothing to ask, the run ends."""
    if state.get("exit_code") is not None:
        return END
    if state.get("agent_signal") in ("awaiting_assertion", "blocked", EXTERNAL_SERVICE):
        return "pause"
    return "report"


def route_commit_assertions(state: Mapping[str, Any]) -> str:
    """Route after the assertion's commit: the run ends, unless the branch can't advance."""
    if state.get("exit_code") is not None:
        return END
    return "pause" if state.get("agent_signal") == "blocked" else "report"
