"""Check every mapping row against a live Bloomberg Terminal.

Run on a machine with a logged-in Terminal:

    python scripts/verify_mapping.py                 # the shipped mapping
    python scripts/verify_mapping.py --overlay my.toml

For each row it asks Bloomberg the two ways the source does:

- today, by a reference request: the row must return a value, and a
  last-update date to stamp it with;
- the previous business day, by a single-date history request: the row must
  return a print.

A row is asked with the overrides it states, as the source asks it. An FX
forward must also agree with its stated quote form: an outright sits near its
pair's spot, points do not. An NDF pillar that names its pair must be an
outright. A points pillar is checked twice more, on the previous business
day: its divisor must be ten to the `FWD_SCALE` Bloomberg reports, and its
pair's spot plus its points over the divisor must give the outright Bloomberg
reports for the same security, to within one spot tick. The second catches a
spot from another pricing source than the one the points are quoted against.
A fixing row is checked against its recent history only: two weeks, or a
quarter for a price index, which prints monthly. Nothing checks a
value's size, so a wrong scale is not caught here.

Each credit curve is checked at five years, three ways:

- conversion: Bloomberg's flat spread (`CDS_FLAT_SPREAD`) is converted to an
  upfront through helixio, at the coupon and recovery read for the curve, and
  compared with the upfront Bloomberg reports beside it (`UPFRONT_LAST`), to
  0.05 percent of notional. The two are the same side of the market on every
  security, so this tests the coupon, the recovery, the contract's dates and
  the conversion, whatever the mapping reads;
- own quote: the curve is fetched and solved as the source would for today,
  and its five-year contract must carry the upfront its own quote converts to;
- maturity: for an index, the maturity Bloomberg reports must be helixio's.

An index family is checked on the series on the run and the one before it, at
the version Bloomberg reports for each. The shipped mapping holds some 470
single names, each a few requests: `--credit` names the entries to check
instead of every one, a name by its identity and an index by its family.

    python scripts/verify_mapping.py --credit BRAZIL/SeniorUnSec/CR14/USD --credit CDX.NA.IG

Each generic pillar is checked for what dates it, beside its value:

- a meeting generic must return its meeting's date and the next meeting's.
  Where either differs from helixio's seeded schedule for the bank, the report
  says so, with both dates; that is information, not a failure, since the
  source follows Bloomberg's dates. The seed is compared in the strip's kind of
  date: its decisions, or the days they take effect by the bank's rule where
  the strip states `dates = "effective"`;
- a futures generic must name its current contract and return its accrual
  dates, and the contract it names must return a convexity adjustment where
  the strip reads one.

Each FX vol strip is checked beside its rows:

- each tenor's ATM vol, scaled, must lie between 0.5% and 50%: the one size a
  vol admits, and what catches a vol-point scale left at 1;
- where Bloomberg reports an expiry date for one of the strip's securities,
  that date must be the template's expiry for the tenor. Where no field
  answers, the report says the dates were not checked.

It writes a report that names each row and its status and holds **no
Bloomberg values**, so the report can be committed. It exits 1 if any row
fails.
"""

from __future__ import annotations

import argparse
import datetime
import functools
import sys
from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path

import helixio as hlx

from helixio_connect.bloomberg import (
    BloombergSource,
    CreditEntry,
    Mapping,
    MappingRow,
    XbbgTransport,
)
from helixio_connect.bloomberg.generic import _seeded
from helixio_connect.bloomberg.mapping import upcoming_contracts
from helixio_connect.bloomberg.transport import Transport

OK = "ok"

#: A row's Bloomberg overrides, as sorted `(name, value)` pairs.
Overrides = tuple[tuple[str, str], ...]

#: Emerging-market sovereigns covering different bond conventions.
EM_BONDS = (
    ("TRT130928T38", "TURKGB 36 09/13/28, 182-day coupons"),
    ("TRT160431T35", "TURKGB 33.26 04/16/31"),
    ("TRT050935T13", "TURKGB 30.06 09/05/35"),
    ("TRT100528F15", "TURKGB 5.2 05/10/28, a USD domestic bond"),
    ("TRT061027F15", "TURKGB 5.9 10/06/27, a USD domestic bond"),
    ("US900123DC14", "TURKEY 5 7/8 06/26/31"),
    ("US900123CM05", "TURKEY 5 3/4 05/11/47"),
    ("XS1504948776", "EGYPT 7 11/10/28"),
    ("XS1953057491", "EGYPT 8.7002 03/01/49"),
    ("US836205BA15", "SOAF 4.85 09/30/29, ISMA-30/360 NONEOM"),
    ("XS2908172260", "SOAF 7.1 11/19/36, ISMA-30/360 NONEOM"),
    ("ZAG000215088", "SAGB 10.5 12/21/26 (R186), in its final coupon period"),
    ("ZAG000106998", "SAGB 8 01/31/30 (R2030)"),
    ("ZAG000096173", "SAGB 8.75 02/28/48 (R2048), dates from its cash flows"),
    ("ZAG000195280", "SAGB 11.625 03/31/53"),
    ("EGT9980CAR19", "EGYTB 0 10/12/27"),
    ("NGO3L0308277", "NGOMOB 08/03/27, quoted as a discount rate"),
)

#: European governments, CGBs, corporate structures and inflation-linked bonds.
COVERAGE_BONDS = (
    ("ES0000012S22", "SPGB 3.4 10/31/36"),
    ("CH0024524966", "SWISS 2 1/2 03/08/36, GERMAN:30/360"),
    ("CND1000BGMP3", "CGB 1.66 08/15/36, onshore"),
    ("CND1000BKBN3", "CGB 1.16 10/15/27, one coupon paid at maturity"),
    ("HK0000200714", "CGB 4.29 05/22/29, offshore, rolled coupon dates"),
    ("US71429MAC91", "PRGO 3.15 06/15/30, a step-up coupon"),
    ("US914886AC07", "USCTRJ 3.841 10/01/47, a sinking fund"),
    ("BE6300372289", "TNETBB, a long last period"),
    ("US912810RR14", "TII 1 02/15/46, a TIPS"),
    ("GB00B3Y1JG82", "UKTI 0 1/8 03/22/29, a three-month-lag UK linker"),
    ("FR0013238268", "FRTR 0.1 03/01/28, an OATi"),
    ("FR0013410552", "FRTR 0.1 03/01/29, on euro HICP"),
    ("IT0005588881", "BTPS 1.8 05/15/36, a BTP€i"),
    ("IT0005648255", "BTPS 1.85 06/04/32, a BTP Italia"),
    ("PL0000117024", "POLGB 2 08/25/36, a Polish linker"),
    ("ZAG000041849", "SACPI 2.6 03/31/28, a South African linker"),
    ("TRT181028T14", "TURKGB 0 10/18/28, a Turkish CPI linker"),
    ("TRT080530T19", "TURKGB 0 05/08/30, maturing off its 182-day chain"),
)

#: Well-known government bonds the bond translation is checked on, by ISIN.
BONDS = (
    "US91282CJJ18",  # US Treasury 4 1/2 11/15/33
    "DE000BU2Z015",  # Bund 2.6 08/15/33
    "GB00BMV7TC88",  # UK gilt 3 1/4 01/31/33
    "FR001400HI98",  # French OAT 2 3/4 02/25/29
    "DE000BU2Z072",  # Bund 3 08/15/36, a long first coupon not yet paid
    "US91282CRX10",  # US Treasury 5 11/15/36, post-auction street convention (102)
    "US912797VF19",  # US Treasury bill 06/10/27, past half a year
    "US912797WN34",  # US Treasury bill 01/05/27
    "JP1103841SA1",  # JGB 3.1 09/20/36, on the Japanese simple yield
    "JP1300771P16",  # JGB 1.6 12/20/52, far from par
    "JP1024671QC8",  # JGB 0.6 12/01/26, in its final coupon period
    *(isin for isin, _ in EM_BONDS),
    *(isin for isin, _ in COVERAGE_BONDS),
)

#: A bond Bloomberg holds no price, yield or settlement for today: not a failure.
UNPRICED = "unpriced: no price, yield or settlement date to check against"
#: How far a booked bond's yield may sit from Bloomberg's, as a decimal: 0.5bp.
YIELD_TOLERANCE = 0.00005
#: How far its accrued interest may sit from Bloomberg's, per 100 face.
ACCRUED_TOLERANCE = 0.0001
#: How far an upfront helixio converts a flat spread to may sit from the one
#: Bloomberg reports beside it, as a fraction of notional: 0.05 percent, about
#: one basis point of spread at five years.
UPFRONT_TOLERANCE = 0.0005
#: How far a solved curve's five-year upfront may sit from the one its own
#: quote converts to: the solve's tolerance, not the market's.
OWN_QUOTE_TOLERANCE = 1e-7
#: The field Bloomberg reports a CDS's flat (conventional) spread in, and its scale.
FLAT_SPREAD_FIELD, FLAT_SPREAD_SCALE = "CDS_FLAT_SPREAD", 0.0001
#: The field Bloomberg reports the upfront of that flat spread in, and its scale.
UPFRONT_FIELD, UPFRONT_SCALE = "UPFRONT_LAST", 0.01
#: The field Bloomberg reports a CDS's maturity in.
MATURITY_FIELD = "MATURITY"
#: The field Bloomberg reports a forward's points scale in: points are in
#: units of ten to the minus this of the pair's quotation.
FWD_SCALE_FIELD = "FWD_SCALE"
#: The override that asks Bloomberg for a forward's outright, whatever the
#: Terminal's own forward-quote setting.
OUTRIGHT = {"FWD_CURVE_QUOTE_FORMAT": "OUTRIGHT"}

OUTRIGHT_NOT_POINTS = "looks like an outright, not points"

#: How far back a fixing must have printed: two weeks for a daily fixing, and
#: for a price index, which prints monthly and late, a quarter.
FIXING_WINDOW_DAYS = 14
PRICE_INDEX_WINDOW_DAYS = 92
#: The range an ATM vol must lie in once scaled, as a decimal.
ATM_RANGE = (0.005, 0.50)
#: Fields that may report an FX vol security's expiry date, tried in order.
VOL_EXPIRY_FIELDS = ("OPT_EXPIRE_DT", "EXPIRE_DT", "MATURITY")
#: The tenor whose expiry is compared with the template's.
VOL_DATED_TENOR = "3M"


def previous_weekday(day: datetime.date) -> datetime.date:
    day -= datetime.timedelta(days=1)
    while day.weekday() >= 5:
        day -= datetime.timedelta(days=1)
    return day


def judge(row: MappingRow, value: object) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "no data"
    return OK


def judge_forward(row: MappingRow, value: object, spot: object) -> str:
    """`judge`, then whether an FX forward agrees with its stated quote form.

    Bloomberg returns a forward as points or as an outright according to the
    Terminal's own default, so a row can name the right security and the
    wrong form. An outright sits near the spot; points do not.
    """
    status = judge(row, value)
    if status != OK or row.pair is None or row.kind != "strip":
        return status
    if isinstance(spot, bool) or not isinstance(spot, (int, float)) or spot <= 0:
        return f"no {row.pair} spot to compare with"
    raw = float(value)  # type: ignore[arg-type]
    if row.quote is None:
        # An NDF pillar: an outright by definition, within a factor of two of spot.
        if 0.5 < raw / spot < 2.0:
            return OK
        if abs(raw / spot) < 0.1:
            return "looks like points, not an outright"
        return "not of the spot's size"
    # In the pair's own quotation: `spot` is the pair's quote, and so is
    # Bloomberg's forward, whichever way helixio takes it.
    scaled = raw * row.scale
    near_spot = abs(scaled / spot - 1.0) < 0.25
    if row.quote == "outright":
        return OK if near_spot else "looks like points, not an outright"
    if abs(scaled / spot - 1.0) < 0.05:
        return OUTRIGHT_NOT_POINTS
    assert row.divisor is not None
    far = spot + scaled / row.divisor
    # helixio's own bound on an outright: within a factor of three of spot. A
    # high-yielding currency's long forward is far from spot (USD/TRY at three
    # years is 2.4 times it), so the bound is not tighter than helixio's.
    return OK if 1.0 / 3.0 < far / spot < 3.0 else "points too large for the divisor"


def judge_points(
    row: MappingRow, points: object, spot: object, outright: object, scale: object
) -> str:
    """Whether a points pillar reproduces Bloomberg's own outright.

    `points` and `spot` are what the source reads, `outright` what Bloomberg
    reports for the same security asked for outrights, and `scale` its
    `FWD_SCALE`, all for one date. The divisor must be ten to the scale, and
    the spot plus the points over it must be the outright to within one tick
    of the spot, ten to the minus the scale.
    """
    for name, value in (("points", points), ("spot", spot), ("outright", outright)):
        if not judge_number(value):
            return f"no {name} to compare"
    if not judge_number(scale):
        return f"no {FWD_SCALE_FIELD}"
    tick = 10.0 ** -float(scale)  # type: ignore[arg-type]
    assert row.divisor is not None
    if abs(row.divisor * tick - 1.0) > 1e-9:
        return f"divisor {row.divisor:g}, and {FWD_SCALE_FIELD} {float(scale):g} says {1 / tick:g}"  # type: ignore[arg-type]
    formed = float(spot) + float(points) * row.scale / row.divisor  # type: ignore[arg-type]
    off = abs(formed - float(outright))  # type: ignore[arg-type]
    if off > tick * 1.0001:
        return (
            f"spot plus points is {formed:.6g}, Bloomberg's outright {float(outright):.6g}: "  # type: ignore[arg-type]
            f"is the spot from another pricing source?"
        )
    return OK


def check_points(
    mapping: Mapping, transport: Transport, past: datetime.date
) -> list[tuple[MappingRow, str]]:
    """Each points pillar with whether it reproduces Bloomberg's outright on
    `past`, and states the divisor Bloomberg's scale implies."""
    rows = [r for r in mapping.rows() if r.kind == "strip" and r.quote == "points"]
    if not rows:
        return []
    securities = sorted({r.security for r in rows})
    spots = {r.pair: mapping.fx(r.pair) for r in rows if r.pair is not None and mapping.fx(r.pair)}

    def closes(names: list[str], field: str, overrides: dict[str, str] | None) -> dict[str, object]:
        if overrides:
            answer = transport.history(names, [field], past, past, overrides)
        else:
            answer = transport.history(names, [field], past, past)
        return {r.security: r.value for r in answer if r.date == past}

    points: dict[str, object] = {}
    for overrides in {r.overrides for r in rows}:
        group = sorted({r.security for r in rows if r.overrides == overrides})
        points.update(closes(group, rows[0].field, dict(overrides)))
    outrights = closes(securities, rows[0].field, OUTRIGHT)
    spot_values = closes(sorted({s.security for s in spots.values() if s}), "PX_LAST", None)
    scales = {r.security: r.value for r in transport.reference(securities, [FWD_SCALE_FIELD])}
    out = []
    for row in rows:
        spot_row = spots.get(row.pair) if row.pair is not None else None
        spot = spot_values.get(spot_row.security) if spot_row is not None else None
        status = judge_points(
            row,
            points.get(row.security),
            spot,
            outrights.get(row.security),
            scales.get(row.security),
        )
        out.append((row, status))
    return out


def check(
    mapping: Mapping, transport: Transport, today: datetime.date
) -> tuple[list[tuple[MappingRow, str, str]], datetime.date]:
    """Each row with its status today and on the previous business day."""
    rows = []
    for row in mapping.rows():
        if row.kind == "future":
            # A family row is a pattern: check its next quarterly contract.
            contract = mapping.future(upcoming_contracts(row.key, today)[0])
            assert contract is not None
            rows.append(contract)
        else:
            rows.append(row)
    marks = [r for r in rows if r.kind != "fixing"]
    fixings = [r for r in rows if r.kind == "fixing"]
    past = previous_weekday(today)

    def spot_of(row: MappingRow, values: dict[tuple[str, Overrides], object]) -> object:
        # The spot is asked in its own request, with no override, so it is
        # looked up across every request made for the date.
        spot_row = mapping.fx(row.pair) if row.pair is not None else None
        return None if spot_row is None else values.get((spot_row.security, spot_row.overrides))

    def asked(overrides: Overrides) -> dict[str, dict[str, str]]:
        # As the source asks: the argument only where the row states overrides.
        return {"overrides": dict(overrides)} if overrides else {}

    live: dict[str, str] = {}
    groups: dict[tuple[str, str, Overrides], list[MappingRow]] = {}
    for row in marks:
        groups.setdefault((row.field, row.date_field, row.overrides), []).append(row)
    today_values: dict[tuple[str, Overrides], object] = {}
    dated: set[tuple[str, Overrides]] = set()
    for (field, date_field, overrides), group in groups.items():
        answer = transport.reference(
            [r.security for r in group], [field, date_field], **asked(overrides)
        )
        today_values.update({(r.security, overrides): r.value for r in answer if r.field == field})
        dated |= {(r.security, overrides) for r in answer if r.field == date_field}
    for row in marks:
        own = (row.security, row.overrides)
        status = judge_forward(row, today_values.get(own), spot_of(row, today_values))
        if status == OK and own not in dated:
            status = f"no {row.date_field}"
        live[row.key] = status
    # Points of the spot's own size (1.27 pips on a spot of 1.31) read as an
    # outright by size alone. Bloomberg's outright for the same security
    # settles it: the value is an outright only if it is that outright.
    doubted = [r for r in marks if live[r.key] == OUTRIGHT_NOT_POINTS]
    if doubted:
        answer = transport.reference(
            sorted({r.security for r in doubted}), [doubted[0].field], overrides=OUTRIGHT
        )
        outrights = {r.security: r.value for r in answer}
        for row in doubted:
            outright = outrights.get(row.security)
            own = (row.security, row.overrides)
            value = today_values.get(own)
            if judge_number(outright) and judge_number(value):
                apart = abs(float(value) * row.scale / float(outright) - 1.0)  # type: ignore[arg-type]
                if apart > 0.005:
                    live[row.key] = OK if own in dated else f"no {row.date_field}"

    history: dict[str, str] = {}
    by_field: dict[tuple[str, Overrides], list[MappingRow]] = {}
    for row in marks:
        by_field.setdefault((row.field, row.overrides), []).append(row)
    past_values: dict[tuple[str, Overrides], object] = {}
    for (field, overrides), group in by_field.items():
        answer = transport.history(
            [r.security for r in group], [field], past, past, **asked(overrides)
        )
        past_values.update({(r.security, overrides): r.value for r in answer if r.date == past})
    for row in marks:
        own = (row.security, row.overrides)
        history[row.key] = judge_forward(row, past_values.get(own), spot_of(row, past_values))

    price_indices = {code for kind, _, code in hlx.Index.codes() if kind == "Price"}
    for row in fixings:
        days = PRICE_INDEX_WINDOW_DAYS if row.key in price_indices else FIXING_WINDOW_DAYS
        start = today - datetime.timedelta(days=days)
        answer = transport.history([row.security], [row.field], start, today)
        status = OK if any(judge(row, r.value) == OK for r in answer) else "no data"
        live[row.key] = "-"
        history[row.key] = status

    return [(row, live[row.key], history[row.key]) for row in rows], past


def vol_strips(mapping: Mapping) -> dict[str, list[MappingRow]]:
    """Every FX vol strip of `mapping`, by template."""
    from helixio_connect.bloomberg.settings import FX_VOL_FAMILY, template_family

    return {
        template: mapping.pillars(template)
        for template in sorted(mapping.templates())
        if template_family(template, template) == FX_VOL_FAMILY
    }


def judge_atm(row: MappingRow, value: object) -> str:
    """Whether an ATM vol, scaled, is of a vol's size."""
    if not judge_number(value):
        return "no data"
    scaled = float(value) * row.scale  # type: ignore[arg-type]
    low, high = ATM_RANGE
    if low <= scaled <= high:
        return OK
    return f"ATM outside {low:.1%} to {high:.0%} once scaled; is the scale right?"


def check_vols(
    mapping: Mapping, transport: Transport, today: datetime.date
) -> list[tuple[str, str, str, str]]:
    """Each FX vol strip with each ATM row's size check, and its dates: one
    `(template, key, status, dates)` per ATM row, `dates` filled on the row the
    expiry was compared on."""
    out: list[tuple[str, str, str, str]] = []
    for template, rows in vol_strips(mapping).items():
        atm = [r for r in rows if (r.locator or "").endswith(":ATM")]
        if not atm:
            continue
        values: dict[str, object] = {}
        for field in {r.field for r in atm}:
            group = [r.security for r in atm if r.field == field]
            values.update(
                {
                    r.security: r.value
                    for r in transport.reference(group, [field])
                    if r.field == field
                }
            )
        dated = next((r for r in atm if (r.locator or "").startswith(f"{VOL_DATED_TENOR}:")), None)
        dates_note = vol_dates_note(template, dated, transport, today) if dated else ""
        for row in atm:
            note = dates_note if row is dated else ""
            out.append((template, row.key, judge_atm(row, values.get(row.security)), note))
    return out


def vol_dates_note(
    template: str, row: MappingRow, transport: Transport, today: datetime.date
) -> str:
    """Whether Bloomberg's expiry for `row`'s security is the template's for
    its tenor, or that no field reported one."""
    tenor = (row.locator or "").split(":")[0]
    expiry, _ = hlx.templates.get(template).vol_dates(today, tenor)
    answer = {
        r.field: r.value for r in transport.reference([row.security], list(VOL_EXPIRY_FIELDS))
    }
    for field in VOL_EXPIRY_FIELDS:
        reported = as_date(answer.get(field))
        if isinstance(reported, datetime.date):
            if reported == expiry:
                return f"{tenor} expiry agrees ({field})"
            return f"{tenor} expiry differs: Bloomberg {reported}, template {expiry} ({field})"
    return "dates not checked: no field reported an expiry"


class _Ask:
    """What helixio asks a security source: identifiers, and no quotes."""

    def __init__(self, ids: list[str]) -> None:
        self.ids = ids
        self.quotes_as_of = None


def check_bonds(mapping: Mapping, transport: Transport, isins: list[str]) -> list[tuple[str, str]]:
    """Each bond with whether, booked from Bloomberg's reference fields, it
    reprices Bloomberg's own yield from Bloomberg's own clean price.

    This is the test that the bond translation tables are right: a wrong day
    count, frequency or calculation type moves the yield.
    """
    source = BloombergSource(mapping, transport=transport)
    specs = source.securities(_Ask(list(isins)))
    fields = ["PX_MID", "YLD_CNV_MID", "SETTLE_DT", "INT_ACC", "PX_DISC_MID", "CALC_TYP"]
    quoted: dict[str, dict[str, object]] = {}
    for row in transport.reference([f"/isin/{i}" for i in isins], fields):
        quoted.setdefault(row.security, {})[row.field] = row.value
    results = []
    for isin in isins:
        spec = specs.get(isin)
        market = quoted.get(f"/isin/{isin}", {})
        price, yield_, settle = (
            market.get("PX_MID"),
            market.get("YLD_CNV_MID"),
            market.get("SETTLE_DT"),
        )
        accrued = market.get("INT_ACC")
        if spec is None:
            status = "not booked: see the log for the reason"
        elif not isinstance(price, float) or not isinstance(yield_, float) or settle is None:
            status = UNPRICED
        else:
            bond = spec.to_bond()
            basis = mapping.discount_quote_basis(market.get("CALC_TYP"))
            discounted = market.get("PX_DISC_MID")
            if basis is not None:
                # Quoted as a discount rate: the price the source answers for
                # it, checked against Bloomberg's own.
                days = (spec.maturity - datetime.date.fromisoformat(str(settle)[:10])).days
                price = 100.0 * (1.0 - price / 100.0 * days / basis)
            status = OK
            ours = bond.yield_(price, settle)
            if basis is not None and (
                not isinstance(discounted, float) or abs(price - discounted) > ACCRUED_TOLERANCE
            ):
                status = "the price of its discount rate differs from Bloomberg's"
            elif abs(ours - yield_ * 0.01) > YIELD_TOLERANCE:
                status = "yield differs from Bloomberg's by more than 0.5bp"
            elif (
                isinstance(accrued, float)
                and abs(bond.accrued(settle) - accrued) > ACCRUED_TOLERANCE
            ):
                status = "accrued interest differs from Bloomberg's"
        results.append((isin, status))
    return results


def check_benchmarks(
    mapping: Mapping, transport: Transport, today: datetime.date
) -> list[tuple[str, str, str]]:
    """Each issuer's benchmark curve, tenor by tenor, as `(issuer, tenor,
    status)`: `ok` where today's member is the security the vendor's generic
    for the tenor (`GTZAR10Y Govt`) answers as, by ISIN; a status naming the
    disagreement otherwise. An issuer whose curve answers no member is one row
    under tenor `-`. No ISIN is written: the report holds no Bloomberg values."""
    from helixio_connect.bloomberg import benchmarks

    isin = mapping.bond_field("isin") or "ID_ISIN"
    results: list[tuple[str, str, str]] = []
    for benchmark in mapping.benchmarks():
        _, held = benchmarks.members(transport, benchmark, today)
        if not held:
            results.append((benchmark.issuer, "-", "the curve answered no member"))
            continue
        if benchmark.generic is None:
            results += [(benchmark.issuer, tenor, "no generic to check against") for tenor in held]
            continue
        generics = {tenor: benchmark.generic.format(tenor=tenor) for tenor in held}
        asked = [*held.values(), *generics.values()]
        isins = {row.security: row.value for row in transport.reference(asked, [isin])}
        for tenor, member in held.items():
            ours, theirs = isins.get(member), isins.get(generics[tenor])
            if theirs is None:
                status = "the generic answered no ISIN"
            elif ours is None:
                status = "the member answered no ISIN"
            else:
                status = OK if ours == theirs else "the member is not the generic's bond"
            results.append((benchmark.issuer, tenor, status))
    return results


def credit_identities(
    mapping: Mapping,
    transport: Transport,
    today: datetime.date,
    only: Sequence[str] | None = None,
) -> list[str]:
    """The credit curves to check: every mapped name, and for each index
    family the series on the run and the one before it, each at the version
    Bloomberg reports where the entry reads one and at version 1 otherwise.

    `only` names the entries to check, each a name's identity or an index
    family, where the whole mapping is more than is wanted: the shipped names
    are some 470 curves, each a few requests of its own."""
    identities = []
    for entry in mapping.credit_entries():
        if only is not None and entry.key not in only:
            continue
        if entry.kind == "credit":
            identities.append(entry.key)
            continue
        latest = hlx.credit.on_the_run(entry.key, today)
        for series in (latest, latest - 1):
            version = 1
            if entry.version_field is not None:
                first = entry.pillars[0][1].replace("{series}", str(series))
                reported = _reference(transport, first, [entry.version_field])
                value = reported.get(entry.version_field)
                if judge_number(value) and float(value).is_integer():  # type: ignore[arg-type]
                    version = int(value)  # type: ignore[call-overload]
            identities.append(f"{entry.key}.{series}v{version}")
    return identities


def _reference(transport: Transport, security: str, fields: list[str]) -> dict[str, object]:
    """One security's reference values, by field."""
    return {r.field: r.value for r in transport.reference([security], fields)}


def standard_contract(
    identity: str,
    today: datetime.date,
    years: int,
    coupon: float,
    upfront: float | None = None,
) -> object:
    """The standard contract of a credit identity, bought on one of notional:
    a name at `coupon`, an index series at its family's coupon."""
    if "/" in identity:
        reference, currency = identity.rsplit("/", 1)
        return hlx.products.credit_default_swap(
            today, reference, currency, f"{years}Y", notional=1.0, coupon=coupon, upfront=upfront
        )
    family, series, version = split_index(identity)
    return hlx.products.index_credit_default_swap(
        family, today, series, f"{years}Y", notional=1.0, version=version, upfront=upfront
    )


def split_index(identity: str) -> tuple[str, int, int]:
    """An index identity as `(family, series, version)`."""
    head, version = identity.rsplit("v", 1)
    family, series = head.rsplit(".", 1)
    return family, int(series), int(version)


def upfront_on(market: object, identity: str, today: datetime.date, coupon: float) -> float:
    """The upfront at which the five-year standard contract is worth nothing on
    `market`: its value is linear in the upfront."""
    bare = standard_contract(identity, today, 5, coupon).npv(market)  # type: ignore[attr-defined]
    paid = standard_contract(identity, today, 5, coupon, 1.0).npv(market)  # type: ignore[attr-defined]
    return float(bare / (bare - paid))


def quoted_to_upfront(
    market: object, identity: str, spread: float, *, coupon: float, recovery: float
) -> float:
    """The upfront helixio converts a five-year quoted spread to."""
    converted = market.quoted_to_upfront(  # type: ignore[attr-defined]
        identity, "5Y", spread, coupon=coupon, recovery=recovery
    )
    return float(converted)


def judge_credit(
    conversion: tuple[float, float] | None,
    own: tuple[float, float],
    maturity: tuple[datetime.date, object] | None,
) -> str:
    """The status of a credit curve from its three checks, each a pair of
    helixio's number and the one it is held to.

    `conversion` is the upfront helixio converts Bloomberg's flat spread to,
    and Bloomberg's own; `None` where Bloomberg reports no pair. `own` is the
    solved curve's five-year upfront and the one its quote converts to.
    `maturity` is helixio's five-year maturity and Bloomberg's, for an index.
    """
    if conversion is None:
        return f"no {FLAT_SPREAD_FIELD} and {UPFRONT_FIELD} pair to compare with"
    if abs(conversion[0] - conversion[1]) > UPFRONT_TOLERANCE:
        return "the upfront of Bloomberg's flat spread differs from Bloomberg's by more than 0.05%"
    if abs(own[0] - own[1]) > OWN_QUOTE_TOLERANCE:
        return "the solved curve does not reprice its own five-year quote"
    if maturity is not None and maturity[0] != maturity[1]:
        return "the five-year maturity differs from Bloomberg's"
    return OK


class _Recording:
    """A source that keeps what it last answered, so the coupon and recovery a
    curve was answered with can be read."""

    def __init__(self, source: BloombergSource) -> None:
        self._source = source
        self.answered: object = None

    def __getattr__(self, name: str) -> object:
        return getattr(self._source, name)

    def fetch(self, demand: object, as_of: datetime.date) -> object:
        self.answered = self._source.fetch(demand, as_of)  # type: ignore[arg-type]
        return self.answered


def check_credit(
    mapping: Mapping,
    transport: Transport,
    today: datetime.date,
    only: Sequence[str] | None = None,
) -> list[tuple[str, CreditEntry, str, str]]:
    """Each credit curve with whether its three five-year checks pass (see the
    module's text), and whether its five-year quote has a print on the
    previous business day. `only` names the entries to check, as
    `credit_identities` takes it.

    The second answers whether the curve can be fetched for a past date. It is
    reported and is not a failure: Bloomberg keeps no history of some fields.
    """
    past = previous_weekday(today)
    results = []
    for identity in credit_identities(mapping, transport, today, only):
        entry = mapping.credit(identity)
        assert entry is not None
        five = dict(entry.pillars).get("5Y")
        if five is None:
            results.append((identity, entry, "no 5Y tenor to compare", "-"))
            continue
        printed = any(
            r.date == past and judge_number(r.value)
            for r in transport.history([five], [entry.field], past, past)
        )
        history = OK if printed else f"no {entry.field} history"
        # A curve missing a tenor is still checked at the five-year one.
        source = _Recording(BloombergSource(mapping, transport=transport, incomplete="warn"))
        try:
            market = hlx.MarketContext(today).with_data_source(source).fetch([("credit", identity)])
        except (hlx.SnapshotError, hlx.CalibrationError) as exc:
            reason = "not answered" if isinstance(exc, hlx.SnapshotError) else "does not solve"
            results.append((identity, entry, f"{reason}: see the log", history))
            continue
        ladder = source.answered.credit.to_dict()  # type: ignore[attr-defined]
        rows = [i for i, c in enumerate(ladder["credit"]) if c == identity]
        quotes = {ladder["tenor"][i]: (ladder["quote"][i], ladder["kind"][i]) for i in rows}
        recovery = float(ladder["recovery"][rows[0]])
        if "5Y" not in quotes:
            results.append((identity, entry, "no 5Y quote today to compare", history))
            continue
        quote, kind = quotes["5Y"]
        # A ladder of par spreads states no coupon: its contract is struck at the quote.
        coupon = float(quote) if kind == "spread" else float(ladder["coupon"][rows[0]])

        convert = functools.partial(
            quoted_to_upfront, market, identity, coupon=coupon, recovery=recovery
        )
        expected = {"spread": 0.0, "upfront": float(quote)}.get(kind)
        own = (
            upfront_on(market, identity, today, coupon),
            convert(float(quote)) if expected is None else expected,
        )
        reported = _reference(transport, five, [FLAT_SPREAD_FIELD, UPFRONT_FIELD, MATURITY_FIELD])
        flat, theirs = reported.get(FLAT_SPREAD_FIELD), reported.get(UPFRONT_FIELD)
        conversion = None
        if judge_number(flat) and judge_number(theirs):
            conversion = (
                convert(float(flat) * FLAT_SPREAD_SCALE),  # type: ignore[arg-type]
                float(theirs) * UPFRONT_SCALE,  # type: ignore[arg-type]
            )
        maturity = None
        if entry.kind == "credit_index":
            family, series, _ = split_index(identity)
            maturity = (
                hlx.credit.series_maturity(family, series, "5Y"),
                as_date(reported.get(MATURITY_FIELD)),
            )
        results.append((identity, entry, judge_credit(conversion, own, maturity), history))
    return results


def check_generics(
    mapping: Mapping, transport: Transport
) -> list[tuple[MappingRow, str, str, str]]:
    """Each generic pillar with its status, what it is now, and a note.

    A meeting generic's status is `ok` where Bloomberg returns its meeting's
    date and the next one; what it is now is the two dates, and the note says
    where either is not a date helixio's seeded schedule holds, compared as the
    strip's kind of date (decisions, or the days they take effect). A futures
    generic's status is `ok` where it names its contract, returns its accrual
    dates and, where the strip reads a convexity field, the named contract
    returns an adjustment; what it is now is the contract.
    """
    out: list[tuple[MappingRow, str, str, str]] = []
    for strip in mapping.generic_strips():
        rows = sorted(mapping.pillars(strip.template), key=lambda r: r.ordinal or 0)
        fields = [strip.start_field, strip.end_field]
        if strip.contract_field is not None:
            fields.append(strip.contract_field)
        read: dict[tuple[str, str], object] = {
            (r.security, r.field): r.value
            for r in transport.reference([row.security for row in rows], fields)
        }
        if not strip.is_futures:
            seeded = _seeded(strip)
            for row in rows:
                start = as_date(read.get((row.security, strip.start_field)))
                end = as_date(read.get((row.security, strip.end_field)))
                missing = [
                    name
                    for name, value in ((strip.start_field, start), (strip.end_field, end))
                    if not isinstance(value, datetime.date)
                ]
                if missing:
                    out.append((row, f"no {' or '.join(missing)}", "-", ""))
                    continue
                assert isinstance(start, datetime.date) and isinstance(end, datetime.date)
                kind = " (effective)" if strip.dates == "effective" else ""
                notes = [
                    f"{strip.bank} seed{kind} has {nearest(seeded, date)}, not {date}"
                    for date in (start, end)
                    if seeded and date not in seeded
                ]
                out.append((row, OK, f"{start} to {end}", "; ".join(notes)))
            continue
        named: dict[str, str] = {}
        for row in rows:
            contract = read.get((row.security, strip.contract_field or ""))
            if isinstance(contract, str) and contract.strip():
                yellow = row.security.split()[-1]
                named[row.security] = (
                    contract.strip() if " " in contract.strip() else f"{contract.strip()} {yellow}"
                )
        adjusted: set[str] = set()
        if strip.convexity_field is not None and named:
            adjusted = {
                r.security
                for r in transport.reference(sorted(set(named.values())), [strip.convexity_field])
                if judge_number(r.value)
            }
        for row in rows:
            dated = all(
                isinstance(as_date(read.get((row.security, name))), datetime.date)
                for name in (strip.start_field, strip.end_field)
            )
            contract_name = named.get(row.security)
            if not dated:
                status = f"no {strip.start_field} or {strip.end_field}"
            elif strip.contract_field is not None and contract_name is None:
                status = f"no {strip.contract_field}"
            elif strip.convexity_field is not None and contract_name not in adjusted:
                status = f"no {strip.convexity_field} on {contract_name}"
            else:
                status = OK
            out.append((row, status, contract_name or "-", ""))
    return out


def nearest(dates: list[datetime.date], date: datetime.date) -> datetime.date:
    """The one of `dates` closest to `date`."""
    return min(dates, key=lambda d: abs((d - date).days))


def as_date(value: object) -> object:
    """A Bloomberg date as a `datetime.date`, or the value where it is none."""
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str):
        try:
            return datetime.date.fromisoformat(value[:10])
        except ValueError:
            return value
    return value


def judge_number(value: object) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float))


def report(
    results: list[tuple[MappingRow, str, str]],
    today: datetime.date,
    past: datetime.date,
    bonds: list[tuple[str, str]] | None = None,
    credit: list[tuple[str, CreditEntry, str, str]] | None = None,
    generics: list[tuple[MappingRow, str, str, str]] | None = None,
    points: list[tuple[MappingRow, str]] | None = None,
    vols: list[tuple[str, str, str, str]] | None = None,
    benchmark_rows: list[tuple[str, str, str]] | None = None,
) -> str:
    failed = [r for r in results if r[1] not in (OK, "-") or r[2] != OK]
    lines = [
        "# Mapping verification",
        "",
        "Written by `scripts/verify_mapping.py`. It records which rows answered and",
        "holds no Bloomberg values.",
        "",
        f"- Run on: {today.isoformat()}",
        f"- Previous business day checked: {past.isoformat()}",
        f"- helixio-connect {version('helixio-connect')}, xbbg {_installed('xbbg')}",
        f"- Rows checked: {len(results)}",
        f"- Rows failing: {len(failed)}",
        "",
        "`today` is the reference request the source makes for today's date: a value",
        "and a last-update date. `history` is the single-date history request it makes",
        "for a past date. An FX forward must also agree with its stated quote form. A",
        "fixing is checked against its last two weeks of history, a price index",
        "against its last quarter.",
        "",
    ]
    if failed:
        lines += [
            "## Failing rows",
            "",
            "| File | Key | Security | Today | History |",
            "|---|---|---|---|---|",
        ]
        lines += [
            f"| {row.source} | {row.key} | {row.security} | {live} | {hist} |"
            for row, live, hist in failed
        ]
        lines.append("")
    lines += [
        "## Every row",
        "",
        "| File | Key | Security | Field | Today | History |",
        "|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {row.source} | {row.key} | {row.security} | {row.field} | {live} | {hist} |"
        for row, live, hist in results
    ]
    if points:
        lines += [
            "",
            "## Forward points",
            "",
            "Each points pillar on the previous business day. `ok` means its divisor is",
            f"ten to the `{FWD_SCALE_FIELD}` Bloomberg reports, and its pair's mapped spot plus",
            "its points over the divisor equals the outright Bloomberg reports for the",
            "same security, to within one tick of the spot.",
            "",
            "| File | Key | Security | Pair | Status |",
            "|---|---|---|---|---|",
        ]
        lines += [
            f"| {row.source} | {row.key} | {row.security} | {row.pair} | {status} |"
            for row, status in points
        ]
    if vols:
        lines += [
            "",
            "## FX vol surfaces",
            "",
            "Each vol strip's ATM rows today. `ok` means the ATM vol, scaled, lies",
            f"between {ATM_RANGE[0]:.1%} and {ATM_RANGE[1]:.0%}. `Dates` compares the expiry",
            f"Bloomberg reports for the {VOL_DATED_TENOR} security with the template's, where",
            "a field reports one.",
            "Whether the butterflies are smile or broker butterflies is not checked here.",
            "",
            "| Template | Key | Status | Dates |",
            "|---|---|---|---|",
        ]
        lines += [f"| {t} | {key} | {status} | {dates} |" for t, key, status, dates in vols]
    if generics is not None:
        lines += [
            "",
            "## Generic pillars",
            "",
            "A generic pillar is the n-th meeting or the n-th contract; what that is now",
            "is read from Bloomberg with its value. `ok` for a meeting generic means it",
            "returned its meeting's date and the next meeting's. `ok` for a futures",
            "generic means it named its contract, returned its accrual dates, and the",
            "contract returned a convexity adjustment. `Now` is the meeting's two",
            "dates, or the contract. `Note` names a meeting date helixio's seeded",
            "schedule does not hold, compared as decisions or, on a strip of effective",
            "dates, as the days decisions take effect; the source follows Bloomberg's date.",
            "",
            "| File | Key | Security | Status | Now | Note |",
            "|---|---|---|---|---|---|",
        ]
        lines += [
            f"| {row.source} | {row.key} | {row.security} | {status} | {now} | {note} |"
            for row, status, now, note in generics
        ]
    if bonds is not None:
        lines += [
            "",
            "## Bonds",
            "",
            "Each bond is booked from Bloomberg's reference fields through the mapping's",
            "translation tables. `ok` means its yield at Bloomberg's clean price and",
            "settlement date equals Bloomberg's yield to within half a basis point, and",
            "its accrued interest agrees.",
            "",
            "| ISIN | Status |",
            "|---|---|",
        ]
        lines += [f"| {isin} | {status} |" for isin, status in bonds]
    if credit is not None:
        lines += [
            "",
            "## Credit curves",
            "",
            "Each curve is checked at five years. `ok` under `Today` means three things.",
            "The upfront helixio converts Bloomberg's flat spread to, at the coupon and",
            "recovery read for the curve, equals the upfront Bloomberg reports beside it",
            "to within 0.05 percent of notional. The curve, fetched and solved as the",
            "source does for today, reprices its own five-year quote. For an index, the",
            "five-year maturity Bloomberg reports is helixio's. An index is checked at",
            "the version Bloomberg reports. `History` says whether the five-year quote",
            "printed on the previous business day, which is whether the curve can be",
            "fetched for a past date; it is not a failure.",
            "",
            "| File | Curve | Quote | Field | Today | History |",
            "|---|---|---|---|---|---|",
        ]
        lines += [
            f"| {entry.source} | {identity} | {entry.quote} | {entry.field} | {status} | {hist} |"
            for identity, entry, status, hist in credit
        ]
    if benchmark_rows is not None:
        lines += [
            "",
            "## Government benchmarks",
            "",
            "Each issuer's benchmark curve is read for today's members. `ok` means the",
            "member at a tenor is the bond the vendor's generic for that tenor answers",
            "as, compared by ISIN.",
            "",
            "| Issuer | Tenor | Status |",
            "|---|---|---|",
        ]
        lines += [f"| {issuer} | {tenor} | {status} |" for issuer, tenor, status in benchmark_rows]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--overlay", action="append", default=[], help="an overlay file to add")
    parser.add_argument(
        "--bond", action="append", default=[], help="an ISIN to check instead of the built-in list"
    )
    parser.add_argument(
        "--credit",
        action="append",
        default=[],
        help="a credit entry to check instead of every one: a name's identity or an index family",
    )
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8194)
    parser.add_argument(
        "--out",
        default=str(Path(__file__).resolve().parents[1] / "docs" / "verification.md"),
        help="where to write the report",
    )
    args = parser.parse_args(argv)

    mapping = Mapping.load(args.overlay or None)
    today = datetime.date.today()
    transport = XbbgTransport(args.host, args.port)
    results, past = check(mapping, transport, today)
    bonds = check_bonds(mapping, transport, args.bond or list(BONDS))
    known = {entry.key for entry in mapping.credit_entries()}
    if unknown := [key for key in args.credit if key not in known]:
        parser.error(f"no credit entry {', '.join(unknown)}")
    credit = check_credit(mapping, transport, today, args.credit or None)
    generics = check_generics(mapping, transport)
    points = check_points(mapping, transport, past)
    vols = check_vols(mapping, transport, today)
    benchmark_rows = check_benchmarks(mapping, transport, today)
    Path(args.out).write_text(
        report(results, today, past, bonds, credit, generics, points, vols, benchmark_rows),
        encoding="utf-8",
        newline="\n",
    )

    failed = [r for r in results if r[1] not in (OK, "-") or r[2] != OK]
    for row, live, hist in failed:
        print(f"FAIL {row.where()}: {row.security} today={live} history={hist}")
    bad_bonds = [(isin, status) for isin, status in bonds if status not in (OK, UNPRICED)]
    for isin, status in bad_bonds:
        print(f"FAIL bond {isin}: {status}")
    bad_credit = [(identity, status) for identity, _, status, _ in credit if status != OK]
    for identity, status in bad_credit:
        print(f"FAIL credit curve {identity}: {status}")
    bad_generics = [(row, status) for row, status, _, _ in generics if status != OK]
    for row, status in bad_generics:
        print(f"FAIL generic {row.where()}: {row.security} {status}")
    bad_points = [(row, status) for row, status in points if status != OK]
    for row, status in bad_points:
        print(f"FAIL points {row.where()}: {row.security} {status}")
    bad_vols = [(key, status) for _, key, status, _ in vols if status != OK]
    for key, status in bad_vols:
        print(f"FAIL vol {key}: {status}")
    bad_benchmarks = [(i, t, status) for i, t, status in benchmark_rows if status != OK]
    for issuer, tenor, status in bad_benchmarks:
        print(f"FAIL benchmark {issuer}-GOVT-{tenor}: {status}")
    for _, key, _, dates in vols:
        if dates:
            print(f"NOTE vol {key}: {dates}")
    for row, _, now, note in generics:
        if note:
            print(f"NOTE generic {row.key} ({now}): {note}")
    print(
        f"{len(generics) - len(bad_generics)} of {len(generics)} generic pillars ok; "
        f"{len(results) - len(failed)} of {len(results)} rows ok; "
        f"{len(points) - len(bad_points)} of {len(points)} points pillars ok; "
        f"{len(vols) - len(bad_vols)} of {len(vols)} vol ATMs ok; "
        f"{len(bonds) - len(bad_bonds)} of {len(bonds)} bonds ok; "
        f"{len(credit) - len(bad_credit)} of {len(credit)} credit curves ok; "
        f"{len(benchmark_rows) - len(bad_benchmarks)} of {len(benchmark_rows)} benchmarks ok; "
        f"report at {args.out}"
    )
    failing = (
        failed
        or bad_bonds
        or bad_credit
        or bad_generics
        or bad_points
        or bad_vols
        or bad_benchmarks
    )
    return 1 if failing else 0


def _installed(package: str) -> str:
    """The installed version of `package`, or that it is not installed: xbbg
    is an optional extra, and the checks run on a substitute transport too."""
    from importlib.metadata import PackageNotFoundError

    try:
        return version(package)
    except PackageNotFoundError:
        return "not installed"


if __name__ == "__main__":
    sys.exit(main())
