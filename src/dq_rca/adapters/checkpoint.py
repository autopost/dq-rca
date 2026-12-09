"""LangGraph checkpointer in DQ-RCA's own store (the ``dq`` schema).

``PostgresSaver`` needs its own connection (autocommit, dict rows). Its tables live in
``dq`` next to the rest of DQ-RCA's state, so resetting the state clears paused threads.
"""

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import DictRow, dict_row


def postgres_checkpointer(database_url: str) -> PostgresSaver:
    conn: psycopg.Connection[DictRow] = psycopg.connect(
        database_url, autocommit=True, row_factory=dict_row, options="-c search_path=dq"
    )
    saver = PostgresSaver(conn)
    saver.setup()
    return saver
