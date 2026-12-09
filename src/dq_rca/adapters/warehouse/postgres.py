"""``WarehouseProfiler`` for PostgreSQL: aggregate queries only, never row data (ADR-0012).

One pass computes row count, null rates, distinct counts and numeric statistics
(min, max, mean, p05/p50/p95) for every column. Low-cardinality text columns get a
second, grouped query for their top value shares. Exact aggregates are fine at demo
volume; warehouse adapters for Snowflake or BigQuery would use approximate ones
(HLL distinct counts, t-digest quantiles).
"""

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal

import psycopg
from psycopg import Connection, Rollback, sql
from pydantic import JsonValue

from dq_rca.domain import BatchRef, ColumnProfile, ColumnSchema, DatasetProfile, DatasetSpec
from dq_rca.ports import Clock, ExplainResult

NUMERIC_TYPES = frozenset({"smallint", "integer", "bigint", "numeric", "real", "double precision"})
TEXT_TYPES = frozenset({"text", "character varying", "character"})


class PostgresProfiler:
    def __init__(
        self,
        conn: Connection,
        clock: Clock,
        *,
        batch_column: str = "batch_id",
        top_k: int = 10,
        max_categories: int = 50,
    ) -> None:
        self._conn = conn
        self._clock = clock
        self._batch_column = batch_column
        self._top_k = top_k
        self._max_categories = max_categories

    def profile(self, dataset: str, spec: DatasetSpec, batch: BatchRef) -> DatasetProfile:
        table = _table(dataset)
        columns = table_schema(self._conn, dataset)
        time_column = spec.batch.time_column if spec.batch else None
        technical = {self._batch_column, time_column}
        profiled = [c for c in columns if c.name not in technical]
        where, params = batch_filter(batch, time_column, self._batch_column)

        row_count, column_profiles = self._aggregate(table, profiled, where, params)
        latest = None
        if time_column is not None:
            row = self._conn.execute(
                sql.SQL("SELECT max({}) FROM {}").format(sql.Identifier(time_column), table)
            ).fetchone()
            latest = row[0] if row else None
        return DatasetProfile(
            dataset=dataset,
            batch=batch,
            profiled_at=self._clock.now(),
            row_count=row_count,
            latest_record_at=latest,
            columns=columns,
            column_profiles=column_profiles,
        )

    def _aggregate(
        self,
        table: sql.Identifier,
        columns: Sequence[ColumnSchema],
        where: sql.Composable,
        params: dict[str, object],
    ) -> tuple[int, dict[str, ColumnProfile]]:
        select: list[sql.Composable] = [sql.SQL("count(*)")]
        for column in columns:
            name = sql.Identifier(column.name)
            select += [
                sql.SQL("count({})").format(name),
                sql.SQL("count(DISTINCT {})").format(name),
            ]
            if column.data_type in NUMERIC_TYPES:
                value = sql.SQL("{}::float8").format(name)
                select += [
                    sql.SQL("min({})").format(value),
                    sql.SQL("max({})").format(value),
                    sql.SQL("avg({})").format(value),
                    sql.SQL(
                        "percentile_cont(ARRAY[0.05, 0.5, 0.95]) WITHIN GROUP (ORDER BY {})"
                    ).format(value),
                ]
        query = sql.SQL("SELECT {} FROM {} WHERE {}").format(
            sql.SQL(", ").join(select), table, where
        )
        row = self._conn.execute(query, params).fetchone()
        assert row is not None
        values = iter(row)
        row_count = int(next(values))
        profiles: dict[str, ColumnProfile] = {}
        for column in columns:
            non_null, distinct = int(next(values)), int(next(values))
            stats: dict[str, object] = {}
            if column.data_type in NUMERIC_TYPES:
                low, high, mean, quantiles = (next(values) for _ in range(4))
                p05, p50, p95 = quantiles if quantiles is not None else (None, None, None)
                stats = {"min": low, "max": high, "mean": mean, "p05": p05, "p50": p50, "p95": p95}
            if row_count == 0:
                continue
            if column.data_type in TEXT_TYPES and 0 < distinct <= self._max_categories:
                stats["top_values"] = self._top_values(table, column.name, where, params, non_null)
            profiles[column.name] = ColumnProfile.model_validate(
                {
                    "name": column.name,
                    "null_rate": 1 - non_null / row_count,
                    "distinct_count": distinct,
                    **stats,
                }
            )
        return row_count, profiles

    def _top_values(
        self,
        table: sql.Identifier,
        column: str,
        where: sql.Composable,
        params: dict[str, object],
        non_null: int,
    ) -> dict[str, float]:
        name = sql.Identifier(column)
        query = sql.SQL(
            "SELECT {name}, count(*) FROM {table} WHERE {where} AND {name} IS NOT NULL "
            "GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT %(top_k)s"
        ).format(name=name, table=table, where=where)
        rows = self._conn.execute(query, {**params, "top_k": self._top_k}).fetchall()
        return {str(value): count / non_null for value, count in rows}


def batch_filter(
    batch: BatchRef, time_column: str | None, batch_column: str
) -> tuple[sql.Composable, dict[str, object]]:
    """Rows of one batch: a time window at L0, a batch id at L1+."""
    if batch.window_start is not None and batch.window_end is not None:
        if time_column is None:
            raise ValueError("a time-window batch needs a time column in the catalog")
        column = sql.Identifier(time_column)
        return (
            sql.SQL("{} >= %(start)s AND {} < %(end)s").format(column, column),
            {"start": batch.window_start, "end": batch.window_end},
        )
    return (
        sql.SQL("{} = %(batch_id)s").format(sql.Identifier(batch_column)),
        {"batch_id": batch.batch_id},
    )


def table_schema(conn: Connection, dataset: str) -> list[ColumnSchema]:
    schema, table = dataset.split(".", 1)
    rows = conn.execute(
        "SELECT column_name, data_type, is_nullable = 'YES' FROM information_schema.columns "
        "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
        (schema, table),
    ).fetchall()
    if not rows:
        raise LookupError(f"dataset {dataset!r} does not exist in the warehouse")
    return [ColumnSchema(name=n, data_type=t, nullable=nullable) for n, t, nullable in rows]


def _table(dataset: str) -> sql.Identifier:
    schema, table = dataset.split(".", 1)
    return sql.Identifier(schema, table)


class PostgresRowSampler:
    """``RowSampler`` for PostgreSQL: a few rows of one batch, requested columns only."""

    def __init__(self, conn: Connection, *, batch_column: str = "batch_id") -> None:
        self._conn = conn
        self._batch_column = batch_column

    def sample(
        self,
        dataset: str,
        spec: DatasetSpec,
        batch: BatchRef,
        columns: Sequence[str],
        limit: int,
    ) -> list[dict[str, JsonValue]]:
        known = {c.name for c in table_schema(self._conn, dataset)}
        selected = [c for c in columns if c in known]
        if not selected:
            return []
        where, params = batch_filter(
            batch, spec.batch.time_column if spec.batch else None, self._batch_column
        )
        query = sql.SQL("SELECT {} FROM {} WHERE {} ORDER BY 1 LIMIT %(limit)s").format(
            sql.SQL(", ").join(map(sql.Identifier, selected)), _table(dataset), where
        )
        rows = self._conn.execute(query, {**params, "limit": limit}).fetchall()
        return [{c: _plain(v) for c, v in zip(selected, row, strict=True)} for row in rows]


def _plain(value: object) -> JsonValue:
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, date | datetime):
        return value.isoformat()
    return str(value)


class PostgresSqlValidator:
    """``SqlValidator`` for PostgreSQL: ``EXPLAIN`` in a read-only transaction, rolled back.

    ``EXPLAIN`` without ``ANALYZE`` plans a statement without running it, and Postgres
    accepts it for INSERT, UPDATE and DELETE in a read-only transaction while refusing
    to execute them. So even a statement that slipped past the policy check could not
    change data. Needs an autocommit connection, so the transaction is our own.
    """

    def __init__(self, conn: Connection, *, timeout: str = "5s") -> None:
        self._conn = conn
        self._timeout = timeout

    def explain(self, statement: str) -> ExplainResult:
        try:
            with self._conn.transaction():
                self._conn.execute("SET TRANSACTION READ ONLY")
                self._conn.execute(
                    sql.SQL("SET LOCAL statement_timeout = {}").format(sql.Literal(self._timeout))
                )
                rows = self._conn.execute(
                    sql.SQL("EXPLAIN (VERBOSE) ") + sql.SQL(statement)
                ).fetchall()
                raise Rollback()
        except Rollback:
            pass
        except psycopg.Error as error:
            return ExplainResult(error=_database_error(error))
        return ExplainResult(plan=[str(row[0]) for row in rows])


def _database_error(error: psycopg.Error) -> str:
    message = error.diag.message_primary or str(error).strip().splitlines()[0]
    if error.diag.message_hint:
        message += f" (hint: {error.diag.message_hint})"
    return message
