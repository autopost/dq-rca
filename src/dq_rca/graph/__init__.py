"""LangGraph orchestration (build step 4, ADR-0019).

One incident graph thread per incident (``thread_id = incident_id``), started by the
detection runtime when it opens an incident:

    prefetch -> diagnose <-> tools -> ground -> [HITL #1] -> (propose <-> validate ->
    [HITL #2]) -> report

Every loop has a budget; exhaustion escalates (ADR-0013). Graph state is a TypedDict
carrying domain models (ADR-0014). Detection and classification stay plain code.
"""
