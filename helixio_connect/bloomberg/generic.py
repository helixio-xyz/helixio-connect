"""Generic pillars: resolved to a dated window or a contract when fetched.

A strip of fixed pillars names where each quote sits. A generic strip names
which one it is: the n-th central-bank meeting after the fetch date, or the
n-th listed contract. Which meeting or contract that is changes as time
passes, so it is read from Bloomberg with the quote:

- a **meeting** generic is answered as the window from the date its decision
  takes effect to the date the next decision does. The two meeting dates are
  Bloomberg's. Where they are the days decisions are announced (the strip's
  `dates` is `decision`), the day each takes effect is helixio's rule for the
  bank; where they are already the days decisions take effect (`effective`,
  as Bloomberg's ECB generics report), they are used as they stand.
- a **futures** generic is answered under its contract month, with the
  convexity adjustment Bloomberg reports for the contract it names, or the
  Hull-White adjustment from the strip's stated model where Bloomberg has none.

The source's contract holds here as everywhere: a pillar whose value, dates or
adjustment cannot be established is left out and logged, never filled.
"""

from __future__ import annotations

import datetime
import logging
from dataclasses import dataclass
from typing import Any

from ..completeness import Notes
from .mapping import GenericStrip, Mapping, MappingRow
from .transport import Transport

log = logging.getLogger(__name__)

#: A generic strip as helixio takes it: the template, the observed date, and
#: each pillar as `(locator, value)` or, for a future, `(locator, price,
#: convexity)`.
Strip = tuple[str, datetime.date, list[tuple[Any, ...]]]

#: A meeting window as answered: the dates its two decisions take effect.
_Window = tuple[datetime.date, datetime.date]


@dataclass
class _Read:
    """What Bloomberg returned for one generic security."""

    row: MappingRow
    value: float | None = None
    observed: datetime.date | None = None
    start: datetime.date | None = None
    end: datetime.date | None = None
    contract: str | None = None


def resolve(
    transport: Transport,
    mapping: Mapping,
    templates: list[str],
    as_of: datetime.date,
    today: datetime.date,
    notes: Notes | None = None,
) -> list[Strip]:
    """The generic strips among `templates`, each resolved as of `as_of`.

    Meeting strips are resolved first: a futures strip that follows one starts
    after its last answered window. What is left out or substituted is added to
    `notes`.
    """
    notes = Notes() if notes is None else notes
    stated = [g for g in (mapping.generic(t) for t in templates) if g is not None]
    windows: dict[str, list[_Window]] = {}
    out: list[Strip] = []
    for strip in sorted(stated, key=lambda g: g.is_futures):
        rows = sorted(mapping.pillars(strip.template), key=lambda r: r.ordinal or 0)
        reads = _read(transport, strip, rows, as_of, today)
        if strip.is_futures:
            anchor = max((end for _, end in windows.get(strip.follows or "", [])), default=None)
            answered = _futures(transport, strip, reads, anchor, as_of, today, notes)
        else:
            answered, windows[strip.template] = _meetings(strip, reads, as_of, today, notes)
        entries = [entry for entry, _ in answered]
        if entries:
            out.append((strip.template, max(observed for _, observed in answered), entries))
    return out


# --- reading ------------------------------------------------------------------


def _read(
    transport: Transport,
    strip: GenericStrip,
    rows: list[MappingRow],
    as_of: datetime.date,
    today: datetime.date,
) -> list[_Read]:
    """Each generic's value as of `as_of`, and its dates and contract as
    Bloomberg reports them now: it keeps no history of which meeting or
    contract a generic was."""
    reads = {row.security: _Read(row) for row in rows}
    statics = [strip.start_field, strip.end_field]
    if strip.contract_field is not None:
        statics.append(strip.contract_field)
    live = as_of >= today
    groups: dict[tuple[str, str], list[MappingRow]] = {}
    for row in rows:
        groups.setdefault((row.field, row.date_field), []).append(row)
    for (field, date_field), group in groups.items():
        names = [row.security for row in group]
        fields = list(dict.fromkeys([*statics, *([field, date_field] if live else [])]))
        for r in transport.reference(names, fields):
            read = reads[r.security]
            if live and r.field == field:
                read.value = _number(r.value)
            if live and r.field == date_field:
                read.observed = _as_date(r.value)
            if r.field == strip.start_field:
                read.start = _as_date(r.value)
            if r.field == strip.end_field:
                read.end = _as_date(r.value)
            if r.field == strip.contract_field and isinstance(r.value, str):
                read.contract = r.value.strip() or None
        if not live:
            for r in transport.history(names, [field], as_of, as_of):
                if r.date == as_of and r.field == field:
                    reads[r.security].value = _number(r.value)
                    reads[r.security].observed = as_of
    return [reads[row.security] for row in rows]


def _usable(read: _Read, as_of: datetime.date, notes: Notes) -> bool:
    """Whether a generic's value can be answered; logs why where it cannot."""
    row = read.row
    if read.value is None:
        _omitted(notes, row, f"returned no value for {as_of}")
        return False
    if read.observed is None:
        _omitted(notes, row, f"returned no {row.date_field} to stamp its value with")
        return False
    if read.observed > as_of:
        _omitted(notes, row, f"was last updated on {read.observed}, after {as_of}")
        return False
    return True


# --- meetings -----------------------------------------------------------------


def _meetings(
    strip: GenericStrip,
    reads: list[_Read],
    as_of: datetime.date,
    today: datetime.date,
    notes: Notes,
) -> tuple[list[tuple[tuple[Any, ...], datetime.date]], list[_Window]]:
    """Each meeting generic as a `(window locator, rate)` entry with its
    observed date, and the windows answered."""
    decisions = (
        {read.row.security: (read.start, read.end) for read in reads}
        if as_of >= today
        else _decisions_then(strip, reads, as_of, today, notes)
    )
    answered: list[tuple[tuple[Any, ...], datetime.date]] = []
    windows: list[_Window] = []
    for read in reads:
        row = read.row
        if not _usable(read, as_of, notes):
            continue
        decision, following = decisions.get(row.security, (None, None))
        if decision is None:
            _omitted(notes, row, f"has no {strip.start_field} naming its meeting's date")
            continue
        if following is None:
            _omitted(notes, row, f"has no {strip.end_field} naming the next meeting's date")
            continue
        if following <= decision:
            _omitted(
                notes,
                row,
                f"names a next meeting on {following}, not after its own on {decision}",
            )
            continue
        start, end = _effective(strip, decision, following)
        assert read.value is not None and read.observed is not None
        answered.append(((f"{start} - {end}", row.convert(read.value)), read.observed))
        if as_of >= today:
            notes.observed("strip", row.key, row.security, read.observed, today)
        windows.append((start, end))
    notes.answered(len(answered), len(reads))
    return answered, windows


def _effective(strip: GenericStrip, decision: datetime.date, following: datetime.date) -> _Window:
    """The dates two meetings' decisions take effect: by helixio's rule for
    the bank where the strip's dates are decisions, as they stand where they
    are effective dates already."""
    import helixio as hlx

    if strip.dates == "effective":
        return decision, following
    assert strip.bank is not None  # a meeting strip states its bank, or it is refused at load
    start, end = hlx.dates.MeetingSchedule(strip.bank, [decision, following]).effective_dates()
    return start, end


def _seeded(strip: GenericStrip) -> list[datetime.date]:
    """helixio's seeded meetings for the strip's bank, in the strip's kind of
    date: the decisions, or the days they take effect by the bank's rule."""
    import helixio as hlx

    assert strip.bank is not None  # a meeting strip states its bank, or it is refused at load
    schedule = hlx.dates.MeetingSchedule.seeded(strip.bank)
    dates = schedule.effective_dates() if strip.dates == "effective" else schedule.decisions()
    return list(dates)


def _seeded_rolls(strip: GenericStrip) -> list[tuple[datetime.date, datetime.date]]:
    """helixio's seeded meetings for the strip's bank, each as its date of the
    strip's kind and the last day a generic still refers to it: the decision
    day moved on by the strip's `roll_days` business days."""
    import helixio as hlx

    assert strip.bank is not None  # a meeting strip states its bank, or it is refused at load
    decisions = list(hlx.dates.MeetingSchedule.seeded(strip.bank).decisions())
    lag = strip.roll_days or 0
    calendar = hlx.templates.get(strip.template).calendar() if lag else None
    rolls = [calendar.add_business_days(d, lag) if calendar else d for d in decisions]
    return list(zip(_seeded(strip), rolls, strict=True))


def _decisions_then(
    strip: GenericStrip,
    reads: list[_Read],
    as_of: datetime.date,
    today: datetime.date,
    notes: Notes,
) -> dict[str, tuple[datetime.date | None, datetime.date | None]]:
    """For a past date: the meeting each generic referred to then, and the
    next, as dates of the strip's kind.

    A generic refers to a meeting through its decision day and the strip's
    `roll_days` business days after it, then moves on: Bloomberg's Fed and BoE
    generics move on the day after the decision (0), its ECB generics on the
    second business day after (1). The n-th generic on a date was the n-th
    meeting a generic still referred to then. The meetings the generics refer
    to today are Bloomberg's, read from them as they stand; those they have
    moved off since that date are helixio's seeded schedule for the bank, as
    decisions or as the days they take effect to match the strip. Where the
    meetings between that date and today cannot all be established, no generic
    is placed.
    """
    current = sorted({d for read in reads for d in (read.start, read.end) if d is not None})
    seeded = _seeded_rolls(strip)
    known_from, known_to = (seeded[0][1], seeded[-1][1]) if seeded else (None, None)
    why = None
    if not current:
        why = "the source reports no meeting date today"
    elif known_from is None or as_of < known_from:
        why = f"helixio's seeded {strip.bank} schedule does not reach back to {as_of}"
    elif known_to is not None and known_to < today:
        why = f"helixio's seeded {strip.bank} schedule ends on {known_to}, before today"
    if why is not None:
        log.warning(
            "the meetings of %s on %s cannot be established: %s; the strip is left out",
            strip.template,
            as_of,
            why,
        )
        notes.omit("strip", strip.template, None, f"has no meetings established on {as_of}: {why}")
        return {}
    # Meetings a generic referred to on that date and no longer refers to today.
    moved_off = {date for date, last in seeded if as_of <= last < today}
    chain = sorted(moved_off | set(current))
    out: dict[str, tuple[datetime.date | None, datetime.date | None]] = {}
    for read in reads:
        n = read.row.ordinal or 0
        decision = chain[n - 1] if 0 < n <= len(chain) else None
        following = chain[n] if 0 < n < len(chain) else None
        out[read.row.security] = (decision, following)
    return out


# --- futures ------------------------------------------------------------------


@dataclass
class _Contract:
    """One contract a futures strip answers."""

    read: _Read
    start: datetime.date
    end: datetime.date
    security: str | None
    """The named contract's own security, where it is known."""


def _futures(
    transport: Transport,
    strip: GenericStrip,
    reads: list[_Read],
    anchor: datetime.date | None,
    as_of: datetime.date,
    today: datetime.date,
    notes: Notes,
) -> list[tuple[tuple[Any, ...], datetime.date]]:
    """Each answered future as `(contract month, price, convexity)` with its
    observed date: `count` consecutive contracts, from the first whose accrual
    starts on or after `anchor`.

    That is where helixio's recipe hands over from the meeting strip: a
    future starting before the last meeting window ends overlaps it, and the
    recipe would drop it."""
    contracts = (
        _contracts_now(strip, reads) if as_of >= today else _contracts_then(strip, reads, as_of)
    )
    first = next(
        (
            i
            for i, c in enumerate(contracts)
            if c is not None and (anchor is None or c.start >= anchor)
        ),
        None,
    )
    # A generic whose contract is unknown matters where it could be one of those
    # wanted: not before a contract known to start too early, nor past the count.
    before = contracts[:first]
    known = max((i for i, c in enumerate(before) if c is not None), default=-1)
    undated = [i for i, c in enumerate(before) if c is None and i > known]
    if first is not None:
        within = contracts[first : first + (strip.count or 0)]
        undated += [first + i for i, c in enumerate(within) if c is None]
    for i in undated:
        row = reads[i].row
        notes.omit("strip", row.key, row.security, f"names no dated contract for {as_of}")
    if first is None:
        notes.omit(
            "strip",
            strip.template,
            None,
            "has no dated contract" if anchor is None else f"has no contract from {anchor}",
        )
        log.warning(
            "no contract of %s starts on or after %s; the strip is left out",
            strip.template,
            anchor,
        )
        return []
    wanted = strip.count or 0
    chosen = contracts[first : first + wanted]
    if len(chosen) < wanted:
        log.warning(
            "%s takes %d contracts and the mapping has generics for %d from the first one; "
            "map more generics",
            strip.template,
            wanted,
            len(chosen),
        )
    usable = [c for c in chosen if c is not None and _usable(c.read, as_of, notes)]
    adjustments = _convexity(transport, strip, usable, as_of, notes)
    answered: list[tuple[tuple[Any, ...], datetime.date]] = []
    for contract in usable:
        row, read = contract.read.row, contract.read
        convexity = adjustments.get(row.security)
        if convexity is None:
            _omitted(
                notes,
                row,
                f"has no convexity adjustment for {contract.start:%b %Y}: the source returned "
                f"none and the strip states no convexity_model",
            )
            continue
        assert read.value is not None and read.observed is not None
        month = f"{contract.start.year}-{contract.start.month:02d}"
        answered.append(((month, row.convert(read.value), convexity), read.observed))
        if as_of >= today:
            notes.observed("strip", row.key, row.security, read.observed, today)
    missing = wanted - len(answered)
    if missing > 0 and answered:
        log.warning(
            "%s is answered with %d of its %d contracts; %d are missing",
            strip.template,
            len(answered),
            wanted,
            missing,
        )
        notes.omit(
            "strip",
            strip.template,
            None,
            f"is answered with {len(answered)} of its {wanted} contracts"
            + (f"; the mapping has generics for {len(chosen)}" if len(chosen) < wanted else ""),
        )
    # An undated generic can also hide the contract the strip should start at.
    notes.answered(len(answered), wanted + len(undated))
    return answered


def _contracts_now(strip: GenericStrip, reads: list[_Read]) -> list[_Contract | None]:
    """Each generic's contract as Bloomberg reports it now, in ordinal order;
    `None` for a generic that reports no accrual dates."""
    out: list[_Contract | None] = []
    for read in reads:
        if read.start is None or read.end is None:
            # Whether the strip wanted it is known only once the strip is placed.
            log.warning(
                "security %s returned no %s and %s dating its contract; %s is left out",
                read.row.security,
                strip.start_field,
                strip.end_field,
                read.row.key,
            )
            out.append(None)
        else:
            out.append(_Contract(read, read.start, read.end, _named(read)))
    return out


def _contracts_then(
    strip: GenericStrip, reads: list[_Read], as_of: datetime.date
) -> list[_Contract | None]:
    """For a past date: the contract each generic referred to then.

    The n-th generic was the n-th contract not yet expired on that date, on the
    template's own cycle and last-trading rule. A contract still listed now is
    matched to the generic that names it today, for its convexity adjustment.
    """
    import helixio as hlx

    template = hlx.templates.get(strip.template)
    now = {read.start: _named(read) for read in reads if read.start is not None}
    alive: list[tuple[datetime.date, datetime.date]] = []
    year, month = as_of.year, as_of.month
    # A contract expires within a few months of its delivery month: start a
    # year back, and stop once every generic has its contract.
    year -= 1
    while len(alive) < max((read.row.ordinal or 0) for read in reads) and year < as_of.year + 12:
        period = _period(template, year, month)
        if period is not None and period[2] >= as_of:
            alive.append(period[:2])
        month += 1
        if month > 12:
            year, month = year + 1, 1
    out: list[_Contract | None] = []
    for read in reads:
        n = read.row.ordinal or 0
        if not 0 < n <= len(alive):
            out.append(None)
            continue
        start, end = alive[n - 1]
        out.append(_Contract(read, start, end, now.get(start)))
    return out


def _period(
    template: Any, year: int, month: int
) -> tuple[datetime.date, datetime.date, datetime.date] | None:
    """A listed contract's accrual start, accrual end and last trading day, or
    `None` for a month off the template's cycle."""
    try:
        start, end = template.reference_period(year, month)
        last = template.last_trading_day(year, month) or end
    except ValueError:
        return None
    return start, end, last


def _named(read: _Read) -> str | None:
    """The security of the contract a generic names: its ticker with the
    generic's own yellow key, `SFRU7` read from `SFR5 Comdty` as `SFRU7 Comdty`."""
    if read.contract is None:
        return None
    generic = read.row.security.split()
    if len(read.contract.split()) > 1 or len(generic) < 2:
        return read.contract
    return f"{read.contract} {generic[-1]}"


def _convexity(
    transport: Transport,
    strip: GenericStrip,
    contracts: list[_Contract],
    as_of: datetime.date,
    notes: Notes,
) -> dict[str, float]:
    """The convexity adjustment of each contract, by its generic's security:
    Bloomberg's where it reports one, else the strip's model where it states
    one. A contract with neither is absent."""
    out: dict[str, float] = {}
    reported: dict[str, float] = {}
    if strip.convexity_field is not None:
        names = list(dict.fromkeys(c.security for c in contracts if c.security is not None))
        if names:
            for r in transport.reference(names, [strip.convexity_field]):
                value = _number(r.value)
                if r.field == strip.convexity_field and value is not None:
                    reported[r.security] = value * strip.convexity_scale
    for contract in contracts:
        key = contract.read.row.security
        if contract.security is not None and contract.security in reported:
            out[key] = reported[contract.security]
            continue
        modelled = _modelled(strip, contract, as_of)
        if modelled is not None:
            log.warning(
                "security %s returned no %s; %s %s is answered with the Hull-White "
                "adjustment from the strip's convexity_model, %.3fbp",
                contract.security or key,
                strip.convexity_field or "convexity adjustment",
                strip.template,
                f"{contract.start:%b %Y}",
                modelled * 1e4,
            )
            notes.substitute(
                "strip",
                contract.read.row.key,
                contract.security or key,
                f"uses a modelled convexity adjustment for {contract.start:%b %Y}",
            )
            out[key] = modelled
    return out


def _modelled(strip: GenericStrip, contract: _Contract, as_of: datetime.date) -> float | None:
    """The Hull-White convexity adjustment of a contract from the strip's
    stated volatility and mean reversion, or `None` where it states none."""
    if strip.convexity_model is None or contract.read.value is None:
        return None
    price = contract.read.row.convert(contract.read.value)
    return hull_white(strip.convexity_model, contract.start, contract.end, as_of, price)


def hull_white(
    model: tuple[float, float],
    start: datetime.date,
    end: datetime.date,
    as_of: datetime.date,
    price: float,
) -> float:
    """The Hull-White convexity adjustment, as a decimal rate, of a contract
    accruing from `start` to `end` and priced at `price` on `as_of`, under
    `model`'s `(sigma, mean_reversion)`."""
    import helixio as hlx

    sigma, mean_reversion = model
    begins = max((start - as_of).days, 0) / 365.0
    ends = (end - as_of).days / 365.0
    if ends <= begins:
        return 0.0
    return float(hlx.rates.hull_white_convexity_bias(price, begins, ends, sigma, mean_reversion))


#: A fixed futures pillar's contract month: `2027-06`, or `JUN27`.
_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def contract_period(template: str, locator: str) -> tuple[datetime.date, datetime.date] | None:
    """The accrual period the template gives the contract a fixed pillar's
    locator names (`2027-06` or `JUN27`), or `None` where it names no contract
    month the template lists."""
    import helixio as hlx

    text = locator.strip().upper()
    year = month = None
    if len(text) == 7 and text[4] == "-" and text[:4].isdigit() and text[5:].isdigit():
        year, month = int(text[:4]), int(text[5:])
    elif len(text) == 5 and text[:3] in _MONTHS and text[3:].isdigit():
        year, month = 2000 + int(text[3:]), _MONTHS.index(text[:3]) + 1
    if year is None or month is None or not 1 <= month <= 12:
        return None
    try:
        start, end = hlx.templates.get(template).reference_period(year, month)
    except ValueError:
        return None
    return start, end


def _omitted(notes: Notes, row: MappingRow, why: str) -> None:
    notes.omit("strip", row.key, row.security, why)
    log.warning("security %s %s; %s is left out", row.security, why, row.key)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _as_date(value: Any) -> datetime.date | None:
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
