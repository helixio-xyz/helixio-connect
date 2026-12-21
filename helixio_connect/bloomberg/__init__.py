"""The Bloomberg Terminal source: its transport, mapping and substitute transport."""

from pathlib import Path

from .equities import equity_reference
from .fake import FakeTransport, synthetic_transport
from .mapping import CreditEntry, Mapping, MappingError, MappingRow
from .source import BloombergDummySource, BloombergSource
from .transport import BloombergError, Row, Transport, TransportError
from .xbbg_transport import XbbgTransport

#: The opt-in overlay that builds the USD curve as Bloomberg curve 490 (USD SOFR,
#: ICVS), the curve SWPM prices USD SOFR swaps on: `BloombergSource(mapping=CURVE_490)`.
#: It ships with the package and is not part of the shipped mapping.
CURVE_490 = Path(__file__).with_name("profiles") / "curve_490.toml"

__all__ = [
    "CURVE_490",
    "BloombergDummySource",
    "BloombergError",
    "BloombergSource",
    "CreditEntry",
    "FakeTransport",
    "Mapping",
    "MappingError",
    "MappingRow",
    "Row",
    "Transport",
    "TransportError",
    "XbbgTransport",
    "equity_reference",
    "synthetic_transport",
]
