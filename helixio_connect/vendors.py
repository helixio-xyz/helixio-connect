"""Vendor profiles: what each vendor a source can read from allows.

The source selects a profile and labels its cache with the provider name.
"""

from __future__ import annotations

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Vendor:
    """What a vendor's source may answer, and how its mapping is built."""

    name: str
    """The recording's `provider`: `bloomberg`, `bloomberg-dummy` or `customapi`."""
    shipped_mapping: bool
    """Whether the shipped mapping is laid beneath the user's files."""
    equity_default_rule: bool
    """Whether an equity with no mapping row is asked by the default rule (the
    name with the equity yellow key appended). Where it is not, an unmapped
    equity is not asked."""
    bonds: bool
    """Whether bond rules and translation tables may be mapped."""


#: A Bloomberg Terminal, live or recorded.
BLOOMBERG = Vendor(
    name="bloomberg",
    shipped_mapping=True,
    equity_default_rule=True,
    bonds=True,
)

BLOOMBERG_DUMMY = replace(BLOOMBERG, name="bloomberg-dummy")

#: A server of the helixio market data API, live or recorded.
CUSTOMAPI = Vendor(
    name="customapi",
    shipped_mapping=False,
    equity_default_rule=False,
    bonds=False,
)

#: Vendors with live sources.
VENDORS: dict[str, Vendor] = {vendor.name: vendor for vendor in (BLOOMBERG, CUSTOMAPI)}


def by_name(name: str) -> Vendor:
    """The vendor named `name`, or a `ValueError` naming the vendors known."""
    try:
        return VENDORS[name]
    except KeyError:
        known = ", ".join(sorted(VENDORS))
        raise ValueError(f"no vendor is named {name!r}; the vendors are {known}") from None
