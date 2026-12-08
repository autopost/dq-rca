"""Per-seed randomization of scenario parameters.

A scenario value is either a literal or a one-key mapping that is resolved with the
scenario's random stream:

- ``{choice: [a, b, c]}``: one of the listed values
- ``{randint: [low, high]}``: an integer in ``[low, high]``
- ``{uniform: [low, high]}``: a float in ``[low, high]``, rounded to 2 decimals

Randomizing which column, which region and how large the shift is keeps a diagnoser
from fitting to fixed values (docs/evaluation.md).
"""

from random import Random
from typing import Any

_SPECS = frozenset({"choice", "randint", "uniform"})


def is_random_spec(value: object) -> bool:
    return isinstance(value, dict) and len(value) == 1 and next(iter(value)) in _SPECS


def resolve(value: Any, rng: Random) -> Any:
    """Resolve random specs in ``value``, recursing into mappings and lists."""
    if is_random_spec(value):
        ((kind, args),) = value.items()
        if kind == "choice":
            return rng.choice(list(args))
        low, high = args
        if kind == "randint":
            return rng.randint(int(low), int(high))
        return round(rng.uniform(float(low), float(high)), 2)
    if isinstance(value, dict):
        return {key: resolve(item, rng) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve(item, rng) for item in value]
    return value
