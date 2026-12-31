"""Market-data sources for helixio.

`BloombergSource` answers from a Bloomberg Terminal. `BloombergDummySource`
generates invented observations offline. `CustomApiSource`
answers from a server of the helixio market data API. `TableSource` answers
from a CSV file or a DataFrame.
Live sources cache responses in memory only.
"""

__version__ = "0.4.0"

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
from .completeness import FetchReport, IncompleteMarketData, OldMarketData, QuoteIssue
from .customapi import CustomApiError, CustomApiSource, HttpTransport
from .record import RecordReport, default_keys, record
from .recording import Recording, RecordingError
from .table import TableError, TableSource

__all__ = [
    "CURVE_490",
    "BloombergDummySource",
    "BloombergError",
    "BloombergSource",
    "CreditEntry",
    "CustomApiError",
    "CustomApiSource",
    "FakeTransport",
    "FetchReport",
    "HttpTransport",
    "IncompleteMarketData",
    "Mapping",
    "MappingError",
    "MappingRow",
    "OldMarketData",
    "QuoteIssue",
    "RecordReport",
    "Recording",
    "RecordingError",
    "Row",
    "TableError",
    "TableSource",
    "Transport",
    "TransportError",
    "XbbgTransport",
    "__version__",
    "default_keys",
    "equity_reference",
    "record",
    "synthetic_transport",
]
