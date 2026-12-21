"""Reading mapping files and resolving what they state.

Loading is two passes.

`parse` reads one file into a `Document`: what the file states, each value
checked as far as one file can be. Nothing is resolved yet, because a key's
settings may come from several files and several levels.

`layer` folds the documents together and resolves every key by walking its
levels, nearest first:

    a strip pillar     pillar -> template -> [defaults."<family>"] -> built-in
    a generic strip    template -> [defaults."<family>"] -> built-in
    a fixing, spot,    row -> [defaults.<kind>] -> built-in
      equity, future
    a credit entry     entry -> [defaults.credit | credit_index] -> built-in

The first level that states a setting gives its value. A nearer level outranks
a farther one whichever file states it; within one level the file loaded later
wins. A level may name a setting under `unset`: it then has no value there and
takes none from farther away.

Layering is per setting for a strip's pillars and templates, for defaults and
for credit entries. A fixing, spot, equity or future row is replaced whole by a
later row for the same key, as is a credit entry's ladder.

`settings.py` declares the settings; `docs/mapping.md` describes the format.
"""

from __future__ import annotations

import datetime
from collections.abc import Iterable
from collections.abc import Mapping as MappingABC
from dataclasses import dataclass, field
from typing import Any

from .mapping import (
    _CREDIT_TENOR,
    _FX_SERIES,
    _RULES,
    BOND_FIELDS,
    CreditEntry,
    GenericStrip,
    MappingRow,
    RecipeRow,
    TableEntry,
    recipe_spec,
)
from .settings import (
    CREDIT_KINDS,
    DEFAULT_CONVEXITY_SCALE,
    DEFAULT_MEETING_DATES,
    FUTURE_FAMILY,
    FX_SWAP_FAMILY,
    FX_VOL_FAMILY,
    GENERIC_FAMILIES,
    NDF_FAMILY,
    ROW_KINDS,
    SCHEMA,
    UNSET,
    MappingError,
    allowed,
    conventional_pair,
    template_families,
    template_family,
    text,
    vol_locator,
    vol_quote_code,
    vol_quotes,
)

#: Sections holding a list of rows, each one helixio key.
_ROW_SECTIONS = ("strip", *ROW_KINDS)
#: Sections holding one table of named entries.
_TABLE_SECTIONS = (
    "rules",
    "bond_fields",
    "equity_reference",
    "day_count",
    "frequency",
    "calc_type",
    "fixed_to_floating_calc_type",
    "floating_index",
    "calc_type_day_count",
    "coupon_step_days",
    "discount_quoted_calc_type",
    "benchmarks",
    "inflation_index",
    "linker_calc_type",
)
_SECTIONS = (*_ROW_SECTIONS, "recipe", *CREDIT_KINDS, "defaults", *_TABLE_SECTIONS)
#: Sections that may be written grouped (one table) or as rows (a list).
_GROUPED = ("strip", "fixing", "fx")
#: What names a row's key, by kind.
_KEY_NAME = {"fixing": "series", "fx": "pair", "equity": "name", "future": "family"}
#: The kinds a `[defaults]` table may be stated for; a strip's is by family.
_DEFAULT_KINDS = (*ROW_KINDS, *CREDIT_KINDS)
#: Every setting a strip of any family may state, and those a pillar may.
_STRIP_NAMES = tuple(s.name for s in SCHEMA.values() if "strip" in s.kinds)
_PILLAR_NAMES = tuple(name for name in _STRIP_NAMES if "pillar" in SCHEMA[name].levels)
#: The settings only a strip of generic pillars takes.
_GENERIC_NAMES = tuple(
    s.name
    for s in SCHEMA.values()
    if s.families is not None and set(s.families) <= set(GENERIC_FAMILIES)
)
_RECIPE_NAMES = {"key", "currency", "discount", "projection", "via"}
#: The futures settings a strip of fixed pillars takes too: where each
#: contract's convexity adjustment comes from.
_CONVEXITY_NAMES = ("convexity_field", "convexity_scale", "convexity_model")

#: What a level states: each setting's value (or `UNSET`) and the file stating it.
Stated = dict[str, tuple[Any, str]]


@dataclass(frozen=True)
class Resolved:
    """One setting of a key as resolved: its value and where it came from."""

    value: Any
    level: str
    """`pillar`, `row`, `template`, `entry`, `default` or `built-in`."""
    target: str
    """What the level is of: the pillar or row key, the template or entry, or
    the `[defaults]` table. Empty for a built-in value."""
    source: str | None
    """The file that stated it; `None` for a built-in value."""


#: Where every setting of every key came from, by kind and key.
Origins = dict[tuple[str, str], dict[str, Resolved]]


@dataclass
class Pillar:
    """One strip pillar as a file states it, before the layers are combined."""

    template: str
    locator: str
    security: str
    family: str
    settings: dict[str, Any]
    """Only the settings the file states for this pillar itself."""
    source: str
    row: int = 0
    ordinal: int | None = None
    """For a generic pillar, which generic it is; its locator is `#n`."""

    @property
    def key(self) -> str:
        return f"{self.template}:{self.locator}"

    def where(self) -> str:
        if self.row:
            return f"{self.source}, strip row {self.row} ({self.key})"
        if self.ordinal is not None:
            return f"{self.source}, strip {self.template}, generic {self.ordinal}"
        return f"{self.source}, strip {self.template}, pillar {self.locator}"


@dataclass
class TemplateSettings:
    """The settings one file states for every pillar of a template."""

    template: str
    settings: dict[str, Any]
    source: str


@dataclass
class DefaultSettings:
    """The settings one file states as the default of a template family or a
    kind of entry."""

    target: str
    settings: dict[str, Any]
    source: str


@dataclass
class StatedRow:
    """A fixing, spot, equity or future row as a file states it."""

    kind: str
    key: str
    security: str
    settings: dict[str, Any]
    source: str
    row: int
    here: str


@dataclass
class StatedCredit:
    """A credit entry as a file states it: its settings, and whichever parts
    of its ladder the file states."""

    kind: str
    key: str
    settings: dict[str, Any]
    ladder: dict[str, Any]
    """`pillars` for a single name; `security` and `tenors` for an index family."""
    source: str

    @property
    def here(self) -> str:
        return f"{self.source}, {self.kind} {self.key}"


@dataclass
class Document:
    """One mapping file, read and checked against helixio, not yet layered."""

    source: str
    pillars: list[Pillar] = field(default_factory=list)
    templates: list[TemplateSettings] = field(default_factory=list)
    defaults: list[DefaultSettings] = field(default_factory=list)
    rows: list[StatedRow] = field(default_factory=list)
    """Fixing, spot, equity and future rows: they have no template level."""
    recipes: list[RecipeRow] = field(default_factory=list)
    entries: list[TableEntry] = field(default_factory=list)
    credit: list[StatedCredit] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)
    """Templates whose strip this file states whole (`replace = true`): what
    earlier files state for their pillars and templates is dropped before this
    file's statements land."""


# --- one file -----------------------------------------------------------------


def parse(text_: str, source: str) -> Document:
    """One TOML document, validated against helixio.

    What can be judged from the file alone is refused here. What a key
    resolves to may depend on another file, so keys are completed and checked
    by `layer`.
    """
    import tomllib

    try:
        document = tomllib.loads(text_)
    except tomllib.TOMLDecodeError as exc:
        raise MappingError(f"{source}: not valid TOML: {exc}") from exc
    unknown = sorted(set(document) - set(_SECTIONS))
    if unknown:
        raise MappingError(
            f"{source}: unknown section {unknown[0]!r}; the sections are {', '.join(_SECTIONS)}"
        )
    out = Document(source)
    for kind in _ROW_SECTIONS:
        section = document.get(kind, [])
        if isinstance(section, dict) and kind in _GROUPED:
            _grouped(kind, section, source, out)
            continue
        seen: dict[str, int] = {}
        for number, raw in enumerate(_tables(document, kind, source), start=1):
            entry = _strip_row(raw, source, number) if kind == "strip" else None
            row = _row(kind, raw, source, number) if entry is None else None
            key = entry.key if entry is not None else row.key if row is not None else ""
            if key in seen:
                raise MappingError(f"{source}: {kind} rows {seen[key]} and {number} both map {key}")
            seen[key] = number
            if entry is not None:
                out.pillars.append(entry)
            elif row is not None:
                out.rows.append(row)
    keys: dict[str, int] = {}
    for number, raw in enumerate(_tables(document, "recipe", source), start=1):
        recipe = _recipe(raw, source, number)
        if recipe.key in keys:
            raise MappingError(
                f"{source}: recipe rows {keys[recipe.key]} and {number} both configure {recipe.key}"
            )
        keys[recipe.key] = number
        out.recipes.append(recipe)
    for kind in CREDIT_KINDS:
        for key, value in _table(document, kind, source).items():
            out.credit.append(_credit(kind, str(key), value, source))
    for target, value in _table(document, "defaults", source).items():
        out.defaults.append(_defaults(str(target), value, source))
    out.entries = [
        _entry(section, str(name), value, source)
        for section in _TABLE_SECTIONS
        for name, value in _table(document, section, source).items()
    ]
    return out


def check_disjoint(documents: Iterable[Document]) -> None:
    """Refuse a key, a template's setting or a default that two of
    `documents` state.

    The shipped files are checked with this, so which of them is read first
    never decides anything. An overlay is not: it is there to replace.
    """
    seen: dict[tuple[str, ...], str] = {}
    for document in documents:
        claims: list[tuple[tuple[str, ...], str]] = []
        claims += [(("strip", p.key), f"the pillar {p.key}") for p in document.pillars]
        claims += [
            (("template", t.template, name), f"{name} for {t.template}")
            for t in document.templates
            for name in t.settings
        ]
        claims += [
            (("default", d.target, name), f"the default {name} for {d.target}")
            for d in document.defaults
            for name in d.settings
        ]
        claims += [((r.kind, r.key), f"the {r.kind} {r.key}") for r in document.rows]
        claims += [(("recipe", r.key), f"the recipe {r.key}") for r in document.recipes]
        claims += [((e.section, e.name), f"[{e.section}] {e.name}") for e in document.entries]
        claims += [((c.kind, c.key), f"the {c.kind} entry {c.key}") for c in document.credit]
        for key, what in claims:
            if key in seen:
                raise MappingError(
                    f"{document.source}: {what} is also stated in {seen[key]}; "
                    f"a shipped entry lives in one file"
                )
            seen[key] = document.source


# --- every file ---------------------------------------------------------------


def combine(
    documents: Iterable[Document],
) -> tuple[
    list[MappingRow], list[RecipeRow], list[TableEntry], list[CreditEntry], list[GenericStrip]
]:
    """The rows, recipes, table entries, credit entries and generic strips of
    `documents` layered in order. `layer` also says where each value came from."""
    rows, recipes, entries, credit, generic, _ = layer(documents)
    return rows, recipes, entries, credit, generic


def layer(
    documents: Iterable[Document],
) -> tuple[
    list[MappingRow],
    list[RecipeRow],
    list[TableEntry],
    list[CreditEntry],
    list[GenericStrip],
    Origins,
]:
    """Everything `documents` state, layered in order and resolved, with the
    origin of every setting of every key. A key left incomplete is refused here."""
    order: dict[tuple[str, str], None] = {}
    pillars: dict[str, Pillar] = {}
    own: dict[str, Stated] = {}
    templates: dict[str, Stated] = {}
    defaults: dict[str, Stated] = {}
    rows: dict[tuple[str, str], StatedRow] = {}
    stated_credit: dict[tuple[str, str], Stated] = {}
    ladders: dict[tuple[str, str], Stated] = {}
    latest: dict[tuple[str, str], StatedCredit] = {}
    replaced_by: dict[str, str] = {}
    recipes: list[RecipeRow] = []
    entries: list[TableEntry] = []
    for document in documents:
        for default in document.defaults:
            for name, value in default.settings.items():
                defaults.setdefault(default.target, {})[name] = (value, default.source)
        for replaced in document.replaced:
            # The strip is stated whole here: nothing earlier files state for its
            # pillars or its template survives. Its family's default is not the
            # strip's, and stays.
            templates.pop(replaced, None)
            for gone in [k for k, p in pillars.items() if p.template == replaced]:
                del pillars[gone]
                own.pop(gone, None)
                order.pop(("strip", gone), None)
            replaced_by[replaced] = document.source
        for template in document.templates:
            for name, value in template.settings.items():
                templates.setdefault(template.template, {})[name] = (value, template.source)
        for pillar in document.pillars:
            held = own.setdefault(pillar.key, {})
            for name, value in pillar.settings.items():
                held[name] = (value, pillar.source)
            pillars[pillar.key] = pillar
            order.setdefault(("strip", pillar.key))
        for stated_row in document.rows:
            rows[(stated_row.kind, stated_row.key)] = stated_row
            order.setdefault((stated_row.kind, stated_row.key))
        for entry in document.credit:
            held_as = (entry.kind, entry.key)
            for name, value in entry.settings.items():
                stated_credit.setdefault(held_as, {})[name] = (value, entry.source)
            for name, value in entry.ladder.items():
                ladders.setdefault(held_as, {})[name] = (value, entry.source)
            latest[held_as] = entry
        recipes.extend(document.recipes)
        entries.extend(document.entries)

    origins: Origins = {}
    resolved_rows: list[MappingRow] = []
    chain: list[tuple[str, str, Stated]]
    for kind, key in order:
        if kind == "strip":
            pillar = pillars[key]
            chain = [
                ("pillar", key, own[key]),
                ("template", pillar.template, templates.get(pillar.template, {})),
                ("default", _default_name(pillar.family), defaults.get(pillar.family, {})),
            ]
            resolved, origin = _resolve(pillar, chain)
            if pillar.template in replaced_by:
                source = replaced_by[pillar.template]
                origin = {
                    **origin,
                    "replaced": Resolved(source, "template", pillar.template, source),
                }
        else:
            a_row = rows[(kind, key)]
            chain = [
                ("row", key, {n: (v, a_row.source) for n, v in a_row.settings.items()}),
                ("default", _default_name(kind), defaults.get(kind, {})),
            ]
            resolved, origin = _resolve_row(a_row, chain)
        resolved_rows.append(resolved)
        origins[(kind, key)] = origin

    credit: list[CreditEntry] = []
    for (credit_kind, credit_key), entry in latest.items():
        chain = [
            ("entry", credit_key, stated_credit.get((credit_kind, credit_key), {})),
            ("default", _default_name(credit_kind), defaults.get(credit_kind, {})),
        ]
        built, origin = _credit_entry(
            credit_kind, credit_key, chain, ladders.get((credit_kind, credit_key), {}), entry.here
        )
        credit.append(built)
        origins[(credit_kind, credit_key)] = origin

    generic = _generic_strips(pillars, templates, defaults, origins)
    return resolved_rows, recipes, entries, credit, generic, origins


def _default_name(target: str) -> str:
    """A `[defaults]` table as a message and an explanation name it."""
    return f"defaults.{target}" if target in _DEFAULT_KINDS else f'defaults."{target}"'


def _walk(name: str, kind: str, chain: list[tuple[str, str, Stated]]) -> Resolved | None:
    """The value of one setting: the nearest level that states it, else its
    built-in default, else nothing. A level that unsets it stops the walk."""
    for level, target, stated in chain:
        if name in stated:
            value, source = stated[name]
            if value is UNSET:
                break
            return Resolved(value, level, target, source)
    builtin = SCHEMA[name].default(kind)
    return None if builtin is None else Resolved(builtin, "built-in", "", None)


def _settle(
    kind: str, family: str | None, chain: list[tuple[str, str, Stated]], level: str
) -> dict[str, Resolved]:
    """Every setting an entry of `kind` takes at `level` or above, resolved;
    one with no value anywhere is left out."""
    out: dict[str, Resolved] = {}
    for name in allowed(kind, level, family):
        found = _walk(name, kind, chain)
        if found is not None:
            out[name] = found
    return out


def _resolve(
    pillar: Pillar, chain: list[tuple[str, str, Stated]]
) -> tuple[MappingRow, dict[str, Resolved]]:
    """The row a pillar states once every level's settings are applied."""
    got = _settle("strip", pillar.family, chain, "pillar")

    def value(name: str) -> Any:
        return got[name].value if name in got else None

    where = pillar.where()
    levels = f"for the pillar, for {pillar.template} or under [{_default_name(pillar.family)}]"
    scale = value("scale")
    if scale is None:
        raise MappingError(
            f"{where}: no scale; state 0.01 for a percent quote or 1 for none, {levels}"
        )
    quote, divisor, pair = value("quote"), value("divisor"), value("pair")
    if pillar.family == FX_SWAP_FAMILY:
        if quote is None:
            raise MappingError(
                f'{where}: an FX-swap pillar must state quote = "points" or "outright", {levels}'
            )
        if quote == "points":
            origin = got["quote"]
            stated = (
                f' (quote = "points" is stated for {origin.target} in {origin.source})'
                if origin.level != "pillar"
                else ""
            )
            for name, held in (("divisor", divisor), ("pair", pair)):
                if held is None:
                    raise MappingError(
                        f"{where}: a points quote must state its {name}, "
                        f"and no file states one {levels}{stated}"
                    )
        else:
            divisor = None
            got.pop("divisor", None)
    reciprocal = (
        _reciprocal(pillar.template, pair, where) if pillar.family == FX_SWAP_FAMILY else False
    )
    # A fixed futures pillar takes its strip's convexity settings, stated for
    # its template or family; a generic one is answered by its GenericStrip.
    if pillar.family == FUTURE_FAMILY and pillar.ordinal is None:
        for name in _CONVEXITY_NAMES:
            found = _walk(name, "strip", chain[1:])
            if found is not None:
                got[name] = found
    row = MappingRow(
        kind="strip",
        key=pillar.key,
        security=pillar.security,
        field=str(value("field")),
        scale=scale,
        source=pillar.source,
        row=pillar.row,
        template=pillar.template,
        locator=None if pillar.ordinal is not None else pillar.locator,
        date_field=str(value("date_field")),
        quote=quote,
        divisor=divisor,
        pair=pair,
        ordinal=pillar.ordinal,
        overrides=value("overrides") or (),
        convexity_field=value("convexity_field"),
        convexity_scale=value("convexity_scale") or DEFAULT_CONVEXITY_SCALE,
        convexity_model=value("convexity_model"),
        reciprocal=reciprocal,
    )
    origin_of = {"security": Resolved(pillar.security, "pillar", pillar.key, pillar.source), **got}
    return row, origin_of


def _resolve_row(
    stated: StatedRow, chain: list[tuple[str, str, Stated]]
) -> tuple[MappingRow, dict[str, Resolved]]:
    """A fixing, spot, equity or future row once its kind's default is applied."""
    got = _settle(stated.kind, None, chain, "pillar")
    if "scale" not in got:
        raise MappingError(
            f"{stated.here}: no scale; state 0.01 for a percent quote or 1 for none, "
            f"on the row or under [{_default_name(stated.kind)}]"
        )
    row = MappingRow(
        kind=stated.kind,
        key=stated.key,
        security=stated.security,
        field=str(got["field"].value),
        scale=got["scale"].value,
        source=stated.source,
        row=stated.row,
        date_field=str(got["date_field"].value),
        pair=stated.key if stated.kind == "fx" else None,
    )
    origin = {"security": Resolved(stated.security, "row", stated.key, stated.source), **got}
    return row, origin


def _generic_strips(
    pillars: dict[str, Pillar],
    templates: dict[str, Stated],
    defaults: dict[str, Stated],
    origins: Origins,
) -> list[GenericStrip]:
    """The generic strips the layered pillars and settings state.

    Judged here and not in `parse`, because a strip's pillars and its settings
    may come from different files.
    """
    by_template: dict[str, list[Pillar]] = {}
    for pillar in pillars.values():
        by_template.setdefault(pillar.template, []).append(pillar)
    out: list[GenericStrip] = []
    for template, settings in templates.items():
        stated = sorted(
            name
            for name, (held, _) in settings.items()
            if name in _GENERIC_NAMES and name not in _CONVEXITY_NAMES and held is not UNSET
        )
        if stated and not any(p.ordinal is not None for p in by_template.get(template, [])):
            raise MappingError(
                f"{settings[stated[0]][1]}, strip {template}: {stated[0]} is stated and the "
                f"strip has no generic pillars; state them under generics"
            )
    for template, members in by_template.items():
        generic = [p for p in members if p.ordinal is not None]
        if not generic:
            continue
        fixed = [p for p in members if p.ordinal is None]
        first = generic[0]
        if fixed:
            raise MappingError(
                f"{first.source}, strip {template}: the strip states generic pillars and "
                f"{fixed[0].source} states fixed pillars for it; a strip is one or the other"
            )
        chain = [
            ("template", template, templates.get(template, {})),
            ("default", _default_name(first.family), defaults.get(first.family, {})),
        ]
        got = {
            name: found
            for name, found in _settle("strip", first.family, chain, "template").items()
            if name in _GENERIC_NAMES
        }
        here = f"{first.source}, strip {template}"

        def value(name: str, got: dict[str, Resolved] = got) -> Any:
            return got[name].value if name in got else None

        futures = first.family == FUTURE_FAMILY
        dates = (
            "a contract's first and last accrual dates"
            if futures
            else "a meeting's date and the next meeting's"
        )
        for name in ("start_field", "end_field"):
            if value(name) is None:
                raise MappingError(
                    f"{here}: no {name}; a generic strip states the fields holding {dates}"
                )
        if futures and value("count") is None:
            raise MappingError(
                f"{here}: no count; a generic futures strip states how many contracts it takes"
            )
        if not futures and value("bank") is None:
            raise MappingError(
                f"{here}: no bank; a generic meeting strip names the central bank whose "
                f'rule dates its windows, as in bank = "FED"'
            )
        if futures and value("convexity_field") is not None and value("contract_field") is None:
            raise MappingError(
                f"{here}: convexity_field is stated with no contract_field; the adjustment "
                f"is read from the contract a generic names"
            )
        out.append(
            GenericStrip(
                template=template,
                family=first.family,
                start_field=str(value("start_field")),
                end_field=str(value("end_field")),
                source=first.source,
                bank=value("bank"),
                dates=None if futures else (value("dates") or DEFAULT_MEETING_DATES),
                roll_days=None if futures else int(value("roll_days") or 0),
                contract_field=value("contract_field"),
                count=value("count"),
                follows=value("follows"),
                convexity_field=value("convexity_field"),
                convexity_scale=value("convexity_scale") or DEFAULT_CONVEXITY_SCALE,
                convexity_model=value("convexity_model"),
            )
        )
        origins[("generic", template)] = got
    return out


def _credit_entry(
    kind: str,
    key: str,
    chain: list[tuple[str, str, Stated]],
    ladder_stated: Stated,
    here: str,
) -> tuple[CreditEntry, dict[str, Resolved]]:
    """A credit entry once every file's settings and its kind's default are
    applied: the ladder is the one stated last, the settings merge one by one."""
    got = _settle(kind, None, chain, "template")

    def value(name: str) -> Any:
        return got[name].value if name in got else None

    origin: dict[str, Resolved] = {}
    if kind == "credit":
        if "pillars" not in ladder_stated:
            raise MappingError(f"{here}: pillars must be a table of tenor = security")
        ladder, source = ladder_stated["pillars"]
        origin["pillars"] = Resolved(dict(ladder), "entry", key, source)
    else:
        if "security" not in ladder_stated:
            raise MappingError(f"{here}: no security")
        if "tenors" not in ladder_stated:
            raise MappingError(f'{here}: tenors must be a list of tenors, as in ["3Y", "5Y"]')
        pattern, source = ladder_stated["security"]
        tenors, tenors_source = ladder_stated["tenors"]
        ladder = [(tenor, pattern.replace("{tenor}", tenor)) for tenor in tenors]
        origin["security"] = Resolved(pattern, "entry", key, source)
        origin["tenors"] = Resolved(list(tenors), "entry", key, tenors_source)

    quote = value("quote")
    if quote is None:
        raise MappingError(
            f'{here}: quote must be "spread" (a par spread), "quoted" (a quoted spread), '
            f'"upfront" or "price", not {quote!r}'
        )
    if value("scale") is None:
        raise MappingError(
            f"{here}: no scale; state 0.0001 for a spread in basis points "
            f"or 0.01 for an upfront in percent or a price per 100"
        )
    coupon, coupon_field = value("coupon"), value("coupon_field")
    if quote != "spread" and coupon is None and coupon_field is None:
        what = {"quoted": "a quoted-spread", "upfront": "an upfront", "price": "a price"}[quote]
        raise MappingError(
            f"{here}: {what} entry must state the running coupon its quotes are against: "
            f'coupon as a decimal (0.01 for 100bp), coupon_field (as in "SW_SPREAD") to read '
            f"it from Bloomberg, or both"
        )
    if "coupon_scale" in got and got["coupon_scale"].level != "built-in" and coupon_field is None:
        raise MappingError(f"{here}: coupon_scale is stated with no coupon_field to scale")
    if value("recovery_field") is None:
        raise MappingError(f"{here}: no recovery_field")
    entry = CreditEntry(
        kind=kind,
        key=key,
        quote=quote,
        field=str(value("field")),
        scale=value("scale"),
        recovery_field=value("recovery_field"),
        pillars=tuple(ladder),
        source=source,
        coupon=coupon,
        date_field=str(value("date_field")),
        coupon_field=coupon_field,
        coupon_scale=value("coupon_scale"),
        version_field=value("version_field"),
    )
    return entry, {**origin, **got}


# --- what one table states ----------------------------------------------------


def _with_unset(
    stated: dict[str, Any], raw: MappingABC[str, Any], names: Iterable[str], here: str
) -> dict[str, Any]:
    """`stated` with each setting `raw` names under `unset` marked as having
    no value at this level."""
    if "unset" not in raw:
        return stated
    unset = raw["unset"]
    takes = list(names)
    if not isinstance(unset, list) or not all(isinstance(name, str) for name in unset):
        raise MappingError(
            f'{here}: unset must be a list of setting names, as in unset = ["coupon_field"]'
        )
    for name in unset:
        if name not in takes:
            raise MappingError(
                f"{here}: unset names {name!r}, which is not a setting stated here; "
                f"the settings are {', '.join(takes)}"
            )
        if name in raw:
            raise MappingError(f"{here}: {name} is both stated and unset")
        stated[name] = UNSET
    return stated


def _defaults(target: str, raw: Any, source: str) -> DefaultSettings:
    """A `[defaults]` table: the default settings of a kind of entry, or of
    every strip of a template family."""
    here = f"{source}, defaults {target}"
    if not isinstance(raw, dict):
        raise MappingError(f"{here}: must be a table of settings")
    if target in _DEFAULT_KINDS:
        kind, family = target, None
    elif target in template_families():
        kind, family = "strip", target
    else:
        raise MappingError(
            f"{here}: {target!r} is neither a kind of entry nor a helixio template family; "
            f"a default is stated for {', '.join(_DEFAULT_KINDS)}, or for a family: "
            f"{', '.join(template_families())}"
        )
    names = allowed(kind, "default", family)
    out: dict[str, Any] = {}
    for name, value in raw.items():
        if name == "unset":
            continue
        if name not in names:
            setting = SCHEMA.get(name)
            if (
                setting is not None
                and kind == "strip"
                and setting.families
                and "strip" in setting.kinds
            ):
                raise MappingError(
                    f"{here}: {name} belongs to strips of the {' and '.join(setting.families)} "
                    f"families; a {target} strip does not take it"
                )
            raise MappingError(
                f"{here}: unknown entry {name!r}; a default for {target} takes {', '.join(names)}"
            )
        out[name] = SCHEMA[name].check(value, name, here, kind)
    if out.get("quote") == "outright" and "divisor" in out:
        raise MappingError(f"{here}: an outright row takes no divisor")
    return DefaultSettings(target, _with_unset(out, raw, names, here), source)


def _credit(kind: str, key: str, raw: Any, source: str) -> StatedCredit:
    """One credit table: a single name's ladder, or an index family's pattern,
    as this file states it. What it leaves out may come from another file."""
    import helixio as hlx

    here = f"{source}, {kind} {key}"
    if not isinstance(raw, dict):
        raise MappingError(f"{here}: must be a table of settings and tenors")
    own = ("pillars",) if kind == "credit" else ("security", "tenors")
    if kind == "credit" and "version_field" in raw:
        raise MappingError(
            f"{here}: a single name has no version; version_field belongs to an index family"
        )
    names = allowed(kind, "template")
    _unknown(raw, (*names, *own, "unset"), here)
    ladder: dict[str, Any] = {}
    if kind == "credit":
        if "/" not in key:
            raise MappingError(
                f"{here}: not a full credit identity; a name is spelled entity, seniority, "
                f"clause and currency, as in ACME/SeniorUnSec/XR14/USD"
            )
        if "pillars" in raw:
            stated = raw["pillars"]
            if not isinstance(stated, dict) or not stated:
                raise MappingError(f"{here}: pillars must be a table of tenor = security")
            pairs = [(str(t), text(stated[t], str(t), f"{here}, tenor {t}")) for t in stated]
            order = _tenor_order([tenor for tenor, _ in pairs], here)
            ladder["pillars"] = tuple(sorted(pairs, key=lambda pillar: order[pillar[0]]))
    else:
        try:
            hlx.credit.on_the_run(key, datetime.date(2030, 1, 1))
        except ValueError as exc:
            raise MappingError(
                f"{here}: {key} is not an index family helixio registers: {exc}"
            ) from exc
        if "security" in raw:
            pattern = text(raw["security"], "security", here)
            if "{series}" not in pattern or "{tenor}" not in pattern:
                raise MappingError(
                    f"{here}: the security must carry the {{series}} and {{tenor}} placeholders, "
                    f'as in "CDX IG CDSI S{{series}} {{tenor}} Corp"'
                )
            ladder["security"] = pattern
        if "tenors" in raw:
            tenors = raw["tenors"]
            if (
                not isinstance(tenors, list)
                or not tenors
                or not all(isinstance(t, str) for t in tenors)
            ):
                raise MappingError(f'{here}: tenors must be a list of tenors, as in ["3Y", "5Y"]')
            order = _tenor_order(tenors, here)
            ladder["tenors"] = tuple(sorted(tenors, key=lambda tenor: order[tenor]))
    settings = {
        name: SCHEMA[name].check(raw[name], name, here, kind) for name in names if name in raw
    }
    if kind == "credit":
        # helixio is the judge of an identity: building an answer for it reads the key.
        try:
            hlx.MarketData(
                credit=[(key, datetime.date(2030, 1, 1), 0.4, None, [("5Y", 0.01, "spread")])]
            )
        except ValueError as exc:
            raise MappingError(f"{here}: helixio does not read the identity: {exc}") from exc
    return StatedCredit(kind, key, _with_unset(settings, raw, names, here), ladder, source)


def _tenor_order(tenors: Iterable[str], here: str) -> dict[str, int]:
    """Each tenor's length in months, refusing one helixio cannot read and two
    of the same length."""
    months: dict[int, str] = {}
    for tenor in tenors:
        read = _CREDIT_TENOR.fullmatch(tenor)
        if read is None:
            raise MappingError(
                f"{here}: helixio cannot read the tenor {tenor!r}; "
                f"a CDS tenor is whole months or years, as in 6M or 5Y"
            )
        length = int(read[1]) * (12 if read[2] == "Y" else 1)
        if length in months:
            raise MappingError(f"{here}: the tenors {months[length]} and {tenor} are the same")
        months[length] = tenor
    return {tenor: length for length, tenor in months.items()}


def _unknown(raw: MappingABC[str, Any], names: Iterable[str], here: str) -> None:
    _no_range(raw, here)
    extra = sorted(set(raw) - set(names))
    if extra:
        raise MappingError(f"{here}: unknown entry {extra[0]!r}")


def _grouped(kind: str, section: dict[str, Any], source: str, out: Document) -> None:
    """A section written as one table: a strip per template, or one entry per key."""
    for key, value in section.items():
        here = f"{source}, {kind} {key}"
        if kind != "strip":
            raw = {"security": value} if isinstance(value, str) else value
            if not isinstance(raw, dict):
                raise MappingError(f"{here}: must be a security, or a table naming one")
            _unknown(raw, (*allowed(kind, "pillar"), "security", "unset"), here)
            out.rows.append(_row(kind, {**raw, _KEY_NAME[kind]: key}, source, 0, here))
            continue
        if not isinstance(value, dict):
            raise MappingError(f"{here}: must be a table of settings and pillars")
        family = template_family(key, here)
        # An FX vol strip may state its pillars as one pattern over tenors.
        pattern_names = ("security", "tenors") if family == FX_VOL_FAMILY else ()
        _unknown(
            value, (*_STRIP_NAMES, "pillars", "generics", "unset", "replace", *pattern_names), here
        )
        if "replace" in value:
            if not isinstance(value["replace"], bool):
                raise MappingError(f"{here}: replace must be true or false")
            if value["replace"]:
                stated = value.get("pillars") or value.get("generics") or "security" in value
                if not stated:
                    raise MappingError(
                        f"{here}: replace = true states the whole strip, so the file must "
                        f"state its pillars or generics"
                    )
                out.replaced.append(key)
        settings = {
            **_strip_settings(value, key, family, here),
            **_generic_settings(value, key, family, here),
        }
        settings = _with_unset(settings, value, allowed("strip", "template", family), here)
        if settings:
            out.templates.append(TemplateSettings(key, settings, source))
        generics = value.get("generics", {})
        if not isinstance(generics, dict):
            raise MappingError(f"{here}: generics must be a table of ordinal = security")
        if generics and family not in GENERIC_FAMILIES:
            raise MappingError(
                f"{here}: generic pillars belong to a meeting-OIS or rate-future strip; "
                f"{key} is a {family} template"
            )
        if generics and value.get("pillars"):
            raise MappingError(
                f"{here}: the strip states both pillars and generics; a strip is one or the other"
            )
        for ordinal, entry in generics.items():
            there = f"{here}, generic {ordinal}"
            if not str(ordinal).isdigit() or int(ordinal) < 1:
                raise MappingError(
                    f"{there}: a generic is keyed by its ordinal, a positive whole number"
                )
            out.pillars.append(
                _pillar(entry, key, f"#{int(ordinal)}", family, source, there, int(ordinal))
            )
        pillars = value.get("pillars", {})
        if not isinstance(pillars, dict):
            raise MappingError(f"{here}: pillars must be a table of locator = security")
        if family == FX_VOL_FAMILY and ("security" in value or "tenors" in value):
            if pillars:
                raise MappingError(
                    f"{here}: the strip states both pillars and a security pattern; "
                    f"state one or the other"
                )
            out.pillars.extend(_vol_pattern(value, key, source, here))
        for locator, entry in pillars.items():
            there = f"{here}, pillar {locator}"
            locator = _pillar_locator(key, family, locator, there)
            out.pillars.append(_pillar(entry, key, locator, family, source, there, None))


def _vol_pattern(raw: MappingABC[str, Any], template: str, source: str, here: str) -> list[Pillar]:
    """The pillars an FX vol strip's pattern states: one per tenor and per
    quote the template takes, each security the pattern with `{tenor}` the
    tenor and `{quote}` Bloomberg's code for the quote (`V`, `25R`, `25B`)."""
    pattern = raw.get("security")
    tenors = raw.get("tenors")
    if pattern is None or tenors is None:
        missing = "tenors" if pattern is not None else "security"
        raise MappingError(
            f"{here}: a security pattern is stated with the tenors it runs over; "
            f"the strip states no {missing}"
        )
    pattern = text(pattern, "security", here)
    for placeholder in ("{tenor}", "{quote}"):
        if placeholder not in pattern:
            raise MappingError(
                f"{here}: the pattern {pattern!r} lacks {placeholder}; it is written as "
                f'"EURUSD{{quote}}{{tenor}} BGN Curncy"'
            )
    if not isinstance(tenors, list) or not tenors or not all(isinstance(t, str) for t in tenors):
        raise MappingError(f'{here}: tenors must be a list of tenors, as ["1M", "3M"]')
    pillars: list[Pillar] = []
    seen: set[str] = set()
    for tenor in tenors:
        for quote in vol_quotes(template):
            there = f"{here}, tenor {tenor}"
            locator = vol_locator(template, f"{tenor}:{quote}", there)
            if locator in seen:
                raise MappingError(f"{there}: the tenor is listed twice")
            seen.add(locator)
            security = pattern.format(tenor=tenor, quote=vol_quote_code(quote))
            pillars.append(
                Pillar(
                    template=template,
                    locator=locator,
                    security=security,
                    family=FX_VOL_FAMILY,
                    settings={},
                    source=source,
                )
            )
    return pillars


def _pillar_locator(template: str, family: str, locator: str, here: str) -> str:
    """A pillar's locator as its template reads it: an FX vol strip's
    `<tenor>:<quote>`, canonically spelled, or any other strip's tenor, date,
    contract or window, as written."""
    if family == FX_VOL_FAMILY:
        return vol_locator(template, locator, here)
    _check_locator(locator, here)
    return locator


def _pillar(
    entry: Any,
    template: str,
    locator: str,
    family: str,
    source: str,
    there: str,
    ordinal: int | None,
) -> Pillar:
    """One pillar of a grouped strip: a security, or a table naming one with
    the pillar's own settings."""
    raw = {"security": entry} if isinstance(entry, str) else entry
    if not isinstance(raw, dict):
        raise MappingError(f"{there}: must be a security, or a table naming one")
    _unknown(raw, (*_PILLAR_NAMES, "security", "unset"), there)
    security = text(raw.get("security"), "security", there)
    settings = _strip_settings(raw, template, family, there)
    return Pillar(
        template=template,
        locator=locator,
        security=security,
        family=family,
        settings=_with_unset(settings, raw, allowed("strip", "pillar", family), there),
        source=source,
        ordinal=ordinal,
    )


def _strip_row(raw: dict[str, Any], source: str, number: int) -> Pillar:
    """A `[[strip]]` row: one pillar, stating its own settings."""
    here = f"{source}, strip row {number}"
    _unknown(raw, (*_PILLAR_NAMES, "template", "locator", "security", "unset"), here)
    template = text(raw.get("template"), "template", here)
    locator = text(raw.get("locator"), "locator", here)
    here = f"{here} ({template}:{locator})"
    security = text(raw.get("security"), "security", here)
    family = template_family(template, here)
    locator = _pillar_locator(template, family, locator, here)
    settings = _strip_settings(raw, template, family, here)
    return Pillar(
        template=template,
        locator=locator,
        security=security,
        family=family,
        settings=_with_unset(settings, raw, allowed("strip", "pillar", family), here),
        source=source,
        row=number,
    )


def _strip_settings(
    raw: MappingABC[str, Any], template: str, family: str, here: str
) -> dict[str, Any]:
    """The strip settings `raw` states, each checked as far as one file can."""
    if family == NDF_FAMILY:
        if any(name in raw for name in ("quote", "divisor")):
            raise MappingError(
                f"{here}: an NDF strip is quoted as outrights and takes no quote or divisor; "
                f"map the outright ticker (NTN+1M Curncy), not the points ticker"
            )
    elif family != FX_SWAP_FAMILY and any(name in raw for name in ("quote", "divisor", "pair")):
        raise MappingError(
            f"{here}: quote, divisor and pair belong to FX-swap rows; "
            f"{template} is a {family} template"
        )
    if raw.get("quote") == "outright" and "divisor" in raw:
        SCHEMA["quote"].check(raw["quote"], "quote", here, "strip")
        raise MappingError(f"{here}: an outright row takes no divisor")
    return {
        name: SCHEMA[name].check(raw[name], name, here, "strip")
        for name in _PILLAR_NAMES
        if name in raw
    }


def _generic_settings(
    raw: MappingABC[str, Any], template: str, family: str, here: str
) -> dict[str, Any]:
    """The generic-strip settings `raw` states for a template, each checked
    as far as one file can."""
    stated = [name for name in _GENERIC_NAMES if name in raw]
    if not stated:
        return {}
    if family not in GENERIC_FAMILIES:
        raise MappingError(
            f"{here}: {stated[0]} belongs to a strip of generic pillars, on a meeting-OIS "
            f"or rate-future template; {template} is a {family} template"
        )
    for name in stated:
        if not SCHEMA[name].takes("strip", family):
            which = "futures" if FUTURE_FAMILY in (SCHEMA[name].families or ()) else "meeting"
            raise MappingError(
                f"{here}: {name} belongs to a generic {which} strip; "
                f"{template} is a {family} template"
            )
    return {name: SCHEMA[name].check(raw[name], name, here, "strip") for name in stated}


def _row(
    kind: str, raw: dict[str, Any], source: str, number: int, here: str | None = None
) -> StatedRow:
    """A fixing, spot, equity or future row. These have no template level."""
    named = here is not None
    here = here or f"{source}, {kind} row {number}"
    names = allowed(kind, "pillar")
    _unknown(raw, (*names, "security", _KEY_NAME[kind], "unset"), here)
    key = text(raw.get(_KEY_NAME[kind]), _KEY_NAME[kind], here)
    if not named:
        here = f"{here} ({key})"

    security = text(raw.get("security"), "security", here)
    settings = {
        name: SCHEMA[name].check(raw[name], name, here, kind) for name in names if name in raw
    }
    if kind == "fixing":
        _check_series(key, here)
    elif kind == "future":
        _check_family(key, security, here)
    elif kind == "fx":
        conventional_pair(key, here)
    return StatedRow(
        kind=kind,
        key=key,
        security=security,
        settings=_with_unset(settings, raw, names, here),
        source=source,
        row=number,
        here=here,
    )


def _reciprocal(template: str, pair: str | None, where: str) -> bool:
    """Whether an FX-swap row on `template` delivers one over its quotation.

    The template is spelled `<foreign>-<collateral>-FXSWAP` and helixio takes
    its outright in collateral units per foreign unit. `pair` is the pair as
    helixio, and the market, quote it: where its base is the collateral
    currency, the market's number is the other way round.
    """
    foreign, collateral = template.upper().split("-")[:2]
    if pair is None:
        # An outright row may leave its pair out, and is then read as quoted.
        # That is right only where the market quotes the pair foreign first.
        if _spelled(f"{foreign}{collateral}") != f"{foreign}/{collateral}":
            raise MappingError(
                f"{where}: {template} takes its outright in {collateral} per {foreign} and "
                f"the market quotes {_spelled(foreign + collateral)}; state the pair, so the "
                f"outright is turned round"
            )
        return False
    base, quote = pair.split("/")
    if {base, quote} != {foreign, collateral}:
        raise MappingError(
            f"{where}: {template} is a forward of {foreign} against {collateral}, not of {pair}"
        )
    return base == collateral


def _spelled(pair: str) -> str:
    """`pair` as helixio quotes it: `USDTRY` and `TRYUSD` are both `USD/TRY`."""
    import helixio as hlx

    return str(hlx.fx.conventional_pair(pair))


def _table(document: MappingABC[str, Any], section: str, source: str) -> dict[str, Any]:
    table = document.get(section, {})
    if not isinstance(table, dict):
        raise MappingError(f"{source}: {section} must be one table, written [{section}]")
    return table


#: What a `[benchmarks.<ISSUER>]` table may state, and the text each must be.
_BENCHMARK_ENTRIES = (
    "curve",
    "field",
    "date_override",
    "tenor_column",
    "ticker_column",
    "calendar",
    "generic",
)


def _benchmark(issuer: str, value: Any, here: str) -> None:
    """A benchmark curve table: the curve whose members are the issuer's
    benchmarks, and how its bulk answer is read."""
    import helixio as hlx

    if not (len(issuer) == 3 and issuer.isalpha() and issuer.isupper()):
        raise MappingError(f"{here}: an issuer is a three-letter currency code, such as ZAR")
    if not isinstance(value, dict):
        raise MappingError(f"{here}: must be a table, written [benchmarks.{issuer}]")
    _unknown(value, _BENCHMARK_ENTRIES, here)
    if "curve" not in value:
        raise MappingError(f"{here}: names no curve, the security whose members are the benchmarks")
    for name, entry in value.items():
        if not isinstance(entry, str) or not entry.strip():
            raise MappingError(f"{here}: {name} must be text, not {entry!r}")
    if "generic" in value and "{tenor}" not in value["generic"]:
        raise MappingError(
            f"{here}: generic must spell the tenor as {{tenor}}, as GTZAR{{tenor}} Govt"
        )
    if "calendar" in value:
        try:
            hlx.Calendar(value["calendar"])
        except ValueError as exc:
            calendar = value["calendar"]
            raise MappingError(f"{here}: {calendar!r} is not a calendar helixio holds") from exc


def _entry(section: str, name: str, value: Any, source: str) -> TableEntry:
    """One table entry, validated against helixio where it names helixio's vocabulary."""
    import helixio as hlx

    here = f"{source}, [{section}] {name}"
    if section == "rules":
        if name not in _RULES:
            raise MappingError(f"{here}: unknown rule; the rules are {', '.join(sorted(_RULES))}")
        if not isinstance(value, _RULES[name]) or (
            isinstance(value, list) and not all(isinstance(v, str) for v in value)
        ):
            raise MappingError(f"{here}: must be a {_RULES[name].__name__}, not {value!r}")
        if _RULES[name] is int and (
            isinstance(value, bool) or (isinstance(value, int) and value < 0)
        ):
            raise MappingError(f"{here}: must be a whole number of 0 or more, not {value!r}")
    elif section == "benchmarks":
        _benchmark(name, value, here)
    elif section == "bond_fields":
        if name not in BOND_FIELDS:
            raise MappingError(
                f"{here}: not a bond field the source reads; they are {', '.join(BOND_FIELDS)}"
            )
        if not isinstance(value, str) or not value.strip():
            raise MappingError(f"{here}: must name a Bloomberg field, not {value!r}")
    elif section == "equity_reference":
        if name == "name":
            raise MappingError(f"{here}: the table's name column is the name asked for")
        if not isinstance(value, str) or not value.strip():
            raise MappingError(f"{here}: must name a Bloomberg field, not {value!r}")
    elif section == "day_count":
        try:
            hlx.dates.DayCountFraction.parse(str(value))
        except ValueError as exc:
            raise MappingError(f"{here}: {value!r} is not a day count helixio accepts") from exc
    elif section == "frequency":
        if not name.isdigit():
            raise MappingError(f"{here}: the key is Bloomberg's coupons per year, a whole number")
        try:
            hlx.dates.Frequency.parse(str(value))
        except ValueError as exc:
            raise MappingError(f"{here}: {value!r} is not a frequency helixio accepts") from exc
    elif section in ("calc_type", "fixed_to_floating_calc_type"):
        if not name.isdigit():
            raise MappingError(f"{here}: the key is Bloomberg's calculation-type code")
        registered = {int(code) for code in hlx.bonds.yield_convention_status()["code"]}
        if isinstance(value, bool) or not isinstance(value, int) or value not in registered:
            raise MappingError(f"{here}: {value!r} is not a calculation type helixio registers")
    elif section == "calc_type_day_count":
        if not name.isdigit():
            raise MappingError(f"{here}: the key is Bloomberg's calculation-type code")
        if not isinstance(value, MappingABC) or not value:
            raise MappingError(
                f"{here}: must be a table of Bloomberg day-count descriptions, "
                f'as in {{ "ACT/365" = "ACT/ACT.ICMA" }}'
            )
        for description, day_count in value.items():
            try:
                hlx.dates.DayCountFraction.parse(str(day_count))
            except ValueError as exc:
                raise MappingError(
                    f"{here}, {description!r}: {day_count!r} is not a day count helixio accepts"
                ) from exc
    elif section == "coupon_step_days":
        if not name.isdigit():
            raise MappingError(f"{here}: the key is Bloomberg's calculation-type code")
        if not isinstance(value, MappingABC) or not value:
            raise MappingError(
                f"{here}: must be a table of coupons per year to days, as in {{ 2 = 182 }}"
            )
        for per_year, days in value.items():
            if not str(per_year).isdigit():
                raise MappingError(f"{here}: {per_year!r} is not a number of coupons per year")
            if isinstance(days, bool) or not isinstance(days, int) or not 0 < days <= 366:
                raise MappingError(f"{here}, {per_year}: {days!r} is not a number of days")
    elif section == "discount_quoted_calc_type":
        if not name.isdigit():
            raise MappingError(f"{here}: the key is Bloomberg's calculation-type code")
        if isinstance(value, bool) or value not in (360, 365):
            raise MappingError(f"{here}: the days in the year must be 360 or 365, not {value!r}")
    elif section == "inflation_index":
        price_indices = {
            code for kind, _, code in hlx.Index.codes() if str(kind).lower() == "price"
        }
        if not isinstance(value, str) or value not in price_indices:
            raise MappingError(f"{here}: {value!r} is not a price index helixio registers")
    elif section == "linker_calc_type":
        if not name.isdigit():
            raise MappingError(f"{here}: the key is Bloomberg's calculation-type code")
        if (
            not isinstance(value, MappingABC)
            or isinstance(value.get("lag"), bool)
            or not isinstance(value.get("lag"), int)
            or value.get("interpolation") not in ("daily", "flat")
            or not isinstance(value.get("floor", False), bool)
        ):
            raise MappingError(
                f"{here}: must be a table of lag (months), interpolation (daily or flat) "
                f'and floor, as in {{ lag = 3, interpolation = "daily", floor = true }}'
            )
    elif section == "floating_index":
        rate_indices = {code for kind, _, code in hlx.Index.codes() if str(kind).lower() != "price"}
        if not isinstance(value, str) or value not in rate_indices:
            raise MappingError(f"{here}: {value!r} is not a rate index helixio registers")
    return TableEntry(section, name, value, source)


def _check_family(family: str, pattern: str, here: str) -> None:
    import helixio as hlx

    try:
        hlx.products.listed_future_id(f"{family}-2030-03")
    except ValueError as exc:
        raise MappingError(
            f"{here}: {family} is not a futures family helixio reads: {exc}"
        ) from exc
    if "{month}" not in pattern or ("{year}" not in pattern and "{year2}" not in pattern):
        raise MappingError(
            f"{here}: the security must carry the {{month}} and {{year}} placeholders, "
            f'as in "TY{{month}}{{year}} Comdty"'
        )


def _tables(document: MappingABC[str, Any], kind: str, source: str) -> list[dict[str, Any]]:
    tables = document.get(kind, [])
    if not isinstance(tables, list) or not all(isinstance(t, dict) for t in tables):
        raise MappingError(f"{source}: {kind} must be a list of rows, written [[{kind}]]")
    return tables


def _no_range(raw: MappingABC[str, Any], here: str) -> None:
    if "range" in raw:
        raise MappingError(
            f"{here}: ranges are no longer part of the mapping; delete the range entry"
        )


def _recipe(raw: dict[str, Any], source: str, number: int) -> RecipeRow:
    here = f"{source}, recipe row {number}"
    extra = sorted(set(raw) - _RECIPE_NAMES)
    if extra:
        raise MappingError(f"{here}: unknown entry {extra[0]!r}")
    key = text(raw.get("key"), "key", here)
    here = f"{here} ({key})"
    currency = text(raw.get("currency"), "currency", here)
    discount_raw = raw.get("discount", [])
    if not isinstance(discount_raw, list) or not all(
        isinstance(s, list) and len(s) == 2 and all(isinstance(x, str) for x in s)
        for s in discount_raw
    ):
        raise MappingError(f"{here}: discount must be a list of [role, template] pairs")
    projection_raw = raw.get("projection", {})
    if not isinstance(projection_raw, dict) or not all(
        isinstance(v, str) for v in projection_raw.values()
    ):
        raise MappingError(f'{here}: projection must map an index to "telescoping" or a template')
    via = raw.get("via")
    recipe = RecipeRow(
        key=key,
        currency=currency,
        discount=tuple((role, template) for role, template in discount_raw),
        projection=tuple(projection_raw.items()),
        via=None if via is None else str(via),
        source=source,
        row=number,
    )
    try:
        recipe_spec(recipe).to_recipe()
    except ValueError as exc:
        raise MappingError(f"{here}: helixio refuses the recipe: {exc}") from exc
    return recipe


def _check_locator(locator: str, here: str) -> None:
    import helixio as hlx

    try:
        hlx.curves.locator(locator)
    except ValueError as exc:
        raise MappingError(f"{here}: helixio cannot read the locator {locator!r}: {exc}") from exc


def _check_series(series: str, here: str) -> None:
    """Refuse a fixing series helixio would never ask for.

    A series is a rate index helixio registers, or an FX fixing series: `FX-`
    and two different currency codes, in the order helixio asks for them. The
    order is kept as written, since helixio asks for `FX-CADUSD` as well as
    `FX-USDCAD`. helixio's currency vocabulary is open, so the codes are
    checked by shape only.
    """
    import helixio as hlx

    forms = "a series is a rate index helixio registers, or FX- and two currency codes (FX-USDKRW)"
    if series.startswith("FX-"):
        pair = series[3:]
        if _FX_SERIES.fullmatch(series) is None or pair[:3] == pair[3:]:
            raise MappingError(f"{here}: {series} is not an FX fixing series; {forms}")
        return
    try:
        hlx.Index(series)
    except ValueError as exc:
        raise MappingError(f"{here}: {series} is not an index helixio registers; {forms}") from exc
