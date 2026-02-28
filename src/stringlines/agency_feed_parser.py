#!/usr/bin/env -S uv run

from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
import io
from typing import Iterable

import pandas as pd
import requests
import structlog
import httpx
import gtfslite

from stringlines.proto_definitions.py import CurrentTrip, FeedMessage, nyct_subway_pb2
from stringlines.proto_definitions.py.current_trip_pb2 import Stop
from stringlines.proto_definitions.py.gtfs_realtime_pb2 import (
    TripDescriptor,
    VehiclePosition,
)

logger = structlog.get_logger(__name__)


@dataclass
class AgencyFeedParser:
    @property
    def agency_ns(self) -> str: ...

    def latest_feed_messages(self) -> Iterable[tuple[FeedMessage, str]]:
        """Fetch the latest FeedMessages from the agency's feed URL(s)"""
        ...

    def parse_trips(self, feeds: Iterable[FeedMessage] | None) -> Iterable[CurrentTrip]:
        """Parse unmerged current trips from the given FeedMessages (or latest)."""
        ...

    def merge(self, old: CurrentTrip | None, new: CurrentTrip, *, ignore_older: bool = False) -> CurrentTrip:
        """Merge an old and new CurrentTrip message, returning the merged result."""
        ...

    def _format_stop_id(self, stop_id: str) -> str:
        return f"{self.agency_ns}:{stop_id}"

    def fetch_stop_list(self) -> Iterable[Stop]:
        ...


_NYCT_GTFS_STATIC_URL = "https://rrgtfsfeeds.s3.amazonaws.com/gtfs_subway.zip"
_NYCT_FEED_URLS = [
    "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs",
    "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-ace",
    "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-bdfm",
    "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-g",
    "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-jz",
    "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-l",
    "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-nqrw",
    "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-si",
]


@dataclass
class NYCTAgencyFeedParser(AgencyFeedParser):
    """
    GTFS-RT feed configuration for the New York City Transit Authority (NYCT).

    Several parts of this code are taken from:
    https://github.com/Andrew-Dickinson/nyct-gtfs/blob/master/nyct_gtfs/feed.py
    (andrew, is this license compatible? please reach out if you have a problem w/ it -kjw)
    I don't want to just use that library because I want to also support other feed specifications, and I also want to save historical trips
    """

    @property
    def agency_ns(self) -> str:
        return "nyct"

    def latest_feed_messages(self) -> Iterable[tuple[FeedMessage, str]]:
        for feed_url in _NYCT_FEED_URLS:
            logger.info("Fetching NYCT feeds", url=feed_url)
            response = requests.get(feed_url)
            response.raise_for_status()
            feed_msg = FeedMessage.FromString(response.content)
            yield feed_msg, feed_url

    def _trip_identifier(self, trip: TripDescriptor | VehiclePosition) -> str:
        if isinstance(trip, TripDescriptor):
            return f"{trip.start_date} {trip.trip_id} {trip.Extensions[nyct_subway_pb2.nyct_trip_descriptor].train_id[-7:]}"
        elif isinstance(trip, VehiclePosition):
            return self._trip_identifier(trip.trip)
        else:
            raise ValueError(f"Unexpected trip type {type(trip)}")

    def parse_trips(
        self, feeds: Iterable[FeedMessage] | None
    ) -> Iterable[CurrentTrip]:
        if feeds is None:
            feeds = (feed for feed, url in self.latest_feed_messages())
        for feed in feeds:
            trips = defaultdict(CurrentTrip)
            for entity in feed.entity:
                if entity.HasField("trip_update"):
                    trip_update = entity.trip_update
                    trip = trip_update.trip
                    key = self._trip_identifier(trip)
                    if key in trips:
                        logger.warning(
                            "Duplicate trip identifier in the same feed",
                            key=key,
                            feed_timestamp=feed.header.timestamp,
                        )
                    trips[key].key = key
                    trips[key].agency_ns = self.agency_ns
                    trips[key].fetch_timestamp = feed.header.timestamp
                    trips[key].full_trip.CopyFrom(trip_update)
                    for stu in trips[key].full_trip.stop_time_update:
                        stu.stop_id = self._format_stop_id(stu.stop_id)
                elif entity.HasField("vehicle"):
                    vehicle_position = entity.vehicle
                    vehicle_position.stop_id = self._format_stop_id(vehicle_position.stop_id)
                    key = self._trip_identifier(vehicle_position.trip)
                    if key not in trips:
                        logger.warning(
                            "VehicleDescriptor has no previously associated trip in the same feed",
                            key=key,
                            feed_timestamp=feed.header.timestamp,
                        )
                    trips[key].vehicle_position.CopyFrom(vehicle_position)
            yield from trips.values()

    def merge(self, old: CurrentTrip | None, new: CurrentTrip, *, ignore_older: bool = False) -> CurrentTrip:
        """Merge an old and new CurrentTrip message, returning the merged result.

        See also: https://github.com/ResidentMario/gtfs-tripify/blob/f47debcc9bf2056aa607960f3cf42db5e308dcd8/gtfs_tripify/tripify.py#L1-L10
        """
        if old is None:
            return new
        log = logger.bind(key=old.key, old_fetch_timestamp=old.fetch_timestamp, new_fetch_timestamp=new.fetch_timestamp)
        assert old.key == new.key, (
            "Can only merge CurrentTrip messages with the same key"
        )
        if ignore_older:
            if old.fetch_timestamp >= new.fetch_timestamp:
                return old
        assert old.fetch_timestamp < new.fetch_timestamp, (
            "Can only merge older data into newer data"
        )

        old_schedule = old.full_trip.stop_time_update
        new_schedule = new.full_trip.stop_time_update

        updated_schedule = []
        opcodes = SequenceMatcher(
            a=[stop.stop_id for stop in old_schedule],
            b=[stop.stop_id for stop in new_schedule],
        ).get_opcodes()
        if len(opcodes) > 2:
            log.warn(
                "Significant schedule divergence, please check",
                old_schedule=" ".join(stop.stop_id for stop in old_schedule),
                new_schedule=" ".join(stop.stop_id for stop in new_schedule),
                old_stop_id=old.vehicle_position.stop_id,
                new_stop_id=new.vehicle_position.stop_id,
                opcodes=opcodes,
            )
        for tag, i1, i2, j1, j2 in opcodes:
            if tag == "equal":
                # use new arrival times etc
                for stop in new_schedule[j1:j2]:
                    updated_schedule.append(stop)
            elif tag == "replace":
                log.info(
                    "Station reroute",
                    old_slice=" ".join(stop.stop_id for stop in old_schedule[i1:i2]),
                    new_slice=" ".join(stop.stop_id for stop in new_schedule[j1:j2]),
                )
                # If the new scheduled stops doesn't include the current location, we need to add it manually
                new_stop_ids = {stop.stop_id for stop in new_schedule[j1:j2]}
                for stop in old_schedule[i1:i2]:
                    if (
                        stop.stop_id == new.vehicle_position.stop_id
                        and stop.stop_id not in new_stop_ids
                    ):
                        log.warn(
                            "Refusing to reroute current location stop",
                            stop_id=stop.stop_id,
                        )
                        updated_schedule.append(stop)
                for stop in new_schedule[j1:j2]:
                    updated_schedule.append(stop)
            elif tag in ("delete"):
                if j1 == 0:
                    # add previous stops from old schedule until the first upcoming stop in the new schedule
                    for stop in old_schedule[i1:i2]:
                        updated_schedule.append(stop)
                else:
                    log.info(
                        "Stations skipped",
                        skipped_stations=" ".join(
                            stop.stop_id for stop in old_schedule[i1:i2]
                        ),
                    )
                    # If the new scheduled stops doesn't include the current location, we need to add it manually
                    for stop in old_schedule[i1:i2]:
                        if stop.stop_id == new.vehicle_position.stop_id:
                            updated_schedule.append(stop)
                            log.warn(
                                "Refusing to delete current location stop",
                                stop_id=stop.stop_id,
                            )
            elif tag == "insert":
                for stop in new_schedule[j1:j2]:
                    updated_schedule.append(stop)
                log.info(
                    "Stations added to schedule",
                    added_stations=" ".join(
                        stop.stop_id for stop in new_schedule[j1:j2]
                    ),
                )
            else:
                raise ValueError(f"Unexpected tag {tag!r} from SequenceMatcher")

        new.full_trip.stop_time_update.clear()
        new.full_trip.stop_time_update.extend(updated_schedule)
        return new

    def fetch_stop_list(self) -> Iterable[Stop]:
        logger.info("Fetching NYCT GTFS static data")
        response = httpx.get(_NYCT_GTFS_STATIC_URL)
        response.raise_for_status()
        gtfs = gtfslite.GTFS.load_zip(io.BytesIO(response.content))
        for _, row in gtfs.stops.iterrows():
            stop = Stop(
                stop_id=self._format_stop_id(row.stop_id),
                agency_ns=self.agency_ns,
                stop_name=row.stop_name,
                stop_lat=row.stop_lat,
                stop_lon=row.stop_lon,
                location_type=row.location_type if not pd.isna(row.location_type) else None,
                parent_station=self._format_stop_id(row.parent_station) if not pd.isna(row.parent_station) else None,
            )
            yield stop


