#!/usr/bin/env -S uv run

from collections import OrderedDict
import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Literal

import duckdb
import pyarrow as pa
from cyclopts import App
from nyct_gtfs import NYCTFeed, Trip
from pydantic import BaseModel
from pydantic_to_pyarrow import get_pyarrow_schema
from tqdm.rich import tqdm
import structlog

logger = structlog.get_logger(__name__)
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

    all_stops: list[StopUpdate]
    "The train has departed these stations."
    scheduled_stops: list[StopUpdate]
    "The train has not yet departed these stations. (Could be sitting at the first one if location_status is STOPPED_AT)"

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
                all_stops=[],
                scheduled_stops=upcoming_stops,
            )
            result.append(tripupdate)
        return result


def merge_trip_updates(old: TripUpdate, new: TripUpdate, verbose: bool = False) -> TripUpdate:
    """
    Add historic trip information from `old` into `new`, returning a shallow copy of `new`.

    See https://github.com/ResidentMario/gtfs-tripify/blob/f47debcc9bf2056aa607960f3cf42db5e308dcd8/gtfs_tripify/tripify.py#L1-L10
    """
    log = logger.bind(trip_id=old.trip_id, trip_start_date=str(old.start_date)) #, old=old.model_dump(), new=new.model_dump())
    assert old.trip_id == new.trip_id
    assert old.start_date == new.start_date
    assert new.all_stops == []

    if old.scheduled_stops == []:
        # degenerate
        result = new.model_copy(deep=False)
        result.all_stops = old.all_stops
        return result

    if old.last_generated > new.last_generated:
        log.error("Old update generated after new update", old_last_generated=old.last_generated, new_last_generated=new.last_generated, old_last_position_update=old.last_position_update, new_last_position_update=new.last_position_update)
        raise ValueError("old update generated after new update")
    # if old.last_position_update is not None and new.last_position_update is not None and old.last_position_update > new.last_position_update:
    #    print("Generated")
    #    print(old.last_generated, new.last_generated)
    #    print("Position updated")
    #    print(old.last_position_update, new.last_position_update)
    #    raise ValueError("old update has position update after new update")

    if verbose:
        from rich import print
        print(f"\nmerging {old.trip_id!r} on {old.start_date}")
        print(f"old:"
              f" {' '.join(stop.stop_id for stop in old.all_stops)}"
              f" <- {old.location_stop_id}"
              )
        print(f"new:"
              f" {' '.join(stop.stop_id for stop in new.all_stops)}"
              f" <- {new.location_stop_id}"
        )

    replace_from_stopid = None
    if len(new.scheduled_stops) > 0:
        replace_from_stopid = new.scheduled_stops[0].stop_id

    # Update the old schedule by replacing the suffix starting at the first upcoming stop.
    # Old: A, B, C, D, E
    # New: C', D', F'
    # Result: A, B, C', D', F'
    # Old schedule contains all stops, new schedule only contains future scheduled stops.
    old_schedule = old.all_stops
    new_schedule = new.scheduled_stops
    updated_schedule = []
    opcodes = SequenceMatcher(a=[stop.stop_id for stop in old_schedule], b=[stop.stop_id for stop in new_schedule]).get_opcodes()
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            # use new arrival times etc
            for stop in new_schedule[j1:j2]:
                updated_schedule.append(stop)
        elif tag == 'replace':
            log.info("Station reroute", old_slice=' '.join(stop.stop_id for stop in old_schedule[i1:i2]), new_slice=' '.join(stop.stop_id for stop in new_schedule[j1:j2]))
            # If the new scheduled stops doesn't include the current location, we need to add it manually
            new_stop_ids = {stop.stop_id for stop in new_schedule[j1:j2]}
            for stop in old_schedule[i1:i2]:
                if stop.stop_id == new.location_stop_id and stop.stop_id not in new_stop_ids:
                    log.warn("Refusing to reroute current location stop", stop_id=stop.stop_id)
                    updated_schedule.append(stop)
            for stop in new_schedule[j1:j2]:
                updated_schedule.append(stop)
        elif tag in ("delete"):
            if j1 == 0:
                # add previous stops from old schedule until the first upcoming stop in the new schedule
                for stop in old_schedule[i1:i2]:
                    updated_schedule.append(stop)
            else:
                log.info("Stations skipped", skipped_stations=' '.join(stop.stop_id for stop in old_schedule[i1:i2]))
                # If the new scheduled stops doesn't include the current location, we need to add it manually
                for stop in old_schedule[i1:i2]:
                    if stop.stop_id == new.location_stop_id:
                        updated_schedule.append(stop)
                        log.warn("Refusing to delete current location stop", stop_id=stop.stop_id)
        elif tag == "insert":
            for stop in new_schedule[j1:j2]:
                updated_schedule.append(stop)
            log.info("Stations added to schedule", added_stations=' '.join(stop.stop_id for stop in new_schedule[j1:j2]))
        else:
            raise ValueError(f"Unexpected tag {tag!r} from SequenceMatcher")

    if len(updated_schedule) != len(old_schedule):
        log.info("Schedule length changed", old_schedule_length=len(old_schedule), new_schedule_length=len(updated_schedule), old_schedule=' '.join(stop.stop_id for stop in old_schedule), new_schedule=' '.join(stop.stop_id for stop in updated_schedule))

    result = new.model_copy(deep=False)
    # first_future_stop_id = new.location_stop_id
    # stops_in_updated_schedule = {stop.stop_id for stop in updated_schedule}
    # # what if the vehicle is in mystery land
    # if first_future_stop_id is not None and first_future_stop_id not in stops_in_updated_schedule:
    #     if old.all_stops == []:
    #         if new.scheduled_stops != []:
    #             # the vehicle is in the depot. all stops are future stops.
    #             first_future_stop_id = new.scheduled_stops[0].stop_id
    #             #log.info("vehicle has not started its schedule yet, ignoring")
    #         else:
    #             log.error("Location stop is not anywhere on the schedule, and there are no upcoming stops to infer it from", location_stop_id=first_future_stop_id, location_status=new.location_status, stop_updates=' '.join(stop.stop_id for stop in updated_schedule))
    #             first_future_stop_id = new.scheduled_stops[0].stop_id
    #             raise ValueError("Location stop not anywhere on schedule, and no upcoming stops to infer it from")
    #     else:
    #         log.error("Location stop is not anywhere on the schedule", location_stop=first_future_stop_id, location_status=new.location_status, stop_updates=' '.join(stop.stop_id for stop in updated_schedule))
    #         first_future_stop_id = new.scheduled_stops[0].stop_id
    #         #raise ValueError("Location stop not anywhere on schedule")

    # # Populate past stops
    # if first_future_stop_id is not None:
    #     for stop in list(updated_schedule):
    #         if stop.stop_id == first_future_stop_id:
    #             break
    #         result.all_stops.append(updated_schedule.pop(0))

    result.all_stops = updated_schedule
    if verbose:
        print(f"out:"
              f" {' '.join(stop.stop_id for stop in result.all_stops)}"
              f" <- {result.location_stop_id}"
        )

    #if {stop.stop_id for stop in result.past_stops} & {stop.stop_id for stop in result.upcoming_stops}:
    #    log.error("Stop appears in both past and upcoming stops", past_stops=' '.join([stop.stop_id for stop in result.past_stops]), upcoming_stops=' '.join([stop.stop_id for stop in result.upcoming_stops]))
    #    raise ValueError("Stop appears in both past and upcoming stops")

    #if len({stop.stop_id for stop in result.past_stops}) != len(result.past_stops):
    #    log.error("Duplicate stop in past stops", past_stops=' '.join([stop.stop_id for stop in result.past_stops]))
    #    raise ValueError("Duplicate stop in past stops")
    #if len({stop.stop_id for stop in result.upcoming_stops}) != len(result.upcoming_stops):
    #    log.error("Duplicate stop in upcoming stops", upcoming_stops=' '.join([stop.stop_id for stop in result.upcoming_stops]))
    #    raise ValueError("Duplicate stop in upcoming stops")
    return result

    # TODO check: does the same stop ID appear multiple times ?
    # TODO: what to do when


@app.command
def merge(
    start_date: str,
    trip_id: str,
    db_path: Path = Path("trips_history.duckdb"),
    verbose: bool = False,
):
    db = duckdb.connect(db_path)
    trip_updates = db.sql("SELECT * FROM trips_history WHERE trip_id = ? AND start_date = ? ORDER BY (last_generated, last_position_update)", params=[trip_id, start_date])
    trip_updates = trip_updates.fetch_arrow_table().to_pylist()
    if len(trip_updates) < 1:
        raise ValueError(f"No trip updates found for trip_id={trip_id!r} and start_date={start_date!r}")
    merged = TripUpdate.model_validate(trip_updates[0])
    for new_record in trip_updates[1:]:
        new_record = TripUpdate.model_validate(new_record)
        merged = merge_trip_updates(merged, new_record, verbose=verbose)
    return merged

@app.command
def merge_all(
    db_path: Path = Path("trips_history.duckdb"),
    pq_out: Path = Path("trips_history_current.parquet"),
    verbose: bool = False,
):
    db = duckdb.connect(db_path)
    groups = db.sql("SELECT start_date, trip_id FROM trips_history GROUP BY *").fetchall()
    trips = [
        merge(start_date=str(start_date), trip_id=trip_id, db_path=db_path, verbose=verbose)
        for start_date, trip_id in tqdm(groups)
    ]

    trips_table = pa.Table.from_pylist(
        [trip.model_dump() for trip in trips],
        schema=get_pyarrow_schema(TripUpdate, allow_losing_tz=True),
    )
    db.sql(f"COPY (FROM trips_table SELECT * EXCLUDE (scheduled_stops)) TO ? (FORMAT 'parquet', COMPRESSION 'zstd', COMPRESSION_LEVEL 15, OVERWRITE, PARQUET_VERSION v2)", params=[str(pq_out)])
    return None
    return trips


@app.command
def update(
    db_path: Path = Path("trips_history.duckdb"),
):
    db = duckdb.connect(db_path)
    for feed_path in tqdm(set(NYCTFeed._train_to_url.values())):
        feed = NYCTFeed(feed_path)
        db.sql("CREATE TABLE IF NOT EXISTS historical_proto (fetched_on TIMESTAMP, last_generated TIMESTAMP, url TEXT, FeedMessage_proto BLOB)")
        db.sql("INSERT INTO historical_proto VALUES (now(), ?, ?, ?)", params=[feed.last_generated, feed_path, feed._feed.SerializeToString()])
        trips = TripUpdate.from_nyct_feed(feed)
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
    db.sql(f"COPY (from trips_history order by (trip_id, last_generated)) TO ? (FORMAT 'parquet', COMPRESSION 'zstd', COMPRESSION_LEVEL 15, OVERWRITE, PARQUET_VERSION v2)", params=[str(pq_path)])
    #db.sql(f"COPY (from trips_history order by (trip_id, start_date, last_generated)) TO ? (FORMAT 'parquet', COMPRESSION 'uncompressed', OVERWRITE)", params=[str(pq_path)])

# @app.command
# def compact(
#     db_in: Path = Path("trips_history.duckdb"),
#     db_out: Path = Path("trips_history_ordered.duckdb"),
# ):
#     db = duckdb.connect(db_in)
#     if db_out.exists():
#         db_out.unlink()
#     db.sql(f"ATTACH '{str(db_out)}' AS db2")
#     rel = db.sql("FROM trips_history ORDER BY (trip_id, start_date, last_generated)")
#     db.sql("CREATE OR REPLACE TABLE db2.trips_history AS FROM rel")


if __name__ == "__main__":
    app()
