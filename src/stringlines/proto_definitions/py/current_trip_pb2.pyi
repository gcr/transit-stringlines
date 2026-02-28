import gtfs_realtime_pb2 as _gtfs_realtime_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf.internal import python_message as _python_message
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class TransitFilter(_message.Message):
    __slots__ = ("filter_time",)
    FILTER_TIME_FIELD_NUMBER: _ClassVar[int]
    filter_time: _gtfs_realtime_pb2.TimeRange
    def __init__(self, filter_time: _Optional[_Union[_gtfs_realtime_pb2.TimeRange, _Mapping]] = ...) -> None: ...

class PublicTransitStatus(_message.Message):
    __slots__ = ("timestamp", "filter", "n_feed_messages_parsed", "current_trips", "stops")
    Extensions: _python_message._ExtensionDict
    TIMESTAMP_FIELD_NUMBER: _ClassVar[int]
    FILTER_FIELD_NUMBER: _ClassVar[int]
    N_FEED_MESSAGES_PARSED_FIELD_NUMBER: _ClassVar[int]
    CURRENT_TRIPS_FIELD_NUMBER: _ClassVar[int]
    STOPS_FIELD_NUMBER: _ClassVar[int]
    timestamp: int
    filter: TransitFilter
    n_feed_messages_parsed: int
    current_trips: _containers.RepeatedCompositeFieldContainer[CurrentTrip]
    stops: _containers.RepeatedCompositeFieldContainer[Stop]
    def __init__(self, timestamp: _Optional[int] = ..., filter: _Optional[_Union[TransitFilter, _Mapping]] = ..., n_feed_messages_parsed: _Optional[int] = ..., current_trips: _Optional[_Iterable[_Union[CurrentTrip, _Mapping]]] = ..., stops: _Optional[_Iterable[_Union[Stop, _Mapping]]] = ...) -> None: ...

class CurrentTrip(_message.Message):
    __slots__ = ("key", "agency_ns", "fetch_timestamp", "full_trip", "vehicle_position")
    Extensions: _python_message._ExtensionDict
    KEY_FIELD_NUMBER: _ClassVar[int]
    AGENCY_NS_FIELD_NUMBER: _ClassVar[int]
    FETCH_TIMESTAMP_FIELD_NUMBER: _ClassVar[int]
    FULL_TRIP_FIELD_NUMBER: _ClassVar[int]
    VEHICLE_POSITION_FIELD_NUMBER: _ClassVar[int]
    key: str
    agency_ns: str
    fetch_timestamp: int
    full_trip: _gtfs_realtime_pb2.TripUpdate
    vehicle_position: _gtfs_realtime_pb2.VehiclePosition
    def __init__(self, key: _Optional[str] = ..., agency_ns: _Optional[str] = ..., fetch_timestamp: _Optional[int] = ..., full_trip: _Optional[_Union[_gtfs_realtime_pb2.TripUpdate, _Mapping]] = ..., vehicle_position: _Optional[_Union[_gtfs_realtime_pb2.VehiclePosition, _Mapping]] = ...) -> None: ...

class Stop(_message.Message):
    __slots__ = ("stop_id", "agency_ns", "stop_name", "stop_lat", "stop_lon", "location_type", "parent_station")
    Extensions: _python_message._ExtensionDict
    STOP_ID_FIELD_NUMBER: _ClassVar[int]
    AGENCY_NS_FIELD_NUMBER: _ClassVar[int]
    STOP_NAME_FIELD_NUMBER: _ClassVar[int]
    STOP_LAT_FIELD_NUMBER: _ClassVar[int]
    STOP_LON_FIELD_NUMBER: _ClassVar[int]
    LOCATION_TYPE_FIELD_NUMBER: _ClassVar[int]
    PARENT_STATION_FIELD_NUMBER: _ClassVar[int]
    stop_id: str
    agency_ns: str
    stop_name: str
    stop_lat: float
    stop_lon: float
    location_type: int
    parent_station: str
    def __init__(self, stop_id: _Optional[str] = ..., agency_ns: _Optional[str] = ..., stop_name: _Optional[str] = ..., stop_lat: _Optional[float] = ..., stop_lon: _Optional[float] = ..., location_type: _Optional[int] = ..., parent_station: _Optional[str] = ...) -> None: ...
