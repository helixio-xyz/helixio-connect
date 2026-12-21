"""Market-data sources for helixio.

`BloombergSource` answers from a Bloomberg Terminal. `BloombergDummySource`
generates invented observations offline. `CustomApiSource`
answers from a server of the helixio market data API.
Live sources cache responses in memory only.
"""

__version__ = "0.2.0"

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
from .customapi import CustomApiError, CustomApiSource, HttpTransport
from .record import RecordReport, default_keys, record
from .recording import Recording, RecordingError

__all__ = [
    "CURVE_490",
    "BloombergDummySource",
    "BloombergError",
    "BloombergSource",
    "CreditEntry",
    "CustomApiError",
    "CustomApiSource",
    "FakeTransport",
    "HttpTransport",
    "Mapping",
    "MappingError",
    "MappingRow",
    "RecordReport",
    "Recording",
    "RecordingError",
    "Row",
    "Transport",
    "TransportError",
    "XbbgTransport",
    "__version__",
    "default_keys",
    "equity_reference",
    "record",
    "synthetic_transport",
]
