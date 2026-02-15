#!/usr/bin/env -S uv run

import duckdb
import pyarrow as pa
from pydantic import BaseModel
from pydantic_to_pyarrow import get_pyarrow_schema


def ensure_model_table(model: type[BaseModel], connection: duckdb.DuckDBPyConnection, table_name: str | None = None, allow_losing_tz: bool = False) -> None:
    if table_name is None:
        table_name = model.__name__

    schema = get_pyarrow_schema(model, allow_losing_tz=allow_losing_tz)
    table = pa.Table.from_batches([], schema=schema)
    connection.sql(f"CREATE TABLE IF NOT EXISTS {table_name} AS SELECT * FROM table")