"""``PostgresSqlValidator`` against the simulated warehouse: plans, never executes."""

from pathlib import Path

import psycopg
import pytest

from dq_rca.adapters.warehouse.postgres import PostgresSqlValidator
from dq_rca.agents.sql_policy import writes
from dq_rca.generator.simulation import reset

pytestmark = pytest.mark.integration


@pytest.fixture
def validator(conn: psycopg.Connection, repo_root: Path) -> PostgresSqlValidator:
    reset(conn, repo_root / "sql")
    conn.execute(
        "INSERT INTO raw.orders (order_id, customer_id, created_at, batch_id) "
        "VALUES ('o1', 'c1', now(), 'b0001')"
    )
    return PostgresSqlValidator(conn)


def test_dml_is_planned_and_not_executed(
    validator: PostgresSqlValidator, conn: psycopg.Connection
) -> None:
    result = validator.explain("DELETE FROM raw.orders WHERE batch_id = 'b0001'")

    assert result.ok
    assert writes(result.plan) == [("delete", "raw.orders")]
    assert conn.execute("SELECT count(*) FROM raw.orders").fetchone() == (1,)
    assert conn.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


def test_unknown_column_is_reported_by_the_warehouse(validator: PostgresSqlValidator) -> None:
    result = validator.explain("UPDATE raw.orders SET cust_id = 'x'")
    assert result.error == 'column "cust_id" of relation "orders" does not exist'


def test_a_smuggled_statement_cannot_write(
    validator: PostgresSqlValidator, conn: psycopg.Connection
) -> None:
    # The policy rejects semicolons first; this checks the second layer on its own.
    result = validator.explain("SELECT 1; DROP TABLE raw.orders")

    assert result.error is not None
    assert "read-only transaction" in result.error
    assert conn.execute("SELECT to_regclass('raw.orders')").fetchone() == ("raw.orders",)
