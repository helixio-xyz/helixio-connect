"""What a source was answered, kept as the vendor returned it: the cache a
live source reads through.

A `Recording` holds raw rows: every reference and bulk answer under the as-of
date of the fetch that asked for it, every dated print under its own date, and
what was asked, so a value the vendor did not hold is told from one it was
never asked for. Nothing in it has been scaled or converted by a mapping, so a
mapping corrected later still applies to what was recorded.

`CachingTransport` wraps a live transport: a request the recording was already
asked is answered from it, the rest is passed on, and what comes back fills a
buffer that joins the recording only when the fetch returns.

A recording lives in memory only. It is never written to a file or read from
one.

`docs/recording.md` describes all of this for a user.
"""

from __future__ import annotations

import datetime
import logging
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .bloomberg.transport import Overrides, Row, Transport, Value, ask_history

log = logging.getLogger(__name__)

#: A reference or bulk cell's key: security, field, overrides as text.
Cell = tuple[str, str, str]

#: A closed range of dates that was asked.
Span = tuple[datetime.date, datetime.date]

_DAY = datetime.timedelta(days=1)


class RecordingError(Exception):
    """A recording could not be used.

    It is never treated as an empty recording: helixio reports it as a source
    failure, so it is not mistaken for a gap.
    """


def overrides_key(overrides: Overrides | None) -> str:
    """`overrides` as text: the sorted `NAME=value` pairs, empty for none."""
    return ";".join(f"{name}={value}" for name, value in sorted((overrides or {}).items()))


class _Unkeepable(Exception):
    """A value a recording cannot hold."""


def _plain(value: Any) -> Any:
    """`value` as the plain value a recording holds for it.

    A subclass of a number, a text or a date (a library's own float or
    timestamp type) is kept as the plain value it equals, so a recording
    holds no library type. Anything else raises `_Unkeepable`.
    """
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value)
    if isinstance(value, str):
        return str(value)
    if isinstance(value, datetime.datetime):
        if value.tzinfo is not None:
            raise _Unkeepable("a time with a time zone")
        return datetime.datetime(
            value.year,
            value.month,
            value.day,
            value.hour,
            value.minute,
            value.second,
            value.microsecond,
        )
    if isinstance(value, datetime.date):
        return datetime.date(value.year, value.month, value.day)
    if isinstance(value, datetime.time):
        if value.tzinfo is not None:
            raise _Unkeepable("a time with a time zone")
        return datetime.time(value.hour, value.minute, value.second, value.microsecond)
    if isinstance(value, Mapping):
        return {_plain(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    raise _Unkeepable(f"a {type(value).__name__}")


@dataclass
class RecordedDate:
    """One as-of date as recorded: the day and time it was fetched, and the
    reference and bulk answers of that day's fetches."""

    recorded_on: datetime.date
    recorded_at: datetime.datetime
    reference: dict[Cell, Value] = field(default_factory=dict)
    bulk: dict[Cell, list[dict[str, Any]]] = field(default_factory=dict)
    asked: set[Cell] = field(default_factory=set)
    """The reference cells asked for this date, answered or not. A bulk cell
    asked is one `bulk` holds, its rows empty where the vendor held none."""

    def is_close(self, as_of: datetime.date) -> bool:
        """Whether this was fetched after `as_of`, and so holds its close."""
        return self.recorded_on > as_of

    def serves(self, as_of: datetime.date, today: datetime.date) -> bool:
        """Whether a fetch of `as_of` made on `today` may be answered from
        this: it holds the close, or was itself fetched today. Values of a
        moment fetched on an earlier day are not served again."""
        return self.is_close(as_of) or self.recorded_on == today


@dataclass(frozen=True)
class Recorded:
    """One line of a listing: an as-of date a recording can answer.

    `intraday` is a date recorded on the date itself: its values are those of
    the moment, not the close.
    """

    as_of: datetime.date
    recorded_on: datetime.date
    recorded_at: datetime.datetime

    @property
    def intraday(self) -> bool:
        return self.recorded_on <= self.as_of


@dataclass
class Buffer:
    """What one fetch has been answered so far. It joins the recording only
    if the fetch returns."""

    reference: dict[Cell, Value] = field(default_factory=dict)
    bulk: dict[Cell, list[dict[str, Any]]] = field(default_factory=dict)
    undated: dict[tuple[str, str], Value | list[Any]] = field(default_factory=dict)
    prints: dict[Cell, dict[datetime.date, Value]] = field(default_factory=dict)
    asked: dict[Cell, list[Span]] = field(default_factory=dict)
    asked_reference: set[Cell] = field(default_factory=set)
    """The reference cells the vendor was asked, answered or not."""
    asked_undated: set[tuple[str, str]] = field(default_factory=set)
    """The static cells the vendor was asked, answered or not."""
    forwarded: int = 0
    """How many requests reached the vendor."""


class Recording:
    """Everything a source was answered, by as-of date.

    `mapping` is the text of the mapping documents the source was built on, as
    `(name, text)` pairs in order, or `None` where the mapping was built in
    code. `provider` names the vendor whose rows these are.

    Sources fill recordings in memory.
    """

    def __init__(
        self,
        mapping: Iterable[tuple[str, str]] | None = None,
        provider: str = "bloomberg",
    ) -> None:
        self.provider = provider
        self.mapping: tuple[tuple[str, str], ...] | None = (
            None if mapping is None else tuple((str(n), str(t)) for n, t in mapping)
        )
        self.dates: dict[datetime.date, RecordedDate] = {}
        self.undated: dict[tuple[str, str], Value | list[Any]] = {}
        self.prints: dict[Cell, dict[datetime.date, Value]] = {}
        self.asked: dict[Cell, list[Span]] = {}
        self.asked_undated: set[tuple[str, str]] = set()
        """The statics that were asked with no date, answered or not."""
        self.settled: dict[Cell, list[Span]] = {}
        """The ranges of each series asked after their days had passed: what
        they hold, or lack, is what the vendor has for good."""
        self.unsettled: dict[Cell, tuple[datetime.date, list[Span]]] = {}
        """The ranges of each series asked on or before the day they were
        asked, with that day: served again that day only."""
        self._lock = threading.Lock()

    def __getstate__(self) -> dict[str, Any]:
        state = dict(self.__dict__)
        state["_lock"] = None
        return state

    def __setstate__(self, state: dict[str, Any]) -> None:
        self.__dict__.update(state)
        self._lock = threading.Lock()

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, Recording)
            and self.provider == other.provider
            and self.mapping == other.mapping
            and self.dates == other.dates
            and self.undated == other.undated
            and self.prints == other.prints
            and self.asked == other.asked
            and self.asked_undated == other.asked_undated
            and self.settled == other.settled
            and self.unsettled == other.unsettled
        )

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return (
            f"Recording({self.provider}, dates={len(self.dates)}, "
            f"series={len(self.prints)}, statics={len(self.undated)})"
        )

    # --- what it holds ------------------------------------------------------

    @property
    def is_empty(self) -> bool:
        """Whether nothing at all was recorded."""
        return not (self.dates or self.undated or self.prints or self.asked)

    def recorded(self) -> list[Recorded]:
        """The as-of dates held, in date order."""
        return [
            Recorded(as_of, held.recorded_on, held.recorded_at)
            for as_of, held in sorted(self.dates.items())
        ]

    def span(self, security: str, field: str, overrides: str = "") -> Span | None:
        """The first and last date asked of one series, or `None` where it was
        never asked."""
        spans = self.asked.get((security, field, overrides))
        if not spans:
            return None
        return spans[0][0], spans[-1][1]

    def was_asked(
        self, security: str, field: str, date: datetime.date, overrides: str = ""
    ) -> bool:
        """Whether `date` lies inside a range that was asked of the series."""
        return any(
            start <= date <= end for start, end in self.asked.get((security, field, overrides), ())
        )

    def clear(self) -> None:
        """Forgets everything recorded. The mapping is kept."""
        with self._lock:
            self.dates.clear()
            self.undated.clear()
            self.prints.clear()
            self.asked.clear()
            self.asked_undated.clear()
            self.settled.clear()
            self.unsettled.clear()

    def history_held(
        self, security: str, field: str, today: datetime.date, overrides: str = ""
    ) -> list[Span]:
        """The ranges of one series a fetch made on `today` need not ask
        again: those asked after their days had passed, and those asked
        earlier today."""
        cell = (security, field, overrides)
        spans = list(self.settled.get(cell, ()))
        day, fresh = self.unsettled.get(cell, (None, ()))
        if day == today:
            spans.extend(fresh)
        return _united(spans)

    # --- filling it ---------------------------------------------------------

    def commit(
        self,
        buffer: Buffer,
        as_of: datetime.date | None,
        today: datetime.date,
        now: datetime.datetime,
    ) -> None:
        """Joins one finished fetch to the recording.

        `as_of` is the date the fetch was for, or `None` for one that belongs
        to no date (fixings alone, reference data with no quotes). `today` is
        the day the fetch counted as today.

        A date fetched on the date itself holds the values of a moment: a
        fetch on a later day replaces it whole, so it is never a mix of a
        moment and a close. Fetches of the same day are united, and so are
        fetches of a date's close made on different days. Within what is
        united, a cell asked again takes the new answer, and loses its value
        where the vendor no longer holds one. A range of a series asked again
        takes the new prints and loses those the vendor no longer returns.
        """
        with self._lock:
            if as_of is not None:
                held = self.dates.get(as_of)
                if held is None or not (held.recorded_on == today or held.is_close(as_of)):
                    self.dates[as_of] = RecordedDate(
                        today,
                        now,
                        dict(buffer.reference),
                        dict(buffer.bulk),
                        set(buffer.asked_reference),
                    )
                else:
                    for cell in buffer.asked_reference - buffer.reference.keys():
                        held.reference.pop(cell, None)
                    held.reference.update(buffer.reference)
                    held.bulk.update(buffer.bulk)
                    held.asked |= buffer.asked_reference
                    held.recorded_on = max(held.recorded_on, today)
                    held.recorded_at = max(held.recorded_at, now)
            for static in buffer.asked_undated - buffer.undated.keys():
                self.undated.pop(static, None)
            self.undated.update(buffer.undated)
            self.asked_undated |= buffer.asked_undated
            for cell, spans in buffer.asked.items():
                held_prints = self.prints.get(cell)
                if held_prints:
                    for date in [d for d in held_prints if _within(d, spans)]:
                        del held_prints[date]
                self.asked[cell] = _united([*self.asked.get(cell, ()), *spans])
                # A day with no print is one the vendor has nothing for only
                # once a later print shows the series has moved past it. The
                # days after the last print may yet be published, so they are
                # held for the rest of today and asked again on a later day.
                printed = {*(held_prints or ()), *buffer.prints.get(cell, ())}
                proven = [
                    (start, min(end, max(d for d in printed if d >= start)))
                    for start, end in spans
                    if any(d >= start for d in printed)
                ]
                self._settle(cell, proven, today)
                pending = [gap for start, end in spans for gap in _lacking(start, end, proven)]
                if pending:
                    day, fresh = self.unsettled.get(cell, (today, []))
                    self.unsettled[cell] = (
                        today,
                        _united([*(fresh if day == today else ()), *pending]),
                    )
            for cell, prints in buffer.prints.items():
                self.prints.setdefault(cell, {}).update(prints)

    def _settle(self, cell: Cell, spans: Iterable[Span], today: datetime.date) -> None:
        """Notes `spans` of `cell` as asked on `today`: the days before it as
        settled, today and the days after it as asked today alone."""
        past = [(start, min(end, today - _DAY)) for start, end in spans if start < today]
        if past:
            self.settled[cell] = _united([*self.settled.get(cell, ()), *past])
        ahead = [(max(start, today), end) for start, end in spans if end >= today]
        if ahead:
            day, fresh = self.unsettled.get(cell, (today, []))
            self.unsettled[cell] = (today, _united([*(fresh if day == today else ()), *ahead]))

    def merge(self, other: Recording) -> Recording:
        """Joins `other` into this recording, and returns this one.

        Prints and asked ranges are united, `other`'s print winning where both
        hold one. For an as-of date both hold: two closes are united, as are
        two fetches of the same day, `other`'s answer winning for a cell both
        asked; a date fetched on the date itself gives way to the other where
        that was fetched on a later day. This recording keeps its own mapping
        and takes `other`'s only where it has none.
        """
        if other.provider != self.provider:
            raise RecordingError(
                f"a {other.provider} recording cannot be merged into a {self.provider} one"
            )
        with self._lock:
            for as_of, theirs in other.dates.items():
                ours = self.dates.get(as_of)
                same_day = ours is not None and theirs.recorded_on == ours.recorded_on
                closes = ours is not None and ours.is_close(as_of) and theirs.is_close(as_of)
                if ours is not None and (same_day or closes):
                    for cell in theirs.asked - theirs.reference.keys():
                        ours.reference.pop(cell, None)
                    ours.reference.update(theirs.reference)
                    ours.bulk.update(theirs.bulk)
                    ours.asked |= theirs.asked
                    ours.recorded_on = max(ours.recorded_on, theirs.recorded_on)
                    ours.recorded_at = max(ours.recorded_at, theirs.recorded_at)
                elif ours is None or theirs.recorded_on > ours.recorded_on:
                    self.dates[as_of] = RecordedDate(
                        theirs.recorded_on,
                        theirs.recorded_at,
                        dict(theirs.reference),
                        dict(theirs.bulk),
                        set(theirs.asked),
                    )
            for static in other.asked_undated - other.undated.keys():
                self.undated.pop(static, None)
            self.undated.update(other.undated)
            self.asked_undated |= other.asked_undated
            for cell, prints in other.prints.items():
                self.prints.setdefault(cell, {}).update(prints)
            for cell, spans in other.asked.items():
                self.asked[cell] = _united([*self.asked.get(cell, ()), *spans])
            for cell, spans in other.settled.items():
                self.settled[cell] = _united([*self.settled.get(cell, ()), *spans])
            for cell, (day, spans) in other.unsettled.items():
                ours_day, ours_spans = self.unsettled.get(cell, (day, []))
                if day > ours_day:
                    self.unsettled[cell] = (day, list(spans))
                elif day == ours_day:
                    self.unsettled[cell] = (day, _united([*ours_spans, *spans]))
            if self.mapping is None:
                self.mapping = other.mapping
        return self


def _united(spans: Iterable[Span]) -> list[Span]:
    """`spans` in date order, those that touch or overlap joined."""
    out: list[Span] = []
    for start, end in sorted(spans):
        if out and start <= out[-1][1] + _DAY:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def _within(date: datetime.date, spans: Iterable[Span]) -> bool:
    """Whether `date` lies inside one of `spans`."""
    return any(start <= date <= end for start, end in spans)


def _lacking(start: datetime.date, end: datetime.date, held: Iterable[Span]) -> list[Span]:
    """The ranges of `start` to `end` that `held` does not cover, in order."""
    out: list[Span] = []
    at = start
    for held_start, held_end in _united(held):
        if held_end < at or held_start > end:
            continue
        if held_start > at:
            out.append((at, held_start - _DAY))
        at = held_end + _DAY
        if at > end:
            break
    if at <= end:
        out.append((at, end))
    return out


class CachingTransport:
    """A transport that answers what a `Recording` was already asked from it,
    passes the rest to `inner`, and notes what comes back in a `Buffer`.

    `recording` is the cache read, `as_of` the date the fetch is for (or
    `None` for one that belongs to no date) and `today` the day it counts as
    today. A reference or bulk cell is answered from the recording where it
    was asked for `as_of` and the date may still be served (`RecordedDate.
    serves`), or where it is a static the recording holds with no date. A
    history range is answered from the prints held for the days the recording
    was asked, and only the days it was not are passed on; the days after a
    series' last print are passed on again from the next day, since a print
    may yet be published for them. A cell that was asked and has no value is
    a value the vendor did not hold, and is not asked again. What the buffer
    already holds is never asked twice in one fetch.

    With `bypass`, or with no `recording`, nothing is read from the recording:
    every request reaches `inner`, and the buffer's answers replace the
    recording's when it is committed.

    `static_fields` names the reference fields that describe a security and
    carry no date. An answer for one is also kept undated, so the security can
    be found again whichever date is asked. `dated` names the securities that
    never are: the ones the mapping reads marks from. What a generic pillar
    reports under such a field (the next meeting's date under `MATURITY`)
    changes as it rolls, and belongs to the date it was read for.

    It keeps the transport contract: what the vendor does not hold is left
    out, and a failure of `inner` is raised as it came.
    """

    def __init__(
        self,
        inner: Transport,
        buffer: Buffer,
        static_fields: Iterable[str] = (),
        dated: Iterable[str] = (),
        *,
        recording: Recording | None = None,
        as_of: datetime.date | None = None,
        today: datetime.date | None = None,
        bypass: bool = False,
    ) -> None:
        self.inner = inner
        self.buffer = buffer
        self.static_fields = frozenset(static_fields)
        self.dated = frozenset(dated)
        self.as_of = as_of
        self.today = today
        # With no day to judge freshness by, nothing held can be served.
        self.recording = None if bypass or today is None else recording

    def __repr__(self) -> str:
        return f"CachingTransport({self.inner!r})"

    # --- what the cache holds ---------------------------------------------------

    def _served(self) -> RecordedDate | None:
        """What the recording holds for the fetch's date, where it may still
        be served."""
        if self.recording is None or self.as_of is None or self.today is None:
            return None
        held = self.recording.dates.get(self.as_of)
        return held if held is not None and held.serves(self.as_of, self.today) else None

    def _static(self, security: str, name: str, key: str) -> bool:
        return not key and name in self.static_fields and security not in self.dated

    def _reference_held(self, cell: Cell) -> tuple[bool, Value | None]:
        """Whether `cell` was already asked, and the value it was answered
        with: `None` where the vendor held none."""
        if cell in self.buffer.asked_reference:
            return True, self.buffer.reference.get(cell)
        if self.recording is None:
            return False, None
        security, name, key = cell
        held = self._served()
        if held is not None and held.reference.get(cell) is not None:
            return True, held.reference[cell]
        if self._static(security, name, key):
            static = self.recording.undated.get((security, name))
            if static is not None and not isinstance(static, list):
                return True, static
            if (security, name) in self.recording.asked_undated:
                return True, None
        return held is not None and cell in held.asked, None

    def _bulk_held(self, cell: Cell) -> list[dict[str, Any]] | None:
        """The rows `cell` was answered with, or `None` where it was never
        asked."""
        if cell in self.buffer.bulk:
            return self.buffer.bulk[cell]
        if self.recording is None:
            return None
        security, name, key = cell
        held = self._served()
        if held is not None and cell in held.bulk:
            return held.bulk[cell]
        if self._static(security, name, key):
            static = self.recording.undated.get((security, name))
            if isinstance(static, list):
                return static
        return None

    def _history_held(self, cell: Cell) -> list[Span]:
        """The ranges of `cell` that need not be asked."""
        spans = list(self.buffer.asked.get(cell, ()))
        if self.recording is not None and self.today is not None:
            spans.extend(self.recording.history_held(cell[0], cell[1], self.today, cell[2]))
        return spans

    # --- the three requests -------------------------------------------------------

    def reference(
        self,
        securities: Sequence[str],
        fields: Sequence[str],
        overrides: Overrides | None = None,
    ) -> list[Row]:
        key = overrides_key(overrides)
        rows: list[Row] = []
        lacking: dict[str, list[str]] = {}
        for security in dict.fromkeys(securities):
            for name in dict.fromkeys(fields):
                held, value = self._reference_held((security, name, key))
                if not held:
                    lacking.setdefault(security, []).append(name)
                elif value is not None:
                    rows.append(Row(security, name, None, value))
        # One request for each set of fields lacked, so a security lacking
        # them all is asked as it would have been and no cell is asked twice.
        groups: dict[tuple[str, ...], list[str]] = {}
        for security, names in lacking.items():
            groups.setdefault(tuple(names), []).append(security)
        for lacked, group in groups.items():
            rows.extend(self._ask_reference(group, list(lacked), overrides, key))
        return rows

    def _ask_reference(
        self,
        securities: Sequence[str],
        fields: Sequence[str],
        overrides: Overrides | None,
        key: str,
    ) -> list[Row]:
        rows = self.inner.reference(securities, fields, overrides)
        self.buffer.forwarded += 1
        unkept: set[Cell] = set()
        for row in rows:
            cell = (row.security, row.field, key)
            try:
                value = _plain(row.value)
            except _Unkeepable as why:
                _unkept(row, why)
                unkept.add(cell)
                continue
            self.buffer.reference[cell] = value
            if self._static(row.security, row.field, key):
                self.buffer.undated[(row.security, row.field)] = value
        # A cell asked and not answered is a value the vendor does not hold.
        # One whose value cannot be kept is asked again each time.
        for security in securities:
            for name in fields:
                if (security, name, key) in unkept:
                    continue
                self.buffer.asked_reference.add((security, name, key))
                if self._static(security, name, key):
                    self.buffer.asked_undated.add((security, name))
        return rows

    def history(
        self,
        securities: Sequence[str],
        fields: Sequence[str],
        start: datetime.date,
        end: datetime.date,
        overrides: Overrides | None = None,
    ) -> list[Row]:
        frozen = tuple(sorted((overrides or {}).items()))
        key = overrides_key(overrides)
        if start > end:
            self.buffer.forwarded += 1
            return ask_history(self.inner, securities, fields, start, end, frozen)
        asked_securities = list(dict.fromkeys(securities))
        asked_fields = list(dict.fromkeys(fields))
        lacking: dict[tuple[Span, ...], list[tuple[str, str]]] = {}
        for security in asked_securities:
            for name in asked_fields:
                spans = tuple(_lacking(start, end, self._history_held((security, name, key))))
                if spans:
                    lacking.setdefault(spans, []).append((security, name))
        raw: list[Row] = []
        for spans, cells in lacking.items():
            group = list(dict.fromkeys(security for security, _ in cells))
            names = list(dict.fromkeys(name for _, name in cells))
            if len(cells) == len(group) * len(names):
                asks = [(group, names)]
            else:
                asks = [
                    ([security for security, held in cells if held == name], [name])
                    for name in names
                ]
            for ask_securities, ask_fields in asks:
                for span in spans:
                    raw.extend(self._ask_history(ask_securities, ask_fields, span, frozen, key))
        rows: list[Row] = []
        for security in asked_securities:
            for name in asked_fields:
                cell = (security, name, key)
                fresh = self.buffer.asked.get(cell, ())
                prints: dict[datetime.date, Value] = {}
                if self.recording is not None:
                    prints.update(
                        (date, value)
                        for date, value in self.recording.prints.get(cell, {}).items()
                        if start <= date <= end and not _within(date, fresh)
                    )
                prints.update(
                    (date, value)
                    for date, value in self.buffer.prints.get(cell, {}).items()
                    if start <= date <= end
                )
                rows.extend(Row(security, name, date, prints[date]) for date in sorted(prints))
        return rows + raw

    def _ask_history(
        self,
        securities: Sequence[str],
        fields: Sequence[str],
        span: Span,
        frozen: tuple[tuple[str, str], ...],
        key: str,
    ) -> list[Row]:
        """Asks `inner` for one range, notes it, and returns the rows whose
        value cannot be kept: they are part of this answer and of no later
        one."""
        start, end = span
        answer = ask_history(self.inner, securities, fields, start, end, frozen)
        self.buffer.forwarded += 1
        for security in securities:
            for name in fields:
                self.buffer.asked.setdefault((security, name, key), []).append(span)
        unkept: list[Row] = []
        for row in answer:
            if row.date is None:
                continue
            try:
                value = _plain(row.value)
            except _Unkeepable as why:
                _unkept(row, why)
                unkept.append(row)
                continue
            self.buffer.prints.setdefault((row.security, row.field, key), {})[row.date] = value
        return unkept

    def bulk(
        self,
        security: str,
        field: str,
        overrides: Overrides | None = None,
    ) -> list[Row]:
        key = overrides_key(overrides)
        held = self._bulk_held((security, field, key))
        if held is not None:
            return [Row(security, field, None, dict(row)) for row in held]
        rows = self.inner.bulk(security, field, overrides)
        self.buffer.forwarded += 1
        # A sub-field a recording cannot hold (a curve member's `Last Update`,
        # which carries a time zone) is left out of each row and named once;
        # the rest of the row is kept, so the answer is still cached.
        kept: list[dict[Any, Any]] = []
        unkept: dict[str, str] = {}
        for row in rows:
            if not isinstance(row.value, Mapping):
                continue
            plain: dict[Any, Any] = {}
            for name, value in row.value.items():
                try:
                    plain[_plain(name)] = _plain(value)
                except _Unkeepable as why:
                    unkept.setdefault(str(name), str(why))
            kept.append(plain)
        for column, reason in unkept.items():
            log.warning(
                "the bulk answer for %s %s holds %s under %s, which a recording cannot keep; "
                "its rows are recorded without %s",
                security,
                field,
                reason,
                column,
                column,
            )
        self.buffer.bulk[(security, field, key)] = kept
        # A static bulk field (a bond's call schedule) is kept undated too,
        # so the security it describes is stated alike on every date.
        if self._static(security, field, key):
            self.buffer.undated[(security, field)] = kept
        return rows


def _unkept(row: Row, why: Exception) -> None:
    log.warning(
        "the value of %s %s is %s, which a recording cannot keep; it is not recorded",
        row.security,
        row.field,
        why,
    )
