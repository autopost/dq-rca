import os
from collections.abc import Iterator

import psycopg
import pytest

DATABASE_URL = os.environ.get(
    "DQ_RCA_DATABASE_URL", "postgresql://dq_rca:dq_rca@localhost:5432/dq_rca"
)


@pytest.fixture
def conn() -> Iterator[psycopg.Connection]:
    with psycopg.connect(DATABASE_URL, autocommit=True, options="-c TimeZone=UTC") as conn:
        yield conn
