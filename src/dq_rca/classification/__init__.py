"""Anomaly-Classifier: correlation and severity (build step 3).

Deterministic (ADR-0002). Correlates findings of one batch into incidents over lineage,
picks the most upstream dataset as origin, derives effective tier and blast radius, and
assigns severity from a table. At L0 (no lineage) it emits one incident per dataset.
"""

from dq_rca.classification.classifier import SEVERITY, classify
from dq_rca.classification.dedup import Continuation, split_ongoing

__all__ = ["SEVERITY", "Continuation", "classify", "split_ongoing"]
