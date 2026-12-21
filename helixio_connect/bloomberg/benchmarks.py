"""Government benchmarks by issuer and tenor: `ZAR-GOVT-10Y` is the bond the
issuer's benchmark curve holds at 10Y on the market's date.

A benchmark is read off the issuer's sovereign curve (`YCGT0090 Index` for
South Africa), whose members are its benchmark bonds by tenor, with one bulk
request per issuer and date: the curve's members field under a date override.
The date override selects the member for the requested date. The member can change
independently of the newest issue.

A tenor the curve holds no member at on the day is refused, never answered
with the nearest member: the warning names the benchmark and the date and
lists the tenors the curve does hold. A date that is no business day on the
issuer's calendar is read on the business day before it, so a weekend answers
the Friday's members, bills included.
"""

from __future__ import annotations

import datetime
import logging
import re
from typing import Any

from .mapping import Benchmark, Mapping
from .transport import Transport

log = logging.getLogger(__name__)

#: A benchmark name: an issuer's currency, `GOVT`, and a tenor.
NAME = re.compile(r"^([A-Z]{3})-GOVT-(\d+[YM])$")
#: A tenor as a curve's members column spells it: `10Y`, `10 Y`, `10YR`, `6M`.
_TENOR = re.compile(r"^\s*(\d+)\s*([YM])", re.I)


def is_benchmark(identifier: str) -> bool:
    """Whether `identifier` names a benchmark (`ZAR-GOVT-10Y`)."""
    return NAME.match(identifier) is not None


def names_date(ask: Any) -> datetime.date | None:
    """The date the benchmark names of a security ask are read at, or `None`
    where it names none or states no date: the date its quotes are wanted
    at, else the market's own, which helixio states as `names_as_of` whether
    or not quotes are wanted. A helixio before that states neither on an ask
    for reference data alone, and the names are then read today."""
    if not any(is_benchmark(identifier) for identifier in ask.ids):
        return None
    wanted: datetime.date | None = ask.quotes_as_of
    return wanted if wanted is not None else getattr(ask, "names_as_of", None)


def tenor_of(text: Any) -> str | None:
    """A members column's tenor as a benchmark name spells it, or `None`."""
    match = _TENOR.match(str(text or ""))
    return None if match is None else f"{int(match.group(1))}{match.group(2).upper()}"


def read_on(benchmark: Benchmark, as_of: datetime.date) -> datetime.date:
    """The date the curve is read on: `as_of`, or the business day before it
    where `as_of` is none on the issuer's calendar (weekends alone where the
    mapping states no calendar)."""
    if benchmark.calendar is not None:
        import helixio as hlx

        return hlx.Calendar(benchmark.calendar).adjust(as_of, "preceding")
    while as_of.weekday() >= 5:
        as_of -= datetime.timedelta(days=1)
    return as_of


def members(
    transport: Transport, benchmark: Benchmark, as_of: datetime.date
) -> tuple[datetime.date, dict[str, str]]:
    """The curve's members on the day it is read for `as_of`: that day, and
    each tenor with the security that fills it, in the curve's order."""
    day = read_on(benchmark, as_of)
    rows = transport.bulk(
        benchmark.curve, benchmark.field, {benchmark.date_override: day.strftime("%Y%m%d")}
    )
    held: dict[str, str] = {}
    for row in rows:
        value = row.value if isinstance(row.value, dict) else {}
        tenor = tenor_of(value.get(benchmark.tenor_column))
        security = value.get(benchmark.ticker_column)
        if tenor is not None and isinstance(security, str) and security.strip():
            held.setdefault(tenor, security.strip())
    return day, held


def resolve_names(
    transport: Transport,
    mapping: Mapping,
    names: list[str],
    as_of: datetime.date,
) -> dict[str, str]:
    """Each benchmark name of `names` the curves answer on `as_of`, with the
    security that is the benchmark then. One bulk request per issuer. A name
    whose issuer has no `[benchmarks]` table, or whose tenor the curve holds
    no member at that day, is left out and the reason logged."""
    wanted: dict[str, list[tuple[str, str]]] = {}
    for name in names:
        match = NAME.match(name)
        if match is not None:
            wanted.setdefault(match.group(1), []).append((name, match.group(2)))
    found: dict[str, str] = {}
    for issuer, asked in wanted.items():
        benchmark = mapping.benchmark(issuer)
        if benchmark is None:
            for name, _ in asked:
                log.warning(
                    "no [benchmarks.%s] table in the mapping, so %s is not resolved; "
                    "it is left out",
                    issuer,
                    name,
                )
            continue
        day, held = members(transport, benchmark, as_of)
        for name, tenor in asked:
            if tenor in held:
                found[name] = held[tenor]
            else:
                log.warning(
                    "%s on %s: %s holds no %s member that day; it holds %s. "
                    "It is left out, not answered with the nearest tenor",
                    name,
                    day,
                    benchmark.curve,
                    tenor,
                    ", ".join(held) or "none",
                )
    return found
