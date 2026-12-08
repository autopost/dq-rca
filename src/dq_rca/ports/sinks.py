from typing import Protocol

from dq_rca.domain import IncidentReport


class IncidentSink(Protocol):
    """Delivers a finished incident report to people.

    Implementations: Markdown file and stdout (demo); Slack, PagerDuty, Jira (documented).
    """

    def publish(self, report: IncidentReport) -> None: ...
