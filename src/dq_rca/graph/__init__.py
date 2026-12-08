"""LangGraph orchestration (build step 4).

Run graph: profile -> monitor -> classify -> fan-out (``Send``) -> report.
Incident subgraph: prefetch -> diagnose <-> grounding check -> [HITL #1] ->
propose <-> validate -> [HITL #2] -> report. Every loop has a retry budget; exhaustion
escalates (ADR-0013). Graph state is a TypedDict carrying domain models (ADR-0014).
"""
