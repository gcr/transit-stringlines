#!/usr/bin/env -S uv run

from dataclasses import dataclass
from time import sleep
import random
from collections import OrderedDict
import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable, Literal

import duckdb
import pyarrow as pa
from cyclopts import App
import requests
import structlog

from stringlines.feed_entity_store import StoreWriter
from stringlines.proto_definitions.py import FeedMessage

logger = structlog.get_logger(__name__)
app = App()


'''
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
'''

@dataclass
class GTFSRTAgencyConfig:
    agency_ns: str
    feed_url: str
    http_method: Literal["GET", "POST"] = "GET"
    extra_request_args: dict | None = None


GTFSRT_CONFIGS = [
    GTFSRTAgencyConfig(
        agency_ns="nyct",
        feed_url="https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs",
    ),
    GTFSRTAgencyConfig(
        agency_ns="nyct",
        feed_url="https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-ace",
    ),
    GTFSRTAgencyConfig(
        agency_ns="nyct",
        feed_url="https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-bdfm",
    ),
    GTFSRTAgencyConfig(
        agency_ns="nyct",
        feed_url="https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-g",
    ),
    GTFSRTAgencyConfig(
        agency_ns="nyct",
        feed_url="https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-jz",
    ),
    GTFSRTAgencyConfig(
        agency_ns="nyct",
        feed_url="https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-l",
    ),
    GTFSRTAgencyConfig(
        agency_ns="nyct",
        feed_url="https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-nqrw",
    ),
    GTFSRTAgencyConfig(
        agency_ns="njt_testraildata",
        feed_url="https://testraildata.njtransit.com/api/GTFSRT/getTripUpdates",
        http_method="POST",
        extra_request_args={"data": {"token": Path(".njt_token").read_text().strip()}},
    ),
    GTFSRTAgencyConfig(
        agency_ns="nyct",
        feed_url="https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-si",
    ),
]

@app.command
def update(
    out_path: Path = Path('data-archives/'),
    sleep_time: int = 30,
    max_records_per_shard: int = 4096,
):
    log = structlog.get_logger(__name__)
    store = StoreWriter(out_path=out_path, max_records_per_shard=max_records_per_shard)
    while True:
        with store.transaction():
            for gtfsrt_config in GTFSRT_CONFIGS:
                log = log.bind(agency_ns=gtfsrt_config.agency_ns, feed_url=gtfsrt_config.feed_url)
                try:
                    res = requests.request(method=gtfsrt_config.http_method, url=gtfsrt_config.feed_url, **(gtfsrt_config.extra_request_args or {}))
                    res.raise_for_status()
                except Exception as e:
                    log.error("Failed to fetch feed", error=str(e))
                    continue
                message_buf = res.content
                feed_msg = FeedMessage.FromString(message_buf)
                last_generated = datetime.datetime.fromtimestamp(feed_msg.header.timestamp)

                store.write(
                    url=gtfsrt_config.feed_url,
                    last_generated=last_generated,
                    agency_ns=gtfsrt_config.agency_ns,
                    message_data=message_buf,
                )
                log.info("Fetched feed",  last_generated=str(last_generated))
        sleep(sleep_time)


if __name__ == "__main__":
    app()
