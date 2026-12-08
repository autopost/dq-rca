"""Shared base types for domain contracts."""

import re
from datetime import timedelta
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict


class DomainModel(BaseModel):
    """Base class for every contract exchanged between DQ-RCA components.

    Contracts are immutable value objects and reject unknown fields, so a typo in an
    agent's structured output or in a YAML file fails loudly instead of being dropped.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")


_DURATION = re.compile(r"^\s*(\d+)\s*([smhd])\s*$")
_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}


def _parse_duration(value: Any) -> Any:
    """Accept compact durations such as ``"90s"``, ``"30m"``, ``"2h"`` or ``"1d"``."""
    if isinstance(value, str) and (match := _DURATION.match(value)):
        amount, unit = match.groups()
        return timedelta(**{_UNITS[unit]: int(amount)})
    return value


Duration = Annotated[timedelta, BeforeValidator(_parse_duration)]
"""A ``timedelta`` that also accepts compact strings used in the catalog YAML."""
