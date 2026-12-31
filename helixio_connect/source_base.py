"""`LiveSource`: what every source that asks a vendor shares.

helixio's port is structural. An object with `fetch(demand, as_of)` returning
`helixio.MarketData` is a market-data source, one with `recipes(ask)` also
serves curve recipes, and one with `securities(ask)` serves bond reference
data. A live source has all three, the two refresh ports beside them
(`refresh(demand, as_of)` and `refresh_securities(ask)`), and no helixio base.

A live source holds configuration only. It builds its transport on the first
fetch, so it pickles with the market that carries it and reconnects in a
worker. What the vendor answers it keeps as its **cache**: a `Recording` of
the rows returned, marked with the vendor's name. A fetch is answered from the
cache where the cache was already asked, and asks the vendor only for the
rest; a refresh asks the vendor for everything and replaces what was held.
The cache stays in memory and is omitted when the source is pickled.

A subclass names its `vendor` and builds its transport.
`bloomberg/engine.py` holds the fetch itself.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Any, ClassVar, TypeVar

from .bloomberg.benchmarks import names_date
from .bloomberg.engine import Engine, Run, _same_transport, only_fixings
from .bloomberg.mapping import Mapping
from .bloomberg.transport import Transport
from .completeness import (
    INCOMPLETE,
    MAX_QUOTE_AGE,
    OLD_QUOTES,
    FetchReport,
    Incomplete,
    IncompleteMarketData,
    Notes,
    OldMarketData,
    OldQuotes,
)
from .recording import Buffer, CachingTransport, Recording
from .vendors import Vendor

_T = TypeVar("_T")


def _clock() -> Any:
    """The module whose `_today` and `_now` are the live sources' clock.

    It is `bloomberg.source`, where the clock lived before there was more than
    one vendor and where `record` and the tests still set it.
    """
    from .bloomberg import source

    return source


class LiveSource:
    """A helixio data source that asks a vendor, keeping what it is answered.

    `mapping` is the loaded mapping. `transport`, where given (a
    `FakeTransport`, say), is kept as given; otherwise the subclass builds one
    on first use.

    Set `cache=False` to ask the vendor on every fetch.

    A strip, credit curve or vol surface answered only in part is refused with
    `IncompleteMarketData`. Set `incomplete="warn"` to return it instead;
    `last_report` lists what is missing either way.

    A current quote last updated more than `max_quote_age` business days ago
    is logged and listed in `last_report.old`. Set `old_quotes="raise"` to
    refuse it with `OldMarketData`, or `max_quote_age=None` for no limit.
    """

    vendor: ClassVar[Vendor]

    def __init__(
        self,
        mapping: Mapping,
        transport: Transport | None,
        cache: bool = True,
        incomplete: Incomplete = "raise",
        max_quote_age: int | None = MAX_QUOTE_AGE,
        old_quotes: OldQuotes = "warn",
    ) -> None:
        self.mapping = mapping
        if not isinstance(cache, bool):
            raise TypeError("cache must be True or False. File-backed caches are unsupported.")
        if incomplete not in INCOMPLETE:
            raise ValueError(f"incomplete must be one of {INCOMPLETE}, not {incomplete!r}")
        if max_quote_age is not None and (
            isinstance(max_quote_age, bool)
            or not isinstance(max_quote_age, int)
            or max_quote_age < 0
        ):
            raise ValueError(
                f"max_quote_age must be a number of business days or None, not {max_quote_age!r}"
            )
        if old_quotes not in OLD_QUOTES:
            raise ValueError(f"old_quotes must be one of {OLD_QUOTES}, not {old_quotes!r}")
        if old_quotes == "raise" and max_quote_age is None:
            raise ValueError('old_quotes="raise" needs a max_quote_age')
        self.caching = cache
        self.incomplete = incomplete
        self.max_quote_age = max_quote_age
        self.old_quotes = old_quotes
        self._last_report: FetchReport | None = None
        self._given = transport
        self._built: Transport | None = None
        self._cache: Recording | None = None

    # --- what a subclass supplies -----------------------------------------------

    def _build_transport(self) -> Transport:
        """The transport that reaches the vendor, built on first use."""
        raise NotImplementedError

    def _settings(self) -> tuple[Any, ...]:
        """The configuration two sources must share to be equal, besides the
        mapping, the cache setting and a given transport."""
        return ()

    # --- what it is built on ------------------------------------------------------

    @property
    def transport(self) -> Transport:
        """The transport, built on first use where none was given."""
        if self._given is not None:
            return self._given
        if self._built is None:
            self._built = self._build_transport()
        return self._built

    @property
    def transport_built(self) -> bool:
        """Whether the source has built a transport of its own yet."""
        return self._built is not None

    @property
    def cache(self) -> Recording | None:
        """The in-memory recording, or None when caching is disabled."""
        if self.caching and self._cache is None:
            self._cache = Recording(self.mapping.documents or None, provider=self.vendor.name)
        return self._cache

    @property
    def last_report(self) -> FetchReport | None:
        """What the last `fetch` or `refresh` left out, substituted or answered
        with an old quote, or `None` before one and after one whose request
        failed. Where threads share a source, read the `report` of the
        `IncompleteMarketData` or `OldMarketData` raised instead."""
        return self._last_report

    @property
    def _engine(self) -> Engine:
        return Engine(self.mapping, self.vendor)

    def _answered(
        self,
        engine: Engine,
        transport: Transport,
        date: datetime.date | None,
        bypass: bool,
        ask: Callable[[Run], _T],
        notes: Notes | None = None,
    ) -> _T:
        """`ask`'s answer over `transport`, read through the cache.

        `date` is the as-of date the answers belong to, or `None` for ones
        that belong to no date. With `bypass` the cache is not read. What the
        vendor returned joins the cache only here, after `ask` returned: a
        request that failed leaves the cache as it was.
        """
        clock = _clock()
        today = clock._today()
        cache = self.cache
        notes = Notes() if notes is None else notes
        if cache is None:
            return ask(Run(today, transport, notes))
        buffer = Buffer()
        caching = CachingTransport(
            transport,
            buffer,
            engine.static_fields(),
            engine.marked_securities(),
            recording=cache,
            as_of=date,
            today=today,
            bypass=bypass,
        )
        answer = ask(Run(today, caching, notes))
        if buffer.forwarded:
            cache.commit(buffer, date, today, clock._now())
        return answer

    def __getstate__(self) -> dict[str, Any]:
        state = dict(self.__dict__)
        state["_built"] = None
        state["_cache"] = None
        state["_last_report"] = None
        return state

    def __eq__(self, other: object) -> bool:
        return (
            type(other) is type(self)
            and isinstance(other, LiveSource)
            and self._settings() == other._settings()
            and self.mapping == other.mapping
            and self.caching == other.caching
            and self.incomplete == other.incomplete
            and self.max_quote_age == other.max_quote_age
            and self.old_quotes == other.old_quotes
            and _same_transport(self._given, other._given)
        )

    __hash__ = None  # type: ignore[assignment]

    # --- the ports ------------------------------------------------------------

    def recipes(self, ask: Any) -> list[Any]:
        """The curve recipes the mapping configures, as helixio `RecipeSpec`s."""
        return self._engine.recipes()

    def fetch(self, demand: Any, as_of: Any) -> Any:
        """Everything in `demand` that the vendor holds and the mapping
        resolves, answered from the cache where it was already asked."""
        return self._checked(demand, as_of)

    def refresh(self, demand: Any, as_of: Any) -> Any:
        """`fetch`, asking the vendor for everything `demand` needs whatever
        the cache holds, and replacing what it held for those requests. What
        helixio's `MarketContext.refresh` calls."""
        return self._checked(demand, as_of, bypass=True)

    def _checked(self, demand: Any, as_of: Any, bypass: bool = False) -> Any:
        """The answer, reported on, and refused where it is incomplete or
        old and the source does not accept that. What the vendor returned is cached first,
        so asking again costs no request."""
        self._last_report = None
        notes = Notes(self.max_quote_age)
        answer = self._fetch_over(self.transport, demand, as_of, bypass, notes)
        report = FetchReport(as_of, tuple(notes.issues))
        self._last_report = report
        if notes.partial and self.incomplete == "raise":
            raise IncompleteMarketData(report)
        self._refuse_old(report)
        return answer

    def _refuse_old(self, report: FetchReport) -> None:
        if report.old and self.old_quotes == "raise":
            raise OldMarketData(report)

    def _fetch_over(
        self,
        transport: Transport,
        demand: Any,
        as_of: Any,
        bypass: bool = False,
        notes: Notes | None = None,
    ) -> Any:
        """`fetch`, asking `transport` in place of the source's own: the one
        `record` reads a range of dates ahead through. An incomplete answer is
        returned, with what is missing added to `notes`."""
        import helixio as hlx

        engine = self._engine
        pieces = self._answered(
            engine,
            transport,
            None if only_fixings(demand) else as_of,
            bypass,
            lambda run: engine.pieces(demand, as_of, run),
            notes,
        )
        # Convert vendor and recording rows to Helixio's date-first format.
        for field in ("fx", "equity_spots", "future_prices"):
            pieces[field] = [(key, day, value) for key, value, day in pieces[field]]
        pieces["bond_quotes"] = [
            (key, day, value, measure) for key, value, measure, day in pieces["bond_quotes"]
        ]
        return hlx.MarketData(**pieces)

    def benchmark_members(
        self, issuer: str, as_of: datetime.date | None = None
    ) -> tuple[datetime.date, dict[str, str]]:
        """The government benchmarks of `issuer` (`"ZAR"`) on `as_of`, today
        where none is given: the day the curve was read (the business day on
        or before `as_of`), and each tenor (`"10Y"`) with the security the
        curve holds there. What `<ISSUER>-GOVT-<TENOR>` resolves to that day;
        offer these when a tenor is refused."""
        engine = self._engine
        when = _clock()._today() if as_of is None else as_of
        return self._answered(
            engine,
            self.transport,
            when,
            False,
            lambda run: engine.benchmark_members(issuer, when, run),
        )

    def securities(self, ask: Any) -> Any:
        """Bond reference data for `ask.ids`, as helixio `BondSpec` values, with
        their clean prices where the ask wants quotes. An old price is logged or
        refused as `fetch` does, and is not listed in `last_report`."""
        return self._securities(ask, bypass=False)

    def refresh_securities(self, ask: Any) -> Any:
        """`securities`, asking the vendor whatever the cache holds."""
        return self._securities(ask, bypass=True)

    def _securities(self, ask: Any, bypass: bool) -> Any:
        engine = self._engine
        notes = Notes(self.max_quote_age)
        # A benchmark's curve members belong to the date they were read for,
        # quotes wanted or not, so that date's cache resolves the name.
        answer = self._answered(
            engine,
            self.transport,
            names_date(ask) or ask.quotes_as_of,
            bypass,
            lambda run: engine.securities(ask, run),
            notes,
        )
        if ask.quotes_as_of is not None:
            self._refuse_old(FetchReport(ask.quotes_as_of, tuple(notes.issues)))
        return answer
