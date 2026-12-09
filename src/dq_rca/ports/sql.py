from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class ExplainResult:
    """Outcome of planning one statement: the plan lines, or the database's error."""

    plan: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


class SqlValidator(Protocol):
    """Plans a proposed statement in the warehouse without executing it (ADR-0020).

    The warehouse checks syntax, tables, columns and types against its live schema.
    Implementations must never apply the statement: DQ-RCA proposes, it does not apply
    (ADR-0013). The caller has already rejected anything but a single SELECT, INSERT,
    UPDATE or DELETE.
    """

    def explain(self, statement: str) -> ExplainResult: ...
