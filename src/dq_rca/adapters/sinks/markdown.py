"""``IncidentSink`` implementations for the demo: Markdown files, and a list for tests."""

import re
from pathlib import Path

from dq_rca.domain import IncidentReport
from dq_rca.reporting import render_markdown


class MarkdownFileSink:
    """Writes one Markdown file per incident; a re-published report overwrites it."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def publish(self, report: IncidentReport) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", report.incident.incident_id)
        (self.directory / f"{name}.md").write_text(render_markdown(report))


class ListSink:
    def __init__(self) -> None:
        self.reports: list[IncidentReport] = []

    def publish(self, report: IncidentReport) -> None:
        self.reports.append(report)
