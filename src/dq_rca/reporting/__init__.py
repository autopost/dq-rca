"""Incident report rendering (build step 4).

Renders ``IncidentReport`` as Markdown, including the evidence trail and an explicit
statement of the integration level and its limitations.
"""

from dq_rca.reporting.markdown import render_markdown

__all__ = ["render_markdown"]
