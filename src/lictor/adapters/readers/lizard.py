"""lizard's CSV reader: every function `lizard --csv` measured, as a complexity report (0.36.0)."""

from pathlib import Path

from lictor.adapters.readers.files import json_text, report_bytes
from lictor.application.ports import ReportReader
from lictor.domain.reports import ComplexityReport, ReportOf, lizard_report


class LizardReader(ReportReader[ComplexityReport]):
    """Read each function and its value; which are above the limit is the domain's to say."""

    def read(self, path: Path) -> ReportOf[ComplexityReport]:
        raw = report_bytes(path)
        if not isinstance(raw, bytes):
            return raw
        text = json_text(raw)  # lizard writes UTF-8, as JSON is
        return text if not isinstance(text, str) else lizard_report(text)
