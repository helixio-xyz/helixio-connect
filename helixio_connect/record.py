"""Fetch a set of dates into the in-memory cache.

A live source (`BloombergSource`, `CustomApiSource`) keeps whatever is
fetched through it in its cache. `record` fetches
a set of dates and fixing series through helixio in one call. It
asks the vendor for every date whatever the cache holds.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from .bloomberg import source as source_module
from .bloomberg.mapping import Mapping
from .bloomberg.transport import (
    Overrides,
    Row,
    Transport,
    TransportError,
    ask_history,
    frozen_overrides,
)
from .recording import Buffer, CachingTransport
from .source_base import LiveSource

log = logging.getLogger(__name__)

#: The currencies whose spots and forwards the default set holds.
G10 = ("USD", "EUR", "JPY", "GBP", "CHF", "AUD", "NZD", "CAD", "SEK", "NOK")

#: A demanded key as a report names it: its family and its key.
Key = tuple[str, str]

_DAY = datetime.timedelta(days=1)

#: Overrides as a request holds them: sorted pairs.
_Frozen = tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class RecordedDate:
    """What recording one as-of date asked and got.

    `answered` and `gaps` name each key as `(family, key)`: a fixed pillar as
    `("strip", "USD-SOFR-OIS:5Y")`, a strip of generic pillars by its template,
    a spot by its pair, a vol quote as `("fx_vol", "EUR-USD-FXVOL:3M:ATM")`, or
    by its pair where no strip is mapped. `intraday` is a date recorded on the date itself.
    """

    as_of: datetime.date
    intraday: bool
    answered: tuple[Key, ...]
    gaps: tuple[Key, ...]


@dataclass(frozen=True)
class RecordedFixings:
    """A fixing series as recorded: the range asked and how many prints it held."""

    series: str
    start: datetime.date
    end: datetime.date
    prints: int


@dataclass(frozen=True)
class RecordReport:
    """What `record` did: one entry per as-of date, one per fixing series."""

    dates: tuple[RecordedDate, ...]
    fixings: tuple[RecordedFixings, ...]


def default_keys(mapping: Mapping) -> list[Key]:
    """The keys `record` fetches when none are named: every mapped FX spot
    between two G10 currencies, the USD discount curve, and the discount curve
    of every recipe built on an FX-forward strip between two G10 currencies."""
    keys: list[Key] = [
        ("fx", row.key) for row in mapping.rows() if row.kind == "fx" and _is_g10(row.key)
    ]
    recipes = mapping.answerable_recipes()
    if any(recipe.key == "USD" for recipe in recipes):
        keys.append(("discount", "USD"))
    for recipe in recipes:
        for role, template in recipe.discount:
            rows = mapping.pillars(template) if role == "fx_swaps" else []
            if rows and _is_g10(rows[0].pair) and ("discount", recipe.key) not in keys:
                keys.append(("discount", recipe.key))
    return keys


def record(
    source: LiveSource,
    as_of: datetime.date | Iterable[datetime.date],
    keys: Any = None,
    fixings: Sequence[str] = ("USD-SOFR",),
    fixings_from: datetime.date | None = None,
) -> RecordReport:
    """Fetches `as_of`, one date or several, so the source's recording holds them.

    `keys` is what helixio's `MarketContext.fetch` takes: a list of
    `(kind, key)` pairs or a `Book`. Left out, it is `default_keys`. A date
    recorded on the date itself is intraday, and is replaced by the close when
    the date is recorded again on a later day.

    Each series of `fixings` is kept as prints from `fixings_from` (left out,
    one year before the earliest date) to the latest date, or yesterday where
    that is earlier.

    A key Bloomberg does not answer is reported as a gap and fails nothing. A
    request that fails raises, as helixio's `SourceError`, and records nothing
    for that date; the dates before it stay recorded. A date after today
    raises `ValueError`.
    """
    import helixio as hlx

    recording = source.cache
    if recording is None:
        raise ValueError("this source was built with cache=False: build it with a cache")
    dates = sorted({as_of} if isinstance(as_of, datetime.date) else set(as_of))
    if not dates:
        return RecordReport((), ())
    today = source_module._today()
    for date in dates:
        if date > today:
            raise ValueError(
                f"{date} is after today, {today}: a date cannot be recorded before it arrives"
            )
    rows = {}
    for series in fixings:
        row = source.mapping.fixing(series)
        if row is None:
            raise ValueError(f"the mapping has no fixing series {series}")
        rows[series] = row
    wanted = default_keys(source.mapping) if keys is None else keys

    # Several past dates ask the vendor the same securities one day at a
    # time; read through `_Ahead`, a date's ask brings the dates after it.
    ahead = _Ahead(source.transport, [date for date in dates if date < today])
    recorded: list[RecordedDate] = []
    for date in dates:
        ahead.past = date < today
        seen = _Seen(source, ahead)
        try:
            # Helixio calls the source
            # before it reports a gap, so a `SnapshotError` leaves everything
            # Bloomberg did answer recorded.
            hlx.MarketContext(date).with_data_source(seen).fetch(wanted)
        except hlx.SnapshotError as gap:
            log.info("the recording of %s has gaps: %s", date, gap)
        answered, gaps = seen.report(source.mapping)
        recorded.append(RecordedDate(date, date >= today, tuple(answered), tuple(gaps)))

    start, end = fixing_window(dates, fixings_from, today)
    series_kept: list[RecordedFixings] = []
    if start <= end:
        for series, row in rows.items():
            buffer = Buffer()
            recorder = CachingTransport(source.transport, buffer, bypass=True)
            try:
                answer = recorder.history([row.security], [row.field], start, end)
            except TransportError as exc:
                raise hlx.SourceError(f"fixing history for {series} failed: {exc}") from exc
            recording.commit(buffer, None, today, source_module._now())
            series_kept.append(RecordedFixings(series, start, end, len(answer)))
    return RecordReport(tuple(recorded), tuple(series_kept))


class _Ahead:
    """A transport for the length of one `record`: the source's own, asked
    less often.

    Recording a past date asks each group of securities for that one day's
    prints, and the next date asks the same securities for the next day. Here
    the first such ask reads the days after it too, in one request, and the
    later dates are answered from what it returned. A transport leaves a date
    with no print out of a history answer and fills nothing, so a day cut out
    of a range is the answer that day alone would have had, and the recording
    holds the same prints either way.

    While a past date is being recorded, a reference request already made is
    answered again from memory: a past date reads reference data only for
    what Bloomberg keeps no history of, which is the same whichever date
    asked. Today's own values are always asked for. A failed request raises
    as it would have, and nothing is kept from it.
    """

    #: The most prints one read-ahead request may return: a request for many
    #: securities reaches fewer days ahead, so none grows past what a
    #: transport answers within its deadline.
    POINTS = 20_000

    def __init__(self, inner: Transport, dates: Sequence[datetime.date]) -> None:
        self._inner = inner
        self._dates = sorted(dates)
        #: Whether the date being recorded is a past one.
        self.past = False
        self._prints: dict[tuple[str, str, _Frozen], dict[datetime.date, Any]] = {}
        #: The last date each cell has been read to.
        self._read_to: dict[tuple[str, str, _Frozen], datetime.date] = {}
        self._reference: dict[tuple[Any, ...], list[Row]] = {}

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def reference(
        self,
        securities: Sequence[str],
        fields: Sequence[str],
        overrides: Overrides | None = None,
    ) -> list[Row]:
        def ask() -> list[Row]:
            if overrides:
                return self._inner.reference(securities, fields, overrides)
            return self._inner.reference(securities, fields)

        if not self.past:
            return ask()
        key = (tuple(securities), tuple(fields), frozen_overrides(overrides))
        if key not in self._reference:
            self._reference[key] = ask()
        return list(self._reference[key])

    def history(
        self,
        securities: Sequence[str],
        fields: Sequence[str],
        start: datetime.date,
        end: datetime.date,
        overrides: Overrides | None = None,
    ) -> list[Row]:
        frozen = frozen_overrides(overrides)
        if not self.past or start != end or start not in self._dates:
            return ask_history(self._inner, securities, fields, start, end, frozen)
        day = start
        unread = [
            security
            for security in dict.fromkeys(securities)
            if any(
                self._read_to.get((security, field, frozen), datetime.date.min) < day
                for field in fields
            )
        ]
        if unread:
            # As far ahead as the budget allows, and never short of the day.
            reach = max(1, self.POINTS // (len(unread) * max(1, len(fields))))
            last = day + (reach - 1) * _DAY
            to = max(date for date in self._dates if day <= date <= last)
            for row in ask_history(self._inner, unread, fields, day, to, frozen):
                if row.date is not None:
                    cell = (row.security, row.field, frozen)
                    self._prints.setdefault(cell, {})[row.date] = row.value
            for security in unread:
                for field in fields:
                    self._read_to[(security, field, frozen)] = to
        return [
            Row(security, field, day, self._prints[(security, field, frozen)][day])
            for security in securities
            for field in fields
            if day in self._prints.get((security, field, frozen), {})
        ]

    def bulk(self, security: str, field: str, overrides: Overrides | None = None) -> list[Row]:
        if overrides:
            return self._inner.bulk(security, field, overrides)
        return self._inner.bulk(security, field)


class _Seen:
    """The source as helixio sees it, remembering each demand and its answer."""

    def __init__(self, source: LiveSource, transport: Transport) -> None:
        self._source = source
        self._transport = transport
        self._seen: list[tuple[Any, Any]] = []

    def fetch(self, demand: Any, as_of: datetime.date) -> Any:
        # Every date is asked of the vendor, whatever the cache holds.
        answer = self._source._fetch_over(self._transport, demand, as_of, bypass=True)
        self._seen.append((demand, answer))
        return answer

    def recipes(self, ask: Any) -> list[Any]:
        return self._source.recipes(ask)

    def securities(self, ask: Any) -> Any:
        return self._source.refresh_securities(ask)

    def report(self, mapping: Mapping) -> tuple[list[Key], list[Key]]:
        """Each key demanded, as answered or as a gap."""
        answered: dict[Key, None] = {}
        gaps: dict[Key, None] = {}

        def note(key: Key, got: bool) -> None:
            (answered if got else gaps)[key] = None

        for demand, answer in self._seen:
            strips = answer.strips.to_dict()
            pillars = {
                (template, str(locator))
                for template, locator in zip(strips["template"], strips["locator"], strict=True)
            }
            held = {template for template, _ in pillars}
            for template in sorted(set(demand.strips["template"])):
                rows = mapping.pillars(template)
                if not rows or mapping.generic(template) is not None:
                    # A generic strip is answered by contract or window, not
                    # by the pillars the mapping lists.
                    note(("strip", template), template in held)
                    continue
                for row in rows:
                    note(("strip", row.key), (template, str(row.locator)) in pillars)
            for family, column, asked in (
                ("fx", "pair", demand.fx),
                ("equity_spot", "name", demand.equity_spots),
                ("future_price", "contract", demand.future_prices),
                ("bond_quote", "id", demand.bond_quotes),
                ("credit", "credit", demand.credit),
            ):
                records = getattr(answer, _ATTRIBUTE[family]).to_dict()
                got = set(records[column])
                for key in asked:
                    note((family, key), key in got)
            vols = answer.fx_vols.to_dict()
            got_vols = set(zip(vols["pair"], vols["tenor"], vols["quote"], strict=True))
            for pair in demand.fx_vols:
                surface = mapping.vol_strip(pair)
                if surface is None:
                    note(("fx_vol", pair), False)
                    continue
                for row in surface[1]:
                    tenor, _, quote = str(row.locator).partition(":")
                    note(("fx_vol", row.key), (pair, tenor, quote) in got_vols)
            fixed = answer.fixings.to_dict()
            got_fixings = set(zip(fixed["series"], fixed["date"], strict=True))
            for series, date in zip(demand.fixings["series"], demand.fixings["date"], strict=True):
                note(("fixing", f"{series}@{date}"), (series, date) in got_fixings)
        return list(answered), [key for key in gaps if key not in answered]


_ATTRIBUTE = {
    "fx": "fx",
    "equity_spot": "equity_spots",
    "future_price": "future_prices",
    "bond_quote": "bond_quotes",
    "credit": "credit",
}


def _is_g10(pair: str | None) -> bool:
    if pair is None or "/" not in pair:
        return False
    base, _, quote = pair.partition("/")
    return base in G10 and quote in G10


def fixing_window(
    dates: Sequence[datetime.date], requested_start: datetime.date | None, today: datetime.date
) -> tuple[datetime.date, datetime.date]:
    """Inclusive fixing range for a nonempty, sorted set of valuation dates."""
    return requested_start or _a_year_before(dates[0]), min(dates[-1], today - _DAY)


def _a_year_before(date: datetime.date) -> datetime.date:
    try:
        return date.replace(year=date.year - 1)
    except ValueError:  # 29 February
        return date.replace(year=date.year - 1, day=28)
