"""A transport that answers from memory, for tests and offline demos.

It keeps the transport contract exactly: what it does not hold it leaves out,
and it raises `BloombergError` only when told to fail.
"""

from __future__ import annotations

import datetime
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from .transport import (
    BloombergError,
    BulkRequest,
    HistoryRequest,
    Overrides,
    ReferenceRequest,
    Request,
    Row,
    Value,
    frozen_overrides,
)

if TYPE_CHECKING:
    from .mapping import Mapping as BloombergMapping

#: The field the source reads a reference value's observation date from.
LAST_UPDATE = "LAST_UPDATE_DT"


class FakeTransport:
    """An in-memory stand-in for Bloomberg.

    Fill it with `quote` (the usual case), or with `set_reference`,
    `set_history` and `set_bulk` for a single cell. `requests` lists every
    request received, in order, so a test can count round trips.
    """

    def __init__(self) -> None:
        self._reference: dict[tuple[str, str], Value] = {}
        self._history: dict[tuple[str, str], dict[datetime.date, Value]] = {}
        self._bulk: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
        self._failure: str | None = None
        self.requests: list[Request] = []

    # --- filling it ---------------------------------------------------------

    def quote(
        self,
        security: str,
        value: float,
        observed: datetime.date,
        field: str = "PX_LAST",
    ) -> FakeTransport:
        """`security` printed `value` on `observed`.

        A reference request then returns the value with `observed` as its
        last-update date, and a history request returns it on that date.
        """
        self._reference[(security, field)] = value
        self._reference[(security, LAST_UPDATE)] = observed
        self._history.setdefault((security, field), {})[observed] = value
        return self

    def set_reference(self, security: str, field: str, value: Value) -> FakeTransport:
        """The current value of one field."""
        self._reference[(security, field)] = value
        return self

    def set_history(
        self, security: str, field: str, date: datetime.date, value: Value
    ) -> FakeTransport:
        """One dated print."""
        self._history.setdefault((security, field), {})[date] = value
        return self

    def set_bulk(
        self,
        security: str,
        field: str,
        rows: Sequence[Mapping[str, Any]],
        overrides: Overrides | None = None,
    ) -> FakeTransport:
        """The rows a bulk field returns: under `overrides` only, where they
        are given (a curve's members on one `CURVE_DATE`), else under any."""
        key = (security, field, frozen_overrides(overrides)) if overrides else (security, field)
        self._bulk[key] = [dict(row) for row in rows]
        return self

    def fail(self, message: str = "the fake transport was told to fail") -> FakeTransport:
        """Every later request raises `BloombergError(message)`."""
        self._failure = message
        return self

    def recover(self) -> FakeTransport:
        """Undo `fail`."""
        self._failure = None
        return self

    # --- the transport ------------------------------------------------------

    def reference(
        self,
        securities: Sequence[str],
        fields: Sequence[str],
        overrides: Overrides | None = None,
    ) -> list[Row]:
        self._receive(
            ReferenceRequest(tuple(securities), tuple(fields), frozen_overrides(overrides))
        )
        return [
            Row(security, field, None, self._reference[(security, field)])
            for security in securities
            for field in fields
            if (security, field) in self._reference
        ]

    def history(
        self,
        securities: Sequence[str],
        fields: Sequence[str],
        start: datetime.date,
        end: datetime.date,
        overrides: Overrides | None = None,
    ) -> list[Row]:
        # The answer is by security and field alone: an override is recorded
        # with the request and changes nothing that is returned.
        self._receive(
            HistoryRequest(
                tuple(securities), tuple(fields), start, end, frozen_overrides(overrides)
            )
        )
        return [
            Row(security, field, date, value)
            for security in securities
            for field in fields
            for date, value in sorted(self._history.get((security, field), {}).items())
            if start <= date <= end
        ]

    def bulk(
        self,
        security: str,
        field: str,
        overrides: Overrides | None = None,
    ) -> list[Row]:
        frozen = frozen_overrides(overrides)
        self._receive(BulkRequest(security, field, frozen))
        rows = self._bulk.get((security, field, frozen), self._bulk.get((security, field), []))
        return [Row(security, field, None, dict(row)) for row in rows]

    def _receive(self, request: Request) -> None:
        self.requests.append(request)
        if self._failure is not None:
            raise BloombergError(self._failure)


def synthetic_transport(
    observed: datetime.date,
    mapping: BloombergMapping | None = None,
    fixing_days: int = 400,
) -> FakeTransport:
    """A `FakeTransport` holding an invented value for every mapped security.

    Every strip pillar, spot and credit quote printed on `observed`, and every
    fixing series printed on each of the `fixing_days` weekdays before it. An
    index family is quoted for the series on the run on `observed` and the four
    before it. The numbers are made up (flat-ish curves near 3%, every spot
    1.0, every future 100.0, credit near 150bp with a 40% recovery) and are not
    market data. For tests, examples and trying the package with no
    Terminal.
    """
    from .mapping import Mapping as _Mapping
    from .mapping import upcoming_contracts

    held = mapping or _Mapping.load()
    rows = held.rows()
    fake = FakeTransport()

    def spot(row: Any) -> float:
        return 100.0 if row.kind == "future" else 1.0

    position: dict[str | None, int] = {}
    for row in rows:
        i = position.get(row.template, 0)
        position[row.template] = i + 1
        if row.kind == "fixing":
            day = observed
            for _ in range(fixing_days):
                day -= datetime.timedelta(days=1)
                if day.weekday() < 5:
                    fake.set_history(row.security, row.field, day, 3.0)
            continue
        if row.kind == "future":
            # A price for each of the family's next eight quarterly contracts.
            for contract in upcoming_contracts(row.key, observed, 8):
                contract_row = held.future(contract)
                if contract_row is not None:
                    fake.quote(contract_row.security, spot(row), observed, row.field)
            continue
        if row.ordinal is not None:
            _fake_generic(fake, held, row, i, observed)
            continue
        vol = _fake_vol(row)
        if vol is not None:
            value = vol
        elif row.kind in ("fx", "equity"):
            value = spot(row)
        elif row.quote == "points":
            # Five hundredths of a percent of the spot of 1.0 a pillar, in the
            # row's own points: 5, 10, ... for a divisor of 10000.
            value = 0.0005 * (i + 1) * (row.divisor or 10000.0)
        elif row.quote == "outright" or (row.kind == "strip" and row.pair is not None):
            # A forward a little above its pair's spot, where the row names the pair.
            spot_row = held.fx(row.pair) if row.pair is not None else None
            value = (spot(spot_row) if spot_row is not None else 1.0) * (1.0 + 0.001 * (i + 1))
        elif row.scale <= 0.0001:
            value = -10.0 - i
        else:
            value = 3.0 + 0.03 * i
        fake.quote(row.security, value, observed, row.field)

    import helixio as hlx

    for entry in held.credit_entries():
        if entry.kind == "credit":
            curves = [entry]
        else:
            latest = hlx.credit.on_the_run(entry.key, observed)
            found = [
                held.credit(f"{entry.key}.{latest - back}v{_fake_version(entry, back)}")
                for back in range(5)
            ]
            curves = [curve for curve in found if curve is not None]
        coupon = entry.fallback_coupon()
        for curve in curves:
            for tenor, security in curve.pillars:
                years = int(tenor[:-1]) / (1.0 if tenor.endswith("Y") else 12.0)
                if curve.quote == "upfront":
                    # What a spread half a point over the coupon roughly costs.
                    raw = 0.005 * years / curve.scale
                elif curve.quote == "price":
                    # A price above par: the buyer is paid 0.4 points a year.
                    raw = (1.0 + 0.004 * years) / curve.scale
                else:
                    # A spread half a point over the coupon, rising with the tenor.
                    raw = (coupon + 0.005 + 0.0002 * years) / curve.scale
                fake.quote(security, raw, observed, curve.field)
            first = curve.pillars[0][1]
            fake.set_reference(first, curve.recovery_field, 0.4)
            if curve.coupon_field is not None:
                fake.set_reference(first, curve.coupon_field, coupon / curve.coupon_scale)
            if curve.version_field is not None:
                fake.set_reference(first, curve.version_field, curve.version or 1)
    return fake


#: Invented smile quotes in vol points, by quote name: an ATM near 7%, euro
#: puts over calls, wings over ATM.
_FAKE_SMILE = {"ATM": 7.0, "25RR": -0.5, "25BF": 0.2, "10RR": -1.0, "10BF": 0.7}


def _fake_vol(row: Any) -> float | None:
    """An invented quote for an FX vol pillar (`<tenor>:<quote>`), in vol
    points, the ATM rising a little with the tenor; `None` for any other row."""
    locator = row.locator or ""
    if row.kind != "strip" or ":" not in locator:
        return None
    tenor, quote = locator.split(":", 1)
    if quote not in _FAKE_SMILE:
        return None
    days = {"D": 1, "W": 7, "M": 30, "Y": 365}.get(tenor[-1:], 30) * int(tenor[:-1] or 1)
    return _FAKE_SMILE[quote] + (0.3 * days / 365.0 if quote == "ATM" else 0.0)


def _fake_generic(
    fake: FakeTransport, held: BloombergMapping, row: Any, i: int, observed: datetime.date
) -> None:
    """A generic pillar's value, and what dates it: for a meeting generic the
    bank's seeded meetings from `observed` on, as decisions or as the days they
    take effect to match the strip's `dates`; for a futures generic the
    template's own contracts still trading, each named contract with a
    convexity bias rising along the strip."""
    import helixio as hlx

    from .generic import _seeded
    from .mapping import MONTH_CODES

    strip = held.generic(row.template)
    assert strip is not None
    if not strip.is_futures:
        decisions = [d for d in _seeded(strip) if d >= observed]
        fake.quote(row.security, 3.0 + 0.03 * i, observed, row.field)
        if i < len(decisions):
            fake.set_reference(row.security, strip.start_field, decisions[i])
        if i + 1 < len(decisions):
            fake.set_reference(row.security, strip.end_field, decisions[i + 1])
        return
    template = hlx.templates.get(row.template)
    alive: list[tuple[int, int, datetime.date, datetime.date]] = []
    year, month = observed.year - 1, observed.month
    while len(alive) <= i:
        try:
            start, end = template.reference_period(year, month)
            last = template.last_trading_day(year, month) or end
            if last >= observed:
                alive.append((year, month, start, end))
        except ValueError:
            pass
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    year, month, start, end = alive[i]
    root, _, yellow = row.security.partition(" ")
    ticker = f"{root.rstrip('0123456789')}{MONTH_CODES[month - 1]}{year % 100:02d}"
    fake.quote(row.security, 97.0 - 0.03 * i, observed, row.field)
    fake.set_reference(row.security, strip.start_field, start)
    fake.set_reference(row.security, strip.end_field, end)
    if strip.contract_field is not None:
        fake.set_reference(row.security, strip.contract_field, ticker)
    if strip.convexity_field is not None:
        fake.set_reference(f"{ticker} {yellow}".strip(), strip.convexity_field, 0.1 * (i + 1))


def _fake_version(entry: Any, back: int) -> int:
    """The version the fake gives a series `back` rolls behind the one on the
    run: 1, but 3 for the series before the on-the-run one of a price-quoted
    family that reads its version, as a high-yield series past two credit
    events is."""
    if entry.version_field is not None and entry.quote == "price" and back == 1:
        return 3
    return 1
