"""Bond reference data: finding a bond in Bloomberg and stating it for helixio.

Two steps, both driven by the mapping:

- `resolve` finds each identifier, trying it as an ISIN, then as a FIGI, then
  as a ticker. Nothing is guessed from an identifier's shape.
- `bond_spec` translates the reference fields of a found bond, field by field,
  into a helixio `BondSpec`, or says why it cannot. A bond the tables cannot
  state exactly is refused, never approximated.

A bond Bloomberg flags callable is answered when it has a fixed coupon, is
not perpetual, and every row of its call schedule is dated and priced: the par
call near maturity that follows a make-whole on most investment-grade
corporates, an early par call, or a ladder of calls at stepped prices. It is
stated as the bullet with those calls, which helixio's yield to worst, its
quoted yield, reads; the make-whole is not read. A schedule that is empty or
lacks a date or a price is refused with its shape as the reason.

A zero-coupon bill, which Bloomberg gives no coupon frequency, is answered
as a zero-coupon specification. A bond whose coupons step in days (a Turkish
bond's 182) states the step and leaves helixio to lay the dates. A bond whose
coupon dates no rule reproduces, a stepped bond off its chain or a first coupon
off the schedule generated back from maturity, is answered with the dates
Bloomberg's cash-flow field lists, extended back to its accrual start by its
own roll, and refused when the extension does not land on its previous coupon.

A bond whose calculation type the mapping lists as fixed-to-floating (a bank's
6NC5) is answered with its switch: the date its fixed coupon ends, callable at
par, and the floating index and margin after it. helixio reads it to the
switch. Its calls on or after the switch are not stated; a call before it, a
switch off the coupon schedule, a missing switch date or margin, and an
untranslated index are each refused with the reason.
"""

from __future__ import annotations

import calendar
import datetime
import logging
from collections.abc import Callable
from typing import Any, TypeGuard

from .mapping import BOND_FIELDS, YELLOW_KEYS, Mapping
from .transport import Transport

log = logging.getLogger(__name__)

#: A bond Bloomberg knows: the security it answered under, and its fields by mnemonic.
Found = tuple[str, dict[str, Any]]

_FLAGS = (
    ("floater", "is floating-rate"),
    ("perpetual", "is perpetual"),
)

#: A callable bond's call schedule, read only when the rest of the bond can be
#: stated: `(date, price)` rows, as Bloomberg lists them.
CallSchedule = Callable[[], list[tuple[datetime.date | None, float | None]]]

#: A sinking-fund bond's schedule as Bloomberg lists it: `(date, amount)`
#: rows, the amount per 100 of original face or in currency of the whole issue.
SinkSchedule = Callable[[], list[tuple[datetime.date | None, float | None]]]

#: A step-up bond's coupon schedule as Bloomberg lists it: `(period end,
#: coupon in percent)` rows, read only for a bond whose coupon steps.
StepSchedule = Callable[[], list[tuple[datetime.date | None, float | None]]]

#: A bond's coupon payment dates as Bloomberg's cash-flow field lists them,
#: read only for a bond whose dates no rule reproduces.
CashFlowDates = Callable[[], list[datetime.date]]


def static_fields(mapping: Mapping) -> list[str]:
    """The Bloomberg mnemonics of every bond reference field the mapping records."""
    return [m for m in (mapping.bond_field(name) for name in BOND_FIELDS) if m is not None]


def resolve(
    transport: Transport,
    mapping: Mapping,
    ids: list[str],
    fields: list[str],
) -> dict[str, Found]:
    """Each identifier Bloomberg knows, with the security it answered under.

    Three passes, each one batched request over the identifiers still
    unresolved: as an ISIN, as a FIGI, as a ticker. The first hit wins. An
    identifier unknown all three ways is left out, and the three attempts are
    logged.
    """
    isin_field = mapping.bond_field("isin") or "ID_ISIN"
    figi_field = mapping.bond_field("figi") or "ID_BB_GLOBAL"
    asked = list(dict.fromkeys([*fields, isin_field, figi_field]))
    yellow = [str(k) for k in mapping.rule("bond_yellow_keys", ["Govt", "Corp"])]

    def as_ticker(identifier: str) -> list[str]:
        if identifier.rsplit(" ", 1)[-1] in YELLOW_KEYS:
            return [identifier]
        return [f"{identifier} {key}" for key in yellow]

    passes = (
        ("an ISIN", lambda i: [f"/isin/{i}"]),
        ("a FIGI", lambda i: [f"/bbgid/{i}"]),
        ("a ticker", as_ticker),
    )
    found: dict[str, Found] = {}
    tried: dict[str, list[str]] = {i: [] for i in ids}

    def answers_of(securities: list[str]) -> dict[str, dict[str, Any]]:
        answers: dict[str, dict[str, Any]] = {}
        for row in transport.reference(securities, asked):
            answers.setdefault(row.security, {})[row.field] = row.value
        return answers

    def known(data: dict[str, Any]) -> bool:
        return isin_field in data or figi_field in data

    for _, candidates in passes:
        remaining = [i for i in ids if i not in found]
        if not remaining:
            break
        by_id = {i: candidates(i) for i in remaining}
        answers = answers_of(list(dict.fromkeys(s for group in by_id.values() for s in group)))
        for identifier, group in by_id.items():
            tried[identifier].extend(group)
            for security in group:
                data = answers.get(security)
                if data is not None and known(data):
                    found[identifier] = (security, data)
                    break
    for identifier in ids:
        if identifier not in found:
            log.warning(
                "Bloomberg knows %s neither as an ISIN, a FIGI nor a ticker (tried %s); "
                "it is left out",
                identifier,
                ", ".join(tried[identifier]),
            )
    return found


def bond_spec(
    mapping: Mapping,
    data: dict[str, Any],
    calls: CallSchedule | None = None,
    cash_flows: CashFlowDates | None = None,
    steps: StepSchedule | None = None,
    sinks: SinkSchedule | None = None,
) -> tuple[Any, str | None]:
    """The helixio `BondSpec` for a bond's reference fields, or why there is none.

    `calls` reads a callable bond's call schedule. It is called only for a
    bond flagged callable whose other terms can be stated; without it, every
    callable bond is refused. `cash_flows` reads the bond's coupon dates, and
    is called only for a bond whose dates no rule reproduces; without it, such
    a bond is refused. `steps` reads a step-up bond's coupon schedule, and is
    called only for a bond whose coupon type or calculation type says its
    coupon steps; without it, such a bond is refused. `sinks` reads a
    sinking-fund bond's schedule, called only for a bond Bloomberg flags
    sinkable; without it, such a bond is refused.

    Returns `(spec, None)` or `(None, reason)`.
    """
    import helixio as hlx

    def read(name: str) -> Any:
        mnemonic = mapping.bond_field(name)
        return None if mnemonic is None else data.get(mnemonic)

    for name, reason in _FLAGS:
        if _truthy(read(name)):
            return None, reason

    isin, figi = _text(read("isin")), _text(read("figi"))
    identifier = isin or figi
    if identifier is None:
        return None, "has neither an ISIN nor a FIGI"

    currency = _text(read("currency"))
    coupon = read("coupon")
    start = _date(read("accrual_start")) or _date(read("issue"))
    maturity = _date(read("maturity"))
    if currency is None or not _is_number(coupon) or start is None or maturity is None:
        return None, "lacks a currency, a coupon, an accrual start or a maturity"

    code = read("calc_type")
    per_year = read("frequency")
    frequency = mapping.frequency(per_year)
    no_frequency = _text(per_year) is None and not _is_number(per_year)
    if frequency is None and no_frequency and float(coupon) == 0.0:
        # A zero-coupon bill has no coupon frequency: its one period is issue
        # to maturity, whatever frequency is stated for the empty coupons.
        frequency = "12M"
    if frequency is None and _is_number(per_year) and float(per_year) == 0.0:
        # A coupon paid once, at maturity (a one-year CGB): one annual period
        # from accrual start to maturity. Longer, it would compound unstated.
        if (maturity - start).days > 366:
            return None, "pays its coupon once at maturity over more than a year"
        frequency = "12M"
    if frequency is None:
        return None, f"coupon frequency {per_year!r} has no translation"
    description = read("day_count")
    day_count = mapping.calc_type_day_count(code, description) or mapping.day_count(description)
    if day_count is None:
        return None, f"day count {description!r} has no translation"
    # A fixed-to-floating type is checked first: its fixed period has a
    # calculation type of its own, and the bond is read to its switch.
    calc_type = mapping.fixed_to_floating_calc_type(code)
    fixed_to_floating = calc_type is not None
    if calc_type is None:
        calc_type = mapping.calc_type(code)
    if calc_type is None:
        named = _text(read("calc_type_description")) or "no description"
        return None, f"calculation type {code!r} ({named}) has no translation"

    # A linker's stated redemption is indexed; its real bond redeems at par.
    redemption = None if _truthy(read("inflation_linked")) else read("redemption")
    if _is_number(redemption) and abs(float(redemption) - 100.0) > 1e-9:
        return None, f"redeems at {redemption}, not at par"

    schedule: list[tuple[datetime.date, float]] = []
    switch: tuple[datetime.date, str, float] | None = None
    if fixed_to_floating:
        switch, reason = _switch(mapping, read)
        if switch is None:
            return None, reason
        if _truthy(read("callable")):
            # Calls on or after the switch are the issuer's option in the
            # floating period, which reading to the switch assumes is used.
            early, reason = _call_before(calls, switch[0])
            if early is not None or reason:
                return None, reason
    elif _truthy(read("callable")):
        stated, reason = _calls(mapping, read("coupon_type"), calls)
        if stated is None:
            return None, reason
        next_call = _date(read("next_call"))
        next_price = read("next_call_price")
        last = max(date for date, _ in stated)
        if next_call is not None and next_call > last and _is_number(next_price):
            # Callable at any time after its last listed call (NEENST 9 3/4
            # 2028): Bloomberg works it out to its next call, after notice,
            # which is stated as one more call. A market dated in the past
            # still reads today's next call, later than its own.
            stated = [*stated, (next_call, float(next_price))]
        schedule = stated

    days = read("settlement_days")
    terms: dict[str, Any] = {
        "coupon": float(coupon) * 0.01,
        "frequency": frequency,
        "day_count": day_count,
        "aliases": [
            a for a in dict.fromkeys([figi, _text(read("description"))]) if a and a != identifier
        ],
        "settlement_days": int(days) if _is_number(days) else 0,
        # A day count Bloomberg marks NONEOM or NON-EOM pays on the maturity's
        # day of the month, even when the maturity is the last day of its month.
        "end_of_month": "NONEOM" not in str(description).upper().replace("-", "")
        and maturity.day == calendar.monthrange(maturity.year, maturity.month)[1],
        "calc_method": calc_type,
    }
    if schedule:
        terms["calls"] = schedule
    if _truthy(read("inflation_linked")):
        linker, reason = _linker(mapping, read, code)
        if linker is None:
            return None, reason
        terms["linker"] = dict(
            zip(
                ("index", "base_index", "lag_months", "index_interpolation", "redemption_floor"),
                linker,
                strict=True,
            )
        )
    if _truthy(read("sinkable")):
        sinking, reason = _sinking(sinks, read("amount_issued"))
        if sinking is None:
            return None, reason
        terms["sinking"] = sinking
    if _steps_up(read("coupon_type"), code, mapping):
        rate, stepped, reason = _coupon_steps(steps)
        if rate is None:
            return None, reason
        terms["coupon"] = rate
        terms["coupon_steps"] = stepped
    first = _date(read("first_coupon"))
    maturity = _unrolled_maturity(maturity, first)
    step = mapping.coupon_step_days(code, per_year) if _is_number(per_year) else None
    try:
        if step is not None:
            # helixio steps the dates back from maturity and refuses a first
            # coupon off the chain; such a bond takes Bloomberg's dates.
            by_days = {**terms, "coupon_step_days": step}
            if first is not None:
                by_days["first_coupon"] = first
            spec = hlx.bonds.BondSpec(identifier, currency, start, maturity, **by_days)
            try:
                spec.to_bond()
            except ValueError:
                return _listed(
                    identifier,
                    currency,
                    start,
                    maturity,
                    terms,
                    read,
                    cash_flows,
                    f"its first coupon {first} is off its {step}-day chain",
                    step=step,
                )
            return spec, None
        spec = hlx.bonds.BondSpec(identifier, currency, start, maturity, **terms)
        generated = list(spec.to_bond().flows(start)["accrual_end"])
        penultimate = _date(read("penultimate_coupon"))
        if penultimate is not None and switch is None and penultimate not in generated[:-1]:
            # An odd last period (TNETBB pays January and July, maturing on 1
            # March): the grid runs back from the last regular coupon, and the
            # final period is long or short to maturity.
            terms["penultimate_coupon"] = penultimate
            spec = hlx.bonds.BondSpec(identifier, currency, start, maturity, **terms)
            generated = list(spec.to_bond().flows(start)["accrual_end"])
        if first is not None and generated and not _rolls_to(first, generated[0]):
            # A long first coupon: the first payment skips one or more dates
            # of the regular schedule. The specification states its date, and
            # helixio accrues the long period over the regular ones it spans.
            if not any(_rolls_to(first, date) for date in generated):
                if switch is not None:
                    return None, f"first coupon {first} is not on its regular schedule"
                return _listed(
                    identifier,
                    currency,
                    start,
                    maturity,
                    terms,
                    read,
                    cash_flows,
                    f"first coupon {first} is not on its regular schedule",
                    months=int(frequency.rstrip("M")),
                )
            try:
                spec = hlx.bonds.BondSpec(
                    identifier, currency, start, maturity, **{**terms, "first_coupon": first}
                )
                generated = list(spec.to_bond().flows(start)["accrual_end"])
            except ValueError:
                # A weekend first coupon near a regular date that is not that
                # date rolled (SAGB R2048 pays 28 February and 31 August, its
                # first coupon a Saturday 31 August): Bloomberg's own dates.
                if switch is not None:
                    raise
                return _listed(
                    identifier,
                    currency,
                    start,
                    maturity,
                    terms,
                    read,
                    cash_flows,
                    f"first coupon {first} is not on its regular schedule",
                    months=int(frequency.rstrip("M")),
                )
            terms["first_coupon"] = first
        if switch is not None:
            # Off the coupon schedule, the bullet to the switch would end on a
            # short stub the bond does not pay.
            if switch[0] not in generated:
                return None, (
                    f"switches to floating on {switch[0]}, which is not one of its "
                    "regular coupon dates"
                )
            spec = hlx.bonds.BondSpec(
                identifier,
                currency,
                start,
                maturity,
                switch=dict(zip(("date", "index", "margin"), switch, strict=True)),
                **terms,
            )
            spec.to_bond()
    except ValueError as exc:
        return None, f"helixio refuses its terms: {exc}"
    return spec, None


def _unrolled_maturity(maturity: datetime.date, first: datetime.date | None) -> datetime.date:
    """The maturity a bond's coupon grid runs to. Bloomberg reports a rolling
    bond's maturity rolled: CGB 3.95 06/29/43 pays on the 27th, and its
    maturity, Saturday 27 June 2043, is reported as Monday the 29th. Where the
    first coupon's day of the month, taken in the maturity's month, is a
    weekend that rolls to the reported maturity, that weekend date is the
    unrolled maturity; otherwise the maturity is as reported."""
    # A rolled maturity is a business day; one on a weekend was never rolled.
    if first is None or first.day == maturity.day or maturity.weekday() >= 5:
        return maturity
    try:
        candidate = maturity.replace(day=first.day)
    except ValueError:
        return maturity
    if candidate < maturity and _rolls_to(candidate, maturity):
        return candidate
    return maturity


#: The furthest a coupon date moves when it rolls off non-business days: a
#: weekend, or Lunar New Year's three days in Hong Kong.
_ROLL_DAYS = 5


def _rolls_to(stated: datetime.date, generated: datetime.date) -> bool:
    """Whether Bloomberg's date `stated` is `generated`, or the weekend date
    that rolls to it: a bond whose coupon dates roll lists its first coupon
    before the roll, while helixio's schedule holds it after. A bond whose
    dates do not roll keeps a weekend date as it is, so it still matches
    exactly or not at all."""
    if stated == generated:
        return True
    return stated.weekday() >= 5 and abs((generated - stated).days) <= _ROLL_DAYS


def _listed(
    identifier: str,
    currency: str,
    start: datetime.date,
    maturity: datetime.date,
    terms: dict[str, Any],
    read: Callable[[str], Any],
    cash_flows: CashFlowDates | None,
    why: str,
    *,
    step: int | None = None,
    months: int | None = None,
) -> tuple[Any, str | None]:
    """A bond whose coupon dates no rule reproduces, stated on the dates
    Bloomberg lists, or why it cannot be: `why` says what the rule missed.

    Bloomberg lists only the dates still to come. They are extended back to
    the accrual start by the bond's own roll, `step` days or `months` months
    (on the month's last day where the first listed date is one), and the
    extension must land on the bond's previous coupon, or the earlier dates
    are not known and the bond is refused.
    """
    import helixio as hlx

    if cash_flows is None:
        return None, why
    listed = sorted(set(cash_flows()))
    if not listed or listed[-1] != maturity:
        return None, f"{why}, and its cash flows do not list its coupon dates to maturity"
    earlier: list[datetime.date] = []
    anchor = listed[0]
    month_end = anchor.day == calendar.monthrange(anchor.year, anchor.month)[1]
    k = 1
    while True:
        if step is not None:
            date = anchor - datetime.timedelta(days=step * k)
        else:
            assert months is not None
            date = _months_back(anchor, months * k, month_end)
        if date <= start:
            break
        earlier.append(date)
        k += 1
    previous = _date(read("previous_coupon"))
    if previous is not None and previous > start and (not earlier or earlier[0] != previous):
        return None, (
            f"{why}, and its listed coupon dates do not roll back to its previous coupon {previous}"
        )
    dates: list[datetime.date | str] = [
        start,
        *reversed(earlier),
        *[d for d in listed if d > start],
    ]
    try:
        # A day-stepped bond keeps its step on Bloomberg's dates: helixio
        # times its flows in days over the step, as Bloomberg does.
        # The listed dates are the whole schedule: a first or penultimate
        # coupon a rule tried before them is not stated beside it.
        unstated = ("first_coupon", "penultimate_coupon")
        stepped = {k: v for k, v in terms.items() if k not in unstated}
        if step is not None:
            stepped["coupon_step_days"] = step
        spec = hlx.bonds.BondSpec(identifier, currency, start, maturity, schedule=dates, **stepped)
        spec.to_bond()
    except ValueError as exc:
        return None, f"helixio refuses its listed coupon dates: {exc}"
    return spec, None


def _months_back(anchor: datetime.date, months: int, month_end: bool) -> datetime.date:
    """`anchor` less `months` months: on the month's last day where
    `month_end`, else on the anchor's day, clamped into a short month."""
    total = anchor.year * 12 + anchor.month - 1 - months
    year, month = divmod(total, 12)
    last = calendar.monthrange(year, month + 1)[1]
    return datetime.date(year, month + 1, last if month_end else min(anchor.day, last))


def _linker(
    mapping: Mapping, read: Callable[[str], Any], code: Any
) -> tuple[tuple[str, float, int, str, bool] | None, str]:
    """An inflation-linked bond's indexation as `(index, base index, lag in
    months, interpolation, floored)`, or why it cannot be stated: the index
    from `[inflation_index]` by Bloomberg's reference index, the lag,
    interpolation and floor from `[linker_calc_type]` by calculation type, and
    the base index from Bloomberg's own field."""
    reference = _text(read("reference_index"))
    index = mapping.inflation_index(reference) if reference else None
    if index is None:
        return None, f"is inflation-linked on {reference!r}, which has no translation"
    terms = mapping.linker_terms(code)
    if terms is None:
        return None, (
            f"is inflation-linked under calculation type {code!r}, which has no linker terms"
        )
    base = read("base_index")
    if not _is_number(base) or float(base) <= 0.0:
        return None, "is inflation-linked with no base index"
    lag, interpolation, floor = terms
    observed = "Interpolated" if interpolation == "daily" else "Month"
    return (index, float(base), lag, observed, floor), ""


def _sinking(
    sinks: SinkSchedule | None, issued: Any
) -> tuple[list[tuple[datetime.date, float]] | None, str]:
    """A sinking-fund bond's payments as `(date, amount per 100 of original
    face)`, or why there are none. Bloomberg lists the amounts per 100 on a
    sovereign and in currency of the whole issue on a corporate, so amounts
    above 100 are read as currency and divided by the amount issued."""
    if sinks is None:
        return None, "is sinkable"
    rows = sinks()
    if not rows or any(d is None or not _is_number(a) for d, a in rows):
        return None, "is sinkable with a sinking schedule Bloomberg did not date or size"
    amounts = [(d, float(a)) for d, a in rows if d is not None and a is not None]
    if any(a > 100.0 for _, a in amounts):
        if not _is_number(issued) or float(issued) <= 0.0:
            return None, "is sinkable in currency amounts with no amount issued"
        amounts = [(d, a / float(issued) * 100.0) for d, a in amounts]
    return sorted(amounts), ""


def sink_schedule(transport: Transport, mapping: Mapping, security: str) -> SinkSchedule:
    """A reader of `security`'s sinking schedule: one bulk request, made when
    called, its rows as `(date, amount)`."""
    field = str(mapping.rule("bond_sink_schedule_field", "SINK_SCHEDULE"))

    def read() -> list[tuple[datetime.date | None, float | None]]:
        rows = []
        for row in transport.bulk(security, field):
            cells = row.value if isinstance(row.value, dict) else {}
            date = next((_date(v) for k, v in cells.items() if "date" in k.lower()), None)
            amount = next(
                (v for k, v in cells.items() if "price" in k.lower() or "amount" in k.lower()),
                None,
            )
            rows.append((date, float(amount) if _is_number(amount) else None))
        return rows

    return read


def _steps_up(coupon_type: Any, code: Any, mapping: Mapping) -> bool:
    """Whether a bond's coupon steps: Bloomberg's coupon type says so, or its
    calculation type is one the mapping lists as stepping."""
    kind = (_text(coupon_type) or "").upper()
    stepping = {str(c) for c in mapping.rule("bond_step_calc_types", [])}
    return kind == "STEP CPN" or (code is not None and str(int(float(code))) in stepping)


def _coupon_steps(
    steps: StepSchedule | None,
) -> tuple[float | None, list[tuple[datetime.date, float]], str]:
    """A step-up bond's first coupon rate and its steps as `(date, rate)`, or
    why there are none. Bloomberg lists `(period end, coupon)`: each coupon is
    paid on the periods ending on or before its date, so the next row's rate
    takes effect for periods starting on or after that date. Rates are
    decimals."""
    if steps is None:
        return None, [], "has a stepped coupon"
    rows = steps()
    if not rows or any(d is None or not _is_number(c) for d, c in rows):
        return None, [], "has a stepped coupon whose schedule Bloomberg did not date or rate"
    ordered = sorted((d, float(c) * 0.01) for d, c in rows if d is not None and c is not None)
    stepped = [(date, rate) for (date, _), (_, rate) in zip(ordered, ordered[1:], strict=False)]
    # Drop steps that do not change the rate in force.
    kept: list[tuple[datetime.date, float]] = []
    current = ordered[0][1]
    for date, rate in stepped:
        if rate != current:
            kept.append((date, rate))
            current = rate
    return ordered[0][1], kept, ""


def coupon_schedule(transport: Transport, mapping: Mapping, security: str) -> StepSchedule:
    """A reader of `security`'s stepped coupon schedule: one bulk request,
    made when called, its rows as `(period end, coupon in percent)`."""
    field = str(mapping.rule("bond_step_schedule_field", "MULTI_CPN_SCHEDULE"))

    def read() -> list[tuple[datetime.date | None, float | None]]:
        rows = []
        for row in transport.bulk(security, field):
            cells = row.value if isinstance(row.value, dict) else {}
            date = next((_date(v) for k, v in cells.items() if "date" in k.lower()), None)
            rate = next((v for k, v in cells.items() if "coupon" in k.lower()), None)
            rows.append((date, float(rate) if _is_number(rate) else None))
        return rows

    return read


def cash_flow_dates(transport: Transport, mapping: Mapping, security: str) -> CashFlowDates:
    """A reader of `security`'s coupon payment dates: one bulk request, made
    when called, each row's date."""
    field = str(mapping.rule("bond_cash_flow_field", "DES_CASH_FLOW"))

    def read() -> list[datetime.date]:
        dates = []
        for row in transport.bulk(security, field):
            cells = row.value if isinstance(row.value, dict) else {}
            date = next((_date(v) for k, v in cells.items() if "date" in k.lower()), None)
            if date is not None:
                dates.append(date)
        return dates

    return read


def _switch(
    mapping: Mapping, read: Callable[[str], Any]
) -> tuple[tuple[datetime.date, str, float] | None, str]:
    """A fixed-to-floating bond's switch as `(date, index, margin)`, or why it
    has none that can be stated. Bloomberg's margin is in basis points."""
    date = _date(read("switch_date"))
    if date is None:
        return None, "is fixed-to-floating with no switch date"
    name = read("floating_index")
    index = mapping.floating_index(name) if _text(name) else None
    if index is None:
        return None, f"floating index {name!r} has no translation"
    margin = read("floating_margin")
    if not _is_number(margin):
        return None, "is fixed-to-floating with no floating margin"
    return (date, index, float(margin) * 1e-4), ""


def _call_before(
    calls: CallSchedule | None, switch: datetime.date
) -> tuple[datetime.date | None, str]:
    """A fixed-to-floating bond's earliest call before its switch, or why its
    calls cannot be read; `(None, "")` where every call is on or after it."""
    if calls is None:
        return None, "is callable"
    dates = [date for date, _ in calls()]
    if any(date is None for date in dates):
        return None, "is callable with a call schedule Bloomberg did not date or price"
    early = sorted(date for date in dates if date is not None and date < switch)
    if early:
        return early[0], (f"is callable on {early[0]}, before its switch to floating on {switch}")
    return None, ""


def _calls(
    mapping: Mapping,
    coupon_type: Any,
    calls: CallSchedule | None,
) -> tuple[list[tuple[datetime.date, float]] | None, str]:
    """A callable bond's calls as `(date, clean_price)` in date order, or why
    it has none that can be stated."""
    if calls is None or not mapping.rule("bond_answer_callables", True):
        return None, "is callable"
    kind = _text(coupon_type)
    # A step-up's coupon is fixed in each period, its steps stated beside it.
    if kind is None or kind.upper() not in ("FIXED", "STEP CPN"):
        return None, f"is callable with a {kind or 'unstated'} coupon"
    rows = calls()
    if not rows:
        return None, "is callable with an empty call schedule"
    stated: list[tuple[datetime.date, float]] = []
    for date, price in rows:
        if date is None or not _is_number(price):
            return None, "is callable with a call schedule Bloomberg did not date or price"
        stated.append((date, float(price)))
    return sorted(stated), ""


def call_schedule(transport: Transport, mapping: Mapping, security: str) -> CallSchedule:
    """A reader of `security`'s call schedule: one bulk request, made when
    called, its rows as `(date, price)`."""
    field = str(mapping.rule("bond_call_schedule_field", "CALL_SCHEDULE"))

    def read() -> list[tuple[datetime.date | None, float | None]]:
        rows = []
        for row in transport.bulk(security, field):
            cells = row.value if isinstance(row.value, dict) else {}
            date = next((_date(v) for k, v in cells.items() if "date" in k.lower()), None)
            price = next((v for k, v in cells.items() if "price" in k.lower()), None)
            rows.append((date, float(price) if _is_number(price) else None))
        return rows

    return read


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().upper() in ("Y", "YES", "TRUE", "1")
    return bool(value)


def _is_number(value: Any) -> TypeGuard[float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _date(value: Any) -> datetime.date | None:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str):
        try:
            return datetime.date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None
