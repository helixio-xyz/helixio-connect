"""Account histories a venue reports, normalised and checked for what is missing.

The caller fetches or exports the records. This module reads them: it makes no
request, holds no credentials and places no orders.

`EventFields` says how one kind of source record becomes a `VenueEvent`.
`HistoryRead` is one paginated answer, and `VenueHistory` holds every read so
far. Reads may overlap, repeat and arrive in any order: the same reads give the
same history. A record that changed is kept in each version, and `issues` lists
what is still missing until a later read supplies it.

An event is what the venue recorded for a subaccount. Which of your own trades
it belongs to is an `Allocation`, held apart, so a settlement is never altered
to fit the trades beneath it.

Messages name records, fields and times, never a size, price or amount.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from typing import Any, Literal, NamedTuple, get_args

EventKind = Literal[
    "fill", "funding", "settlement", "interest", "transfer", "fee", "option_settlement"
]
EventStatus = Literal["pending", "final", "reversed"]
TimeFormat = Literal["iso", "iso_utc", "s", "ms", "us", "ns"]

_KINDS: tuple[str, ...] = get_args(EventKind)
_STATUSES: tuple[str, ...] = get_args(EventStatus)
_EPOCH = datetime.datetime(1970, 1, 1, tzinfo=datetime.UTC)
#: Units per microsecond, as (multiply, divide).
_EPOCH_UNITS = {"s": (1_000_000, 1), "ms": (1_000, 1), "us": (1, 1), "ns": (1, 1_000)}
_NUMBERS = ("quantity", "price", "amount", "fee")

#: What each kind of event cannot do without. A transfer needs an amount or a size.
_NEEDED: dict[str, tuple[str, ...]] = {
    "fill": ("instrument", "quantity", "price"),
    "funding": ("instrument", "amount"),
    "settlement": ("instrument", "amount"),
    "interest": ("asset", "amount"),
    "transfer": (),
    "fee": ("fee",),
    "option_settlement": ("instrument", "amount"),
}


class VenueHistoryError(ValueError):
    """A record or read that cannot be read as stated. Nothing was imported."""


class EventKey(NamedTuple):
    """What identifies an event: its source id is unique within a subaccount and
    kind."""

    subaccount: str
    kind: EventKind
    id: str


@dataclass(frozen=True, kw_only=True)
class VenueEvent:
    """One record of a venue's account history.

    `quantity` is signed, positive for a buy or a size received. `amount` is
    cash in `asset`, positive when received, apart from any `fee`. `fee` is
    positive when paid. `settlement` is trading P&L a venue paid into cash, and
    `funding` the funding it paid; a record that states both is read twice, once
    as each kind.

    `batch` is the venue's name for the group a record settled in. `revision`
    is the venue's own version number, and `sequence` its own counter, where it
    states them. `source` is the record as it was read, and is not compared.
    """

    id: str
    subaccount: str
    kind: EventKind
    time: datetime.datetime
    instrument: str | None = None
    asset: str | None = None
    quantity: Decimal | None = None
    price: Decimal | None = None
    amount: Decimal | None = None
    fee: Decimal | None = None
    status: EventStatus = "final"
    batch: str | None = None
    revision: int | None = None
    sequence: int | None = None
    source: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)

    def __post_init__(self) -> None:
        where = f"{self.kind} {self.id!r}"
        if not self.id.strip() or not self.subaccount.strip():
            raise VenueHistoryError(f"{where}: the id and subaccount must not be blank")
        if self.kind not in _KINDS or self.status not in _STATUSES:
            raise VenueHistoryError(f"{where}: unknown kind or status {self.status!r}")
        if self.time.utcoffset() is None:
            raise VenueHistoryError(f"{where}: the time has no time zone")
        for name in _NUMBERS:
            value = getattr(self, name)
            if value is not None and not (isinstance(value, Decimal) and value.is_finite()):
                raise VenueHistoryError(f"{where}: {name} is not a finite Decimal")
        missing = [name for name in _NEEDED[self.kind] if getattr(self, name) is None]
        if self.kind == "transfer" and self.amount is None and self.quantity is None:
            missing.append("amount or quantity")
        if missing:
            raise VenueHistoryError(f"{where}: needs {', '.join(missing)}")
        if self.kind == "fill" and self.quantity == 0:
            raise VenueHistoryError(f"{where}: quantity is zero")
        object.__setattr__(self, "time", self.time.astimezone(datetime.UTC))
        object.__setattr__(self, "source", MappingProxyType(dict(self.source)))

    @property
    def key(self) -> EventKey:
        return EventKey(self.subaccount, self.kind, self.id)

    def __getstate__(self) -> dict[str, Any]:
        # A read-only view does not pickle.
        return {**self.__dict__, "source": dict(self.source)}

    def __setstate__(self, state: dict[str, Any]) -> None:
        self.__dict__.update(state, source=MappingProxyType(state["source"]))


#: The event fields a source column may fill.
_READABLE = frozenset(f.name for f in fields(VenueEvent)) - {"kind", "source"}


@dataclass(frozen=True, kw_only=True)
class EventFields:
    """How one kind of source record is read.

    `columns` names the source's field for each `VenueEvent` field, and
    `constants` gives a field one value for every record, such as the
    subaccount an export was made from. `side` is a column too: `sides` turns
    its value into the sign of an unsigned `quantity`.

    `time_format` is `iso` for a time with an offset, `iso_utc` for one written
    without an offset that is known to be UTC, or the unit of a count since 1970.
    Nanoseconds are cut to microseconds. `statuses` turns the source's words
    into `pending`, `final` or `reversed`; a word it does not list is refused.
    `negate` names the numbers whose sign is the opposite of `VenueEvent`'s.

    An empty or absent optional value is left out, never read as zero.
    """

    kind: EventKind
    columns: Mapping[str, str]
    constants: Mapping[str, str] = field(default_factory=dict)
    time_format: TimeFormat = "iso"
    sides: Mapping[str, int] = field(default_factory=lambda: {"buy": 1, "sell": -1})
    statuses: Mapping[str, EventStatus] = field(default_factory=dict)
    negate: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        named = {*self.columns, *self.constants}
        unknown = named - _READABLE - {"side"}
        if unknown:
            raise VenueHistoryError(f"no event field is called {', '.join(sorted(unknown))}")
        both = set(self.columns) & set(self.constants)
        if both:
            raise VenueHistoryError(f"both a column and a constant: {', '.join(sorted(both))}")
        lacking = {"id", "time", "subaccount"} - named
        if lacking:
            raise VenueHistoryError(f"no column gives {', '.join(sorted(lacking))}")
        if set(self.negate) - set(_NUMBERS):
            raise VenueHistoryError(f"negate takes only {', '.join(_NUMBERS)}")
        if set(self.sides.values()) - {1, -1}:
            raise VenueHistoryError("sides are 1 or -1")
        if self.kind not in _KINDS or self.time_format not in get_args(TimeFormat):
            raise VenueHistoryError("unknown kind or time_format")

    def read(self, record: Mapping[str, Any]) -> VenueEvent:
        """The event `record` states, or `VenueHistoryError` naming the field."""
        given: dict[str, Any] = dict(self.constants)
        for name, column in self.columns.items():
            value = record.get(column)
            if value is not None and value != "":
                given[name] = value
        where = f"{self.kind} {given.get('id')!r}"
        lacking = [name for name in ("id", "time", "subaccount") if name not in given]
        if lacking:
            raise VenueHistoryError(f"{where}: needs {', '.join(lacking)}")

        def refuse(name: str) -> VenueHistoryError:
            column = self.columns.get(name, name)
            return VenueHistoryError(f"{where}: {column!r} cannot be read as {name}")

        values: dict[str, Any] = {}
        for name in ("id", "subaccount", "instrument", "asset", "batch"):
            if name in given:
                values[name] = str(given[name])
        for name in _NUMBERS:
            if name in given:
                number = _decimal(given[name])
                if number is None:
                    raise refuse(name)
                values[name] = -number if name in self.negate else number
        for name in ("revision", "sequence"):
            if name in given:
                number = _decimal(given[name])
                if number is None or number != number.to_integral_value():
                    raise refuse(name)
                values[name] = int(number)
        if "side" in given:
            sign = self.sides.get(str(given["side"]))
            if sign is None or values.get("quantity", Decimal(0)) < 0:
                raise refuse("side")
            if "quantity" in values:
                values["quantity"] *= sign
        if "status" in given:
            status = self.statuses.get(str(given["status"]))
            if status is None:
                raise refuse("status")
            values["status"] = status
        time = _time(given["time"], self.time_format)
        if time is None:
            raise refuse("time")
        return VenueEvent(kind=self.kind, time=time, source=record, **values)


@dataclass(frozen=True)
class HistoryPage:
    """One page of a read. `cursor` is what was sent to ask for it, `None` for
    the first, and `next_cursor` what it gave for the next, `None` on the last.
    `total` is the number of records in the whole read, where the venue says.
    `retrieved` is when this page was asked for, where that differs from its
    read: a record may change while the pages are fetched."""

    events: Sequence[VenueEvent]
    cursor: str | None = None
    next_cursor: str | None = None
    total: int | None = None
    retrieved: datetime.datetime | None = None


@dataclass(frozen=True, kw_only=True)
class HistoryRead:
    """One question put to a venue and the pages that answered it, in any order.

    It asked for the records of `kind` from `start`, included, to `end`,
    excluded, in `subaccount`, or in every subaccount where that is `None`.
    `retrieved` is when it was asked: of two versions of a record without
    revision numbers, the one retrieved later stands. An export with no pages
    is one `HistoryPage`.
    """

    kind: EventKind
    start: datetime.datetime
    end: datetime.datetime
    retrieved: datetime.datetime
    pages: Sequence[HistoryPage]
    subaccount: str | None = None


@dataclass(frozen=True)
class HistoryIssue:
    """Something a history lacks.

    `missing_page` is a page a read was pointed to and does not hold.
    `missing_records` is a read with fewer records than the venue's total.
    `sequence_gap` is a number the venue's own counter skips. `withdrawn` is an
    event that a later complete read of its time no longer holds.
    """

    problem: Literal["missing_page", "missing_records", "sequence_gap", "withdrawn"]
    kind: EventKind
    subaccount: str | None
    detail: str
    event: VenueEvent | None = None

    def __str__(self) -> str:
        account = "all subaccounts" if self.subaccount is None else self.subaccount
        return f"{self.kind} in {account}: {self.detail}"


@dataclass(frozen=True)
class EventRevision:
    """An event whose current version changed."""

    before: VenueEvent
    after: VenueEvent


@dataclass(frozen=True)
class ImportReport:
    """What one read changed.

    `late` holds the events added that an earlier complete read of the same time
    did not show; they are in `added` too. `repeated` counts the records that
    changed nothing.
    """

    added: tuple[VenueEvent, ...]
    revised: tuple[EventRevision, ...]
    late: tuple[VenueEvent, ...]
    repeated: int


@dataclass(frozen=True, kw_only=True)
class Allocation:
    """The part of one venue event that belongs to one of your own trades."""

    event: EventKey
    trade: str
    quantity: Decimal | None = None
    amount: Decimal | None = None
    fee: Decimal | None = None


@dataclass(frozen=True)
class Unallocated:
    """What an event states less what its allocations do. Each is zero where the
    two agree or neither states one."""

    event: VenueEvent
    quantity: Decimal
    amount: Decimal
    fee: Decimal


#: What orders the versions of an event: its revision, then when it was retrieved.
_Seen = tuple[int, datetime.datetime]


@dataclass(frozen=True)
class _Scope:
    """What a read asked and whether it was answered in full."""

    kind: EventKind
    subaccount: str | None
    start: datetime.datetime
    end: datetime.datetime
    retrieved: datetime.datetime
    keys: frozenset[EventKey]
    missing_cursors: tuple[str | None, ...]
    short_by: int

    @property
    def complete(self) -> bool:
        return not self.missing_cursors and self.short_by == 0

    def holds(self, event: VenueEvent) -> bool:
        return (
            event.kind == self.kind
            and self.subaccount in (None, event.subaccount)
            and self.start <= event.time < self.end
        )

    def covers(self, other: _Scope) -> bool:
        return (
            self.kind == other.kind
            and self.subaccount in (None, other.subaccount)
            and self.start <= other.start
            and other.end <= self.end
        )


class VenueHistory:
    """Every event read so far, in each version, and what is missing.

    `add` gives a new history and leaves this one as it is, so a refused read
    changes nothing.
    """

    def __init__(self) -> None:
        self._seen: dict[EventKey, dict[_Seen, VenueEvent]] = {}
        self._scopes: tuple[_Scope, ...] = ()

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, VenueHistory)
            and self._seen == other._seen
            and set(self._scopes) == set(other._scopes)
        )

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return f"VenueHistory({len(self._seen)} events, {len(self._scopes)} reads)"

    def add(self, read: HistoryRead) -> tuple[VenueHistory, ImportReport]:
        """The history with `read` in it, and what that changed.

        Raises `VenueHistoryError` for an event outside what the read asked, and
        for two versions of one event that neither a revision nor the time
        retrieved puts in order.
        """
        scope = _scope(read)
        records = [
            (
                event,
                scope.retrieved
                if page.retrieved is None
                else _utc(page.retrieved, "page's retrieved time"),
            )
            for page in read.pages
            for event in page.events
        ]
        after = VenueHistory()
        after._seen = dict(self._seen)
        after._scopes = self._scopes if scope in self._scopes else (*self._scopes, scope)
        for event, retrieved in records:
            if not scope.holds(event):
                raise VenueHistoryError(
                    f"{event.kind} {event.id!r} at {event.time.isoformat()} is outside what the "
                    "read asked; check its time format and subaccount"
                )
            order = (event.revision or 0, retrieved)
            versions = after._seen.get(event.key, {})
            held = versions.get(order)
            if held is not None and held != event:
                raise VenueHistoryError(
                    f"{event.kind} {event.id!r} is given twice with different details in reads "
                    "of one time"
                )
            if held is None:
                after._seen[event.key] = {**versions, order: event}

        added, revised, late = [], [], []
        for key in scope.keys:
            now = _latest(after._seen[key])
            if key not in self._seen:
                added.append(now)
                if any(s.complete and s.holds(now) and key not in s.keys for s in self._scopes):
                    late.append(now)
            elif (was := _latest(self._seen[key])) != now:
                revised.append(EventRevision(was, now))
        return after, ImportReport(
            tuple(sorted(added, key=_order)),
            tuple(sorted(revised, key=lambda change: _order(change.after))),
            tuple(sorted(late, key=_order)),
            len(records) - len(added) - len(revised),
        )

    def events(self, status: EventStatus | None = "final") -> tuple[VenueEvent, ...]:
        """The current version of each event with `status`, or of all of them for
        `None`, by time and then by the venue's sequence."""
        current = map(_latest, self._seen.values())
        return tuple(sorted((e for e in current if status in (None, e.status)), key=_order))

    def versions(self, key: EventKey) -> tuple[VenueEvent, ...]:
        """Each version of one event, the current one last."""
        kept: list[VenueEvent] = []
        for _, event in sorted(self._seen.get(key, {}).items()):
            if not kept or kept[-1] != event:
                kept.append(event)
        return tuple(kept)

    def issues(self) -> tuple[HistoryIssue, ...]:
        """What is missing now. An issue goes once a later read supplies it."""
        found: list[HistoryIssue] = []
        complete = [scope for scope in self._scopes if scope.complete]
        for scope in sorted(self._scopes, key=lambda s: (s.retrieved, s.kind, s.start)):
            if scope.complete or any(
                other.retrieved >= scope.retrieved and other.covers(scope) for other in complete
            ):
                continue
            window = f"the read of {scope.start.isoformat()} to {scope.end.isoformat()}"
            for cursor in scope.missing_cursors:
                page = "its first page" if cursor is None else f"the page at cursor {cursor!r}"
                detail = f"{window} lacks {page}"
                found.append(HistoryIssue("missing_page", scope.kind, scope.subaccount, detail))
            if scope.short_by:
                detail = f"{window} is {scope.short_by} short of the total the venue stated"
                found.append(HistoryIssue("missing_records", scope.kind, scope.subaccount, detail))
        found.extend(self._sequence_gaps())
        for event in self.events(None):
            last = max(retrieved for _, retrieved in self._seen[event.key])
            if any(
                s.retrieved > last and s.holds(event) and event.key not in s.keys for s in complete
            ):
                detail = f"{event.id!r} is gone from a later read of its time"
                found.append(HistoryIssue("withdrawn", event.kind, event.subaccount, detail, event))
        return tuple(found)

    def _sequence_gaps(self) -> Iterable[HistoryIssue]:
        counters: dict[tuple[str, EventKind], set[int]] = defaultdict(set)
        for event in self.events(None):
            if event.sequence is not None:
                counters[event.subaccount, event.kind].add(event.sequence)
        for (subaccount, kind), numbers in sorted(counters.items()):
            ordered = sorted(numbers)
            for before, after in zip(ordered, ordered[1:], strict=False):
                if after > before + 1:
                    one = after == before + 2
                    gap = f"{before + 1}" if one else f"{before + 1} to {after - 1}"
                    detail = f"the venue's sequence skips {gap}"
                    yield HistoryIssue("sequence_gap", kind, subaccount, detail)

    def unallocated(self, allocations: Iterable[Allocation]) -> tuple[Unallocated, ...]:
        """The final events your allocations do not account for exactly.

        Raises `VenueHistoryError` for an allocation of an event that is not
        final here.
        """
        shares: dict[EventKey, list[Allocation]] = defaultdict(list)
        for allocation in allocations:
            shares[allocation.event].append(allocation)
        left = []
        for event in self.events():
            parts = shares.pop(event.key, [])

            def rest(name: str, event: VenueEvent = event, parts: Any = parts) -> Decimal:
                stated = getattr(event, name) or Decimal(0)
                return stated - sum((getattr(p, name) or Decimal(0) for p in parts), Decimal(0))

            remainder = Unallocated(event, rest("quantity"), rest("amount"), rest("fee"))
            if remainder.quantity or remainder.amount or remainder.fee:
                left.append(remainder)
        for key in shares:
            raise VenueHistoryError(f"{key.kind} {key.id!r} is allocated and is not a final event")
        return tuple(left)


def _scope(read: HistoryRead) -> _Scope:
    start, end = _utc(read.start, "read's start"), _utc(read.end, "read's end")
    if start >= end:
        raise VenueHistoryError("the read must end after it starts")
    if read.kind not in _KINDS:
        raise VenueHistoryError(f"unknown kind {read.kind!r}")
    if not read.pages:
        raise VenueHistoryError("the read has no pages; an empty answer is one empty page")
    asked = {page.cursor for page in read.pages}
    pointed: set[str | None] = {p.next_cursor for p in read.pages if p.next_cursor is not None}
    missing = ({None} | pointed) - asked
    keys = frozenset(event.key for page in read.pages for event in page.events)
    total = max((page.total for page in read.pages if page.total is not None), default=0)
    return _Scope(
        read.kind,
        read.subaccount,
        start,
        end,
        _utc(read.retrieved, "read's retrieved time"),
        keys,
        tuple(sorted(missing, key=lambda cursor: (cursor is not None, cursor or ""))),
        max(0, total - len(keys)),
    )


def _utc(time: datetime.datetime, what: str) -> datetime.datetime:
    if time.utcoffset() is None:
        raise VenueHistoryError(f"the {what} has no time zone")
    return time.astimezone(datetime.UTC)


def _latest(versions: Mapping[_Seen, VenueEvent]) -> VenueEvent:
    return versions[max(versions)]


def _order(event: VenueEvent) -> tuple[datetime.datetime, int, EventKey]:
    return event.time, event.sequence or 0, event.key


def _decimal(value: Any) -> Decimal | None:
    """A number as written: a float is read by its shortest text."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        return None
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _time(value: Any, time_format: TimeFormat) -> datetime.datetime | None:
    if time_format in ("iso", "iso_utc"):
        try:
            time = (
                value
                if isinstance(value, datetime.datetime)
                else datetime.datetime.fromisoformat(str(value).strip())
            )
        except ValueError:
            return None
        if time.utcoffset() is None:
            return time.replace(tzinfo=datetime.UTC) if time_format == "iso_utc" else None
        return time
    count = _decimal(value)
    if count is None:
        return None
    multiply, divide = _EPOCH_UNITS[time_format]
    try:
        return _EPOCH + datetime.timedelta(microseconds=int(count * multiply // divide))
    except OverflowError:
        return None
