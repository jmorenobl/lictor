"""What turned a collateral green (0.36.0): a commit of this run, or the code as the run found it.

A scenario that turns green without the agent got there by somebody else's work, and the person
reviewing the run needs to know whose: the commit of the implementation or the refactor whose tree
first made its test pass, and that commit's scenario. A scenario the code already met when the run
started is something else: no sibling did its work, and its scenario may be weak. The red check is
the only place where that is decided, since it runs before any implementation of the run (with a
fresh driver, on the driver's commit, which adds tests and no code).

`scenario.green` keeps the origin in its field `origin` (`record`); `RunProgress`, `status` and
`report.md` read it back with `of` and tell it with `text`.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal, get_args

OriginKind = Literal["implementation", "refactor", "consolidation", "before_run"]
SHORT_SHA: Final[int] = 7  # as `git log --oneline` names a commit
_KINDS: Final[frozenset[str]] = frozenset(get_args(OriginKind))
# The kinds whose commit is no scenario's own: the red check's, and the consolidation's.
_NO_SCENARIO: Final[frozenset[str]] = frozenset({"consolidation", "before_run"})
# The one wording of a green the code already met before the run, for one scenario or several.
BEFORE_RUN: Final[str] = "ya se cumplía antes del run"
BEFORE_RUN_MANY: Final[str] = "ya se cumplían antes del run"


@dataclass(frozen=True)
class GreenOrigin:
    """The commit whose tree turned a collateral green, and why that commit was there.

    `implementation` and `refactor` name the scenario whose own commit it is; `consolidation`
    names the commit of the run's consolidation of its design, which is no scenario's;
    `before_run` names the commit the red check found, before any implementation of the run.
    """

    kind: OriginKind
    commit: str
    scenario: str = ""

    def record(self) -> dict[str, str]:
        """What `scenario.green` keeps in `origin`."""
        found = {"kind": self.kind, "commit": self.commit}
        return {**found, "scenario": self.scenario} if self.scenario else found

    @classmethod
    def of(cls, raw: object) -> "GreenOrigin | None":
        """The origin a journal kept, or None when it holds none or one this version can't read."""
        if not isinstance(raw, Mapping):
            return None
        kind, commit, scenario = raw.get("kind"), raw.get("commit"), raw.get("scenario", "")
        if kind not in _KINDS or not isinstance(commit, str) or not isinstance(scenario, str):
            return None
        if (kind in _NO_SCENARIO) != (not scenario):
            return None
        return cls(kind, commit, scenario)

    @property
    def before_run(self) -> bool:
        return self.kind == "before_run"

    @property
    def short(self) -> str:
        return self.commit[:SHORT_SHA]

    def by(self) -> str:
        """Whose work a sibling's origin was, in the person's words: «db4787d, de RUN-018», or
        «db4787d, del refactor de RUN-018», or «db4787d, de la consolidación del diseño». A
        `before_run` origin has no one: see `text`."""
        if self.kind == "consolidation":
            return f"{self.short}, de la consolidación del diseño"
        whose = "del refactor de" if self.kind == "refactor" else "de"
        return f"{self.short}, {whose} {self.scenario}"

    def text(self) -> str:
        """How the scenario turned green: «en verde por db4787d, de RUN-018», or that the code
        already met it before the run."""
        return BEFORE_RUN if self.before_run else f"en verde por {self.by()}"


def implemented_by(commit: str, scenario: str) -> GreenOrigin:
    """A collateral of the implementation of `scenario`, whose own commit is `commit`."""
    return GreenOrigin("implementation", commit, scenario)


def refactored_by(commit: str, scenario: str) -> GreenOrigin:
    """A collateral of the refactor of `scenario`, whose own commit is `commit`."""
    return GreenOrigin("refactor", commit, scenario)


def consolidated_by(commit: str) -> GreenOrigin:
    """A collateral of the run's consolidation of its design, whose own commit is `commit`."""
    return GreenOrigin("consolidation", commit)


def met_before_run(commit: str) -> GreenOrigin:
    """A scenario the code at `commit` already met when the run's red check found it."""
    return GreenOrigin("before_run", commit)
