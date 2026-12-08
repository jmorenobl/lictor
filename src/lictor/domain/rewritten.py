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
caller's to say.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from lictor.domain.line_span import LineSpan

# The subject of the commit that seals a driver: what tells the driver's lines apart in a blame.
DRIVER_COMMIT_MESSAGE = "chore(lictor): driver de aceptación"

_SHORT_SHA: Final = 12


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

    @property
    def empty(self) -> bool:
        return not (self.prior or self.driver or self.prior_driver or self.work)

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
        if self.work:
            count = sum(s.last - s.first + 1 for spans in self.work.values() for s in spans)
            lines.append(
                f"  - Reescribió {count} {'línea' if count == 1 else 'líneas'} {self._work_text()}"
            )
        return lines

    def warning(self) -> str:
        """The progress line's warning, or nothing when it rewrote nothing before the base."""
        if not self.touches_prior:
            return ""
        return f"el refactor reescribió código {self.prior_text()}"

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
        """What `scenario.refactored` keeps: every side with its spans, and the base."""
        return {
            "base": self.base,
            "ref": self.ref,
            "prior": _spans_record(self.prior),
            "prior_driver": _spans_record(self.prior_driver),
            "driver": _spans_record(self.driver),
            "work": _spans_record(self.work),
        }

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
        return Rewritten(prior, driver, prior_driver, work, base, ref)


NOTHING_REWRITTEN: Final = Rewritten()


def rewritten(origins: Sequence[LineOrigin], provenance: Provenance) -> Rewritten:
    """The lines of `origins` that aren't the step's own, told apart by who wrote them.

    In this order: a line of an `own` commit is dropped; one of a driver's commit is the driver's,
    on the side of the base its commit is; one of a `work` commit is the work's; the rest was
    there before the base. A commit at the edge of a shallow clone is before it, as it should.
    """
    sides: dict[str, dict[str, list[int]]] = {
        "prior": {},
        "prior_driver": {},
        "driver": {},
        "work": {},
    }
    for origin in origins:
        if origin.commit in provenance.own:
            continue
        ours = origin.commit in provenance.work
        if origin.subject == provenance.driver_subject:
            side = "driver" if ours else "prior_driver"
        else:
            side = "work" if ours else "prior"
        sides[side].setdefault(origin.path, []).append(origin.line)
    return Rewritten(
        prior=_as_spans(sides["prior"]),
        driver=_as_spans(sides["driver"]),
        prior_driver=_as_spans(sides["prior_driver"]),
        work=_as_spans(sides["work"]),
        base=provenance.base,
        ref=provenance.ref,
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
