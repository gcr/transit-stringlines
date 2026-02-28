#!/usr/bin/env -S uv run

from collections import defaultdict
import datetime
import itertools
from pathlib import Path
from time import sleep
from typing import Annotated

import requests
import structlog
from cyclopts import App, Parameter
from tqdm.rich import tqdm

from compression import zstd
from stringlines import agency_feed_parser
from stringlines.feed_entity_store import StoreReader, StoreWriter
from stringlines.proto_definitions.py import FeedMessage
from stringlines.proto_definitions.py.current_trip_pb2 import CurrentTrip, PublicTransitStatus

logger = structlog.get_logger(__name__)
app = App()


AGENCIES = [agency_feed_parser.NYCTAgencyFeedParser()]


@app.command
def update(
    out_path: Path = Path("data-archives/"),
    sleep_time: int = 30,
    max_records_per_shard: int = 4096,
):
    log = structlog.get_logger(__name__)
    store = StoreWriter(out_path=out_path, max_records_per_shard=max_records_per_shard)
    while True:
        with store.transaction():
            for gtfsrt_config in AGENCIES:
                try:
                    feeds = list(gtfsrt_config.latest_feed_messages())
                except Exception as e:
                    logger.error("Failed to fetch feed", error=str(e))
                    continue
                for feed_msg, url in feeds:
                    message_buf = feed_msg.SerializeToString()
                    last_generated = datetime.datetime.fromtimestamp(
                        feed_msg.header.timestamp
                    )

                    store.write(
                        url=url,
                        last_generated=last_generated,
                        agency_ns=gtfsrt_config.agency_ns,
                        message_data=message_buf,
                    )
                    logger.info("Fetched feed", last_generated=str(last_generated))
        sleep(sleep_time)


@app.command
def update_current(
    store_path: Path = Path("data-archives/"),
    out_path: Path = Path("current-trips.proto.zstd"),
    max_trips: Annotated[int | None,
                         Parameter(alias="-n")] = None,
):
    store = StoreReader(in_path=store_path)
    parser = agency_feed_parser.NYCTAgencyFeedParser()

    if out_path.exists():
        status = PublicTransitStatus.FromString(zstd.decompress(out_path.read_bytes()))
        timestamp = datetime.datetime.fromtimestamp(status.timestamp)
        n_feed_messages_parsed = status.n_feed_messages_parsed
        trips = {trip.key: trip for trip in status.current_trips}
        logger.info(
            "Loaded existing public transit status",
            n_trips=len(trips),
            n_feed_messages_parsed=n_feed_messages_parsed,
            file_timestamp=status.timestamp,
            file_timestamp_readable=timestamp.isoformat(),
        )
    else:
        trips = {}
        timestamp = datetime.datetime.fromtimestamp(0)
        n_feed_messages_parsed = 0
    prev_n_trips = len(trips)
    feed_messages = list(store.trips(
        parse_messages=False,
    ))
    feed_messages = feed_messages[n_feed_messages_parsed:]
    if max_trips is not None:
        feed_messages = feed_messages[:max_trips]
    for feed_msg, url in tqdm(feed_messages, desc="Parsing feed messages", unit="FeedMessage protos"):
        if "api-endpoint.mta.info" in url:
            n_feed_messages_parsed += 1
            feed_msg = FeedMessage.FromString(feed_msg)
            for trip in parser.parse_trips([feed_msg]):
                trips[trip.key] = parser.merge(trips.get(trip.key), trip, ignore_older=True)
    status = PublicTransitStatus()
    status.timestamp = max(trip.fetch_timestamp for trip in trips.values())
    status.n_feed_messages_parsed = n_feed_messages_parsed
    for trip in trips.values():
        status.current_trips.append(trip)

    status.stops.extend(parser.fetch_stop_list())
    out_path.write_bytes(zstd.compress(status.SerializeToString(), level=19))
    logger.info(
        "Wrote updated public transit status",
        old_n_trips=prev_n_trips,
        new_n_trips=len(status.current_trips),
        n_feed_messages_parsed=n_feed_messages_parsed,
        out_path=str(out_path),
        file_timestamp=status.timestamp,
        file_timestamp_readable=datetime.datetime.fromtimestamp(status.timestamp).isoformat(),
    )

if __name__ == "__main__":
    app()
