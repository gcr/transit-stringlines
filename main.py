#!/usr/bin/env -S uv run

import datetime
from pathlib import Path
from typing import Literal

import duckdb
import pyarrow as pa
from cyclopts import App
from nyct_gtfs import NYCTFeed, Trip
from pydantic import BaseModel
from pydantic_to_pyarrow import get_pyarrow_schema
from tqdm.auto import tqdm

app = App()


class StopTimeEvent(BaseModel):
    delay: int | None
    time: datetime.datetime
    uncertainty: int | None


class StopUpdate(BaseModel):
    stop_id: str
    arrival: StopTimeEvent | None
    departure: StopTimeEvent | None

    actual_track: str | None
    scheduled_track: str | None


class TripUpdate(BaseModel):
    start_date: datetime.date
    trip_id: str
    route_id: str
    nyc_train_id: str | None

    current_stop_sequence_index: int | None

    last_generated: datetime.datetime
    last_position_update: datetime.datetime | None

    location_stop_id: str | None
    location_status: Literal["INCOMING_AT", "STOPPED_AT", "IN_TRANSIT_TO"] | None

    past_stops: list[StopUpdate]
    upcoming_stops: list[StopUpdate]

    @classmethod
    def from_nyct_feed(cls, feed: NYCTFeed) -> list["TripUpdate"]:
        result = []
        trip: Trip
        for trip in feed.trips:
            upcoming_stops = []
            for stop_time in trip.stop_time_updates:
                arrival = None
                if stop_time.arrival is not None:
                    arrival = StopTimeEvent(
                        delay=stop_time._stop_time_update.arrival.delay,
                        time=stop_time.arrival,
                        uncertainty=stop_time._stop_time_update.arrival.uncertainty,
                    )
                departure = None
                if stop_time.departure is not None:
                    departure = StopTimeEvent(
                        delay=stop_time._stop_time_update.departure.delay,
                        time=stop_time.departure,
                        uncertainty=stop_time._stop_time_update.departure.uncertainty,
                    )
                upcoming_stops.append(
                    StopUpdate(
                        stop_id=stop_time.stop_id,
                        arrival=arrival,
                        departure=departure,
                        actual_track=stop_time.actual_track,
                        scheduled_track=stop_time.scheduled_track,
                    )
                )
            tripupdate = TripUpdate(
                start_date=trip.start_date,
                trip_id=trip.trip_id,
                route_id=trip.route_id,
                nyc_train_id=trip.nyc_train_id,
                current_stop_sequence_index=trip.current_stop_sequence_index,
                last_generated=feed.last_generated,
                last_position_update=trip.last_position_update,
                location_stop_id=trip.location,
                location_status=trip.location_status,
                past_stops=[],
                upcoming_stops=upcoming_stops,
            )
            result.append(tripupdate)
        return result


@app.command
def update(
    db_path: Path = Path("trips_history.duckdb"),
):
    db = duckdb.connect(db_path)
    for feed_path in tqdm(set(NYCTFeed._train_to_url.values())):
        trips = TripUpdate.from_nyct_feed(NYCTFeed(feed_path))
        trips_table = pa.Table.from_pylist(
            [trip.model_dump() for trip in trips],
            schema=get_pyarrow_schema(TripUpdate, allow_losing_tz=True),
        )
        db.sql("CREATE TABLE IF NOT EXISTS trips_history AS FROM trips_table WITH NO DATA")
        db.sql("INSERT INTO trips_history BY NAME FROM trips_table")


@app.command
def to_pq(
    db_path: Path = Path("trips_history.duckdb"),
    pq_path: Path = Path("trips_history.parquet"),
):
    db = duckdb.connect(db_path)
    db.sql(f"COPY (from trips_history order by (trip_id, start_date, last_generated)) TO ? (FORMAT 'parquet', COMPRESSION 'zstd', COMPRESSION_LEVEL 15, OVERWRITE)", params=[str(pq_path)])
    #db.sql(f"COPY (from trips_history order by (trip_id, start_date, last_generated)) TO ? (FORMAT 'parquet', COMPRESSION 'uncompressed', OVERWRITE)", params=[str(pq_path)])

@app.command
def compact(
    db_in: Path = Path("trips_history.duckdb"),
    db_out: Path = Path("trips_history_ordered.duckdb"),
):
    db = duckdb.connect(db_in)
    if db_out.exists():
        db_out.unlink()
    db.sql(f"ATTACH '{str(db_out)}' AS db2")
    rel = db.sql("FROM trips_history ORDER BY (trip_id, start_date, last_generated)")
    db.sql("CREATE OR REPLACE TABLE db2.trips_history AS FROM rel")



if __name__ == "__main__":
    app()
