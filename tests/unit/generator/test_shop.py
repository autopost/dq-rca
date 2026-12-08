from dq_rca.generator.clock import SimClock
from dq_rca.generator.shop import Shop


def test_same_seed_produces_the_same_data() -> None:
    first, second = Shop(1, SimClock()), Shop(1, SimClock())
    assert [first.batch(n) for n in range(3)] == [second.batch(n) for n in range(3)]


def test_different_seeds_differ() -> None:
    assert Shop(1, SimClock()).batch(0) != Shop(2, SimClock()).batch(0)


def test_records_fall_inside_their_batch_window() -> None:
    clock = SimClock()
    data = Shop(1, clock).batch(5)

    assert all(
        clock.window_start(5) <= order["created_at"] < clock.window_end(5) for order in data.orders
    )


def test_payments_reference_orders_and_some_orders_stay_unpaid() -> None:
    data = Shop(1, SimClock()).batch(0)
    order_ids = {order["order_id"] for order in data.orders}

    assert {payment["order_id"] for payment in data.payments} <= order_ids
    assert 0.9 < len(data.payments) / len(data.orders) < 1.0
