"""The fetch itself: a demand answered through a transport, under a mapping.

The source supplies the date and transport in a `Run`. The engine uses the
mapping to resolve requests for both Bloomberg and custom APIs.

The contract it keeps:

- **Absence is a gap.** A pillar, fixing, spot or credit quote the transport
  does not hold for the date is left out. Nothing is filled, carried forward
  or interpolated.
- **A failure is raised.** A `TransportError` from the transport is not
  caught, so helixio reports a source failure and not a gap.
- **Every value is stamped** with the date Bloomberg observed it, never later
  than `as_of`.
- **Only what is mapped is asked.** A key with no mapping row sends no request.

A strip of generic pillars (the n-th meeting, the n-th contract) is resolved
to dated windows and contracts when it is fetched; `generic.py` does that.
"""

from __future__ import annotations

import datetime
import functools
import logging
from dataclasses import dataclass
from dataclasses import field as _field
from typing import TYPE_CHECKING, Any

from ..completeness import Notes, business_days_before
from . import benchmarks, generic
from .bonds import (
    bond_spec,
    call_schedule,
    cash_flow_dates,
    coupon_schedule,
    resolve,
    sink_schedule,
    static_fields,
)
from .mapping import (
    DEFAULT_DATE_FIELD,
    DEFAULT_FIELD,
    CreditEntry,
    Mapping,
    MappingError,
    MappingRow,
    recipe_spec,
)
from .settings import FUTURE_FAMILY, FX_VOL_FAMILY, template_family
from .transport import Row, Transport, ask_history

if TYPE_CHECKING:
    from ..vendors import Vendor

log = logging.getLogger(__name__)

#: Why a demanded key was never asked for.
_UNMAPPED = "has no mapping"

#: A value and the date it was observed.
_Quote = tuple[float, datetime.date]

#: A row's Bloomberg overrides, as sorted `(name, value)` pairs.
_Overrides = tuple[tuple[str, str], ...]

#: What a mark is held under while a fetch is assembled: the row's kind and key.
_Key = tuple[str, str]

#: An equity spot or future price as helixio takes it: key, value, observed.
_Mark = tuple[str, float, datetime.date | str]

#: A bond quote as helixio takes it: identifier, value, measure, observed.
_BondQuote = tuple[str, float, str, datetime.date | str]

#: A credit ladder as helixio takes it: the identity, the observed date, the
#: recovery, the running coupon, and a quote and its kind for each tenor.
_Ladder = tuple[str, datetime.date | str, float, float | None, list[tuple[str, float, str]]]

#: A static of a credit curve to read (its recovery, running coupon or
#: version): the security it is read from, and the field.
_Static = tuple[str, str]

#: A strip as helixio takes it: the template, the observed date, the pillars.
#: A pillar is `(locator, value)`, or `(locator, price, convexity)` for a future
#: answered with its convexity adjustment.
_Strip = tuple[str, datetime.date | str, list[tuple[Any, ...]]]

#: An FX vol surface as helixio takes it: the pair, the observed date, and
#: each quote as its tenor, its name and its value.
_VolQuotes = tuple[str, datetime.date | str, list[tuple[str, str, float]]]


#: The lists of a `helixio.MarketData`, as `Engine.pieces` assembles them.
FAMILIES = (
    "strips",
    "fixings",
    "fx",
    "equity_spots",
    "future_prices",
    "bond_quotes",
    "credit",
    "fx_vols",
)


@dataclass(frozen=True)
class Run:
    """What one fetch is answered with: the day it counts as today, the
    transport, and where what it leaves out or substitutes is noted."""

    today: datetime.date
    transport: Transport
    notes: Notes = _field(default_factory=Notes)


class Engine:
    """Answers helixio's asks through a transport, under one mapping."""

    def __init__(self, mapping: Mapping, vendor: Vendor | None = None) -> None:
        from ..vendors import BLOOMBERG

        self.mapping = mapping
        self.vendor = BLOOMBERG if vendor is None else vendor

    def static_fields(self) -> set[str]:
        """The reference fields that describe a security and carry no date:
        the mapping's bond and equity reference mnemonics, a callable bond's
        call schedule, and never a field a price is read from."""
        named = {str(v) for v in self.mapping.table("bond_fields").values()}
        named |= {str(v) for v in self.mapping.table("equity_reference").values()}
        named.add(str(self.mapping.rule("bond_call_schedule_field", "CALL_SCHEDULE")))
        return named - {DEFAULT_FIELD, DEFAULT_DATE_FIELD, self._bond_price_field()}

    def marked_securities(self) -> set[str]:
        """The securities the mapping reads marks from: every pillar, spot,
        fixing and price row. What one of them reports is never a static."""
        return {row.security for row in self.mapping.rows()}

    def recipes(self) -> list[Any]:
        """The curve recipes the mapping configures, as helixio `RecipeSpec`s.

        Each names only templates that have mapping rows, so helixio demands
        only strips the source can answer. Every configured recipe is
        returned, not only those asked about: a key built from other keys
        (USD under EUR collateral is built from EUR, USD and EUR under USD)
        needs their recipes too, and the ask names only the first. A key the
        mapping does not configure gets no recipe and is left to helixio's own.
        """
        return [recipe_spec(recipe) for recipe in self.mapping.answerable_recipes()]

    def securities(self, ask: Any, run: Run) -> Any:
        """Bond reference data for `ask.ids`, as helixio `BondSpec` values.

        Each identifier is tried as an ISIN, then a FIGI, then a ticker, and
        answered under the identifier as asked. A bond the mapping cannot state
        exactly (floating-rate, inflation-linked, sinkable, callable, or with a
        day count, frequency or calculation type that has no translation) is
        left out and the reason logged, so helixio reports it as unanswered.

        Where the ask wants quotes, clean prices come back with the statics in
        a `SecurityAnswer`: from the same request for today, from one history
        request for a past date.
        """
        import helixio as hlx

        specs, quotes = self._bonds(ask, run)
        if ask.quotes_as_of is None:
            return specs
        return hlx.SecurityAnswer(
            specs, [(key, day, value, measure) for key, value, measure, day in quotes or []]
        )

    def benchmark_members(
        self, issuer: str, as_of: datetime.date, run: Run
    ) -> tuple[datetime.date, dict[str, str]]:
        """The issuer's benchmark curve members on the day read for `as_of`:
        that day, and each tenor with the security filling it. An issuer with
        no `[benchmarks]` table raises `MappingError`."""
        benchmark = self.mapping.benchmark(issuer)
        if benchmark is None:
            held = ", ".join(b.issuer for b in self.mapping.benchmarks()) or "none"
            raise MappingError(
                f"no [benchmarks.{issuer}] table in the mapping; the issuers with one are {held}"
            )
        return benchmarks.members(run.transport, benchmark, as_of)

    def pieces(self, demand: Any, as_of: datetime.date, run: Run) -> dict[str, list[Any]]:
        """The lists of a `helixio.MarketData` answering `demand`, by name."""
        notes = run.notes
        templates = sorted(set(demand.strips["template"]))
        # A strip of generic pillars is resolved apart: which meeting or
        # contract each one is must be read with its value.
        generics = [t for t in templates if self.mapping.generic(t) is not None]
        pillars = {t: self.mapping.pillars(t) for t in templates if self.mapping.generic(t) is None}
        for template, rows in pillars.items():
            if not rows:
                log.info("no mapping rows for %s; it is not asked", template)
                notes.omit("strip", template, None, _UNMAPPED)

        spots: dict[str, MappingRow] = {}
        for pair in demand.fx:
            row = self.mapping.fx(pair)
            if row is None:
                log.info("no mapping row for %s; it is not asked", pair)
                notes.omit("fx", pair, None, _UNMAPPED)
            else:
                spots[pair] = row
        # A points quote needs its pair's spot, whether or not the demand names it.
        hidden: dict[str, MappingRow] = {}
        for rows in pillars.values():
            for row in rows:
                if row.quote == "points" and row.pair is not None and row.pair not in spots:
                    spot_row = self.mapping.fx(row.pair)
                    if spot_row is not None:
                        hidden[row.pair] = spot_row

        equities: list[MappingRow] = []
        for name in demand.equity_spots:
            if self.vendor.equity_default_rule:
                equities.append(self.mapping.equity(name))
                continue
            equity_row = self.mapping.equity_row(name)
            if equity_row is None:
                log.info("no mapping row for the equity %s; it is not asked", name)
                notes.omit("equity_spot", name, None, _UNMAPPED)
            else:
                equities.append(equity_row)
        futures = []
        for contract in demand.future_prices:
            future_row = self.mapping.future(contract)
            if future_row is None:
                log.info("no mapping row for the family of %s; it is not asked", contract)
                notes.omit("future_price", contract, None, _UNMAPPED)
            else:
                futures.append(future_row)

        curves: dict[str, CreditEntry] = {}
        for identity in demand.credit:
            entry = self.mapping.credit(identity)
            if entry is None:
                log.info("no mapping entry for the credit curve %s; it is not asked", identity)
                notes.omit("credit", identity, None, _UNMAPPED)
            else:
                curves[identity] = entry

        surfaces: dict[str, list[MappingRow]] = {}
        for pair in getattr(demand, "fx_vols", ()):
            strip = self.mapping.vol_strip(pair)
            if strip is None:
                log.info("no FX vol strip for %s; it is not asked", pair)
                notes.omit("fx_vol", pair, None, _UNMAPPED)
            else:
                surfaces[pair] = strip[1]

        marks = [row for rows in pillars.values() for row in rows]
        marks += list(spots.values()) + list(hidden.values()) + equities + futures
        marks += [row for entry in curves.values() for row in _credit_rows(entry)]
        marks += [row for rows in surfaces.values() for row in rows]
        # A curve's recovery, coupon and version are read from its shortest
        # tenor's security.
        wanted = {
            (entry.pillars[0][1], field)
            for entry in curves.values()
            for field in _static_fields(entry)
        }
        # A fixed futures pillar's convexity adjustment is read, like a static,
        # from its own security: Bloomberg reports one for today only.
        future_strips = {t for t in pillars if template_family(t, t) == FUTURE_FAMILY}
        wanted |= {
            (row.security, row.convexity_field)
            for t in future_strips
            for row in pillars[t]
            if row.convexity_field is not None
        }
        quotes, statics = self._marks(marks, as_of, wanted, run)

        spot_values = {
            pair: row.convert(quotes[("fx", row.key)][0])
            for pair, row in {**hidden, **spots}.items()
            if ("fx", row.key) in quotes
        }

        strips: list[_Strip] = []
        for template, rows in pillars.items():
            entries: list[tuple[Any, ...]] = []
            observed: list[datetime.date] = []
            flat: list[str] = []
            for row in rows:
                quote = quotes.get(("strip", row.key))
                if quote is None:
                    continue
                spot = None
                if row.quote == "points":
                    spot = spot_values.get(row.pair or "")
                    if spot is None:
                        log.warning(
                            "no %s spot to turn the points of %s into an outright; %s is left out",
                            row.pair,
                            row.security,
                            row.key,
                        )
                        notes.omit(
                            "strip", row.key, row.security, f"has no {row.pair} spot for its points"
                        )
                        continue
                assert row.locator is not None
                value = row.convert(quote[0], spot)
                if template in future_strips:
                    convexity = _convexity(row, value, statics, as_of, notes)
                    if convexity is None:
                        flat.append(row.locator)
                        notes.substitute(
                            "strip", row.key, row.security, "uses a convexity adjustment of zero"
                        )
                        entries.append((row.locator, value))
                    else:
                        entries.append((row.locator, value, convexity))
                else:
                    entries.append((row.locator, value))
                observed.append(quote[1])
            if flat and self.mapping.first_warning("flat convexity", template):
                log.warning(
                    "%s pillars %s carry no convexity adjustment: the strip states no "
                    "convexity_field or convexity_model that gives one, and helixio takes it "
                    "as zero",
                    template,
                    ", ".join(flat),
                )
            notes.answered(len(entries), len(rows))
            if entries:
                strips.append((template, max(observed), entries))
        strips.extend(
            generic.resolve(run.transport, self.mapping, generics, as_of, run.today, notes)
        )

        fx: list[tuple[str, float, datetime.date | str]] = [
            (pair, spot_values[pair], quotes[("fx", row.key)][1])
            for pair, row in spots.items()
            if ("fx", row.key) in quotes
        ]
        equity_spots: list[_Mark] = [
            (row.key, row.convert(quotes[("equity", row.key)][0]), quotes[("equity", row.key)][1])
            for row in equities
            if ("equity", row.key) in quotes
        ]
        future_prices: list[_Mark] = [
            (row.key, row.convert(quotes[("future", row.key)][0]), quotes[("future", row.key)][1])
            for row in futures
            if ("future", row.key) in quotes
        ]
        credit: list[_Ladder] = []
        for identity, entry in curves.items():
            ladder: list[tuple[str, float, str]] = []
            seen: list[datetime.date] = []
            for tenor, _ in entry.pillars:
                quote = quotes.get(("credit", f"{identity}:{tenor}"))
                if quote is not None:
                    ladder.append((tenor, entry.convert(quote[0]), entry.helixio_kind))
                    seen.append(quote[1])
            if not ladder:
                log.warning("no tenor of %s has a value; the credit curve is left out", identity)
                continue
            security = entry.pillars[0][1]
            recovery = _number(statics.get((security, entry.recovery_field)))
            if recovery is None or not 0.0 <= recovery < 1.0:
                log.warning(
                    "security %s returned no %s that is a recovery; "
                    "the credit curve %s is left out",
                    security,
                    entry.recovery_field,
                    identity,
                )
                notes.omit(
                    "credit",
                    identity,
                    security,
                    f"returned no {entry.recovery_field} that is a recovery",
                )
                continue
            if entry.version_field is not None and not _is_current_version(
                entry, security, statics.get((security, entry.version_field)), notes
            ):
                continue
            notes.answered(len(ladder), len(entry.pillars))
            coupon = _coupon(entry, security, statics, notes)
            credit.append((identity, max(seen), recovery, coupon, ladder))
        fx_vols: list[_VolQuotes] = []
        for pair, rows in surfaces.items():
            vol_entries: list[tuple[str, str, float]] = []
            vol_seen: list[datetime.date] = []
            for row in rows:
                quote = quotes.get(("strip", row.key))
                if quote is None:
                    continue
                assert row.locator is not None
                tenor, name = row.locator.split(":")
                vol_entries.append((tenor, name, row.convert(quote[0])))
                vol_seen.append(quote[1])
            notes.answered(len(vol_entries), len(rows))
            if vol_entries:
                fx_vols.append((pair, max(vol_seen), vol_entries))
            else:
                log.warning("no quote of the %s vol surface has a value; it is left out", pair)
        fixings = self._fixings(demand.fixings, run)
        bond_quotes = self._bond_quotes(list(demand.bond_quotes), as_of, run)
        priced = {quote[0] for quote in bond_quotes}
        for identifier in demand.bond_quotes:
            if identifier not in priced:
                notes.omit("bond_quote", identifier, None, f"has no usable price for {as_of}")
        return {
            "strips": strips,
            "fixings": fixings,
            "fx": fx,
            "equity_spots": equity_spots,
            "future_prices": future_prices,
            "bond_quotes": bond_quotes,
            "credit": credit,
            "fx_vols": fx_vols,
        }

    def _bonds(self, ask: Any, run: Run) -> tuple[dict[str, Any], list[_BondQuote] | None]:
        """The specification of each bond of `ask` the mapping can state, and
        their quotes where the ask wants them."""
        ids = list(ask.ids)
        wanted = ask.quotes_as_of
        live = wanted is not None and wanted >= run.today
        price_field, source = self._bond_price_field(), self.mapping.rule("bond_pricing_source")
        fields = static_fields(self.mapping)
        if live and source is None:
            fields = [*fields, price_field, DEFAULT_DATE_FIELD]
        # A benchmark name (`ZAR-GOVT-10Y`) is asked as the security its curve
        # holds at that tenor on the market's date, and answered under the name.
        named = benchmarks.resolve_names(
            run.transport,
            self.mapping,
            [i for i in ids if benchmarks.is_benchmark(i)],
            benchmarks.names_date(ask) or run.today,
        )
        asked_as = {i: named.get(i, i) for i in ids if not benchmarks.is_benchmark(i) or i in named}
        unique = list(dict.fromkeys(asked_as.values()))
        answered = resolve(run.transport, self.mapping, unique, fields)
        found = {i: answered[a] for i, a in asked_as.items() if a in answered}

        specs: dict[str, Any] = {}
        for identifier in ids:
            if identifier not in found:
                continue
            security, data = found[identifier]
            spec, reason = bond_spec(
                self.mapping,
                data,
                call_schedule(run.transport, self.mapping, security),
                cash_flow_dates(run.transport, self.mapping, security),
                coupon_schedule(run.transport, self.mapping, security),
                sink_schedule(run.transport, self.mapping, security),
            )
            if spec is None:
                log.warning("bond %s (%s) %s; it is left out", identifier, security, reason)
            else:
                specs[identifier] = spec
        if wanted is None:
            return specs, None

        held = {i: found[i] for i in specs}
        quotes: list[_BondQuote]
        if live and source is None:
            quotes = []
            for identifier, (security, data) in held.items():
                value, observed = (
                    _number(data.get(price_field)),
                    _as_date(data.get(DEFAULT_DATE_FIELD)),
                )
                if value is None or observed is None or observed > wanted:
                    log.warning(
                        "security %s returned no %s dated on or before %s; "
                        "the quote of %s is left out",
                        security,
                        price_field,
                        wanted,
                        identifier,
                    )
                else:
                    quotes.append((identifier, value, "clean", observed))
                    run.notes.observed("bond_quote", identifier, security, observed, run.today)
        else:
            quotes = self._priced(
                {i: self._priced_security(s, d) for i, (s, d) in held.items()}, wanted, run
            )
        return specs, self._as_clean(quotes, {i: d for i, (_, d) in held.items()})

    def _bond_quotes(self, ids: list[str], as_of: datetime.date, run: Run) -> list[_BondQuote]:
        """The clean price of each demanded bond, by the identifier demanded."""
        if not ids:
            return []
        price_field, source = self._bond_price_field(), self.mapping.rule("bond_pricing_source")
        terms = self._quote_terms()
        if as_of >= run.today and source is None:
            found = resolve(
                run.transport, self.mapping, ids, [*terms, price_field, DEFAULT_DATE_FIELD]
            )
            quotes: list[_BondQuote] = []
            for identifier in ids:
                if identifier not in found:
                    continue
                security, data = found[identifier]
                value, observed = (
                    _number(data.get(price_field)),
                    _as_date(data.get(DEFAULT_DATE_FIELD)),
                )
                if value is None or observed is None or observed > as_of:
                    log.warning(
                        "security %s returned no %s dated on or before %s; "
                        "the bond quote %s is left out",
                        security,
                        price_field,
                        as_of,
                        identifier,
                    )
                else:
                    quotes.append((identifier, value, "clean", observed))
                    run.notes.observed("bond_quote", identifier, security, observed, run.today)
            return self._as_clean(quotes, {i: d for i, (_, d) in found.items()})
        found = resolve(run.transport, self.mapping, ids, terms)
        return self._as_clean(
            self._priced(
                {i: self._priced_security(s, d) for i, (s, d) in found.items()}, as_of, run
            ),
            {i: d for i, (_, d) in found.items()},
        )

    def _priced(
        self, securities: dict[str, str], as_of: datetime.date, run: Run
    ) -> list[_BondQuote]:
        """One request for the clean price of each security on `as_of`."""
        if not securities:
            return []
        price_field = self._bond_price_field()
        names = list(dict.fromkeys(securities.values()))
        values: dict[str, _Quote] = {}
        if as_of >= run.today:
            answer = run.transport.reference(names, [price_field, DEFAULT_DATE_FIELD])
            prices = {r.security: _number(r.value) for r in answer if r.field == price_field}
            dates = {r.security: _as_date(r.value) for r in answer if r.field == DEFAULT_DATE_FIELD}
            for name in names:
                value, observed = prices.get(name), dates.get(name)
                if value is not None and observed is not None and observed <= as_of:
                    values[name] = (value, observed)
        else:
            for r in run.transport.history(names, [price_field], as_of, as_of):
                value = _number(r.value)
                if r.date == as_of and value is not None:
                    values[r.security] = (value, as_of)
        quotes: list[_BondQuote] = []
        for identifier, name in securities.items():
            if name in values:
                quotes.append((identifier, values[name][0], "clean", values[name][1]))
                if as_of >= run.today:
                    run.notes.observed("bond_quote", identifier, name, values[name][1], run.today)
            else:
                log.warning(
                    "security %s has no %s on %s; the bond quote %s is left out",
                    name,
                    price_field,
                    as_of,
                    identifier,
                )
        return quotes

    def _priced_security(self, security: str, data: dict[str, Any]) -> str:
        """The security a bond's price is asked under: itself, or its ISIN at
        the mapping's pricing source where one is set."""
        source = self.mapping.rule("bond_pricing_source")
        if source is None:
            return security
        isin = data.get(self.mapping.bond_field("isin") or "ID_ISIN")
        return f"/isin/{isin}@{source}" if isinstance(isin, str) else security

    def _quote_terms(self) -> list[str]:
        """The reference fields a discount-rate quote is turned into a price
        with: the bond's terms, to settle and mature it as it is booked."""
        if not self.mapping.table("discount_quoted_calc_type"):
            return []
        return static_fields(self.mapping)

    def _as_clean(
        self, quotes: list[_BondQuote], data: dict[str, dict[str, Any]]
    ) -> list[_BondQuote]:
        """Each quote as a clean price per 100. A bond whose calculation type
        the mapping lists under `[discount_quoted_calc_type]` is quoted as a
        discount rate `d` in percent, which is the clean price
        `100 * (1 - d/100 * days/basis)`, with `days` from the quote's
        settlement, as the booked bond settles a trade on the quote's date,
        to maturity."""
        if not self.mapping.table("discount_quoted_calc_type"):
            return quotes

        def field(fields: dict[str, Any], name: str) -> Any:
            mnemonic = self.mapping.bond_field(name)
            return None if mnemonic is None else fields.get(mnemonic)

        out: list[_BondQuote] = []
        for identifier, value, measure, observed in quotes:
            fields = data.get(identifier, {})
            basis = self.mapping.discount_quote_basis(field(fields, "calc_type"))
            if basis is None:
                out.append((identifier, value, measure, observed))
                continue
            spec, reason = bond_spec(self.mapping, fields)
            quoted = _as_date(observed)
            if spec is None or quoted is None:
                log.warning(
                    "bond quote %s is a discount rate on a bond that %s; it is left out",
                    identifier,
                    reason or "has no quote date",
                )
                continue
            bond = spec.to_bond()
            days = (spec.maturity - bond.settlement_date(quoted)).days
            clean = 100.0 * (1.0 - value / 100.0 * days / basis)
            out.append((identifier, clean, measure, observed))
        return out

    def _bond_price_field(self) -> str:
        return str(self.mapping.rule("bond_quote_field", "PX_LAST"))

    def _marks(
        self,
        rows: list[MappingRow],
        as_of: datetime.date,
        statics: set[_Static] | None,
        run: Run,
    ) -> tuple[dict[_Key, _Quote], dict[_Static, Any]]:
        """Each row's raw value and observed date, by helixio key, and the
        value of each credit static (a recovery, a running coupon, a version)
        asked for in `statics`.

        Today is read from reference data and stamped with each security's own
        last-update date; a static rides in the request that carries its
        security. A past date is read from that date's history alone, and the
        statics from one reference request for all of them: Bloomberg keeps no
        history of a recovery, a coupon or a version, so each is the one
        reported today.
        """
        wanted = statics or set()
        read: dict[_Static, Any] = {}
        if not rows:
            return {}, read
        quotes: dict[_Key, _Quote] = {}
        if as_of >= run.today:
            # Rows that state different overrides never share a request: an
            # override changes what the field returns.
            groups: dict[tuple[str, str, _Overrides], list[MappingRow]] = {}
            for row in rows:
                groups.setdefault((row.field, row.date_field, row.overrides), []).append(row)
            for (field, date_field, overrides), group in groups.items():
                names = _securities(group)
                extra = sorted({f for s, f in wanted if s in names} - {field, date_field})
                if overrides:
                    answer = run.transport.reference(
                        names, [field, date_field, *extra], dict(overrides)
                    )
                else:
                    answer = run.transport.reference(names, [field, date_field, *extra])
                for r in answer:
                    if (r.security, r.field) in wanted:
                        read[(r.security, r.field)] = r.value
                values = {r.security: r.value for r in answer if r.field == field}
                dates = {r.security: _as_date(r.value) for r in answer if r.field == date_field}
                for row in group:
                    value, observed = _number(values.get(row.security)), dates.get(row.security)
                    if value is None:
                        _omitted(run.notes, row, "returned no value")
                    elif observed is None:
                        _omitted(
                            run.notes, row, f"returned no {date_field} to stamp its value with"
                        )
                    elif observed > as_of:
                        _omitted(run.notes, row, f"was last updated on {observed}, after {as_of}")
                    else:
                        quotes[(row.kind, row.key)] = (value, observed)
                        run.notes.observed(_family(row), row.key, row.security, observed, run.today)
        else:
            by_field: dict[tuple[str, _Overrides], list[MappingRow]] = {}
            for row in rows:
                by_field.setdefault((row.field, row.overrides), []).append(row)
            unprinted: list[MappingRow] = []
            for (field, overrides), group in by_field.items():
                answer = ask_history(
                    run.transport, _securities(group), [field], as_of, as_of, overrides
                )
                values = {r.security: r.value for r in answer if r.date == as_of}
                for row in group:
                    value = _number(values.get(row.security))
                    if value is None:
                        unprinted.append(row)
                    else:
                        quotes[(row.kind, row.key)] = (value, as_of)
            carried = self._carried_deposits(unprinted, as_of, run)
            quotes.update(carried)
            for row in unprinted:
                if (row.kind, row.key) not in carried:
                    _omitted(run.notes, row, f"has no print on {as_of}")
            if wanted:
                # One request for every static: a field a security does not
                # carry comes back empty and is not one that was asked of it.
                names = sorted({s for s, _ in wanted})
                fields = sorted({f for _, f in wanted})
                for r in run.transport.reference(names, fields):
                    if (r.security, r.field) in wanted:
                        read[(r.security, r.field)] = r.value
        return quotes, read

    def _carried_deposits(
        self, unprinted: list[MappingRow], as_of: datetime.date, run: Run
    ) -> dict[_Key, _Quote]:
        """The deposit pillars among `unprinted` answered from an earlier print.

        Only where the mapping's `deposit_carry_days` rule is above 0: each
        deposit pillar with no print on the past date `as_of` takes its latest
        print in that many business days before it, stamped with the date it
        was printed on. The deposits are asked in one more history request,
        made only when one is missing. Every other row is left as it is.
        """
        days = int(self.mapping.rule("deposit_carry_days", 0) or 0)
        deposits = [row for row in unprinted if row.kind == "strip" and _is_deposit(row.template)]
        if days <= 0 or not deposits:
            return {}
        start = business_days_before(as_of, days)
        carried: dict[_Key, _Quote] = {}
        groups: dict[tuple[str, _Overrides], list[MappingRow]] = {}
        for row in deposits:
            groups.setdefault((row.field, row.overrides), []).append(row)
        for (field, overrides), group in groups.items():
            answer = ask_history(
                run.transport, _securities(group), [field], start, as_of, overrides
            )
            latest: dict[str, tuple[datetime.date, float]] = {}
            for r in answer:
                value, printed = _number(r.value), _as_date(r.date)
                if value is None or printed is None or not start <= printed < as_of:
                    continue
                if r.security not in latest or printed > latest[r.security][0]:
                    latest[r.security] = (printed, value)
            for row in group:
                found = latest.get(row.security)
                if found is None:
                    continue
                printed, value = found
                log.warning(
                    "security %s has no print on %s; %s carries its print of %s",
                    row.security,
                    as_of,
                    row.key,
                    printed,
                )
                run.notes.substitute(
                    _family(row), row.key, row.security, f"uses its earlier print of {printed}"
                )
                carried[(row.kind, row.key)] = (value, printed)
        return carried

    def _fixings(self, demanded: Any, run: Run) -> list[tuple[str, datetime.date | str, float]]:
        """The demanded prints, each from its own date in the series' history."""
        wanted: dict[str, list[datetime.date]] = {}
        for series, date in zip(demanded["series"], demanded["date"], strict=True):
            wanted.setdefault(series, []).append(date)
        rows: dict[str, MappingRow] = {}
        for series in wanted:
            row = self.mapping.fixing(series)
            if row is None:
                log.info("no mapping row for the fixing series %s; it is not asked", series)
                for date in wanted[series]:
                    run.notes.omit("fixing", f"{series}@{date}", None, _UNMAPPED)
            else:
                rows[series] = row
        if not rows:
            return []
        by_field: dict[str, list[MappingRow]] = {}
        for row in rows.values():
            by_field.setdefault(row.field, []).append(row)
        monthly = {row.security for series, row in rows.items() if series in _price_indices()}
        prints: dict[tuple[str, datetime.date], float] = {}
        for field, group in by_field.items():
            dates = [d for row in group for d in wanted[row.key]]
            start, end = min(dates), max(dates)
            if any(row.security in monthly for row in group):
                start, end = start.replace(day=1), _month_end(end)
            answer: list[Row] = run.transport.history(_securities(group), [field], start, end)
            for r in answer:
                value = _number(r.value)
                if r.date is not None and value is not None:
                    day = r.date.replace(day=1) if r.security in monthly else r.date
                    prints[(r.security, day)] = value
        out: list[tuple[str, datetime.date | str, float]] = []
        for series, row in rows.items():
            for date in wanted[series]:
                day = date.replace(day=1) if row.security in monthly else date
                raw = prints.get((row.security, day))
                if raw is None:
                    log.warning(
                        "the source has no %s print of %s on %s; the fixing %s is left out",
                        row.field,
                        row.security,
                        date,
                        series,
                    )
                    run.notes.omit(
                        "fixing", f"{series}@{date}", row.security, f"has no print on {date}"
                    )
                else:
                    out.append((series, date, row.convert(raw)))
        return out


DAY = datetime.timedelta(days=1)


def _month_end(date: datetime.date) -> datetime.date:
    """The last day of `date`'s month."""
    first_next = (date.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    return first_next - DAY


_PRICE_INDICES: frozenset[str] | None = None


def _price_indices() -> frozenset[str]:
    """The price indices helixio registers (`US-CPI-U`, `UK-RPI`).

    helixio keys each print by the first of its reference month; Bloomberg
    dates a monthly print within that month, most often its last day. A
    fixing of one of these series is therefore matched by month, not by day.
    """
    global _PRICE_INDICES
    if _PRICE_INDICES is None:
        import helixio as hlx

        _PRICE_INDICES = frozenset(
            c for kind, _, c in hlx.Index.codes() if str(kind).lower() == "price"
        )
    return _PRICE_INDICES


def only_fixings(demand: Any) -> bool:
    """Whether `demand` names nothing that belongs to an as-of date."""
    return not (
        len(demand.strips["template"])
        or len(demand.fx)
        or len(demand.equity_spots)
        or len(demand.future_prices)
        or len(demand.credit)
        or len(demand.bond_quotes)
        or len(getattr(demand, "fx_vols", ()))
    )


def _convexity(
    row: MappingRow,
    price: float,
    statics: dict[_Static, Any],
    as_of: datetime.date,
    notes: Notes,
) -> float | None:
    """A fixed futures pillar's convexity adjustment as a decimal rate: read
    from its field where the security reports one, else from the strip's
    Hull-White model over the contract's accrual period, else `None`."""
    if row.convexity_field is not None:
        raw = _number(statics.get((row.security, row.convexity_field)))
        if raw is not None:
            return raw * row.convexity_scale
    if row.convexity_model is None:
        return None
    assert row.template is not None and row.locator is not None
    period = generic.contract_period(row.template, row.locator)
    if period is None:
        log.warning(
            "%s pillar %s names no contract month to model its convexity over",
            row.template,
            row.locator,
        )
        return None
    modelled = generic.hull_white(row.convexity_model, period[0], period[1], as_of, price)
    log.warning(
        "security %s returned no %s; %s is answered with the Hull-White adjustment from the "
        "strip's convexity_model, %.3fbp",
        row.security,
        row.convexity_field or "convexity adjustment",
        row.key,
        modelled * 1e4,
    )
    notes.substitute("strip", row.key, row.security, "uses a modelled convexity adjustment")
    return modelled


def _static_fields(entry: CreditEntry) -> list[str]:
    """The fields read once for a credit curve: its recovery, and its running
    coupon and version where the entry reads them from Bloomberg."""
    fields = [entry.recovery_field, entry.coupon_field, entry.version_field]
    return [field for field in fields if field is not None]


def _coupon(
    entry: CreditEntry, security: str, statics: dict[_Static, Any], notes: Notes
) -> float | None:
    """The running coupon a ladder is answered with: Bloomberg's where the
    entry reads it, else the entry's own. Where Bloomberg returns none the
    entry's coupon is used, or 100 basis points where it states none, and
    which was used is logged."""
    if entry.coupon_field is None:
        return entry.coupon
    raw = _number(statics.get((security, entry.coupon_field)))
    if raw is not None and raw > 0.0:
        return raw * entry.coupon_scale
    fallback = entry.fallback_coupon()
    log.warning(
        "security %s returned no %s that is a running coupon; the credit curve %s "
        "is answered at %s, %gbp",
        security,
        entry.coupon_field,
        entry.key,
        "its entry's coupon" if entry.coupon is not None else "the default coupon",
        fallback * 1e4,
    )
    notes.substitute("credit", entry.key, security, "uses an assumed running coupon")
    return fallback


def _is_current_version(entry: CreditEntry, security: str, raw: Any, notes: Notes) -> bool:
    """Whether the version an index identity names is the one Bloomberg
    reports for the series; where it is not, or none is reported, the reason
    is logged and the curve is left out."""
    reported = _number(raw)
    if reported is None or not float(reported).is_integer():
        log.warning(
            "security %s returned no %s that is a version; the credit curve %s is left out",
            security,
            entry.version_field,
            entry.key,
        )
        notes.omit(
            "credit", entry.key, security, f"returned no {entry.version_field} that is a version"
        )
        return False
    if int(reported) != entry.version:
        log.warning(
            "the credit curve %s names version %s and the source reports version %d for %s; "
            "the curve is left out",
            entry.key,
            entry.version,
            int(reported),
            security,
        )
        notes.omit("credit", entry.key, security, f"is reported at version {int(reported)}")
        return False
    return True


def _credit_rows(entry: CreditEntry) -> list[MappingRow]:
    """One mark per tenor of a credit ladder, keyed `<identity>:<tenor>`."""
    return [
        MappingRow(
            kind="credit",
            key=f"{entry.key}:{tenor}",
            security=security,
            field=entry.field,
            scale=entry.scale,
            source=entry.source,
            row=0,
            date_field=entry.date_field,
        )
        for tenor, security in entry.pillars
    ]


@functools.cache
def _is_deposit(template: str | None) -> bool:
    """Whether `template` is one of helixio's deposit templates, the family
    `curves/deposits.toml` states its defaults under."""
    import helixio as hlx

    if template is None:
        return False
    try:
        return str(hlx.templates.get(template).family()) == "deposit"
    except ValueError:
        return False


def _securities(rows: list[MappingRow]) -> list[str]:
    return list(dict.fromkeys(row.security for row in rows))


def _family(row: MappingRow) -> str:
    """The family a row's quote is reported under, as `record` names it."""
    if row.template is not None and template_family(row.template, row.template) == FX_VOL_FAMILY:
        return "fx_vol"
    return {"equity": "equity_spot", "future": "future_price"}.get(row.kind, row.kind)


def _omitted(notes: Notes, row: MappingRow, why: str) -> None:
    notes.omit(_family(row), row.key, row.security, why)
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


def _same_transport(a: Transport | None, b: Transport | None) -> bool:
    if a is None or b is None:
        return a is b
    return type(a) is type(b) and getattr(a, "__dict__", None) == getattr(b, "__dict__", None)
