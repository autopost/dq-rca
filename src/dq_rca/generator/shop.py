"""The simulated e-commerce business: what *really* happened in each batch window.

The shop produces the true orders and payments. Source faults later change what the
source systems *deliver* (``faults``), never what happened: payments keep arriving for
orders that a broken orders feed did not deliver, as they would in reality.

The random stream depends only on the seed, not on the scenario, so every scenario with
the same seed shares an identical baseline. Distributions are stationary (no daily
seasonality); seasonal baselines are out of scope for detection (ADR-0012).
"""

import math
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from itertools import accumulate
from random import Random
from typing import Any

from dq_rca.generator.clock import SimClock

Record = dict[str, Any]

COUNTRY_WEIGHTS: dict[str, float] = {
    "US": 0.30,
    "GB": 0.14,
    "IE": 0.04,
    "DE": 0.16,
    "FR": 0.10,
    "ES": 0.08,
    "PL": 0.10,
    "UA": 0.08,
}

REGIONS: dict[str, tuple[str, ...]] = {
    "north_america": ("US",),
    "uk_ireland": ("GB", "IE"),
    "dach": ("DE",),
    "western_europe": ("FR", "ES"),
    "central_eastern_europe": ("PL", "UA"),
}
"""Partner feeds deliver orders per region; an outage drops one region."""

PAYMENT_METHODS: dict[str, float] = {"card": 0.70, "paypal": 0.20, "bank_transfer": 0.10}

ORDERS_PER_BATCH = 600
VOLUME_NOISE = 0.04
CUSTOMER_POOL = 5000
PAYMENT_RATE = 0.97
"""Share of orders with a payment in the same batch; the rest stay unpaid (null in staging)."""
CAPTURE_RATE = 0.95


@dataclass(frozen=True)
class BatchData:
    orders: list[Record]
    payments: list[Record]


class Shop:
    def __init__(self, seed: int, clock: SimClock) -> None:
        self._rng = Random(f"data:{seed}")
        self._clock = clock
        self._countries = list(COUNTRY_WEIGHTS)
        self._country_weights = list(accumulate(COUNTRY_WEIGHTS.values()))
        self._customers = [f"c{i:05d}" for i in range(CUSTOMER_POOL)]
        # Long-tailed: a few customers order often, most order rarely.
        self._customer_weights = list(accumulate(1 / (i + 1) ** 0.9 for i in range(CUSTOMER_POOL)))
        self._methods = list(PAYMENT_METHODS)
        self._method_weights = list(PAYMENT_METHODS.values())

    def batch(self, batch: int) -> BatchData:
        """Generate one batch. Must be called for batches in order: the stream is shared."""
        rng = self._rng
        window_start = self._clock.window_start(batch)
        window_seconds = self._clock.grain.total_seconds()
        count = round(ORDERS_PER_BATCH * rng.gauss(1, VOLUME_NOISE))

        orders: list[Record] = []
        payments: list[Record] = []
        for i in range(count):
            order_id = f"o-{batch:04d}-{i:04d}"
            created_at = window_start + timedelta(seconds=rng.uniform(0, window_seconds))
            amount = _money(min(rng.lognormvariate(math.log(60), 0.8), 9999.0))
            orders.append(
                {
                    "order_id": order_id,
                    "customer_id": rng.choices(self._customers, cum_weights=self._customer_weights)[
                        0
                    ],
                    "country": rng.choices(self._countries, cum_weights=self._country_weights)[0],
                    "amount": amount,
                    "currency": "EUR",
                    "created_at": created_at,
                }
            )
            if rng.random() < PAYMENT_RATE:
                payments.append(
                    {
                        "payment_id": f"p-{batch:04d}-{i:04d}",
                        "order_id": order_id,
                        "amount": amount,
                        "method": rng.choices(self._methods, weights=self._method_weights)[0],
                        "status": "captured" if rng.random() < CAPTURE_RATE else "failed",
                        "paid_at": created_at + timedelta(seconds=rng.uniform(5, 180)),
                    }
                )
        return BatchData(orders=orders, payments=payments)


def _money(value: float) -> Decimal:
    return Decimal(f"{value:.2f}")
