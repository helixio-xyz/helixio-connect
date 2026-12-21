"""Every mapping setting, declared once.

A setting is something a mapping file states about how a key is read from
Bloomberg: the field, the scale, the quote form. `SCHEMA` holds one `Setting`
for each: which kinds of entry take it, for a strip which template families,
at which levels it may be stated, how its value is checked, and its built-in
default. Loading, the refusals and the reference table in `docs/mapping.md`
all read this one declaration.

The levels, nearest first:

- `pillar`: a strip pillar, or a fixing, spot, equity or future row;
- `template`: a strip's template, or a credit entry;
- `default`: a `[defaults]` table for a template family or a kind of entry;
- the built-in default stated here.

`loading.py` walks them.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

#: The field a value is read from where nothing states one.
DEFAULT_FIELD = "PX_LAST"

#: The field a reference value's observation date is read from.
DEFAULT_DATE_FIELD = "LAST_UPDATE_DT"

#: What a convexity field's value is multiplied by: Bloomberg reports basis points.
DEFAULT_CONVEXITY_SCALE = 0.0001

#: What a coupon field's value is multiplied by: Bloomberg reports basis points.
DEFAULT_COUPON_SCALE = 0.0001

FX_SWAP_FAMILY = "FX swap"
NDF_FAMILY = "NDF"
#: The template family of an FX vol strip: one pair's smile quotes, each
#: pillar located `<tenor>:<quote>`.
FX_VOL_FAMILY = "FX vol"
#: The template families whose pillars may be generic: a meeting-dated OIS
#: (the n-th meeting) and a rate future (the n-th contract).
MEETING_FAMILY = "meeting-date OIS"
FUTURE_FAMILY = "rate future"
GENERIC_FAMILIES = (MEETING_FAMILY, FUTURE_FAMILY)

#: What a meeting strip's date fields may hold: the day a decision is
#: announced, which the source moves by helixio's rule for the bank, or the day
#: it takes effect, which the source uses as it stands.
MEETING_DATE_KINDS = ("decision", "effective")
DEFAULT_MEETING_DATES = "decision"

#: The forms an FX-swap strip may be quoted in.
QUOTE_FORMS = ("points", "outright")
#: What a credit ladder may be quoted as. The first three are helixio's own
#: kinds; a price is answered to helixio as the upfront it implies.
CREDIT_QUOTES = ("spread", "quoted", "upfront", "price")

#: The kinds of entry a setting may belong to.
ROW_KINDS = ("fixing", "fx", "equity", "future")
CREDIT_KINDS = ("credit", "credit_index")
KINDS = ("strip", *ROW_KINDS, *CREDIT_KINDS)

#: The levels a setting may be stated at, nearest first.
LEVELS = ("pillar", "template", "default")


class MappingError(ValueError):
    """A mapping file was refused. The message names the file and the row."""


class _Marker:
    def __init__(self, name: str) -> None:
        self._name = name

    def __repr__(self) -> str:
        return self._name


#: Stated for a setting a level names under `unset`: the level has no value
#: for it, and takes none from a farther level.
UNSET: Any = _Marker("unset")

#: A check: the value as a file states it, the setting's name, where it is
#: stated, and the kind of entry; returns the value as kept.
Check = Callable[[Any, str, str, str], Any]


@dataclass(frozen=True)
class Setting:
    """One setting a mapping file may state."""

    name: str
    kinds: tuple[str, ...]
    """The kinds of entry that take it."""
    check: Check
    levels: tuple[str, ...] = LEVELS
    """The levels it may be stated at."""
    families: tuple[str, ...] | None = None
    """For a strip: the template families that take it; `None` for all."""
    builtin: dict[str, Any] = field(default_factory=dict)
    """The built-in default, by kind; `"*"` for every kind not named."""
    required: tuple[str, ...] = ()
    """The kinds that must have a value once every level is read."""
    meaning: str = ""

    def takes(self, kind: str, family: str | None = None) -> bool:
        """Whether an entry of `kind` (a strip on a template of `family`)
        takes this setting."""
        if kind not in self.kinds:
            return False
        return kind != "strip" or self.families is None or family in self.families

    def default(self, kind: str) -> Any:
        """The built-in default for `kind`, or `None` where there is none."""
        return self.builtin.get(kind, self.builtin.get("*"))


# --- checks -------------------------------------------------------------------


def positive(value: Any, name: str, here: str, kind: str = "") -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise MappingError(f"{here}: {name} must be a positive number, not {value!r}")
    return float(value)


def text(value: Any, name: str, here: str, kind: str = "") -> str:
    if not isinstance(value, str) or not value.strip():
        raise MappingError(f"{here}: no {name}")
    return value.strip()


def _field(value: Any, name: str, here: str, kind: str = "") -> str:
    if not isinstance(value, str) or not value.strip():
        raise MappingError(f"{here}: {name} must name a Bloomberg field, not {value!r}")
    return value


def _quote(value: Any, name: str, here: str, kind: str = "") -> str:
    if kind in CREDIT_KINDS:
        if value not in CREDIT_QUOTES:
            raise MappingError(
                f'{here}: quote must be "spread" (a par spread), "quoted" (a quoted spread), '
                f'"upfront" or "price", not {value!r}'
            )
        return str(value)
    if value not in QUOTE_FORMS:
        raise MappingError(f'{here}: quote must be "points" or "outright"')
    return str(value)


def overrides(value: Any, name: str, here: str, kind: str = "") -> tuple[tuple[str, str], ...]:
    """Bloomberg field overrides as sorted pairs. An empty table states that
    there are none, which is how an overlay removes a shipped one."""
    if not isinstance(value, dict) or not all(
        isinstance(key, str) and key.strip() and isinstance(setting, str)
        for key, setting in value.items()
    ):
        raise MappingError(
            f"{here}: overrides must be a table of Bloomberg override names to text values, "
            f'as in overrides = {{ FWD_CURVE_QUOTE_FORMAT = "POINTS" }}'
        )
    return tuple(sorted(value.items()))


def conventional_pair(pair: str, here: str) -> str:
    import helixio as hlx

    try:
        spelled = hlx.fx.conventional_pair(pair)
    except ValueError as exc:
        raise MappingError(f"{here}: {pair!r} is not a currency pair: {exc}") from exc
    if spelled != pair:
        raise MappingError(
            f"{here}: helixio quotes this pair as {spelled}, so a row for {pair} is never asked"
        )
    return pair


def _pair(value: Any, name: str, here: str, kind: str = "") -> str:
    return conventional_pair(text(value, name, here), here)


def template_family(template: str, here: str) -> str:
    import helixio as hlx

    try:
        family = hlx.templates.get(template).family()
        return family if isinstance(family, str) else family.label()
    except ValueError as exc:
        raise MappingError(f"{here}: {template} is not a template helixio registers") from exc


def template_families() -> list[str]:
    """Every template family helixio registers, in name order."""
    import helixio as hlx

    return sorted({str(family) for family in hlx.templates.catalogue().to_dict()["family"]})


def vol_locator(template: str, locator: str, here: str) -> str:
    """The canonical spelling of an FX vol pillar's `<tenor>:<quote>` locator,
    as the template reads it, or a refusal naming the template and the
    locator: a tenor beyond its reach, a quote it does not take."""
    import helixio as hlx

    try:
        tenor, quote = hlx.templates.get(template).vol_locator(locator)
    except ValueError as exc:
        raise MappingError(f"{here}: {exc}") from exc
    return f"{tenor}:{quote}"


def vol_quotes(template: str) -> list[str]:
    """The quotes an FX vol template takes per tenor, as the market names them."""
    import helixio as hlx

    return [str(quote) for quote in hlx.templates.get(template).vol_quotes()]


def vol_quote_code(quote: str) -> str:
    """What Bloomberg's FX vol tickers spell a quote as: `V` for the ATM vol,
    `25R` for the 25-delta risk reversal, `25B` for its butterfly.

    This is Bloomberg's ticker grammar, not a convention: what the numbers mean
    is the template's.
    """
    if quote == "ATM":
        return "V"
    for suffix, code in (("RR", "R"), ("BF", "B")):
        if quote.endswith(suffix):
            return quote[: -len(suffix)] + code
    raise ValueError(f"{quote} is not an FX vol quote")


def vol_pair(template: str) -> str:
    """The pair an FX vol template is for, from its code: `EUR-USD-FXVOL` is
    `EUR/USD`."""
    base, quote = template.upper().split("-")[:2]
    return f"{base}/{quote}"


def _bank(value: Any, name: str, here: str, kind: str = "") -> str:
    import helixio as hlx

    bank = text(value, name, here)
    try:
        hlx.dates.MeetingSchedule.seeded(bank)
    except ValueError as exc:
        raise MappingError(
            f"{here}: {bank} is not a central bank helixio dates decisions for: {exc}"
        ) from exc
    return bank


def _dates(value: Any, name: str, here: str, kind: str = "") -> str:
    if value not in MEETING_DATE_KINDS:
        raise MappingError(
            f'{here}: dates must be "decision" (the day a decision is announced) or '
            f'"effective" (the day it takes effect), not {value!r}'
        )
    return str(value)


def _roll_days(value: Any, name: str, here: str, kind: str = "") -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise MappingError(
            f"{here}: roll_days must be a whole number of business days, 0 or more, not {value!r}"
        )
    return value


def _count(value: Any, name: str, here: str, kind: str = "") -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise MappingError(
            f"{here}: count must be a positive whole number of contracts, not {value!r}"
        )
    return value


def _follows(value: Any, name: str, here: str, kind: str = "") -> str:
    follows = text(value, name, here)
    if template_family(follows, here) != MEETING_FAMILY:
        raise MappingError(f"{here}: follows names {follows}, which is not a meeting-OIS template")
    return follows


def _convexity_model(value: Any, name: str, here: str, kind: str = "") -> tuple[float, float]:
    if not isinstance(value, dict) or set(value) != {"sigma", "mean_reversion"}:
        raise MappingError(
            f"{here}: convexity_model must state sigma and mean_reversion, "
            f"as in {{ sigma = 0.011, mean_reversion = 0.01 }}"
        )
    return (
        positive(value["sigma"], "sigma", here),
        positive(value["mean_reversion"], "mean_reversion", here),
    )


# --- the declaration ----------------------------------------------------------

_ABOVE_PILLAR = ("template", "default")

_SETTINGS = (
    Setting(
        "field",
        KINDS,
        _field,
        builtin={"*": DEFAULT_FIELD},
        meaning="The Bloomberg field the value is read from.",
    ),
    Setting(
        "date_field",
        KINDS,
        _field,
        builtin={"*": DEFAULT_DATE_FIELD},
        meaning="The field today's value is dated from.",
    ),
    Setting(
        "scale",
        KINDS,
        positive,
        builtin={"fx": 1.0, "equity": 1.0, "future": 1.0},
        required=("strip", "fixing", *CREDIT_KINDS),
        meaning="What Bloomberg's number is multiplied by: 0.01 for a percent quote.",
    ),
    Setting(
        "quote",
        ("strip", *CREDIT_KINDS),
        _quote,
        families=(FX_SWAP_FAMILY,),
        required=CREDIT_KINDS,
        meaning='An FX-swap strip: "points" or "outright". A credit entry: "spread", '
        '"quoted", "upfront" or "price".',
    ),
    Setting(
        "divisor",
        ("strip",),
        positive,
        families=(FX_SWAP_FAMILY,),
        meaning="What forward points are divided by before they are added to spot.",
    ),
    Setting(
        "pair",
        ("strip",),
        _pair,
        families=(FX_SWAP_FAMILY, NDF_FAMILY),
        meaning="The pair a forward is of, as helixio quotes it.",
    ),
    Setting(
        "overrides",
        ("strip",),
        overrides,
        builtin={"*": ()},
        meaning="Bloomberg field overrides sent with the strip's requests.",
    ),
    Setting(
        "start_field",
        ("strip",),
        text,
        levels=_ABOVE_PILLAR,
        families=GENERIC_FAMILIES,
        meaning="A generic strip: the field holding a meeting's date, "
        "or a contract's first accrual date.",
    ),
    Setting(
        "end_field",
        ("strip",),
        text,
        levels=_ABOVE_PILLAR,
        families=GENERIC_FAMILIES,
        meaning="A generic strip: the field holding the next meeting's date, "
        "or a contract's last accrual date.",
    ),
    Setting(
        "contract_field",
        ("strip",),
        text,
        levels=_ABOVE_PILLAR,
        families=(FUTURE_FAMILY,),
        meaning="A generic futures strip: the field naming the contract a generic is now.",
    ),
    Setting(
        "convexity_field",
        ("strip",),
        text,
        levels=_ABOVE_PILLAR,
        families=(FUTURE_FAMILY,),
        meaning="A futures strip: the field a contract's convexity adjustment is read "
        "from, on the contract a generic names or on a fixed pillar's own security.",
    ),
    Setting(
        "bank",
        ("strip",),
        _bank,
        levels=_ABOVE_PILLAR,
        families=(MEETING_FAMILY,),
        meaning="A generic meeting strip: the central bank whose rule dates its windows.",
    ),
    Setting(
        "dates",
        ("strip",),
        _dates,
        levels=_ABOVE_PILLAR,
        families=(MEETING_FAMILY,),
        builtin={"*": DEFAULT_MEETING_DATES},
        meaning="A generic meeting strip: whether its date fields hold the day a decision is "
        'announced ("decision") or the day it takes effect ("effective").',
    ),
    Setting(
        "roll_days",
        ("strip",),
        _roll_days,
        levels=_ABOVE_PILLAR,
        families=(MEETING_FAMILY,),
        builtin={"*": 0},
        meaning="A generic meeting strip: how many business days after a decision its "
        "generics still refer to that meeting, for a past date.",
    ),
    Setting(
        "count",
        ("strip",),
        _count,
        levels=_ABOVE_PILLAR,
        families=(FUTURE_FAMILY,),
        meaning="A generic futures strip: how many consecutive contracts it answers.",
    ),
    Setting(
        "follows",
        ("strip",),
        _follows,
        levels=_ABOVE_PILLAR,
        families=(FUTURE_FAMILY,),
        meaning="A generic futures strip: the meeting strip it starts after.",
    ),
    Setting(
        "convexity_scale",
        ("strip",),
        positive,
        levels=_ABOVE_PILLAR,
        families=(FUTURE_FAMILY,),
        builtin={"*": DEFAULT_CONVEXITY_SCALE},
        meaning="What the convexity field's value is multiplied by.",
    ),
    Setting(
        "convexity_model",
        ("strip",),
        _convexity_model,
        levels=_ABOVE_PILLAR,
        families=(FUTURE_FAMILY,),
        meaning="The Hull-White sigma and mean reversion an adjustment is computed "
        "from where the field gives none.",
    ),
    Setting(
        "coupon",
        CREDIT_KINDS,
        positive,
        levels=_ABOVE_PILLAR,
        meaning="The running coupon the quotes are against, as a decimal.",
    ),
    Setting(
        "coupon_field",
        CREDIT_KINDS,
        text,
        levels=_ABOVE_PILLAR,
        meaning="The field the running coupon is read from.",
    ),
    Setting(
        "coupon_scale",
        CREDIT_KINDS,
        positive,
        levels=_ABOVE_PILLAR,
        builtin={"*": DEFAULT_COUPON_SCALE},
        meaning="What the coupon field's value is multiplied by.",
    ),
    Setting(
        "recovery_field",
        CREDIT_KINDS,
        text,
        levels=_ABOVE_PILLAR,
        required=CREDIT_KINDS,
        meaning="The field the recovery the quotes assume is read from.",
    ),
    Setting(
        "version_field",
        ("credit_index",),
        text,
        levels=_ABOVE_PILLAR,
        meaning="An index family: the field its series' current version is read from.",
    ),
)

#: Every setting, by name, in the order the reference lists them.
SCHEMA: dict[str, Setting] = {setting.name: setting for setting in _SETTINGS}


def allowed(kind: str, level: str, family: str | None = None) -> list[str]:
    """The settings an entry of `kind` may state at `level`, in reference
    order. For a strip, `family` is its template's family."""
    return [
        setting.name
        for setting in SCHEMA.values()
        if setting.takes(kind, family) and level in setting.levels
    ]


def describe() -> list[tuple[str, str, str, str]]:
    """The reference table: each setting's name, what takes it, the levels it
    may be stated at, and its built-in default."""
    rows = []
    for setting in SCHEMA.values():
        takers = []
        for kind in setting.kinds:
            if kind == "strip":
                families = "any strip" if setting.families is None else ", ".join(setting.families)
                takers.append(families if setting.families is None else f"strip: {families}")
            else:
                takers.append(kind)
        defaults = []
        for kind, value in setting.builtin.items():
            shown = "none sent" if value == () else str(value)
            defaults.append(shown if kind == "*" else f"{shown} ({kind})")
        if setting.required:
            defaults.append("required: " + ", ".join(setting.required))
        rows.append(
            (
                setting.name,
                "; ".join(takers),
                ", ".join(level for level in LEVELS if level in setting.levels),
                "; ".join(defaults) or "none",
            )
        )
    return rows
