"""The scope of a refactor, drawn from its green's commit and what its verification measured.

`RefactorScenario` writes the prompt from it and `VerifyAttempt` judges `L0-alcance` with it: one
function, so what the prompt names is what the gate allows (F84). It keeps nothing: git objects
don't change, so a resume draws the same scope again.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from lictor.application.ports import Vcs
from lictor.domain.consolidation import RefactorTarget, consolidation_scope
from lictor.domain.controls import CommandControl
from lictor.domain.declared_open import reasons_by_key
from lictor.domain.open_findings import Design, OpenFinding, with_reasons
from lictor.domain.refactor import Findings, Measure
from lictor.domain.refactor_scope import (
    CodePaths,
    RefactorScope,
    refactor_need,
    refactor_scope,
    scope_findings,
)
from lictor.domain.scratch import ScratchArea, scratch_paths


@dataclass(frozen=True)
class FindingRules:
    """What decides the findings of a change beside the change: where the code is, where a
    scratch name counts, and the controls that measure the code (`code_controls`)."""

    code: CodePaths
    area: ScratchArea
    controls: Sequence[CommandControl]


def baseline_findings(baseline: Mapping[str, Measure]) -> list[Findings]:
    """What each control of the code found in the green's verification, in their order."""
    return [m.findings for m in baseline.values() if m.findings is not None]


def green_scope(
    vcs: Vcs,
    refactor_of: str,
    baseline: Mapping[str, Measure],
    code: CodePaths,
    area: ScratchArea,
) -> RefactorScope:
    """Where the refactor of the green `refactor_of` may work, and what it is asked there."""
    parent = vcs.parent_of(refactor_of)
    return change_scope(vcs, (parent, refactor_of), baseline, code, area)


def target_scope(
    vcs: Vcs,
    target: RefactorTarget,
    measures: Mapping[str, Measure],
    code: CodePaths,
    area: ScratchArea,
) -> RefactorScope:
    """Where a refactor's target may work: a green's lines, or the work's (0.36.0), narrowed for
    the consolidation to the files holding a finding."""
    scope = change_scope(vcs, (target.base, target.head), measures, code, area)
    return consolidation_scope(scope, code) if target.whole_run else scope


def change_scope(
    vcs: Vcs,
    span: tuple[str | None, str],
    measures: Mapping[str, Measure],
    code: CodePaths,
    area: ScratchArea,
) -> RefactorScope:
    """What the measures found on the lines `base..head` (`span`) wrote, and the files it added
    with a scratch name where an agent may rename them (0.36.0); without a base, nothing of the
    lines."""
    base, head = span
    if not base:
        return refactor_scope({}, code, baseline_findings(measures))
    changed = vcs.changed_lines(base, head)
    scratch = scratch_paths(vcs.added_paths(base, head), area)
    return refactor_scope(changed, code, baseline_findings(measures), scratch)


def declared_reasons(
    vcs: Vcs,
    refactor_of: str,
    baseline: Mapping[str, Measure],
    rules: FindingRules,
    declared: Mapping[str, str],
) -> dict[str, str]:
    """The reasons a refactor declared, by the key of the finding each id named in its prompt.

    The ids are drawn again from the green's scope, which git keeps as it was: nothing of them
    goes in the state.
    """
    if not declared:
        return {}
    scope = green_scope(vcs, refactor_of, baseline, rules.code, rules.area)
    asked = scope_findings(scope, baseline)
    return reasons_by_key(declared, {i: finding.key for i, finding in asked})


def open_after(
    vcs: Vcs,
    refactor: tuple[str, str],
    measures: Mapping[str, Measure],
    rules: FindingRules,
    reasons: Mapping[str, str],
) -> tuple[OpenFinding, ...] | None:
    """What stays open after a refactor: the findings on what the green and the refactor wrote,
    measured on what it left. `refactor` is the green and what the refactor left (its commit, or
    the green when it left nothing), and `measures` that tree's; each finding takes its declared
    reason. None when nothing measured it (`refactor_need`): not «nothing open»."""
    refactor_of, result = refactor
    span = (vcs.parent_of(refactor_of), result)
    scope = change_scope(vcs, span, measures, rules.code, rules.area)
    if refactor_need(scope, measures, rules.controls) in ("unmeasured", "no_controls"):
        return None
    return with_reasons([finding for _, finding in scope_findings(scope, measures)], reasons)


def design_open(
    vcs: Vcs,
    base: str | None,
    measures: Mapping[str, Measure] | None,
    rules: FindingRules,
) -> Design:
    """The findings on what the work wrote since its base, as HEAD measured them (0.36.0).

    By `refactor_need`'s rule: when nothing measured HEAD, or a control of the code left no
    findings, it is `unmeasured`; with no control of the code and no scratch name, `no_controls`.
    The person is told which, never that nothing is open.
    """
    if base is None or measures is None:
        return "unmeasured"
    head = vcs.get_head_sha()
    scope = (
        change_scope(vcs, (base, head), measures, rules.code, rules.area)
        if head != base
        else RefactorScope(frozenset(), frozenset())
    )
    match refactor_need(scope, measures, rules.controls):
        case "unmeasured" | "no_controls" as gap:
            return gap
        case "asked" | "nothing":
            return tuple(finding for _, finding in scope_findings(scope, measures))
