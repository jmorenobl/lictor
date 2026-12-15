"""What turned a collateral green (0.36.0): a commit of this run, or the code as the run found it.

A scenario that turns green without the agent got there by somebody else's work, and the person
reviewing the run needs to know whose: the commit of the implementation or the refactor whose tree
first made its test pass, and that commit's scenario. A scenario the code already met when the run
started is something else: no sibling did its work, and its scenario may be weak. The red check is
the only place where that is decided, since it runs before any implementation of the run.

`scenario.green` keeps the origin in its field `origin` (`record`); `RunProgress`, `status` and
`report.md` read it back with `of` and tell it with `text`.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal, get_args

OriginKind = Literal["implementation", "refactor", "before_run"]
SHORT_SHA: Final[int] = 7  # as `git log --oneline` names a commit
_KINDS: Final[frozenset[str]] = frozenset(get_args(OriginKind))


@dataclass(frozen=True)
class GreenOrigin:
    """The commit whose tree turned a collateral green, and why that commit was there.

    `implementation` and `refactor` name the scenario whose own commit it is; `before_run` names
    the commit the red check found, which no work of the run had touched yet.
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
        if (kind == "before_run") != (not scenario):
            return None
        return cls(kind, commit, scenario)

    @property
    def before_run(self) -> bool:
        return self.kind == "before_run"

    @property
    def short(self) -> str:
        return self.commit[:SHORT_SHA]

    def by(self) -> str:
        """Who did the work, in the person's words: «db4787d, de RUN-018»."""
        if self.kind == "refactor":
            return f"{self.short}, del refactor de {self.scenario}"
        if self.kind == "implementation":
            return f"{self.short}, de {self.scenario}"
        return f"{self.short}, el código con que empezó el run"

    def text(self) -> str:
        """How the scenario turned green: «en verde por db4787d, de RUN-018», or that the code
        already met it before the run."""
        if self.before_run:
            return f"ya lo cumplía antes del run (en {self.short})"
        return f"en verde por {self.by()}"


def implemented_by(commit: str, scenario: str) -> GreenOrigin:
    """A collateral of the implementation of `scenario`, whose own commit is `commit`."""
    return GreenOrigin("implementation", commit, scenario)


def refactored_by(commit: str, scenario: str) -> GreenOrigin:
    """A collateral of the refactor of `scenario`, whose own commit is `commit`."""
    return GreenOrigin("refactor", commit, scenario)


def met_before_run(commit: str) -> GreenOrigin:
    """A scenario the code at `commit` already met when the run's red check found it."""
    return GreenOrigin("before_run", commit)
