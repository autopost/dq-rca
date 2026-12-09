"""Drives detection and classification over time (ADR-0017).

L1+: run events trigger profiling; a per-batch watermark triggers classification.
L0: a timer profiles fixed time windows declared in the catalog.
"""

from dq_rca.runtime.detection import DetectionRuntime, RuntimeConfig

__all__ = ["DetectionRuntime", "RuntimeConfig"]
