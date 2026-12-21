"""The seam between the source and Bloomberg.

Everything above this module speaks in plain rows; nothing above it imports a
Bloomberg library. A transport is any object with the three methods of
`Transport`. `XbbgTransport` reaches a Terminal; `FakeTransport` answers from
memory.

The contract a transport keeps:

- A security or a field Bloomberg does not know is **left out** of the rows
  returned. It is never an exception and never a placeholder row.
- A date with no print is left out of a history answer. No fill is applied.
- A failure of the request as a whole (no connection, a timeout, a refused
  request) raises `BloombergError`.
- `history` takes `overrides` as its last, optional argument. The source
  passes it only for rows that state overrides, so a transport written
  without it still serves every other row.
"""

from __future__ import annotations

import datetime
import inspect
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple, Protocol, runtime_checkable

#: What a cell can hold. A bulk row's value is a mapping of its sub-fields.
Value = float | int | str | bool | datetime.date | datetime.datetime | Mapping[str, Any]

#: Bloomberg field overrides, as `{"SETTLE_DT": "20261117"}`.
Overrides = Mapping[str, str]


class TransportError(Exception):
    """A vendor could not be reached, or a request failed as a whole.

    The base of every transport's failure, whichever vendor it reaches.
    helixio wraps it in a `SourceError` and keeps it as the `__cause__`, so a
    failure is reported as a failure and never as a gap.
    """


class BloombergError(TransportError):
    """Bloomberg could not be reached, or a request failed as a whole.

    helixio wraps it in a `SourceError` and keeps it as the `__cause__`, so a
    failure is reported as a failure and never as a gap.
    """


class Row(NamedTuple):
    """One value Bloomberg returned.

    `date` is the print's date in a history answer and `None` in a reference
    or bulk answer.
    """

    security: str
    field: str
    date: datetime.date | None
    value: Value


@dataclass(frozen=True)
class ReferenceRequest:
    """A reference-data request: the current value of each field."""

    securities: tuple[str, ...]
    fields: tuple[str, ...]
    overrides: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class HistoryRequest:
    """A historical request: each field's daily prints from `start` to `end`."""

    securities: tuple[str, ...]
    fields: tuple[str, ...]
    start: datetime.date
    end: datetime.date
    overrides: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class BulkRequest:
    """A bulk request: one field of one security that returns many rows."""

    security: str
    field: str
    overrides: tuple[tuple[str, str], ...] = ()


Request = ReferenceRequest | HistoryRequest | BulkRequest


@runtime_checkable
class Transport(Protocol):
    """The three requests the source makes of Bloomberg."""

    def reference(
        self,
        securities: Sequence[str],
        fields: Sequence[str],
        overrides: Overrides | None = None,
    ) -> list[Row]:
        """The current value of each field of each security, `date` unset."""
        ...

    def history(
        self,
        securities: Sequence[str],
        fields: Sequence[str],
        start: datetime.date,
        end: datetime.date,
        overrides: Overrides | None = None,
    ) -> list[Row]:
        """Each field's prints dated from `start` to `end` inclusive."""
        ...

    def bulk(
        self,
        security: str,
        field: str,
        overrides: Overrides | None = None,
    ) -> list[Row]:
        """One row per bulk row, its `value` a mapping of the sub-fields."""
        ...


def frozen_overrides(overrides: Overrides | None) -> tuple[tuple[str, str], ...]:
    """`overrides` as a sorted tuple, so a request compares and hashes."""
    return tuple(sorted((overrides or {}).items()))


def ask_history(
    transport: Transport,
    securities: Sequence[str],
    fields: Sequence[str],
    start: datetime.date,
    end: datetime.date,
    overrides: tuple[tuple[str, str], ...],
) -> list[Row]:
    """A history request, carrying `overrides` where the rows state any.

    The argument is passed only then, so a transport whose `history` was
    written before overrides existed still serves every row that states
    none. Given overrides it cannot carry, it is refused by name: sending
    the request without them would return a different quantity.
    """
    if not overrides:
        return transport.history(securities, fields, start, end)
    parameters = inspect.signature(transport.history).parameters
    takes = "overrides" in parameters or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()
    )
    if not takes:
        stated = ", ".join(f"{name}={value}" for name, value in overrides)
        raise BloombergError(
            f"{type(transport).__name__}.history takes no overrides, and the mapping states "
            f"{stated} for {securities[0]}; add an optional overrides argument to it"
        )
    return transport.history(securities, fields, start, end, overrides=dict(overrides))
