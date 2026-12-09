"""LangGraph checkpointer in DQ-RCA's own store (the ``dq`` schema).

``PostgresSaver`` needs its own connection (autocommit, dict rows). Its tables live in
``dq`` next to the rest of DQ-RCA's state, so resetting the state clears paused threads.

Checkpoints hold domain models. They are deserialized against an explicit allow-list
(LangGraph's safe built-ins plus ``dq_rca.domain``), not LangGraph's permissive default,
which accepts any importable type and is being phased out.
"""

from enum import Enum
from inspect import isclass

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg.rows import DictRow, dict_row
from pydantic import BaseModel

from dq_rca import domain


def checkpoint_serializer() -> JsonPlusSerializer:
    types = [
        obj for obj in vars(domain).values() if isclass(obj) and issubclass(obj, BaseModel | Enum)
    ]
    return JsonPlusSerializer(allowed_msgpack_modules=types)


def postgres_checkpointer(database_url: str) -> PostgresSaver:
    conn: psycopg.Connection[DictRow] = psycopg.connect(
        database_url, autocommit=True, row_factory=dict_row, options="-c search_path=dq"
    )
    saver = PostgresSaver(conn, serde=checkpoint_serializer())
    saver.setup()
    return saver
