"""Structure report reader: every dead module the structure command found, as JSON (0.36.0)."""

from pathlib import Path

from lictor.adapters.readers.files import json_report
from lictor.application.ports import ReportReader
from lictor.domain.reports import ReportOf, StructureReport, structure_report


class StructureReader(ReportReader[StructureReport]):
    """Read each dead module; what counts against the refactor is the domain's to say."""

    def read(self, path: Path) -> ReportOf[StructureReport]:
        return json_report(path, structure_report)
