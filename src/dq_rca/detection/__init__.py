"""Monitor: deterministic checks over profiles (build step 3).

Declared checks come from data contracts; learned checks compare a profile with a
rolling median/MAD baseline of previous profiles (ADR-0018). No LLM: numeric detection
is never delegated to an LLM (ADR-0012).
"""

from dq_rca.detection.config import DetectionConfig
from dq_rca.detection.declared import declared_findings
from dq_rca.detection.learned import learned_findings, missing_output_finding
from dq_rca.detection.monitor import Monitor

__all__ = [
    "DetectionConfig",
    "Monitor",
    "declared_findings",
    "learned_findings",
    "missing_output_finding",
]
