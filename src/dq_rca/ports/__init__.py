"""Ports: the interfaces through which DQ-RCA talks to the outside world (ADR-0011).

Ports are owned by the core and expressed in domain types. Adapters in ``dq_rca.adapters``
implement them. Nothing in the core imports an adapter, so a host platform is integrated
by adding adapters, never by changing the core. See docs/integration.md.

External inputs and outputs:
    WarehouseProfiler, RowSampler, RunEventSource, ChangeEventSource, CatalogSource,
    IncidentSink, HumanGate, SqlValidator
DQ-RCA's own state and time:
    StateStore, Clock
"""

from dq_rca.ports.catalog import CatalogSource
from dq_rca.ports.changes import ChangeEventSource
from dq_rca.ports.clock import Clock
from dq_rca.ports.human import HumanGate
from dq_rca.ports.runs import RunEventSource
from dq_rca.ports.sampler import RowSampler
from dq_rca.ports.sinks import IncidentSink
from dq_rca.ports.sql import ExplainResult, SqlValidator
from dq_rca.ports.store import StateStore
from dq_rca.ports.warehouse import WarehouseProfiler

__all__ = [
    "CatalogSource",
    "ChangeEventSource",
    "Clock",
    "ExplainResult",
    "HumanGate",
    "IncidentSink",
    "RowSampler",
    "RunEventSource",
    "SqlValidator",
    "StateStore",
    "WarehouseProfiler",
]
