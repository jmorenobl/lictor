"""The scope of a refactor, drawn from its green's commit and what its verification measured.

`RefactorScenario` writes the prompt from it and `VerifyAttempt` judges `L0-alcance` with it: one
function, so what the prompt names is what the gate allows (F84). It keeps nothing: git objects
don't change, so a resume draws the same scope again.
"""

from collections.abc import Mapping

from lictor.application.ports import Vcs
from lictor.domain.declared_open import reasons_by_key
from lictor.domain.open_findings import OpenFinding, with_reasons
from lictor.domain.refactor import Findings, Measure
from lictor.domain.refactor_scope import CodePaths, RefactorScope, refactor_scope, scope_findings


def baseline_findings(baseline: Mapping[str, Measure]) -> list[Findings]:
    """What each control of the code found in the green's verification, in their order."""
    return [m.findings for m in baseline.values() if m.findings is not None]


def green_scope(
    vcs: Vcs, refactor_of: str, baseline: Mapping[str, Measure], code: CodePaths
) -> RefactorScope:
    """Where the refactor of the green `refactor_of` may work, and what it is asked there."""
    parent = vcs.parent_of(refactor_of)
    return change_scope(vcs, parent, refactor_of, baseline, code)


def change_scope(
    vcs: Vcs, base: str | None, head: str, measures: Mapping[str, Measure], code: CodePaths
) -> RefactorScope:
    """What the measures found on the lines `base..head` wrote, and the files it added with a
    scratch name (0.36.0); without a base, nothing of the lines."""
    if not base:
        return refactor_scope({}, code, baseline_findings(measures))
    changed = vcs.changed_lines(base, head)
    return refactor_scope(changed, code, baseline_findings(measures), vcs.added_paths(base, head))


def declared_reasons(
    vcs: Vcs,
    refactor_of: str,
    baseline: Mapping[str, Measure],
    code: CodePaths,
    declared: Mapping[str, str],
) -> dict[str, str]:
    """The reasons a refactor declared, by the key of the finding each id named in its prompt.

    The ids are drawn again from the green's scope, which git keeps as it was: nothing of them
    goes in the state.
    """
    if not declared:
        return {}
    asked = scope_findings(green_scope(vcs, refactor_of, baseline, code), baseline)
    return reasons_by_key(declared, {i: finding.key for i, finding in asked})


def open_after(
    vcs: Vcs,
    refactor: tuple[str, str],
    measures: Mapping[str, Measure],
    code: CodePaths,
    reasons: Mapping[str, str],
) -> tuple[OpenFinding, ...]:
    """What stays open after a refactor: the findings on what the green and the refactor wrote,
    measured on what it left. `refactor` is the green and what the refactor left (its commit, or
    the green when it left nothing), and `measures` that tree's; each finding takes its declared
    reason."""
    refactor_of, result = refactor
    scope = change_scope(vcs, vcs.parent_of(refactor_of), result, measures, code)
    return with_reasons([finding for _, finding in scope_findings(scope, measures)], reasons)


def design_open(
    vcs: Vcs, base: str | None, measures: Mapping[str, Measure] | None, code: CodePaths
) -> tuple[OpenFinding, ...] | None:
    """The findings on what the work wrote since its base, as HEAD measured them (0.36.0).

    None when nothing measured HEAD: the person is told so, not that nothing is open.
    """
    if base is None or measures is None:
        return None
    head = vcs.get_head_sha()
    scope = change_scope(vcs, base, head, measures, code) if head != base else None
    if scope is None:
        return ()
    return tuple(finding for _, finding in scope_findings(scope, measures))
