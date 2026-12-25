"""Market-data sources for helixio.

`BloombergSource` answers from a Bloomberg Terminal. `BloombergDummySource`
generates invented observations offline. `CustomApiSource`
answers from a server of the helixio market data API.
Live sources cache responses in memory only.

`VenueHistory` reads an account's fills, funding, fees and settlements from
records you supply, and says which are missing.
"""

__version__ = "0.3.0"

from .bloomberg import (
    CURVE_490,
    BloombergDummySource,
    BloombergError,
    BloombergSource,
    CreditEntry,
    FakeTransport,
    Mapping,
    MappingError,
    MappingRow,
    Row,
    Transport,
    TransportError,
    XbbgTransport,
    equity_reference,
    synthetic_transport,
)
from .completeness import FetchReport, IncompleteMarketData, QuoteIssue
from .customapi import CustomApiError, CustomApiSource, HttpTransport
from .record import RecordReport, default_keys, record
from .recording import Recording, RecordingError
from .venue_history import (
    Allocation,
    EventFields,
    EventKey,
    EventRevision,
    HistoryIssue,
    HistoryPage,
    HistoryRead,
    ImportReport,
    Unallocated,
    VenueEvent,
    VenueHistory,
    VenueHistoryError,
)

__all__ = [
    "Allocation",
    "BloombergDummySource",
    "BloombergError",
    "BloombergSource",
    "CURVE_490",
    "CreditEntry",
    "CustomApiError",
    "CustomApiSource",
    "EventFields",
    "EventKey",
    "EventRevision",
    "FakeTransport",
    "FetchReport",
    "HistoryIssue",
    "HistoryPage",
    "HistoryRead",
    "HttpTransport",
    "ImportReport",
    "IncompleteMarketData",
    "Mapping",
    "MappingError",
    "MappingRow",
    "QuoteIssue",
    "RecordReport",
    "Recording",
    "RecordingError",
    "Row",
    "Transport",
    "TransportError",
    "Unallocated",
    "VenueEvent",
    "VenueHistory",
    "VenueHistoryError",
    "XbbgTransport",
    "__version__",
    "default_keys",
    "equity_reference",
    "record",
    "synthetic_transport",
]
