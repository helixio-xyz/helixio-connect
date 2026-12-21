"""Offline observations. All levels and variations here are invented."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from datetime import date, timedelta

from .fake import FakeTransport, _fake_generic, _fake_vol
from .mapping import Mapping, MappingRow
from .transport import Overrides, Value, frozen_overrides


def factor(seed: int, name: str, day: date, overrides: Overrides | None = None) -> float:
    """A stable shock in [-1, 1), independent of process and request ordering."""
    key = (seed, name, day.isoformat(), frozen_overrides(overrides))
    digest = hashlib.blake2b(repr(key).encode(), digest_size=8).digest()
    return (int.from_bytes(digest, "big") >> 11) / 2**52 - 1


def _years(row: MappingRow) -> float:
    tenor = row.locator or ""
    if tenor[:-1].isdigit():
        return int(tenor[:-1]) / {"D": 365, "W": 52, "M": 12}.get(tenor[-1], 1)
    return (row.ordinal or 1) / 4


class Market:
    """Resolve the same raw quote for reference and history on a given day."""

    def __init__(self, mapping: Mapping, seed: int) -> None:
        self.mapping = mapping
        self.seed = seed
        self.quotes: dict[tuple[str, str, tuple[tuple[str, str], ...]], MappingRow] = {}
        self.dates = set()
        self.generics = []
        self._metadata_day: date | None = None
        self._metadata: dict[tuple[str, str], Value] = {}
        for row in mapping.rows():
            if row.kind == "future":
                continue  # Contract patterns are not individual instruments.
            key = (row.security, row.field, tuple(sorted(row.overrides)))
            if key not in self.quotes or row.kind == "fixing":
                self.quotes[key] = row
            self.dates.add((row.security, row.date_field))
            if row.ordinal is not None:
                self.generics.append(row)

    def metadata(self, security: str, field: str, day: date) -> Value | None:
        if (security, field) in self.dates:
            return day
        if day != self._metadata_day:
            # Reuse the fixture's contract dates and meeting schedule only.
            snapshot = FakeTransport()
            for row in self.generics:
                _fake_generic(snapshot, self.mapping, row, (row.ordinal or 1) - 1, day)
            self._metadata = snapshot._reference
            self._metadata_day = day
        if (security, field, ()) in self.quotes:
            return None
        return self._metadata.get((security, field))

    def _spot(self, pair: str, day: date) -> float:
        def level(ccy: str) -> float:
            return 1 + 0.2 * factor(self.seed, ccy, date.min) + 0.005 * factor(self.seed, ccy, day)

        base, terms = pair.split("/")
        return level(base) / level(terms)

    def _rate(self, ccy: str, day: date, years: float) -> float:
        level = 0.03 + 0.01 * factor(self.seed, ccy + "-rate", date.min)
        return level + 0.0002 * factor(self.seed, ccy, day) + 0.004 * years / (1 + years)

    def quote(self, row: MappingRow, day: date) -> float:
        years = _years(row)
        if row.pair:
            spot = self._spot(row.pair, day)
            if row.kind == "fx":
                return spot / row.scale
            base, terms = row.pair.split("/")
            forward = (
                spot
                * (1 + years * self._rate(terms, day, years))
                / (1 + years * self._rate(base, day, years))
            )
            if row.quote == "points":
                return (forward - spot) * (row.divisor or 10000)
            return forward / row.scale
        if row.key.startswith("FX-") and len(row.key) == 9:
            return self._spot(row.key[3:6] + "/" + row.key[6:], day) / row.scale
        vol = _fake_vol(row)
        if vol is not None:
            return vol
        if row.kind == "equity":
            return 100 + 5 * factor(self.seed, row.security, day)
        if row.scale <= 0.0001:
            return -10 + factor(self.seed, row.security, day, dict(row.overrides))
        rate = self._rate(row.key[:3], day, 0 if row.kind == "fixing" else years)
        strip = self.mapping.generic(row.template) if row.ordinal and row.template else None
        if strip and strip.is_futures:
            return 100 * (1 - rate)
        return rate / row.scale

    def history(self, row: MappingRow, start: date, end: date) -> Iterator[tuple[date, float]]:
        calendar = None
        if row.kind == "fixing":
            import helixio as hlx

            if any(code == row.key for _, _, code in hlx.Index.codes()):
                calendar = hlx.Index(row.key).fixing_calendar()
        for offset in range((end - start).days + 1):
            day = start + timedelta(days=offset)
            eligible = calendar.is_business_day(day) if calendar else day.weekday() < 5
            if eligible:
                yield day, self.quote(row, day)


class _Table:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows

    def to_pylist(self) -> list[dict[str, object]]:
        return self.rows


def _cell(security: str, field: str, value: Value) -> dict[str, object]:
    column = {
        float: "value_f64",
        int: "value_i64",
        str: "value_str",
        date: "value_date",
        bool: "value_bool",
    }[type(value)]
    return {"security": security, "field": field, column: value}


class SyntheticClient:
    """The native xbbg calls used by XbbgTransport, scoped to one source."""

    class BlpError(Exception):
        pass

    class BlpTimeoutError(BlpError):
        pass

    def __init__(self, mapping: Mapping, seed: int) -> None:
        self.market = Market(mapping, seed)

    def bdp(
        self,
        securities: list[str],
        fields: list[str],
        *,
        format: str,
        backend: str,
        include_security_errors: bool,
        **overrides: str,
    ) -> _Table:
        from .source import _today

        day = _today()
        rows = []
        options = frozen_overrides(overrides)
        for security in securities:
            for field in fields:
                row = self.market.quotes.get((security, field, options))
                value: Value | None = None
                if row:
                    value = self.market.quote(row, day)
                elif not options or (security, field) in self.market.dates:
                    value = self.market.metadata(security, field, day)
                if value is not None:
                    rows.append(_cell(security, field, value))
        return _Table(rows)

    def bdh(
        self,
        securities: list[str],
        fields: list[str],
        *,
        start_date: date,
        end_date: date,
        format: str,
        backend: str,
        **overrides: str,
    ) -> _Table:
        rows = []
        options = frozen_overrides(overrides)
        for security in securities:
            for field in fields:
                row = self.market.quotes.get((security, field, options))
                if row:
                    for day, value in self.market.history(row, start_date, end_date):
                        rows.append({**_cell(security, field, value), "date": day})
        return _Table(rows)

    def bds(self, security: str, field: str, *, backend: str, **overrides: str) -> _Table:
        for benchmark in self.market.mapping.benchmarks():
            if (security, field) != (benchmark.curve, benchmark.field):
                continue
            if overrides.keys() != {benchmark.date_override}:
                break
            try:
                day = date.fromisoformat(overrides[benchmark.date_override])
            except ValueError:
                break
            prefix = f"DUMMY-{benchmark.issuer}-{day.year}"
            return _Table(
                [
                    {
                        benchmark.tenor_column: tenor,
                        benchmark.ticker_column: f"{prefix}-{tenor} Govt",
                    }
                    for tenor in ("2Y", "5Y", "10Y")
                ]
            )
        return _Table([])
