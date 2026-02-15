#!/usr/bin/env -S uv run

from pathlib import Path
from typing import Literal
from pydantic import BaseModel
from pydantic_duckdb import ensure_model_table
from rich import print
import datetime

from nyct_gtfs import NYCTFeed, Trip
from cyclopts import App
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
    nyc_train_id: str | None
    "None if the train has not been assigned yet"

    last_generated: datetime.datetime
    last_position_update: datetime.datetime | None

    location_stop_id: str | None
    location_status: Literal['INCOMING_AT', 'STOPPED_AT', 'IN_TRANSIT_TO'] | None

    past_stops: list[StopUpdate]
    upcoming_stops: list[StopUpdate]

    @classmethod
    def from_nyct_feed(cls, feed: NYCTFeed) -> list['TripUpdate']:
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
                upcoming_stops.append(StopUpdate(
                    stop_id=stop_time.stop_id,
                    arrival=arrival,
                    departure=departure,
                    actual_track=stop_time.actual_track,
                    scheduled_track=stop_time.scheduled_track,
                ))
            tripupdate = TripUpdate(
                start_date=trip.start_date,
                trip_id=trip.trip_id,
                nyc_train_id=trip.nyc_train_id,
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
    db_path: Path = Path("trips.duckdb"),
    feed_path: str = "F",
):
    trips = TripUpdate.from_nyct_feed(NYCTFeed(feed_path))