from dataclasses import dataclass
from contextlib import contextmanager
import datetime
import random
from pathlib import Path

import duckdb
import structlog

@dataclass
class StoreWriter:
    out_path: Path
    max_records_per_shard: int = 10000
    uuid_length: int = 16

    _uuid: str|None = None
    _datestamp: str|None = None
    _db: duckdb.DuckDBPyConnection|None = None
    _log: structlog.BoundLogger|None = None
    _in_transaction: bool = False

    def _start_new_shard(self):
        self.out_path.mkdir(parents=True, exist_ok=True)
        self._uuid = "".join(random.choices("abcdefghijklmnopqrstuvwxyz0123456789", k=self.uuid_length))
        self._datestamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        if self._db is None:
            self._db = duckdb.connect(":memory:")
        self._db.sql("CREATE TEMPORARY TABLE IF NOT EXISTS historical_proto (fetched_on TIMESTAMP, last_generated TIMESTAMP, url TEXT, FeedMessage_proto BLOB)")
        self._db.sql("TRUNCATE historical_proto")
        self.log.info("New update shard")

    @property
    def log(self):
        if self._log is None:
            self._log = structlog.get_logger(__name__)
        return self._log.bind(current_shard_path=str(self.out_file))

    @property
    def out_file(self):
        if self._datestamp is None or self._uuid is None:
            self._start_new_shard()
        return self.out_path / f"proto-{self._datestamp}-{self._uuid}.parquet"

    @property
    def record_count(self):
        if self._db is None:
            self._start_new_shard()
        return self._db.sql("SELECT COUNT(*) FROM historical_proto").fetchone()[0]

    def write(self, url: str, last_generated: datetime.datetime, message_data: bytes):
        assert self._in_transaction, "Writes must be done within a transaction context"
        self._db.sql("INSERT INTO historical_proto VALUES (now(), ?, ?, ?)", params=[last_generated, url, message_data])

    @contextmanager
    def transaction(self):
        if self._db is None:
            self._start_new_shard()
        self._in_transaction = True
        try:
            yield
        finally:
            self._in_transaction = False

            self._db.sql(f"""
                COPY historical_proto TO ? (
                    FORMAT PARQUET,
                    COMPRESSION zstd,
                    COMPRESSION_LEVEL 14
                )
                """, params=[str(self.out_file)])
            self.log.info("Wrote shard to disk", record_count=self.record_count)
        if self.record_count >= self.max_records_per_shard:
            self._start_new_shard()