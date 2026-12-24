"""What a refactor rewrote that its scenario didn't write (S63, S43, S88; amendments of ADR-0010).

The gate of the refactor works by file (F84): inside a file its scenario changed, a refactor may
rewrite code integrated and reviewed in earlier runs, or what the driver wrote as the interface
(literal tables a person compares with a document), and every control stays green. Nothing is
discarded for it; the journal and `report.md` say which lines, so the review knows where to look.

The lines are the parent's, before the refactor: each with the commit that last wrote it there.
Which side a line is on depends on the run's base (S88): the commit the run started from, or where
it left `api.base`. A commit of the work since that base wrote lines nobody has reviewed yet as
integrated, so they are counted, never flagged; the rest was there before the base. A driver's
commit is told by its subject, whatever its side, since its lines are interface (S43).

The function knows nothing of refactors: what is the step's own and what is the work's is the
caller's to say. An implementation says the same since 0.32.0, with its green as the step's own,
and names who wrote what was there before: the scenarios of those commits, by their trailers.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from lictor.domain.line_span import LineSpan

# The subject of the commit that seals a driver: what tells the driver's lines apart in a blame.
DRIVER_COMMIT_MESSAGE = "chore(lictor): driver de aceptación"

_SHORT_SHA: Final = 12
# The commits without a scenario a record names; the rest are counted.
_MAX_UNOWNED: Final = 20


@dataclass(frozen=True)
class LineOrigin:
    """A line the refactor changed or deleted, in its parent's numbering, and who wrote it."""

    path: str
    line: int
    commit: str
    subject: str


@dataclass(frozen=True)
class Provenance:
    """What tells the lines of a commit apart: the step's own, the work's, the driver's and the
    rest, by the base of the run."""

    own: frozenset[str]  # the commits whose lines are the step's own: a refactor's green
    work: frozenset[str]  # the commits since the base, up to the step's parent
    driver_subject: str
    base: str  # where the run started, or where it left `api.base`
    ref: str | None = None  # `api.base`, when the base is where the work will be integrated
    # The scenarios of each commit, by its `Scenario:` trailer, or its refactor's (0.32.0): only
    # to name who wrote the lines before the base, never to judge them. None when nobody asked, as
    # a refactor: a commit missing from a map, even an empty one, has no scenario (0.38.3).
    owners: Mapping[str, tuple[str, ...]] | None = None


type Spans = Mapping[str, tuple[LineSpan, ...]]


@dataclass(frozen=True)
class Rewritten:
    """What a refactor rewrote outside its scenario, by who wrote it and on which side of the base.

    `prior` and `prior_driver` were there before the base: integrated into `ref` with `api.base`,
    or earlier than this run without it; they are what the review has to look at. `driver` are
    the lines of a driver this work sealed, and `work` those of earlier scenarios of this work.
    """

    prior: Spans = field(default_factory=dict)
    driver: Spans = field(default_factory=dict)
    prior_driver: Spans = field(default_factory=dict)
    work: Spans = field(default_factory=dict)
    base: str = ""
    ref: str | None = None
    # The scenarios that last wrote the lines before the base, in the order found (0.32.0). Only
    # the last commit of each line counts: one a later refactor touched is that refactor's.
    owners: tuple[str, ...] = ()
    # Why its lines couldn't be read, as git failing (M3 of the code review of 0.32.0): it only
    # tells, so the step it tells of stands, and says it couldn't.
    unread: str = ""
    # The commits of the lines before the base that name no scenario, as `(commit, subject)` in
    # the order found (0.38.3): by hand or a merge, Lictor can't tell which. `unowned_more` counts
    # those a record left out.
    unowned: tuple[tuple[str, str], ...] = ()
    unowned_more: int = 0

    @property
    def empty(self) -> bool:
        return not (self.prior or self.driver or self.prior_driver or self.work or self.unread)

    @property
    def touches_prior(self) -> bool:
        """Whether it rewrote anything that was there before the base, the driver's included."""
        return bool(self.prior or self.prior_driver)

    def prior_text(self) -> str:
        """What was there before the base, as the person knows it."""
        base = f"`{self.base[:_SHORT_SHA]}`"
        if self.ref is not None:
            return f"integrado en `{self.ref}` (base {base})"
        return f"anterior a este run (base {base})"

    def report_lines(self) -> list[str]:
        """What `report.md` says under the refactor: one line for each side with lines.

        The work's lines are only counted: they are this work's own, which the review sees whole.
        """
        sides = (
            (f"Reescribió código {self.prior_text()}", self.prior),
            (f"Reescribió líneas del driver {self._prior_driver_text()}", self.prior_driver),
            ("Reescribió líneas del driver", self.driver),
        )
        lines = [f"  - {what}: {_spans_text(spans)}" for what, spans in sides if spans]
        if self.unread:
            lines.append(f"  - No se pudo saber qué código anterior reescribió: {self.unread}")
        if self.work:
            count = sum(s.last - s.first + 1 for spans in self.work.values() for s in spans)
            lines.append(
                f"  - Reescribió {count} {'línea' if count == 1 else 'líneas'} {self._work_text()}"
            )
        return lines

    def warning(self, who: str = "el refactor") -> str:
        """The progress line's warning, or nothing when it rewrote nothing before the base."""
        if self.unread:
            return f"no se pudo saber qué código anterior reescribió {who} ({self.unread})"
        if not self.touches_prior:
            return ""
        return f"{who} reescribió código {self.prior_text()}{self.owners_text()}"

    def prior_spans_text(self) -> str:
        """The lines before the base, the driver's included, as the terminal says them."""
        sides = (_spans_text(self.prior), _spans_text(self.prior_driver))
        return "; ".join(side for side in sides if side)

    def owners_text(self) -> str:
        """Whose that code was, by the scenarios of the commits that last wrote it, and how many
        of those commits name none."""
        told = [f"de {', '.join(self.owners)}"] if self.owners else []
        if self.unowned:
            told.append(f"de {self._unowned_count()}")
        return f", {' y '.join(told)}" if told else ""

    def unowned_text(self) -> str:
        """The commits without a scenario, counted and each with its subject, as `report.md`
        says them."""
        told = "; ".join(f"`{commit[:_SHORT_SHA]}` «{subject}»" for commit, subject in self.unowned)
        more = f" y {self.unowned_more} más" if self.unowned_more else ""
        return f"{self._unowned_count()}: {told}{more}"

    def _unowned_count(self) -> str:
        count = len(self.unowned) + self.unowned_more
        return f"{count} {'commit' if count == 1 else 'commits'} sin escenario"

    def _prior_driver_text(self) -> str:
        if self.ref is not None:
            return f"integradas en `{self.ref}`"
        return "anteriores a este run"

    def _work_text(self) -> str:
        """Who wrote the work's lines: since `api.base` a person's commits on the branch count too,
        not only the run's scenarios (E4 of the code review)."""
        if self.ref is not None:
            return f"de commits de esta rama sin integrar en `{self.ref}`"
        return "escritas antes en este run"

    def record(self) -> dict[str, object]:
        """What `scenario.refactored` and `scenario.green` keep: every side with its spans, the
        base and, when any is known, who wrote what was there before it."""
        found: dict[str, object] = {
            "base": self.base,
            "ref": self.ref,
            "prior": _spans_record(self.prior),
            "prior_driver": _spans_record(self.prior_driver),
            "driver": _spans_record(self.driver),
            "work": _spans_record(self.work),
        }
        if self.owners:
            found["owners"] = list(self.owners)
        found.update(self._unowned_record())
        return {**found, "unread": self.unread} if self.unread else found

    def _unowned_record(self) -> dict[str, object]:
        """The first commits without a scenario, and how many more there were."""
        if not self.unowned:
            return {}
        kept = [list(entry) for entry in self.unowned[:_MAX_UNOWNED]]
        more = len(self.unowned) - len(kept) + self.unowned_more
        return {"unowned": kept, **({"unowned_more": more} if more else {})}

    @staticmethod
    def of(value: object) -> "Rewritten":
        """Read back what `record` wrote; one that can't be read tells nothing."""
        if not isinstance(value, Mapping):
            return NOTHING_REWRITTEN
        sides = [_spans_or_none(value.get(k)) for k in ("prior", "prior_driver", "driver", "work")]
        base, ref = value.get("base"), value.get("ref")
        if not isinstance(base, str) or not (ref is None or isinstance(ref, str)):
            return NOTHING_REWRITTEN
        prior, prior_driver, driver, work = sides
        if prior is None or prior_driver is None or driver is None or work is None:
            return NOTHING_REWRITTEN
        return Rewritten(
            prior,
            driver,
            prior_driver,
            work,
            base,
            ref,
            _owners(value),
            _unread(value),
            *_unowned(value),
        )


def _owners(value: Mapping[str, object]) -> tuple[str, ...]:
    """The owners a record names; a record from before 0.32.0 names none."""
    owners = value.get("owners", [])
    return tuple(o for o in owners if isinstance(o, str)) if isinstance(owners, list) else ()


def _unowned(value: Mapping[str, object]) -> tuple[tuple[tuple[str, str], ...], int]:
    """The commits without a scenario a record names, and how many more; a record without them,
    or with one that can't be read, has none."""
    raw, more = value.get("unowned"), value.get("unowned_more", 0)
    if not isinstance(raw, list):
        return (), 0
    found = [_commit_or_none(item) for item in raw]
    if None in found or not isinstance(more, int):
        return (), 0
    return tuple(entry for entry in found if entry is not None), more


def _commit_or_none(item: object) -> tuple[str, str] | None:
    match item:
        case [str(commit), str(subject)]:
            return commit, subject
        case _:
            return None


def _unread(value: Mapping[str, object]) -> str:
    """Why a record's lines couldn't be read; a record that read them says nothing (M3)."""
    unread = value.get("unread", "")
    return unread if isinstance(unread, str) else ""


NOTHING_REWRITTEN: Final = Rewritten()


def unreadable(base: str, ref: str | None, error: Exception) -> Rewritten:
    """What a step says when what it rewrote couldn't be read: that it couldn't, and why (M3)."""
    return Rewritten(base=base, ref=ref, unread=f"{type(error).__name__}: {error}")


def _side(origin: LineOrigin, provenance: Provenance) -> str | None:
    """Which side a line is on; None for the step's own.

    In this order: a line of an `own` commit is dropped; one of a driver's commit is the driver's,
    on the side of the base its commit is; one of a `work` commit is the work's; the rest was
    there before the base. A commit at the edge of a shallow clone is before it, as it should.
    """
    if origin.commit in provenance.own:
        return None
    ours = origin.commit in provenance.work
    if origin.subject == provenance.driver_subject:
        return "driver" if ours else "prior_driver"
    return "work" if ours else "prior"


def prior_commits(origins: Sequence[LineOrigin], provenance: Provenance) -> tuple[str, ...]:
    """The commits that wrote the lines before the base, each once: those whose owners are named.

    The same rule as `rewritten`, so the caller asks the owners of exactly those (M4).
    """
    found = (o.commit for o in origins if _side(o, provenance) == "prior")
    return tuple(dict.fromkeys(found))


def rewritten(origins: Sequence[LineOrigin], provenance: Provenance) -> Rewritten:
    """The lines of `origins` that aren't the step's own, told apart by who wrote them (`_side`)."""
    sides: dict[str, dict[str, list[int]]] = {
        "prior": {},
        "prior_driver": {},
        "driver": {},
        "work": {},
    }
    asked = provenance.owners
    owners: list[str] = []
    unowned: dict[str, str] = {}
    for origin in origins:
        side = _side(origin, provenance)
        if side is None:
            continue
        sides[side].setdefault(origin.path, []).append(origin.line)
        if side == "prior" and asked is not None:
            scenarios = asked.get(origin.commit, ())
            owners.extend(o for o in scenarios if o not in owners)
            if not scenarios:
                unowned.setdefault(origin.commit, origin.subject)
    return Rewritten(
        prior=_as_spans(sides["prior"]),
        driver=_as_spans(sides["driver"]),
        prior_driver=_as_spans(sides["prior_driver"]),
        work=_as_spans(sides["work"]),
        base=provenance.base,
        ref=provenance.ref,
        owners=tuple(owners),
        unowned=tuple(unowned.items()),
    )


def _as_spans(lines: Mapping[str, list[int]]) -> dict[str, tuple[LineSpan, ...]]:
    found: dict[str, tuple[LineSpan, ...]] = {}
    for path, numbers in sorted(lines.items()):
        spans: list[LineSpan] = []
        for number in sorted(set(numbers)):
            if spans and spans[-1].last == number - 1:
                spans[-1] = LineSpan(spans[-1].first, number)
            else:
                spans.append(LineSpan(number, number))
        found[path] = tuple(spans)
    return found


def _spans_text(spans: Spans) -> str:
    return "; ".join(
        f"`{path}` {', '.join(_span_text(s) for s in found)}" for path, found in spans.items()
    )


def _span_text(span: LineSpan) -> str:
    return str(span.first) if span.first == span.last else f"{span.first}-{span.last}"


def _spans_record(spans: Spans) -> dict[str, list[list[int]]]:
    return {path: [[s.first, s.last] for s in found] for path, found in spans.items()}


def _spans_or_none(value: object) -> dict[str, tuple[LineSpan, ...]] | None:
    if not isinstance(value, Mapping):
        return None
    found: dict[str, tuple[LineSpan, ...]] = {}
    for path, raw in value.items():
        spans = [_span_or_none(item) for item in raw] if isinstance(raw, list) else [None]
        if not isinstance(path, str) or None in spans:
            return None
        found[path] = tuple(s for s in spans if s is not None)
    return found


def _span_or_none(item: object) -> LineSpan | None:
    match item:
        case [int(first), int(last)]:
            return LineSpan(first, last)
        case _:
            return None


@dataclass
class GreenRewrites:
    """What `report.md` says of the code each implementation rewrote before the run's base.

    The same rule as the refactor's (0.32.0): every green that rewrote such code is told with its
    lines and who wrote them last; one whose owners include a scenario the sealed conflict named
    goes in «Resumen» too. Only the last commit of each line is known: none named doesn't rule
    the crossing out.
    """

    # By scenario: a kill in `commit` after its event repeats the event, and the last one counts
    # (M1 of the code review of 0.32.0).
    _greens: dict[str, tuple[str, Rewritten, tuple[str, ...]]] = field(default_factory=dict)

    def green(self, sid: str, data: Mapping[str, object]) -> None:
        """A scenario's own green, with what its implementation rewrote, if it rewrote any."""
        found = Rewritten.of(data.get("rewritten"))
        if found.empty:
            self._greens.pop(sid, None)
            return
        raw = data.get("conflict_owners")
        named = tuple(o for o in raw if isinstance(o, str)) if isinstance(raw, list) else ()
        commit = data.get("commit")
        self._greens[sid] = (commit if isinstance(commit, str) else "", found, named)

    def summary_lines(self) -> list[str]:
        """The line of «Resumen» for each green that rewrote code of the conflict's scenarios."""
        return [
            f"- **Código del conflicto reescrito**: {sid} reescribió código de {', '.join(named)}, "
            f"{_with_which(named)} el driver declaró el conflicto"
            for sid, (_, _, named) in self._greens.items()
            if named
        ]

    def section_lines(self) -> list[str]:
        """«Código anterior reescrito por la implementación»: each green, its lines and owners."""
        lines: list[str] = []
        for sid, (commit, found, named) in self._greens.items():
            lines.append(f"- **{sid}** (`{commit[:_SHORT_SHA]}`):")
            lines.extend(found.report_lines())
            if found.owners:
                lines.append(
                    f"  - Lo escribieron por última vez: {', '.join(found.owners)} (de cada línea "
                    "solo se sabe su último commit)"
                )
            if found.unowned:
                lines.append(f"  - {found.unowned_text()}")
            if named:
                lines.append(
                    f"  - {', '.join(named)}: {_with_which(named)} el driver declaró el conflicto"
                )
        return lines


def _with_which(named: Sequence[str]) -> str:
    """«con el que» one scenario, «con los que» several."""
    return "con el que" if len(named) == 1 else "con los que"
