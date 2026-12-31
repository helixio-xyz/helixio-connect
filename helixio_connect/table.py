"""`TableSource`: a helixio data source answered from a table of your own quotes.

The table is a CSV file, a pandas DataFrame or a polars DataFrame, with one
quote to a row: `key` and `value`, and optionally `date` and `scale`. A key is
helixio's own name for the quote, so there is no mapping. `docs/table.md`
describes the keys and their units.

It keeps the contract every source keeps: a quote the table does not hold for
the date asked is a gap, never filled or carried forward, and a strip or vol
surface held only in part is refused.

Neither dataframe library is imported here. A frame is read through its own
methods.
"""

from __future__ import annotations

import csv
import datetime
import logging
import math
import os
from collections.abc import Iterable, Iterator
from typing import Any

from .bloomberg.settings import (
    FUTURE_FAMILY,
    FX_VOL_FAMILY,
    MappingError,
    template_family,
    vol_pair,
)
from .completeness import INCOMPLETE, FetchReport, Incomplete, IncompleteMarketData, Notes

log = logging.getLogger(__name__)

#: The columns a table must have, and those it may. Any other is ignored.
_REQUIRED = ("key", "value")
_OPTIONAL = ("date", "scale")

#: One key's values by date; `None` where the table has a row and no value.
_Prints = dict[datetime.date, float | None]


class TableError(ValueError):
    """A table cannot be read as quotes. The message names the row."""


class TableSource:
    """A helixio data source that answers from a table of quotes.

    `table` is the path of a CSV file, a pandas DataFrame or a polars
    DataFrame, with the columns `key` and `value`. Where it has a
    `scale` column, each value is multiplied by it: 0.01 for a rate in percent.

    `date` is the day the quotes were observed, for a table with no `date`
    column. Where there is one, `date` fills its empty cells. A row with a date
    from neither is refused, so a quote of an unknown day is never used.

    The table is read when the source is built, and a DataFrame changed
    afterwards does not change the source. A refresh reads a CSV file again.

    A strip that lacks a tenor the table holds on another date is refused, as
    is such a vol surface. Set `incomplete="warn"` to accept it and read what
    is missing from `last_report`.
    """

    def __init__(
        self,
        table: Any,
        *,
        date: datetime.date | str | None = None,
        incomplete: Incomplete = "raise",
    ) -> None:
        if incomplete not in INCOMPLETE:
            raise ValueError(f"incomplete must be one of {INCOMPLETE}, not {incomplete!r}")
        self.incomplete = incomplete
        self.date = None if date is None else _date(date, "TableSource")
        self.path = os.fspath(table) if isinstance(table, (str, os.PathLike)) else None
        self._last_report: FetchReport | None = None
        self._fill(_csv_rows(self.path) if self.path is not None else _frame_rows(table))

    def _fill(self, rows: Iterable[_Raw]) -> None:
        quotes, strips = _quotes(rows, self.date)
        self._quotes: dict[str, _Prints] = quotes
        #: The locators the table holds of each template, on any date.
        self._strips: dict[str, list[str]] = strips

    def __getstate__(self) -> dict[str, Any]:
        return {**self.__dict__, "_last_report": None}

    def __eq__(self, other: object) -> bool:
        return isinstance(other, TableSource) and (
            self.path,
            self.incomplete,
            self._quotes,
        ) == (other.path, other.incomplete, other._quotes)

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        held = "a DataFrame" if self.path is None else repr(self.path)
        return f"TableSource({held}, keys={len(self._quotes)})"

    @property
    def last_report(self) -> FetchReport | None:
        """What the last `fetch` or `refresh` left out or substituted, or
        `None` before one."""
        return self._last_report

    # --- the ports ------------------------------------------------------------

    def recipes(self, ask: Any) -> list[Any]:
        """helixio's own curve recipes, cut down to the strips the table holds.

        helixio builds USD from a deposit, meetings, futures and swaps. A table
        of swaps alone builds it from the swaps. A recipe the table holds in
        full, or not at all, is left to helixio.
        """
        import helixio as hlx

        market = hlx.MarketContext(ask.as_of)
        specs = []
        for key in dict.fromkeys(market.recipes().to_dict()["key"]):
            recipe = market.recipe(key)
            segments = recipe.discount_segments().to_dict()
            if any(segments["window"]):
                continue
            stated = list(zip(segments["role"], segments["template"], strict=True))
            own = {index: recipe.own_strip(index) for index in recipe.projection_indices()}
            kept = [(role, template) for role, template in stated if template in self._strips]
            projection = {
                index: template or "telescoping"
                for index, template in own.items()
                if template is None or template in self._strips
            }
            if not kept or (len(kept) == len(stated) and len(projection) == len(own)):
                continue
            log.info("the %s curve is built from %s", key, ", ".join(t for _, t in kept))
            specs.append(
                hlx.curves.RecipeSpec(
                    key,
                    recipe.currency(),
                    kept,
                    projection or None,
                    via=recipe.discount_via(),
                    overlap=recipe.overlap(),
                )
            )
        return specs

    def refresh(self, demand: Any, as_of: Any) -> Any:
        """`fetch`, reading a CSV file again first."""
        if self.path is not None:
            self._fill(_csv_rows(self.path))
        return self.fetch(demand, as_of)

    def fetch(self, demand: Any, as_of: Any) -> Any:
        """Everything in `demand` that the table holds for `as_of`; a fixing
        is read from its own date."""
        import helixio as hlx

        self._last_report = None
        notes = Notes()
        strips: list[Any] = [
            (template, as_of, entries)
            for template in sorted(set(demand.strips["template"]))
            if (entries := self._strip("strip", template, as_of, notes))
        ]
        fx_vols: list[Any] = []
        for pair in getattr(demand, "fx_vols", ()):
            template = self._vol_template(pair)
            if template is None:
                self._absent("fx_vol", pair, as_of, notes)
                continue
            surface = self._strip("fx_vol", template, as_of, notes)
            if surface:
                fx_vols.append(
                    (pair, as_of, [(*locator.split(":", 1), value) for locator, value in surface])
                )
        for identity in demand.credit:
            notes.omit("credit", identity, None, "is a credit curve, which a table cannot hold")

        def dated(family: str, keys: Iterable[str]) -> list[Any]:
            found = ((key, self._value(family, key, as_of, notes)) for key in keys)
            return [(key, as_of, value) for key, value in found if value is not None]

        fixings: list[Any] = []
        for series, date in zip(demand.fixings["series"], demand.fixings["date"], strict=True):
            value = self._quotes.get(series, {}).get(date)
            if value is None:
                self._absent("fixing", series, date, notes, f"{series}@{date}")
            else:
                fixings.append((series, date, value))
        answer = hlx.MarketData(
            strips=strips,
            fixings=fixings,
            fx=dated("fx", demand.fx),
            equity_spots=dated("equity_spot", demand.equity_spots),
            future_prices=dated("future_price", demand.future_prices),
            bond_quotes=[
                (key, day, value, "clean")
                for key, day, value in dated("bond_quote", demand.bond_quotes)
            ],
            fx_vols=fx_vols,
        )
        report = FetchReport(as_of, tuple(notes.issues))
        self._last_report = report
        if notes.partial and self.incomplete == "raise":
            raise IncompleteMarketData(report)
        return answer

    # --- reading the table ------------------------------------------------------

    def _value(self, family: str, key: str, date: datetime.date, notes: Notes) -> float | None:
        value = self._quotes.get(key, {}).get(date)
        if value is None:
            self._absent(family, key, date, notes)
        return value

    def _strip(
        self, family: str, template: str, as_of: datetime.date, notes: Notes
    ) -> list[tuple[str, float]]:
        """The `(locator, value)` pillars the table holds of `template` on
        `as_of`. A tenor it holds on another date and not on this one is
        missing. A dated pillar (a meeting window, a contract month) is not:
        such pillars come and go."""
        locators = self._strips.get(template)
        if locators is None:
            self._absent(family, template, as_of, notes)
            return []
        entries: list[tuple[str, float]] = []
        missing = []
        for locator in locators:
            prints = self._quotes[f"{template}:{locator}"]
            value = prints.get(as_of)
            if value is not None:
                entries.append((locator, value))
            elif as_of in prints or _is_tenor(locator):
                missing.append(locator)
        if not entries:
            dates = [d for x in locators for d in self._quotes[f"{template}:{x}"]]
            notes.omit(family, template, None, _why(as_of, dates))
            log.warning("%s %s; it is left out", template, _why(as_of, dates))
            return []
        for locator in missing:
            self._absent(family, f"{template}:{locator}", as_of, notes)
        if template_family(template, template) == FUTURE_FAMILY:
            for locator, _ in entries:
                notes.substitute(
                    family, f"{template}:{locator}", None, "uses a convexity adjustment of zero"
                )
            log.warning(
                "%s has no convexity adjustments, which a table cannot hold; "
                "helixio takes them as zero",
                template,
            )
        notes.answered(len(entries), len(entries) + len(missing))
        return entries

    def _vol_template(self, pair: str) -> str | None:
        """The FX vol template the table holds for `pair`, either way round."""
        base, _, quote = pair.partition("/")
        for template in self._strips:
            if template_family(template, template) == FX_VOL_FAMILY and vol_pair(template) in (
                pair,
                f"{quote}/{base}",
            ):
                return template
        return None

    def _absent(
        self, family: str, key: str, date: datetime.date, notes: Notes, named: str | None = None
    ) -> None:
        why = _why(date, self._quotes.get(key, ()))
        notes.omit(family, named or key, None, why)
        log.warning("%s %s; it is left out", key, why)


#: A row as read: where it is, then its key, value, date and scale.
_Raw = tuple[str, Any, Any, Any, Any]


def _why(date: datetime.date, dates: Iterable[datetime.date]) -> str:
    """Why nothing is held for `date`, with the nearest earlier date held."""
    dates = set(dates)
    if not dates:
        return "is not in the table"
    if date in dates:
        return f"has a row with no value on {date}"
    earlier = max((d for d in dates if d < date), default=None)
    return f"has no row on {date}" + (f"; its last before then is {earlier}" if earlier else "")


def _is_tenor(locator: str) -> bool:
    """Whether a locator is a tenor (`5Y`, or `3M:ATM`), and not a date, a
    window or a contract month."""
    tenor = locator.partition(":")[0].strip().upper()
    return tenor in ("ON", "TN", "SN") or tenor[:-1].isdigit() and tenor[-1:] in tuple("DWMY")


def _csv_rows(path: str) -> Iterator[_Raw]:
    # utf-8-sig: spreadsheets often save a byte-order mark.
    with open(path, encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        columns = reader.fieldnames or []
        _check_columns(columns, path)
        for row in reader:
            # A blank cell and one missing from a short row are both no value.
            cells = [(row.get(name) or "").strip() or None for name in (*_REQUIRED, *_OPTIONAL)]
            if any(cells):
                yield f"{path}, line {reader.line_num}", *cells  # type: ignore[misc]


def _frame_rows(table: Any) -> Iterator[_Raw]:
    if hasattr(table, "get_column"):  # polars

        def column(name: str) -> list[Any]:
            return list(table.get_column(name).to_list())
    elif hasattr(table, "iloc") and hasattr(table, "columns"):  # pandas

        def column(name: str) -> list[Any]:
            held = table[name].astype(object)
            return list(held.where(held.notna(), None).tolist())
    else:
        hint = "; call .collect() first" if hasattr(table, "collect") else ""
        raise TypeError(
            "a table is the path of a CSV file, a pandas DataFrame or a polars DataFrame, "
            f"not a {type(table).__name__}{hint}"
        )
    names = [str(name) for name in table.columns]
    _check_columns(names, "the DataFrame")
    size = len(table)
    optional = (column(name) if name in names else [None] * size for name in _OPTIONAL)
    where = (f"the DataFrame, row {n}" for n in range(size))
    yield from zip(where, *(column(name) for name in _REQUIRED), *optional, strict=True)


def _check_columns(columns: Iterable[str], where: str) -> None:
    names = list(columns)
    for name in _REQUIRED:
        if name not in names:
            raise TableError(
                f"{where} has no {name!r} column; it needs {', '.join(_REQUIRED)}, "
                f"and has {', '.join(names) or 'none'}"
            )
    for name in (*_REQUIRED, *_OPTIONAL):
        if names.count(name) > 1:
            raise TableError(f"{where} has more than one {name!r} column")


def _quotes(
    rows: Iterable[_Raw], observed: datetime.date | None
) -> tuple[dict[str, _Prints], dict[str, list[str]]]:
    """Every key's values by date, and the locators held of each template."""
    quotes: dict[str, _Prints] = {}
    strips: dict[str, list[str]] = {}
    for where, raw_key, raw_value, raw_date, raw_scale in rows:
        if not isinstance(raw_key, str) or not raw_key.strip():
            raise TableError(f"{where}: the key is {raw_key!r}, not text")
        key = raw_key.strip()
        date = observed if raw_date is None else _date(raw_date, where)
        if date is None:
            raise TableError(
                f"{where}: {key} has no date; add a date column, or give one date for every "
                f'quote, as in TableSource(table, date="2026-09-25")'
            )
        value, scale = _number(raw_value, "value", where), _number(raw_scale, "scale", where)
        prints = quotes.get(key)
        if prints is None:
            prints = quotes[key] = {}
            template, colon, locator = key.partition(":")
            if colon:
                try:
                    template_family(template, where)
                except MappingError as failure:
                    raise TableError(str(failure)) from None
                strips.setdefault(template, []).append(locator)
        if date in prints:
            raise TableError(f"{where}: {key} already has a row on {date}")
        prints[date] = value if value is None or scale is None else value * scale
    return quotes, strips


def _date(value: Any, where: str) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str):
        try:
            return datetime.datetime.fromisoformat(value.strip()).date()
        except ValueError:
            pass
    raise TableError(f"{where}: the date is {value!r}, not a date as in 2026-09-25")


def _number(value: Any, name: str, where: str) -> float | None:
    """`value` as a number; `None` where the cell is empty or NaN."""
    if value is None:
        return None
    try:
        if isinstance(value, bool):
            raise ValueError
        number = float(value)
    except (TypeError, ValueError):
        raise TableError(f"{where}: the {name} is {value!r}, not a number") from None
    if math.isinf(number):
        raise TableError(f"{where}: the {name} is infinite")
    return None if math.isnan(number) else number
