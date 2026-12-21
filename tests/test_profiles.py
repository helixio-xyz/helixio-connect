"""The opt-in profiles: CURVE_490, the USD curve as Bloomberg curve 490 builds it."""

import datetime

import helixio as hlx

from helixio_connect import CURVE_490, BloombergSource, FakeTransport, Mapping
from helixio_connect.bloomberg.mapping import shipped_files

#: Expected tenor and ticker pairs for the Curve 490 profile.
MEMBERS = {
    "1W": "USOSFR1Z", "2W": "USOSFR2Z", "3W": "USOSFR3Z",
    "1M": "USOSFRA", "2M": "USOSFRB", "3M": "USOSFRC", "4M": "USOSFRD", "5M": "USOSFRE",
    "6M": "USOSFRF", "7M": "USOSFRG", "8M": "USOSFRH", "9M": "USOSFRI", "10M": "USOSFRJ",
    "11M": "USOSFRK", "12M": "USOSFR1", "18M": "USOSFR1F",
    "2Y": "USOSFR2", "3Y": "USOSFR3", "4Y": "USOSFR4", "5Y": "USOSFR5", "6Y": "USOSFR6",
    "7Y": "USOSFR7", "8Y": "USOSFR8", "9Y": "USOSFR9", "10Y": "USOSFR10", "12Y": "USOSFR12",
    "15Y": "USOSFR15", "20Y": "USOSFR20", "25Y": "USOSFR25", "30Y": "USOSFR30",
    "40Y": "USOSFR40", "50Y": "USOSFR50",
}  # fmt: skip

AS_OF = datetime.date(2026, 11, 18)


def test_the_profile_ships_with_the_package_and_is_not_part_of_the_shipped_mapping():
    assert CURVE_490.is_file()
    assert not any("profiles" in name or "490" in name for name, _ in shipped_files())


def test_curve_490_states_its_members_and_nothing_else():
    rows = Mapping.load(CURVE_490).pillars("USD-SOFR-OIS")
    assert [(r.locator, r.security) for r in rows] == [
        (tenor, f"{ticker} BGN Curncy") for tenor, ticker in MEMBERS.items()
    ]
    assert {(r.scale, r.field) for r in rows} == {(0.01, "PX_LAST")}
    # The shipped strip's pillars curve 490 does not quote are gone, not kept beneath.
    shipped = {r.locator for r in Mapping.load().pillars("USD-SOFR-OIS")}
    assert {"11Y", "35Y", "45Y"} <= shipped
    assert not {"11Y", "35Y", "45Y"} & {r.locator for r in rows}


def test_curve_490_builds_usd_from_swaps_alone_and_leaves_every_other_key_alone():
    mine, shipped = Mapping.load(CURVE_490), Mapping.load()
    recipes = {r.key: r for r in mine.answerable_recipes()}
    assert list(recipes["USD"].discount) == [("swaps", "USD-SOFR-OIS")]
    assert dict(recipes["USD"].projection) == {"SOFR": "telescoping"}
    others = {r.key: r for r in shipped.answerable_recipes() if r.key != "USD"}
    assert {k: v for k, v in recipes.items() if k != "USD"} == others
    for template in ("EUR-ESTR-OIS", "USD-SOFR-3M-FUT", "EUR-USD-FXSWAP"):
        assert mine.pillars(template) == shipped.pillars(template)


def test_a_book_opting_in_asks_for_the_curve_490_strip_alone():
    swap = (
        hlx.templates.get("USD-SOFR-OIS")
        .swap(AS_OF)
        .with_maturity("1Y")
        .with_fixed_rate(0.046)
        .build()
    )
    book = hlx.Book().add("SWPM", swap, 1.0)
    for mapping, asked in [
        (CURVE_490, ["USD-SOFR-OIS"]),
        (None, ["USD-SOFR-3M-FUT", "USD-SOFR-DEPO", "USD-SOFR-MeetingOIS", "USD-SOFR-OIS"]),
    ]:
        source = BloombergSource(mapping=mapping, transport=FakeTransport())
        market = hlx.MarketContext(AS_OF).with_recipes_from(book, source)
        templates = sorted(set(market.demand(book).strips.to_dict()["template"]))
        assert templates == asked, mapping


def test_the_profile_composes_with_a_desk_overlay(tmp_path):
    desk = tmp_path / "desk.toml"
    desk.write_text('[strip."USD-SOFR-OIS".pillars]\n5Y = "DESK5 Curncy"\n', encoding="utf-8")
    rows = Mapping.load([CURVE_490, desk]).pillars("USD-SOFR-OIS")
    assert len(rows) == len(MEMBERS)
    assert {r.locator: r.security for r in rows}["5Y"] == "DESK5 Curncy"


def test_the_cache_preserves_the_curve_profile(monkeypatch):
    import helixio_connect.bloomberg.source as source_module
    from helixio_connect import synthetic_transport

    day = datetime.date(2026, 11, 13)
    monkeypatch.setattr(source_module, "_today", lambda: day + datetime.timedelta(days=3))
    mapping = Mapping.load(CURVE_490)
    live = BloombergSource(mapping, transport=synthetic_transport(day, mapping))
    fetched = hlx.MarketContext(day).with_data_source(live).fetch([("discount", "USD")])
    live.transport.requests.clear()
    assert [r.locator for r in live.mapping.pillars("USD-SOFR-OIS")] == list(MEMBERS)
    cached = hlx.MarketContext(day).with_data_source(live).fetch([("discount", "USD")])
    assert not live.transport.requests
    curve, again = fetched.curve("discount(USD)"), cached.curve("discount(USD)")
    assert again.parameter_count() == curve.parameter_count() == len(MEMBERS)
    later = datetime.date(2056, 11, 13)
    assert again.discount(later) == curve.discount(later)
