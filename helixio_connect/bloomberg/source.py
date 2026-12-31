"""`BloombergSource`: a helixio data source answered from Bloomberg.

What every live source shares (the ports, the cache, the transport built on
first use) is `LiveSource`, in `source_base.py`. This module adds the
Bloomberg vendor, the shipped mapping beneath the user's, and the Terminal's
address. It also holds the live sources' clock, `_today` and `_now`, which
`record` and the tests set.
"""

from __future__ import annotations

import datetime
import logging
import os
from collections.abc import Sequence
from typing import Any

from ..completeness import MAX_QUOTE_AGE, Incomplete, OldQuotes
from ..recording import Buffer, CachingTransport, Recording
from ..source_base import LiveSource
from ..vendors import BLOOMBERG, BLOOMBERG_DUMMY
from .mapping import Mapping
from .transport import Transport
from .xbbg_transport import XbbgTransport

log = logging.getLogger(__name__)

#: Reachable here as they were before `LiveSource` was split out.
__all__ = ["BloombergDummySource", "BloombergSource", "Buffer", "CachingTransport", "Recording"]


def _today() -> datetime.date:
    return datetime.date.today()


def _now() -> datetime.datetime:
    return datetime.datetime.now().replace(microsecond=0)


class BloombergSource(LiveSource):
    """A helixio data source that answers from a Bloomberg Terminal.

    `mapping` is `None` for the shipped mapping, the path of an overlay file
    (or a list of them) to lay over it, or a `Mapping` to use as given.

    The source holds configuration only. It builds its transport on the first
    fetch, so it pickles with the market that carries it and reconnects in a
    worker. A `transport` passed here, such as a `FakeTransport`, is kept as
    given.

    `cache=True` keeps responses in memory. Set `cache=False` to
    ask the provider on every fetch. A refresh always asks the provider.

    A curve with missing points is refused. Set `incomplete="warn"` to accept
    it and read what is missing from `last_report`.

    A quote last updated more than `max_quote_age` business days ago is listed
    in `last_report.old`. Set `old_quotes="raise"` to refuse it.
    """

    vendor = BLOOMBERG

    def __init__(
        self,
        mapping: Mapping | str | os.PathLike[str] | Sequence[str | os.PathLike[str]] | None = None,
        host: str = "localhost",
        port: int = 8194,
        transport: Transport | None = None,
        timeout: float = 30.0,
        cache: bool = True,
        incomplete: Incomplete = "raise",
        max_quote_age: int | None = MAX_QUOTE_AGE,
        old_quotes: OldQuotes = "warn",
    ) -> None:
        super().__init__(
            mapping if isinstance(mapping, Mapping) else Mapping.load(mapping),
            transport,
            cache,
            incomplete,
            max_quote_age,
            old_quotes,
        )
        self.host = host
        self.port = port
        self.timeout = timeout

    def _build_transport(self) -> Transport:
        return XbbgTransport(self.host, self.port, self.timeout)

    def _settings(self) -> tuple[Any, ...]:
        return (self.host, self.port, self.timeout)

    def __repr__(self) -> str:
        via = type(self._given).__name__ if self._given is not None else f"{self.host}:{self.port}"
        return f"BloombergSource({self.mapping!r}, via {via})"


class BloombergDummySource(LiveSource):
    """Seeded, offline Bloomberg-shaped data for examples and tests.

    Uses the same mapping overlays as BloombergSource. No vendor session is
    created. The values are invented and unsuitable for financial decisions.
    """

    vendor = BLOOMBERG_DUMMY

    def __init__(
        self,
        mapping: Mapping | str | os.PathLike[str] | Sequence[str | os.PathLike[str]] | None = None,
        *,
        seed: int = 42,
        cache: bool = True,
        incomplete: Incomplete = "raise",
        max_quote_age: int | None = MAX_QUOTE_AGE,
        old_quotes: OldQuotes = "warn",
    ) -> None:
        super().__init__(
            mapping if isinstance(mapping, Mapping) else Mapping.load(mapping),
            None,
            cache,
            incomplete,
            max_quote_age,
            old_quotes,
        )
        self.seed = seed

    def _build_transport(self) -> Transport:
        from .synthetic import SyntheticClient

        return XbbgTransport(_local_client=SyntheticClient(self.mapping, self.seed))

    def _settings(self) -> tuple[int]:
        return (self.seed,)

    def __repr__(self) -> str:
        return f"BloombergDummySource(seed={self.seed}, cache={self.caching}, synthetic)"
