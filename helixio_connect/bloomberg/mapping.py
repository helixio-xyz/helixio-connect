"""The instrument mapping: helixio keys to Bloomberg securities, as data.

A mapping is a stack of TOML files. Each entry names one helixio key and the
Bloomberg security, field and scale that answer it:

- a `[strip."<template>"]` table states a quote strip: the settings its
  pillars share, and under `pillars` one locator and security per pillar,
  or under `generics` one ordinal and security per generic pillar, whose
  locator the source resolves at fetch time,
- a `[fixing]` entry maps a fixing series,
- an `[fx]` entry maps a currency pair,
- a `[credit."<identity>"]` table states a single name's CDS ladder, and a
  `[credit_index."<family>"]` table an index family's, for any series,
- a `[[recipe]]` row states how a collateral key's curves are built from the
  strips this mapping can answer.

Strips, fixings and spots may also be written one row per key (`[[strip]]`,
`[[fixing]]`, `[[fx]]`).

Files are layered: the shipped files first, then the user's overlays in the
order given. Each setting of a key comes from the nearest level that states
it: the pillar, then its template, then the `[defaults]` table of its family,
then the built-in default; within a level, from the latest file. `loading.py`
reads and resolves the files, and `settings.py` declares every setting. No
translation exists outside these files; the only arithmetic applied to a value
is `MappingRow.convert`.

`docs/mapping.md` describes the file format.
"""

from __future__ import annotations

import datetime
import logging
import os
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .settings import (
    DEFAULT_CONVEXITY_SCALE,
    DEFAULT_COUPON_SCALE,
    DEFAULT_DATE_FIELD,
    DEFAULT_FIELD,
    FUTURE_FAMILY,
    SCHEMA,
    MappingError,
)

if TYPE_CHECKING:
    from .loading import Origins

log = logging.getLogger(__name__)

__all__ = [
    "BOND_FIELDS",
    "DEFAULT_CONVEXITY_SCALE",
    "DEFAULT_COUPON_SCALE",
    "DEFAULT_DATE_FIELD",
    "DEFAULT_FIELD",
    "MONTH_CODES",
    "YELLOW_KEYS",
    "CreditEntry",
    "Explained",
    "GenericStrip",
    "Mapping",
    "MappingError",
    "MappingRow",
    "RecipeRow",
    "TableEntry",
    "recipe_spec",
    "shipped_files",
    "split_contract",
    "upcoming_contracts",
]

#: The rules a mapping may state, and the type each takes.
_RULES: dict[str, type] = {
    "equity_yellow_key": str,
    "bond_yellow_keys": list,
    "bond_quote_field": str,
    "bond_pricing_source": str,
    "bond_answer_callables": bool,
    "bond_call_schedule_field": str,
    "bond_cash_flow_field": str,
    "bond_step_schedule_field": str,
    "bond_step_calc_types": list,
    "bond_sink_schedule_field": str,
    # Business days a deposit pillar on a past date may carry its latest
    # earlier print over; 0 (unset) carries nothing.
    "deposit_carry_days": int,
}
#: The bond reference fields the source reads, by the name the code uses.
BOND_FIELDS = (
    "isin",
    "figi",
    "description",
    "currency",
    "coupon",
    "frequency",
    "day_count",
    "accrual_start",
    "issue",
    "first_coupon",
    "previous_coupon",
    "penultimate_coupon",
    "next_call",
    "next_call_price",
    "maturity",
    "settlement_days",
    "calc_type",
    "calc_type_description",
    "redemption",
    "callable",
    "coupon_type",
    "perpetual",
    "floater",
    "inflation_linked",
    "sinkable",
    "amount_issued",
    "reference_index",
    "base_index",
    "switch_date",
    "floating_index",
    "floating_margin",
)
#: Bloomberg's futures month letters, January to December.
MONTH_CODES = "FGHJKMNQUVXZ"
#: Bloomberg's yellow keys: a ticker ending in one is sent as written.
YELLOW_KEYS = (
    "Govt",
    "Corp",
    "Mtge",
    "M-Mkt",
    "Muni",
    "Pfd",
    "Equity",
    "Comdty",
    "Index",
    "Curncy",
)
#: The helixio kind each mapping quote is answered as.
_HELIXIO_KIND = {"spread": "spread", "quoted": "quoted", "upfront": "upfront", "price": "upfront"}
#: The running coupon used where Bloomberg returns none and the entry states
#: none: 100 basis points.
DEFAULT_COUPON = 0.01
#: An index identity as helixio spells it: family, series, version.
_INDEX_IDENTITY = re.compile(r"(?P<family>.+)\.(?P<series>\d+)v(?P<version>\d+)")
#: A CDS tenor: whole months or years.
_CREDIT_TENOR = re.compile(r"([1-9]\d*)([MY])")
#: An FX fixing series as helixio spells it: `FX-USDKRW`.
_FX_SERIES = re.compile(r"FX-[A-Z]{6}")


@dataclass(frozen=True)
class Benchmark:
    """An issuer's benchmark curve: the security whose members are its
    benchmark bonds by tenor, read with one bulk request per date.

    `field` is the bulk field listing the members, `date_override` the
    override naming the date they are read on, and `tenor_column` and
    `ticker_column` the bulk columns holding each member's tenor and its
    security. `calendar` is the issuer's: a date that is no business day on
    it is read on the business day before. `generic`, where stated, spells
    the vendor's generic for a tenor (`GTZAR{tenor} Govt`), which
    verification checks against today's member.
    """

    issuer: str
    curve: str
    field: str = "CURVE_TENOR_RATES"
    date_override: str = "CURVE_DATE"
    tenor_column: str = "Tenor"
    ticker_column: str = "Tenor Ticker"
    calendar: str | None = None
    generic: str | None = None


@dataclass(frozen=True)
class MappingRow:
    """One helixio key and the Bloomberg security that answers it."""

    kind: str
    """`strip`, `fixing`, `fx`, `equity` or `future`."""
    key: str
    """The helixio key: `USD-SOFR-OIS:5Y`, `USD-SOFR`, `EUR/USD`, an equity
    name, or a futures family (`CBOT-ZN`) or contract (`CBOT-ZN-2027-03`)."""
    security: str
    field: str
    scale: float
    source: str
    """The file the row's security came from."""
    row: int
    """The row's position in its section of that file, from 1; 0 for an
    entry written in the grouped form."""
    template: str | None = None
    locator: str | None = None
    date_field: str = DEFAULT_DATE_FIELD
    quote: str | None = None
    """For an FX-swap row: `points` or `outright`."""
    divisor: float | None = None
    """For a points row: what the points are divided by."""
    pair: str | None = None
    """For an FX-swap or NDF row: the pair it is a forward of. A points row
    needs it, for the spot the points are added to; on an outright it is
    optional, and lets verification compare the forward with its spot."""
    ordinal: int | None = None
    """For a generic pillar: which generic it is, from 1. Its key is
    `USD-SOFR-MeetingOIS:#1` and it has no locator: the source resolves one
    at fetch time."""
    overrides: tuple[tuple[str, str], ...] = ()
    """For a strip row: the Bloomberg field overrides sent with the request
    that reads it, as sorted `(name, value)` pairs."""
    convexity_field: str | None = None
    """For a fixed rate-future pillar: the field its convexity adjustment is
    read from, on its own security; `None` where the strip states none."""
    convexity_scale: float = DEFAULT_CONVEXITY_SCALE
    """For a fixed rate-future pillar: what the convexity field's value is
    multiplied by to give a decimal rate."""
    convexity_model: tuple[float, float] | None = None
    """For a fixed rate-future pillar: the Hull-White `(sigma, mean_reversion)`
    its adjustment is computed from where no field gives one."""
    reciprocal: bool = False
    """For an FX-swap row: whether helixio's unit is the reciprocal of the
    pair's quotation. helixio takes an FX-swap outright in collateral units
    per foreign unit; USD/TRY is quoted in TRY per USD, so a `TRY-USD-FXSWAP`
    row is delivered as one over the market outright. Derived from the pair
    and the template, never stated."""

    def convert(self, raw: float, spot: float | None = None) -> float:
        """The helixio value for Bloomberg's `raw` value.

        The value is multiplied by the row's scale. A points row is then
        turned into the far outright in the pair's quotation,
        `spot + points / divisor`, `spot` being the pair's own quote. A
        reciprocal row delivers one over that outright.
        """
        value = raw * self.scale
        if self.quote == "points":
            if spot is None or self.divisor is None:
                raise ValueError(f"{self.key}: a points quote needs its spot and divisor")
            value = spot + value / self.divisor
        return 1.0 / value if self.reciprocal else value

    def where(self) -> str:
        if self.row:
            return f"{self.source}, {self.kind} row {self.row} ({self.key})"
        if self.ordinal is not None:
            return f"{self.source}, strip {self.template}, generic {self.ordinal}"
        if self.template is not None:
            return f"{self.source}, strip {self.template}, pillar {self.locator}"
        return f"{self.source}, {self.kind} {self.key}"


@dataclass(frozen=True)
class GenericStrip:
    """What a strip of generic pillars states for its template: where each
    pillar's dates are read from and, for a futures strip, which contracts it
    takes and where their convexity adjustments come from.

    The pillars themselves are `MappingRow`s with an `ordinal`.
    """

    template: str
    family: str
    """helixio's family of the template: `meeting-date OIS` or `rate future`."""
    start_field: str
    """A meeting's date, or a contract's first accrual date."""
    end_field: str
    """The next meeting's date, or a contract's last accrual date."""
    source: str
    """The file the strip's first generic pillar came from."""
    bank: str | None = None
    """For a meeting strip: the central bank whose rule gives the date a
    decision takes effect, as helixio spells it (`FED`)."""
    dates: str | None = None
    """For a meeting strip: `decision` where its date fields hold the day a
    decision is announced, which the bank's rule moves to the day it takes
    effect; `effective` where they hold that day already. `None` for a
    futures strip."""
    roll_days: int | None = None
    """For a meeting strip: how many business days after a decision its
    generics still refer to that meeting. 0 where the 1st generic moves on the
    day after the decision (the Fed, the BoE); 1 for Bloomberg's ECB generics,
    which move on the second business day after. `None` for a futures strip."""
    contract_field: str | None = None
    """For a futures strip: the field naming the contract a generic is now,
    whose own security the convexity adjustment is read from."""
    count: int | None = None
    """For a futures strip: how many consecutive contracts it answers."""
    follows: str | None = None
    """For a futures strip: the meeting strip it starts after. The first
    contract answered is the first whose accrual starts on or after that
    strip's last answered window ends, where helixio's recipe hands over from
    the meetings; where that strip answers nothing, the first generic."""
    convexity_field: str | None = None
    convexity_scale: float = DEFAULT_CONVEXITY_SCALE
    convexity_model: tuple[float, float] | None = None
    """`(sigma, mean_reversion)`: the Hull-White pair an adjustment is
    computed from where Bloomberg returns none."""

    @property
    def is_futures(self) -> bool:
        return self.family == FUTURE_FAMILY

    def where(self) -> str:
        return f"{self.source}, strip {self.template}"


@dataclass(frozen=True)
class RecipeRow:
    """How one collateral key's curves are built, as the mapping states it."""

    key: str
    currency: str
    discount: tuple[tuple[str, str], ...]
    projection: tuple[tuple[str, str], ...]
    via: str | None
    source: str
    row: int

    def templates(self) -> list[str]:
        """Every template the recipe names."""
        own = [source for _, source in self.projection if source != "telescoping"]
        return [template for _, template in self.discount] + own

    def where(self) -> str:
        return f"{self.source}, recipe row {self.row} ({self.key})"


@dataclass(frozen=True)
class TableEntry:
    """One named entry of a table section, and the file it came from."""

    section: str
    name: str
    value: Any
    source: str

    def where(self) -> str:
        return f"{self.source}, [{self.section}] {self.name}"


@dataclass(frozen=True)
class CreditEntry:
    """One credit curve's ladder: the securities that quote it, tenor by tenor.

    As a file states it, `key` is a single name's full identity
    (`TURKEY/SeniorUnSec/CR14/USD`) or an index family (`CDX.NA.IG`). As
    `Mapping.credit` returns it, `key` is the identity asked for and every
    security is one Bloomberg answers.
    """

    kind: str
    """`credit` for a single name, `credit_index` for an index family."""
    key: str
    quote: str
    """What the field holds: `spread` (a par spread), `quoted` (a quoted, or
    conventional, spread), `upfront` or `price`."""
    field: str
    scale: float
    recovery_field: str
    """The field the recovery the quotes assume is read from, as a fraction."""
    pillars: tuple[tuple[str, str], ...]
    """`(tenor, security)`, shortest tenor first. For an index family as a
    file states it, each security still carries the `{series}` placeholder."""
    source: str
    coupon: float | None = None
    """The running coupon the quotes are against, as a decimal. Where the
    entry also states a `coupon_field`, this is what is used when Bloomberg
    returns none."""
    date_field: str = DEFAULT_DATE_FIELD
    coupon_field: str | None = None
    """The field the running coupon is read from, or `None` to use `coupon`."""
    coupon_scale: float = DEFAULT_COUPON_SCALE
    """What the coupon field's value is multiplied by to give a decimal."""
    version_field: str | None = None
    """For an index family, the field the series' current version is read
    from. `None` means the entry serves version 1 only."""
    version: int | None = None
    """As `Mapping.credit` returns an index: the version the identity asked
    for, which the source answers only where Bloomberg reports the same."""

    @property
    def helixio_kind(self) -> str:
        """The kind the quotes are answered to helixio as: a price is answered
        as the upfront it implies."""
        return _HELIXIO_KIND[self.quote]

    def convert(self, raw: float) -> float:
        """The helixio quote for Bloomberg's `raw` value. A price converts to
        the upfront it implies: par less the price, as a fraction of notional."""
        if self.quote == "price":
            return 1.0 - raw * self.scale
        return raw * self.scale

    def fallback_coupon(self) -> float:
        """The coupon used where Bloomberg returns none: the entry's own, or
        100 basis points where it states none."""
        return DEFAULT_COUPON if self.coupon is None else self.coupon

    def where(self) -> str:
        return f"{self.source}, {self.kind} {self.key}"


@dataclass(frozen=True)
class Explained:
    """One setting of a key as `Mapping.explain` reports it."""

    setting: str
    value: Any
    level: str
    """`pillar`, `row`, `template`, `entry`, `default` or `built-in`."""
    target: str
    """What the level is of: the pillar or row key, the template or entry, or
    the `[defaults]` table. Empty for a built-in value."""
    source: str | None
    """The file that stated it; `None` for a built-in value."""

    def __str__(self) -> str:
        where = self.level if not self.target else f"{self.level} {self.target}"
        stated = "" if self.source is None else f" ({self.source})"
        return f"{self.setting} = {self.value!r}  <- {where}{stated}"


def split_contract(contract: str) -> tuple[str, int | None, int | None]:
    """A helixio contract code as `(family, year, month)`.

    `CBOT-ZN-2027-03` is `("CBOT-ZN", 2027, 3)`. A code of another shape gives
    its year and month as `None`.
    """
    parts = contract.rsplit("-", 2)
    if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
        year, month = int(parts[1]), int(parts[2])
        if 1 <= month <= 12:
            return parts[0], year, month
    return contract, None, None


def upcoming_contracts(family: str, on: datetime.date, count: int = 1) -> list[str]:
    """The next `count` quarterly contracts of `family` after `on`'s month,
    as helixio codes: `CBOT-ZN-2027-03`."""
    year, month = on.year, on.month
    out: list[str] = []
    while len(out) < count:
        month += 1
        if month > 12:
            year, month = year + 1, 1
        if month % 3 == 0:
            out.append(f"{family}-{year}-{month:02d}")
    return out


def _code(value: object) -> str:
    """A Bloomberg numeric code as a table key: `2`, `2.0` and `"2"` are `"2"`."""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)) and float(value).is_integer():
        return str(int(value))
    return str(value).strip()


class Mapping:
    """A loaded, validated mapping."""

    def __init__(
        self,
        rows: Iterable[MappingRow],
        recipes: Iterable[RecipeRow] = (),
        entries: Iterable[TableEntry] = (),
        credit: Iterable[CreditEntry] = (),
        generic: Iterable[GenericStrip] = (),
    ) -> None:
        self._rows: dict[tuple[str, str], MappingRow] = {}
        self._recipes: dict[str, RecipeRow] = {}
        self._entries: dict[tuple[str, str], TableEntry] = {}
        self._credit: dict[tuple[str, str], CreditEntry] = {}
        self._generic: dict[str, GenericStrip] = {g.template: g for g in generic}
        for curve in credit:
            self._credit[(curve.kind, curve.key)] = curve
        for row in rows:
            self._rows[(row.kind, row.key)] = row
        for recipe in recipes:
            self._recipes[recipe.key] = recipe
        for entry in entries:
            self._entries[(entry.section, entry.name)] = entry
        self.documents: tuple[tuple[str, str], ...] = ()
        """The name and text of each document the mapping was loaded from, in
        order; empty for a mapping built from rows."""
        self._origins: Origins = {}

    # --- loading ------------------------------------------------------------

    @classmethod
    def load(
        cls,
        overlay: str | os.PathLike[str] | Sequence[str | os.PathLike[str]] | None = None,
        *,
        shipped: bool = True,
    ) -> Mapping:
        """The shipped mapping with the user's `overlay` file or files on top.

        Every file is validated against the installed helixio. A refused entry
        raises `MappingError` naming the file and the entry.
        """
        from .loading import check_disjoint, parse

        documents = []
        texts: list[tuple[str, str]] = []
        if shipped:
            texts = shipped_files()
            documents = [parse(text, name) for name, text in texts]
            check_disjoint(documents)
        if overlay is not None:
            paths = [overlay] if isinstance(overlay, (str, os.PathLike)) else list(overlay)
            for path in paths:
                # utf-8-sig: Windows editors often save a byte-order mark, which TOML refuses.
                text = Path(path).read_text(encoding="utf-8-sig")
                documents.append(parse(text, str(path)))
                texts.append((str(path), text))
        return cls._layered(documents, texts)

    @classmethod
    def from_toml(cls, text: str, source: str = "<text>") -> Mapping:
        """A mapping from one TOML document, with nothing shipped beneath it."""
        return cls.from_documents([(source, text)])

    @classmethod
    def from_documents(cls, documents: Iterable[tuple[str, str]]) -> Mapping:
        """A mapping from `(name, text)` documents layered in order, as
        `Mapping.documents` lists them, with nothing else beneath."""
        from .loading import parse

        texts = [(str(name), str(text)) for name, text in documents]
        return cls._layered([parse(text, name) for name, text in texts], texts)

    @classmethod
    def _layered(cls, documents: list[Any], texts: list[tuple[str, str]]) -> Mapping:
        # Imported here: the loader builds the row types this module defines.
        from .loading import layer

        rows, recipes, entries, credit, generic, origins = layer(documents)
        mapping = cls(rows, recipes, entries, credit, generic)
        mapping.documents = tuple(texts)
        mapping._origins = origins
        return mapping

    # --- explaining ---------------------------------------------------------

    def explain(self, key: str, kind: str | None = None) -> list[Explained]:
        """Each setting of `key` with its value and where it came from: the
        level that stated it and the file.

        `key` is a pillar (`USD-SOFR-OIS:5Y`), a template whose pillars are
        generic, a fixing series, a currency pair, a futures family, or a
        credit name or index family. `kind` (`strip`, `generic`, `fixing`,
        `fx`, `equity`, `future`, `credit`, `credit_index`) is needed
        only where two kinds hold the same key.

        A key the mapping does not hold raises `MappingError`, as does a
        mapping built from rows in code, which has no files to name.
        """
        if not self._origins:
            raise MappingError(
                "this mapping was built from rows in code, so there is no file to name: "
                "explain works on a mapping loaded from files"
            )
        found = [k for k in self._origins if k[1] == key and (kind is None or k[0] == kind)]
        if not found:
            what = key if kind is None else f"{kind} {key}"
            raise MappingError(f"the mapping holds no {what} to explain")
        if len(found) > 1:
            kinds = ", ".join(sorted(k[0] for k in found))
            raise MappingError(f"{key} is held as {kinds}: name the kind, as in kind=...")
        origin = self._origins[found[0]]
        order = ["security", "replaced", "pillars", "tenors", *SCHEMA]
        return [
            Explained(name, held.value, held.level, held.target, held.source)
            for name in order
            if (held := origin.get(name)) is not None
        ]

    # --- resolving ----------------------------------------------------------

    def pillars(self, template: str) -> list[MappingRow]:
        """Every pillar row of `template`, in file order; empty if unmapped."""
        return [r for r in self._rows.values() if r.kind == "strip" and r.template == template]

    def pillar(self, template: str, locator: str) -> MappingRow | None:
        """The row answering one pillar, or `None`."""
        return self._rows.get(("strip", f"{template}:{locator}"))

    def vol_strip(self, pair: str) -> tuple[str, list[MappingRow]] | None:
        """The FX vol strip answering `pair`'s surface, in either orientation:
        its template and its pillar rows, each located `<tenor>:<quote>`; or
        `None` where the mapping has none."""
        from .settings import FX_VOL_FAMILY, template_family, vol_pair

        base, quote = pair.upper().split("/")
        for template in sorted(self.templates()):
            if vol_pair(template) not in (f"{base}/{quote}", f"{quote}/{base}"):
                continue
            if template_family(template, template) == FX_VOL_FAMILY:
                return template, self.pillars(template)
        return None

    def generic(self, template: str) -> GenericStrip | None:
        """What `template`'s strip states where its pillars are generic, or
        `None` for a strip of fixed pillars or an unmapped template."""
        return self._generic.get(template)

    def generic_strips(self) -> list[GenericStrip]:
        """Every strip of generic pillars in force."""
        return list(self._generic.values())

    def fixing(self, series: str) -> MappingRow | None:
        """The row whose history holds a fixing series, or `None`."""
        return self._rows.get(("fixing", series))

    def fx(self, pair: str) -> MappingRow | None:
        """The row answering a currency pair's spot, or `None`."""
        return self._rows.get(("fx", pair))

    def equity_row(self, name: str) -> MappingRow | None:
        """The `[[equity]]` row stated for the name, or `None` where there is
        none. Unlike `equity`, no default rule applies."""
        return self._rows.get(("equity", name))

    def equity(self, name: str) -> MappingRow:
        """The row answering an equity's spot.

        A `[[equity]]` row for the name where there is one. Otherwise the
        default rule: the name with the equity yellow key appended, so a name
        that is a Bloomberg ticker (`AAPL US`) needs no row.
        """
        row = self._rows.get(("equity", name))
        if row is not None:
            return row
        yellow = str(self.rule("equity_yellow_key", "Equity"))
        return MappingRow(
            kind="equity",
            key=name,
            security=f"{name} {yellow}",
            field=DEFAULT_FIELD,
            scale=1.0,
            source="the default equity rule",
            row=0,
        )

    def future(self, contract: str) -> MappingRow | None:
        """The row answering a listed future's price, or `None` where its
        family has no `[[future]]` row.

        `contract` is helixio's code, `CBOT-ZN-2027-03`. The family row's
        security is a pattern; `{month}` becomes the month letter and `{year}`
        the last digit of the year.
        """
        family, year, month = split_contract(contract)
        row = self._rows.get(("future", family)) if family else None
        if row is None or year is None or month is None:
            return None
        security = row.security.replace("{month}", MONTH_CODES[month - 1])
        security = security.replace("{year2}", f"{year % 100:02d}").replace(
            "{year}", str(year % 10)
        )
        return MappingRow(
            kind="future",
            key=contract,
            security=security,
            field=row.field,
            scale=row.scale,
            source=row.source,
            row=row.row,
            date_field=row.date_field,
        )

    def credit(self, identity: str) -> CreditEntry | None:
        """The ladder answering a credit curve, or `None`.

        `identity` is helixio's: `TURKEY/SeniorUnSec/CR14/USD` for a single
        name, `CDX.NA.IG.45v1` for an index. An index is answered from its
        family's entry, with the series written into each security.

        Bloomberg's security names a series and not a version. An entry that
        states a `version_field` resolves any version, carrying the version
        asked for so the source can answer it only where Bloomberg reports the
        same. An entry that states none serves version 1 only, so a later
        version resolves to nothing.
        """
        entry = self._credit.get(("credit", identity))
        if entry is not None:
            return entry
        index = _INDEX_IDENTITY.fullmatch(identity)
        if index is None:
            return None
        family = self._credit.get(("credit_index", index["family"]))
        if family is None:
            return None
        version = int(index["version"])
        if family.version_field is None and version != 1:
            return None
        series = str(int(index["series"]))
        return replace(
            family,
            key=identity,
            pillars=tuple((t, s.replace("{series}", series)) for t, s in family.pillars),
            version=version,
        )

    def credit_entries(self) -> list[CreditEntry]:
        """Every credit entry in force, as written, each with its file."""
        return list(self._credit.values())

    def rule(self, name: str, default: Any = None) -> Any:
        """A rule the mapping states under `[rules]`, or `default`."""
        entry = self._entries.get(("rules", name))
        return default if entry is None else entry.value

    def table(self, section: str) -> dict[str, Any]:
        """One table section (`bond_fields`, `day_count`, ...) as in force."""
        return {name: e.value for (s, name), e in self._entries.items() if s == section}

    def entries(self) -> list[TableEntry]:
        """Every table entry in force, each with the file it came from."""
        return list(self._entries.values())

    def benchmark(self, issuer: str) -> Benchmark | None:
        """The benchmark curve `[benchmarks.<issuer>]` states, or `None`."""
        entry = self._entries.get(("benchmarks", issuer))
        if entry is None:
            return None
        stated = dict(entry.value)
        return Benchmark(issuer=issuer, **stated)

    def benchmarks(self) -> list[Benchmark]:
        """Every benchmark curve in force, by issuer."""
        return [b for issuer in sorted(self.table("benchmarks")) if (b := self.benchmark(issuer))]

    def bond_field(self, name: str) -> str | None:
        """The Bloomberg mnemonic recorded for a bond reference field."""
        entry = self._entries.get(("bond_fields", name))
        return None if entry is None else str(entry.value)

    def day_count(self, description: object) -> str | None:
        """helixio's day count for Bloomberg's description, or `None`."""
        entry = self._entries.get(("day_count", str(description).strip()))
        return None if entry is None else str(entry.value)

    def frequency(self, per_year: object) -> str | None:
        """helixio's frequency for Bloomberg's coupons-per-year, or `None`."""
        entry = self._entries.get(("frequency", _code(per_year)))
        return None if entry is None else str(entry.value)

    def calc_type(self, code: object) -> int | None:
        """helixio's calculation type for Bloomberg's code, or `None`."""
        entry = self._entries.get(("calc_type", _code(code)))
        return None if entry is None else int(entry.value)

    def fixed_to_floating_calc_type(self, code: object) -> int | None:
        """helixio's calculation type for the fixed period of a bond whose
        Bloomberg calculation type is a fixed-to-floating one, or `None` for a
        code the mapping does not list as fixed-to-floating."""
        entry = self._entries.get(("fixed_to_floating_calc_type", _code(code)))
        return None if entry is None else int(entry.value)

    def calc_type_day_count(self, code: object, description: object) -> str | None:
        """helixio's day count for Bloomberg's description on a bond of
        calculation type `code`, where the mapping states one for that type
        (a SAGB's "ACT/365" is its accrued basis, so its coupons are ICMA), or
        `None` to fall back to the `[day_count]` table."""
        entry = self._entries.get(("calc_type_day_count", _code(code)))
        if entry is None:
            return None
        value = entry.value.get(str(description).strip())
        return None if value is None else str(value)

    def coupon_step_days(self, code: object, per_year: object) -> int | None:
        """The days between coupons of a bond of calculation type `code`
        paying `per_year` coupons, where its coupons step in days rather than
        calendar months (a Turkish bond's 182), or `None`."""
        entry = self._entries.get(("coupon_step_days", _code(code)))
        if entry is None:
            return None
        value = entry.value.get(_code(per_year))
        return None if value is None else int(value)

    def discount_quote_basis(self, code: object) -> int | None:
        """The days in the year a bond of calculation type `code` is quoted
        on as a discount rate (an NGOMOB bill's 365), or `None` for a bond
        quoted as a price."""
        entry = self._entries.get(("discount_quoted_calc_type", _code(code)))
        return None if entry is None else int(entry.value)

    def inflation_index(self, name: object) -> str | None:
        """helixio's price index for Bloomberg's reference index name, or
        `None`."""
        entry = self._entries.get(("inflation_index", str(name).strip()))
        return None if entry is None else str(entry.value)

    def linker_terms(self, code: object) -> tuple[int, str, bool] | None:
        """An inflation-linked calculation type's indexation as `(lag in
        months, interpolation, floored at par)`, or `None`."""
        entry = self._entries.get(("linker_calc_type", _code(code)))
        if entry is None:
            return None
        value = entry.value
        return int(value["lag"]), str(value["interpolation"]), bool(value.get("floor", False))

    def floating_index(self, name: object) -> str | None:
        """helixio's rate-index code for Bloomberg's floating index name, or
        `None`."""
        entry = self._entries.get(("floating_index", str(name).strip()))
        return None if entry is None else str(entry.value)

    def rows(self) -> list[MappingRow]:
        """Every row in force, each with the file it came from."""
        return list(self._rows.values())

    def templates(self) -> set[str]:
        """The templates that have at least one pillar row."""
        return {r.template for r in self._rows.values() if r.template is not None}

    def recipes(self) -> list[RecipeRow]:
        """The recipes the mapping configures, as written."""
        return list(self._recipes.values())

    def recipe(self, key: str) -> RecipeRow | None:
        """The recipe configured for a collateral key, or `None`."""
        return self._recipes.get(key)

    def answerable_recipes(self) -> list[RecipeRow]:
        """Each configured recipe, cut down to the templates that have rows.

        A discount segment or an own-strip projection whose template is
        unmapped is dropped. A recipe left with no discount segment and no
        `via` is dropped whole, so helixio falls back to its own.
        """
        mapped = self.templates()
        out = []
        for recipe in self._recipes.values():
            discount = tuple((role, t) for role, t in recipe.discount if t in mapped)
            projection = tuple(
                (index, s) for index, s in recipe.projection if s == "telescoping" or s in mapped
            )
            served = bool(discount) or recipe.via is not None
            self._warn_trimmed(recipe, mapped, served)
            if not served:
                continue
            out.append(
                RecipeRow(
                    recipe.key,
                    recipe.currency,
                    discount,
                    projection,
                    recipe.via,
                    recipe.source,
                    recipe.row,
                )
            )
        return out

    def _warn_trimmed(self, recipe: RecipeRow, mapped: set[str], served: bool) -> None:
        """Says, once for this mapping, what of `recipe` is not served because
        its template has no rows: each discount segment and projection dropped,
        or the whole recipe, with the file it came from."""
        warned: set[str] = self.__dict__.setdefault("_warned_recipes", set())
        if recipe.key in warned:
            return
        segments = [(role, t) for role, t in recipe.discount if t not in mapped]
        projections = [
            (index, t) for index, t in recipe.projection if t != "telescoping" and t not in mapped
        ]
        if not segments and not projections:
            return
        warned.add(recipe.key)
        if not served:
            missing = ", ".join(f"{name} {t}" for name, t in segments + projections)
            log.warning(
                "recipe %s (%s) is not served: no template of its discount has mapping rows "
                "(%s); helixio's own recipe is used for %s",
                recipe.key,
                recipe.source,
                missing,
                recipe.key,
            )
            return
        for role, template in segments:
            log.warning(
                "recipe %s (%s) is served without its %s discount segment: template %s "
                "has no mapping rows",
                recipe.key,
                recipe.source,
                role,
                template,
            )
        for index, template in projections:
            log.warning(
                "recipe %s (%s) is served without its %s projection: template %s "
                "has no mapping rows",
                recipe.key,
                recipe.source,
                index,
                template,
            )

    def first_warning(self, kind: str, key: str) -> bool:
        """Whether a warning of `kind` about `key` is due: true the first time
        it is asked of this mapping, false after, so a source built on the
        mapping says it once and not on every fetch."""
        warned: set[tuple[str, str]] = self.__dict__.setdefault("_warned", set())
        if (kind, key) in warned:
            return False
        warned.add((kind, key))
        return True

    def __getstate__(self) -> dict[str, Any]:
        state = dict(self.__dict__)
        # A restored mapping warns again: it may be serving another process.
        state.pop("_warned_recipes", None)
        state.pop("_warned", None)
        return state

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, Mapping)
            and self._rows == other._rows
            and self._recipes == other._recipes
            and self._entries == other._entries
            and self._credit == other._credit
            and self._generic == other._generic
        )

    def __repr__(self) -> str:
        kinds = [r.kind for r in self._rows.values()]
        return (
            f"Mapping(strip={kinds.count('strip')}, fixing={kinds.count('fixing')}, "
            f"fx={kinds.count('fx')}, recipe={len(self._recipes)}, credit={len(self._credit)})"
        )


def shipped_files() -> list[tuple[str, str]]:
    """The shipped mapping files, as `(name, text)`, in path order.

    A file's name is its path under the `mappings` folder, with forward
    slashes: `curves/ois.toml`.
    """

    def walk(folder: Any, prefix: str) -> list[tuple[str, str]]:
        found: list[tuple[str, str]] = []
        for entry in sorted(folder.iterdir(), key=lambda e: e.name):
            if entry.is_dir():
                found.extend(walk(entry, f"{prefix}{entry.name}/"))
            elif entry.name.endswith(".toml"):
                found.append((prefix + entry.name, entry.read_text(encoding="utf-8")))
        return found

    return walk(resources.files("helixio_connect.bloomberg") / "mappings", "")


# --- parsing and validation ---------------------------------------------------


def recipe_spec(recipe: RecipeRow) -> Any:
    """The helixio `RecipeSpec` a recipe row states."""
    import helixio as hlx

    return hlx.curves.RecipeSpec(
        recipe.key,
        recipe.currency,
        list(recipe.discount),
        dict(recipe.projection) or None,
        via=recipe.via,
    )


#: The loader's names, still reachable here: they lived in this module before
#: the loader was split out.
_LOADER_NAMES = ("Document", "check_disjoint", "combine", "layer", "parse")


def __getattr__(name: str) -> Any:
    if name in _LOADER_NAMES:
        from . import loading

        return getattr(loading, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
