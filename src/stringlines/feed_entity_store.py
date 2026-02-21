import datetime
import random
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb
import structlog

from stringlines.proto_definitions.py import FeedMessage


@dataclass
class StoreReader:
    in_path: Path

    _db: duckdb.DuckDBPyConnection = field(default_factory=duckdb.connect)

    def __post_init__(self):
        self.in_path = Path(self.in_path)

    def _relation(self):
        relation = (
            self._db.read_parquet(str(self.in_path / "*.parquet"))
            .sort(duckdb.ColumnExpression("last_generated"))
        )
        relation = relation.select("FeedMessage_proto", "url")
        return relation

    def __len__(self):
        return len(self._relation())

    def trips(self, *, parse_messages: bool = True):
        rel = self._relation()
        while row := rel.fetchone():
            msg, url = row
            # feed_msg.ParseFromString(msg)
            if parse_messages:
                yield FeedMessage.FromString(msg), url
            else:
                yield msg, url

    def __iter__(self):
        yield from self.trips()


if __name__ == "__main__":
    reader = StoreReader(in_path=Path("data-archives/"))
    for msg in reader:
        pass  # print(msg.header.timestamp)


@dataclass
class StoreWriter:
    out_path: Path
    max_records_per_shard: int = 10000
    uuid_length: int = 16

    _uuid: str | None = None
    _datestamp: str | None = None
    _db: Any = field(default_factory=lambda: duckdb.connect(":memory:"))
    _log: Any = field(default_factory=lambda: structlog.get_logger(__name__))
    _in_transaction: bool = False

    def __post_init__(self):
        self.out_path = Path(self.out_path)
        self._start_new_shard()

    def _start_new_shard(self):
        self.out_path.mkdir(parents=True, exist_ok=True)
        self._uuid = "".join(
            random.choices("abcdefghijklmnopqrstuvwxyz0123456789", k=self.uuid_length)
        )
        self._datestamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        self._db.sql(
            "CREATE TEMPORARY TABLE IF NOT EXISTS historical_proto (fetched_on TIMESTAMP, last_generated TIMESTAMP, url TEXT, agency_ns TEXT, FeedMessage_proto BLOB)"
        )
        self._db.sql("TRUNCATE historical_proto")
        self.log.info("New update shard")

    @property
    def log(self):
        return self._log.bind(current_shard_path=str(self.out_file))

    @property
    def out_file(self):
        return self.out_path / f"proto-{self._datestamp}-{self._uuid}.parquet"

    def __len__(self):
        return self._db.sql("SELECT COUNT(*) FROM historical_proto").fetchone()[0]

    def write(
        self,
        url: str,
        agency_ns: str,
        last_generated: datetime.datetime,
        message_data: bytes,
    ):
        assert self._in_transaction, "Writes must be done within a transaction context"
        self._db.sql(
            "INSERT INTO historical_proto VALUES (now(), ?, ?, ?, ?)",
            params=[last_generated, url, agency_ns, message_data],
        )

    @contextmanager
    def transaction(self):
        self._in_transaction = True
        try:
            yield
        finally:
            self._in_transaction = False

            self._db.sql(
                """
                COPY historical_proto TO ? (
                    FORMAT PARQUET,
                    COMPRESSION zstd,
                    COMPRESSION_LEVEL 14
                )
                """,
                params=[str(self.out_file)],
            )
            self.log.info("Wrote shard to disk", record_count=len(self))
        if len(self) >= self.max_records_per_shard:
            self._start_new_shard()
