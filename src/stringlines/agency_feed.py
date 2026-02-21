#!/usr/bin/env -S uv run

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable, Literal

import requests

from stringlines.proto_definitions.py import FeedMessage, CurrentTrip

import structlog
logger = structlog.get_logger(__name__)

@dataclass
class GTFSRTAgencyConfig:
    @property
    def agency_ns(self) -> str:
        ...

    def latest_feed_messages(self) -> Iterable[FeedMessage]:
        """Fetch the latest FeedMessages from the agency's feed URL(s)"""
        ...

    def parse_trips(self, fm: Iterable[FeedMessage]|None) -> Iterable[CurrentTrip]:
        """Parse unmerged current trips from the given FeedMessages (or latest)."""
        ...

    def merge(self, old: CurrentTrip, new: CurrentTrip) -> CurrentTrip:
        """Merge an old and new CurrentTrip message, returning the merged result."""
        ...


_NYCT_FEED_URLS = [
    "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs",
    "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-ace",
    "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-bdfm",
    "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-g",
    "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-jz",
    "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-l",
    "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-nqrw",
    "https://testraildata.njtransit.com/api/GTFSRT/getTripUpdates",
    "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-si",
]
@dataclass
class NYCAgency(GTFSRTAgencyConfig):
    @property
    def agency_ns(self) -> str:
        return "nyct"

    def latest_feed_messages(self) -> Iterable[FeedMessage]:
        for feed_url in _NYCT_FEED_URLS:
            logger.info("Fetching NYCT feeds", url=feed_url)
            response = requests.get(feed_url)
            response.raise_for_status()
            feed_msg = FeedMessage.FromString(response.content)
            yield feed_msg

    def parse_trips(self, fm: Iterable[FeedMessage]|None) -> Iterable[CurrentTrip]:
        if fm is None:
            fm = self.latest_feed_messages()

        trips = defaultdict(CurrentTrip)
        return (entity.trip_update.trip for entity in fm.entity if entity.HasField("trip_update"))