"""The mapping: loading, layering, resolving, validating and converting."""

import pickle
from pathlib import Path

import pytest

from helixio_connect import Mapping, MappingError
from helixio_connect.bloomberg.mapping import shipped_files

BASE = """
[[strip]]
template = "USD-SOFR-OIS"
locator = "5Y"
security = "BASE5 Curncy"
scale = 0.01

[[strip]]
template = "USD-SOFR-OIS"
locator = "10Y"
security = "BASE10 Curncy"
scale = 0.01

[[fixing]]
series = "USD-SOFR"
security = "BASEFIX Index"
field = "PX_SETTLE"
scale = 0.01

[[fx]]
pair = "EUR/USD"
security = "EURUSD Curncy"

[[recipe]]
key = "USD"
currency = "USD"
discount = [["swaps", "USD-SOFR-OIS"]]
projection = { SOFR = "telescoping" }
"""


def write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def layered(tmp_path, overlay):
    return Mapping.load(
        [write(tmp_path, "base.toml", BASE), write(tmp_path, "desk.toml", overlay)],
        shipped=False,
    )


# resolution


def test_a_strip_pillar_resolves_to_its_security_field_and_scale():
    row = Mapping.from_toml(BASE).pillar("USD-SOFR-OIS", "5Y")
    assert (row.security, row.field, row.scale) == ("BASE5 Curncy", "PX_LAST", 0.01)
    assert row.date_field == "LAST_UPDATE_DT"


def test_a_fixing_series_resolves_to_the_security_whose_history_holds_it():
    row = Mapping.from_toml(BASE).fixing("USD-SOFR")
    assert (row.security, row.field, row.scale) == ("BASEFIX Index", "PX_SETTLE", 0.01)


def test_a_currency_pair_resolves_and_its_scale_defaults_to_one():
    row = Mapping.from_toml(BASE).fx("EUR/USD")
    assert (row.security, row.scale) == ("EURUSD Curncy", 1.0)


def test_an_unmapped_key_resolves_to_nothing():
    mapping = Mapping.from_toml(BASE)
    assert mapping.pillars("EUR-ESTR-OIS") == []
    assert mapping.pillar("USD-SOFR-OIS", "30Y") is None
    assert mapping.fixing("EUR-ESTR") is None
    assert mapping.fx("GBP/USD") is None
    assert mapping.recipe("EUR") is None


def test_pillars_come_back_in_file_order():
    assert [r.locator for r in Mapping.from_toml(BASE).pillars("USD-SOFR-OIS")] == ["5Y", "10Y"]


def test_an_overlay_row_replaces_the_row_beneath_it(tmp_path):
    mapping = layered(
        tmp_path,
        """
        [[strip]]
        template = "USD-SOFR-OIS"
        locator = "5Y"
        security = "DESK5 Curncy"
        scale = 0.01
        """,
    )
    row = mapping.pillar("USD-SOFR-OIS", "5Y")
    assert row.security == "DESK5 Curncy" and row.source.endswith("desk.toml")
    assert mapping.pillar("USD-SOFR-OIS", "10Y").security == "BASE10 Curncy"
    assert [r.locator for r in mapping.pillars("USD-SOFR-OIS")] == ["5Y", "10Y"]


def test_an_overlay_adds_a_key_the_base_lacks(tmp_path):
    mapping = layered(
        tmp_path,
        """
        [[strip]]
        template = "JPY-TONA-OIS"
        locator = "1Y"
        security = "DESKJPY1 Curncy"
        scale = 0.01

        [[recipe]]
        key = "JPY"
        currency = "JPY"
        discount = [["swaps", "JPY-TONA-OIS"]]
        projection = { TONA = "telescoping" }
        """,
    )
    assert [r.security for r in mapping.pillars("JPY-TONA-OIS")] == ["DESKJPY1 Curncy"]
    assert mapping.templates() == {"USD-SOFR-OIS", "JPY-TONA-OIS"}
    assert {r.key for r in mapping.recipes()} == {"USD", "JPY"}


def test_the_user_overlay_outranks_the_shipped_mapping(tmp_path):
    overlay = write(
        tmp_path,
        "desk.toml",
        """
        [[strip]]
        template = "USD-SOFR-OIS"
        locator = "5Y"
        security = "DESK5 Curncy"
        scale = 0.01
        """,
    )
    shipped, mine = Mapping.load(), Mapping.load(overlay)
    assert shipped.pillar("USD-SOFR-OIS", "5Y").security != "DESK5 Curncy"
    assert mine.pillar("USD-SOFR-OIS", "5Y").security == "DESK5 Curncy"
    assert len(mine.rows()) == len(shipped.rows())


def test_every_row_is_listed_with_the_file_it_came_from(tmp_path):
    mapping = layered(
        tmp_path,
        """
        [[fx]]
        pair = "GBP/USD"
        security = "GBPUSD Curncy"
        """,
    )
    listed = [
        (r.kind, r.key, r.security, r.field, r.scale, Path(r.source).name) for r in mapping.rows()
    ]
    assert listed == [
        ("strip", "USD-SOFR-OIS:5Y", "BASE5 Curncy", "PX_LAST", 0.01, "base.toml"),
        ("strip", "USD-SOFR-OIS:10Y", "BASE10 Curncy", "PX_LAST", 0.01, "base.toml"),
        ("fixing", "USD-SOFR", "BASEFIX Index", "PX_SETTLE", 0.01, "base.toml"),
        ("fx", "EUR/USD", "EURUSD Curncy", "PX_LAST", 1.0, "base.toml"),
        ("fx", "GBP/USD", "GBPUSD Curncy", "PX_LAST", 1.0, "desk.toml"),
    ]


def test_a_mapping_survives_a_pickle():
    mapping = Mapping.from_toml(BASE)
    assert pickle.loads(pickle.dumps(mapping)) == mapping


# --- recipes --------------------------------------------------------------------


def test_a_recipe_is_cut_down_to_the_templates_that_have_rows():
    mapping = Mapping.from_toml(
        BASE
        + """
        [[recipe]]
        key = "EUR"
        currency = "EUR"
        discount = [["swaps", "EUR-ESTR-OIS"]]
        projection = { ESTR = "telescoping", EURIBOR = "EUR-EURIBOR-3M-IRS" }
        """
    )
    answerable = {r.key: r for r in mapping.answerable_recipes()}
    assert set(answerable) == {"USD"}, "EUR has no mapped discount template, so it is dropped"
    assert answerable["USD"].discount == (("swaps", "USD-SOFR-OIS"),)


# validation


def refused(text, source="desk.toml"):
    with pytest.raises(MappingError) as caught:
        Mapping.from_toml(text, source)
    return str(caught.value)


def test_an_unknown_template_is_refused_naming_the_file_row_and_code():
    message = refused(
        BASE
        + """
        [[strip]]
        template = "USD-NOPE-OIS"
        locator = "5Y"
        security = "X Curncy"
        scale = 0.01
        """
    )
    assert "desk.toml" in message and "strip row 3" in message and "USD-NOPE-OIS" in message


def test_an_unparseable_locator_is_refused_naming_the_file_and_row():
    message = refused(
        """
        [[strip]]
        template = "USD-SOFR-OIS"
        locator = "banana"
        security = "X Curncy"
        scale = 0.01
        """
    )
    assert "desk.toml" in message and "strip row 1" in message and "banana" in message


@pytest.mark.parametrize("scale", ["0", "-0.01", '"0.01"', "nan", "true"])
def test_a_scale_that_is_not_a_positive_number_is_refused(scale):
    message = refused(
        f"""
        [[fixing]]
        series = "USD-SOFR"
        security = "X Index"
        scale = {scale}
        """
    )
    assert "desk.toml" in message and "fixing row 1" in message and "scale" in message


def test_a_missing_scale_is_refused():
    message = refused(
        """
        [[strip]]
        template = "USD-SOFR-OIS"
        locator = "5Y"
        security = "X Curncy"
        """
    )
    assert "strip row 1" in message and "scale" in message


def test_two_rows_sharing_a_key_in_one_file_are_refused_naming_both():
    message = refused(
        BASE
        + """
        [[strip]]
        template = "USD-SOFR-OIS"
        locator = "5Y"
        security = "AGAIN Curncy"
        scale = 0.01
        """
    )
    assert "desk.toml" in message and "rows 1 and 3" in message and "USD-SOFR-OIS:5Y" in message


def test_the_same_key_in_two_files_is_layering_not_a_duplicate(tmp_path):
    assert layered(tmp_path, BASE).pillar("USD-SOFR-OIS", "5Y").source.endswith("desk.toml")


def test_an_unknown_fixing_series_is_refused():
    message = refused(
        """
        [[fixing]]
        series = "USD-NOPE"
        security = "X Index"
        scale = 0.01
        """
    )
    assert "fixing row 1" in message and "USD-NOPE" in message
    assert "rate index helixio registers" in message and "FX- and two currency codes" in message


@pytest.mark.parametrize("series", ["FX-USDKRW", "FX-USDTHB", "FX-EURUSD"])
def test_an_fx_fixing_series_is_accepted(series):
    mapping = Mapping.from_toml(f'[fixing]\n"{series}" = {{ security = "X Index", scale = 1 }}\n')
    row = mapping.fixing(series)
    assert (row.key, row.security, row.scale) == (series, "X Index", 1.0)


def test_an_fx_fixing_series_is_kept_as_written_not_folded_to_its_quotation():
    mapping = Mapping.from_toml(
        '[fixing]\n"FX-CADUSD" = { security = "A Index", scale = 1 }\n'
        '"FX-USDCAD" = { security = "B Index", scale = 1 }\n'
    )
    assert mapping.fixing("FX-CADUSD").security == "A Index"
    assert mapping.fixing("FX-USDCAD").security == "B Index"


@pytest.mark.parametrize("series", ["FX-USDUSD", "FX-usdkrw", "FX-USD", "FX-USD/KRW", "FX-USDKRWX"])
def test_a_malformed_fx_fixing_series_is_refused(series):
    message = refused(f'[fixing]\n"{series}" = {{ security = "X Index", scale = 1 }}\n')
    assert "desk.toml" in message and series in message
    assert "rate index helixio registers" in message and "FX- and two currency codes" in message


def test_a_pair_helixio_never_asks_for_is_refused_naming_its_spelling():
    message = refused(
        """
        [[fx]]
        pair = "USD/EUR"
        security = "USDEUR Curncy"
        """
    )
    assert "fx row 1" in message and "EUR/USD" in message


def test_a_misspelt_entry_is_refused():
    message = refused(
        """
        [[fx]]
        pair = "EUR/USD"
        secuirty = "EURUSD Curncy"
        """
    )
    assert "fx row 1" in message and "secuirty" in message


def test_a_recipe_helixio_refuses_is_refused_naming_the_row():
    message = refused(
        """
        [[recipe]]
        key = "USD"
        currency = "USD"
        discount = [["swaps", "USD-NOPE-OIS"]]
        """
    )
    assert "recipe row 1" in message and "USD-NOPE-OIS" in message


def test_invalid_toml_is_refused_naming_the_file():
    assert "desk.toml" in refused("[[strip]\n")


# FX-swap rows and conversions

POINTS = """
[[strip]]
template = "EUR-USD-FXSWAP"
locator = "1M"
security = "EUR1M Curncy"
scale = 1.0
quote = "points"
divisor = 10000.0
pair = "EUR/USD"
"""


def test_a_percent_quote_is_scaled_to_a_decimal():
    row = Mapping.from_toml(BASE).pillar("USD-SOFR-OIS", "5Y")
    assert row.convert(3.95) == pytest.approx(0.0395, abs=1e-15)


def test_a_points_quote_becomes_the_far_outright():
    row = Mapping.from_toml(POINTS).pillar("EUR-USD-FXSWAP", "1M")
    assert row.convert(42.0, spot=1.1000) == pytest.approx(1.1042, abs=1e-12)


def test_an_outright_quote_passes_through():
    row = Mapping.from_toml(
        POINTS.replace(
            'quote = "points"\ndivisor = 10000.0\npair = "EUR/USD"', 'quote = "outright"'
        )
    ).pillar("EUR-USD-FXSWAP", "1M")
    assert row.convert(1.1042) == 1.1042
    assert row.convert(1.1042, spot=1.1000) == 1.1042


def test_a_points_quote_without_its_spot_cannot_be_converted():
    row = Mapping.from_toml(POINTS).pillar("EUR-USD-FXSWAP", "1M")
    with pytest.raises(ValueError, match="spot"):
        row.convert(42.0)


def test_an_fx_swap_row_must_state_its_quote_form():
    message = refused(POINTS.replace('quote = "points"\n', ""))
    assert "strip row 1" in message and "points" in message and "outright" in message


def test_a_points_row_must_state_its_divisor_and_pair():
    assert "divisor" in refused(POINTS.replace("divisor = 10000.0\n", ""))
    assert "pair" in refused(POINTS.replace('pair = "EUR/USD"\n', ""))


NDF_STRIP = """
[strip."TWD-USD-NDF"]
pair = "USD/TWD"
scale = 1.0

[strip."TWD-USD-NDF".pillars]
1M = "NTN+1M Curncy"
"""


def test_an_ndf_pillar_may_name_its_pair_and_takes_no_quote_form():
    row = Mapping.from_toml(NDF_STRIP).pillar("TWD-USD-NDF", "1M")
    assert (row.security, row.pair, row.quote, row.divisor) == (
        "NTN+1M Curncy",
        "USD/TWD",
        None,
        None,
    )
    assert row.convert(31.5) == 31.5


@pytest.mark.parametrize("setting", ['quote = "points"', 'quote = "outright"', "divisor = 1.0"])
def test_a_quote_form_on_an_ndf_strip_is_refused(setting):
    message = refused(NDF_STRIP.replace("scale = 1.0", f"scale = 1.0\n{setting}"))
    assert "desk.toml" in message and "strip TWD-USD-NDF" in message
    assert "outright ticker" in message
    pillar = refused(
        NDF_STRIP.replace('"NTN+1M Curncy"', '{ security = "NTN1M Curncy", quote = "points" }')
    )
    assert "desk.toml" in pillar and "TWD-USD-NDF" in pillar and "pillar 1M" in pillar


def test_a_quote_form_on_another_family_is_refused():
    message = refused(
        """
        [[strip]]
        template = "USD-SOFR-OIS"
        locator = "5Y"
        security = "X Curncy"
        scale = 0.01
        quote = "points"
        """
    )
    assert "FX-swap" in message and "OIS" in message


@pytest.mark.parametrize(
    "text",
    [
        '[[strip]]\ntemplate = "USD-SOFR-OIS"\nlocator = "5Y"\nsecurity = "X Curncy"\n'
        "scale = 0.01\nrange = [-2.0, 15.0]\n",
        '[[fixing]]\nseries = "USD-SOFR"\nsecurity = "X Index"\nscale = 0.01\nrange = [0, 9]\n',
        '[[fx]]\npair = "EUR/USD"\nsecurity = "EURUSD Curncy"\nrange = [0.2, 4.0]\n',
        '[[equity]]\nname = "ACME"\nsecurity = "ACME LN Equity"\nrange = [1, 2]\n',
        '[[future]]\nfamily = "CBOT-ZN"\nsecurity = "TY{month}{year} Comdty"\nrange = [80, 160]\n',
        '[strip."USD-SOFR-OIS"]\nscale = 0.01\nrange = [-2.0, 15.0]\n',
        '[strip."USD-SOFR-OIS".pillars]\n5Y = { security = "X Curncy", range = [-2.0, 15.0] }\n',
        '[fx]\n"EUR/USD" = { security = "EURUSD Curncy", range = [0.2, 4.0] }\n',
    ],
)
def test_a_range_is_refused_saying_ranges_were_removed(text):
    message = refused(text)
    assert "desk.toml" in message and "ranges are no longer part of the mapping" in message


# --- the grouped form -------------------------------------------------------------

GROUPED = """
[strip."USD-SOFR-OIS"]
scale = 0.01

[strip."USD-SOFR-OIS".pillars]
5Y = "BASE5 Curncy"
10Y = { security = "BASE10 Curncy", field = "PX_MID" }

[fixing]
"USD-SOFR" = { security = "BASEFIX Index", field = "PX_SETTLE", scale = 0.01 }

[fx]
"EUR/USD" = "EURUSD Curncy"
"GBP/USD" = { security = "GBPUSD Curncy", scale = 0.01 }
"""

FORWARDS = """
[strip."EUR-USD-FXSWAP"]
quote = "outright"
pair = "EUR/USD"
scale = 1.0

[strip."EUR-USD-FXSWAP".pillars]
1M = "EUR1M Curncy"
3M = "EUR3M Curncy"
"""


def test_pillars_inherit_their_templates_settings():
    mapping = Mapping.from_toml(GROUPED)
    five, ten = mapping.pillars("USD-SOFR-OIS")
    assert (five.locator, five.security, five.scale, five.field) == (
        "5Y",
        "BASE5 Curncy",
        0.01,
        "PX_LAST",
    )
    assert (ten.locator, ten.scale) == ("10Y", 0.01)


def test_a_pillar_states_a_setting_of_its_own():
    five, ten = Mapping.from_toml(GROUPED).pillars("USD-SOFR-OIS")
    assert (five.field, ten.field) == ("PX_LAST", "PX_MID")


def test_a_spot_and_a_fixing_are_one_entry_each():
    mapping = Mapping.from_toml(GROUPED)
    assert (mapping.fx("EUR/USD").security, mapping.fx("EUR/USD").scale) == ("EURUSD Curncy", 1.0)
    assert mapping.fx("GBP/USD").scale == 0.01
    fixing = mapping.fixing("USD-SOFR")
    assert (fixing.security, fixing.field, fixing.scale) == ("BASEFIX Index", "PX_SETTLE", 0.01)


def test_the_grouped_form_resolves_as_the_row_form_does():
    def stated(mapping):
        return [(r.kind, r.key, r.security, r.scale, r.template, r.locator) for r in mapping.rows()]

    rows = BASE.replace('security = "EURUSD Curncy"', 'security = "EURUSD Curncy"\n').split(
        "[[recipe]]"
    )[0]
    grouped = GROUPED.split('"GBP/USD"')[0]
    assert stated(Mapping.from_toml(grouped)) == stated(Mapping.from_toml(rows))


def test_a_grouped_entry_says_where_it_is():
    mapping = Mapping.from_toml(GROUPED, "desk.toml")
    assert (
        mapping.pillar("USD-SOFR-OIS", "5Y").where() == "desk.toml, strip USD-SOFR-OIS, pillar 5Y"
    )
    assert mapping.fx("EUR/USD").where() == "desk.toml, fx EUR/USD"
    assert mapping.fixing("USD-SOFR").where() == "desk.toml, fixing USD-SOFR"


def test_a_template_may_state_settings_and_no_pillars():
    assert Mapping.from_toml('[strip."USD-SOFR-OIS"]\nscale = 0.01\n').rows() == []


def test_the_grouped_form_is_refused_naming_the_template_and_the_pillar():
    message = refused('[strip."USD-SOFR-OIS"]\nscale = 0.01\npillars = { banana = "X Curncy" }\n')
    assert "desk.toml, strip USD-SOFR-OIS, pillar banana" in message
    assert "USD-NOPE-OIS" in refused('[strip."USD-NOPE-OIS"]\nscale = 0.01\n')
    assert "scael" in refused('[strip."USD-SOFR-OIS"]\nscael = 0.01\n')
    assert "sclae" in refused(
        '[strip."USD-SOFR-OIS".pillars]\n5Y = { security = "X", sclae = 1 }\n'
    )
    assert "fx USD/EUR" in refused('[fx]\n"USD/EUR" = "USDEUR Curncy"\n')
    assert "no scale" in refused('[fixing]\n"USD-SOFR" = "SOFRRATE Index"\n')
    assert "FX-swap" in refused('[strip."USD-SOFR-OIS"]\nscale = 0.01\nquote = "points"\n')
    assert "[[equity]]" in refused('[equity]\nACME = "ACME LN Equity"\n')


# --- settings across layers -----------------------------------------------------------


def over(tmp_path, base, overlay):
    return Mapping.load(
        [write(tmp_path, "base.toml", base), write(tmp_path, "desk.toml", overlay)],
        shipped=False,
    )


POINTS_SWITCH = """
[strip."EUR-USD-FXSWAP"]
quote = "points"
divisor = 10000.0
"""


def test_one_overlay_table_switches_a_strip_to_points(tmp_path):
    mapping = over(tmp_path, FORWARDS, POINTS_SWITCH)
    rows = mapping.pillars("EUR-USD-FXSWAP")
    assert [(r.locator, r.security) for r in rows] == [
        ("1M", "EUR1M Curncy"),
        ("3M", "EUR3M Curncy"),
    ]
    assert {(r.quote, r.divisor, r.pair) for r in rows} == {("points", 10000.0, "EUR/USD")}
    assert all(r.source.endswith("base.toml") for r in rows), "the security's file"
    assert rows[0].convert(42.0, spot=1.1000) == pytest.approx(1.1042, abs=1e-12)


def test_a_pillars_own_setting_outranks_an_overlays_template_setting(tmp_path):
    base = GROUPED.replace('5Y = "BASE5 Curncy"', '5Y = { security = "BASE5 Curncy", scale = 1.0 }')
    mapping = over(tmp_path, base, '[strip."USD-SOFR-OIS"]\nscale = 0.0001\n')
    five, ten = mapping.pillars("USD-SOFR-OIS")
    assert (five.scale, ten.scale) == (1.0, 0.0001)


def test_an_overlay_pillar_keeps_what_the_pillar_beneath_it_stated(tmp_path):
    mapping = over(tmp_path, GROUPED, '[strip."USD-SOFR-OIS".pillars]\n10Y = "DESK10 Curncy"\n')
    ten = mapping.pillar("USD-SOFR-OIS", "10Y")
    assert (ten.security, ten.field, ten.scale) == ("DESK10 Curncy", "PX_MID", 0.01)
    assert ten.source.endswith("desk.toml")
    assert [r.locator for r in mapping.pillars("USD-SOFR-OIS")] == ["5Y", "10Y"]


def test_a_row_inherits_what_it_does_not_state_from_its_template(tmp_path):
    row = """
    [[strip]]
    template = "USD-SOFR-OIS"
    locator = "30Y"
    security = "DESK30 Curncy"
    """
    thirty = over(tmp_path, GROUPED, row).pillar("USD-SOFR-OIS", "30Y")
    assert (thirty.security, thirty.scale) == ("DESK30 Curncy", 0.01)
    assert "strip row 1" in thirty.where()


def test_a_pillar_with_no_scale_in_any_file_is_refused_naming_it():
    message = refused('[strip."USD-SOFR-OIS".pillars]\n5Y = "X Curncy"\n')
    assert "desk.toml, strip USD-SOFR-OIS, pillar 5Y" in message and "no scale" in message


def test_points_with_no_divisor_in_any_file_are_refused_naming_the_template(tmp_path):
    with pytest.raises(MappingError) as caught:
        over(tmp_path, FORWARDS, '[strip."EUR-USD-FXSWAP"]\nquote = "points"\n')
    message = str(caught.value)
    assert "base.toml, strip EUR-USD-FXSWAP, pillar 1M" in message and "divisor" in message
    assert "desk.toml" in message, "the file that stated points for the template"


def test_an_fx_swap_pillar_with_no_quote_form_in_any_file_is_refused():
    message = refused(FORWARDS.replace('quote = "outright"\n', ""))
    assert "EUR-USD-FXSWAP" in message and "points" in message and "outright" in message


def test_an_outright_stated_over_points_drops_the_divisor(tmp_path):
    points = FORWARDS.replace('quote = "outright"', 'quote = "points"\ndivisor = 10000.0')
    mapping = over(tmp_path, points, '[strip."EUR-USD-FXSWAP"]\nquote = "outright"\n')
    assert {(r.quote, r.divisor) for r in mapping.pillars("EUR-USD-FXSWAP")} == {("outright", None)}
    assert "divisor" in refused('[strip."EUR-USD-FXSWAP"]\nquote = "outright"\ndivisor = 1.0\n')


# --- shipped files state each key once --------------------------------------------------


@pytest.mark.parametrize(
    ("second", "what"),
    [
        ('[strip."USD-SOFR-OIS".pillars]\n5Y = "AGAIN Curncy"\n', "USD-SOFR-OIS:5Y"),
        ('[strip."USD-SOFR-OIS"]\nscale = 0.01\n', "scale for USD-SOFR-OIS"),
        ('[fixing]\n"USD-SOFR" = { security = "AGAIN Index", scale = 0.01 }\n', "USD-SOFR"),
        ('[fx]\n"EUR/USD" = "AGAIN Curncy"\n', "EUR/USD"),
    ],
)
def test_a_key_stated_in_two_shipped_files_is_refused_naming_both(second, what):
    from helixio_connect.bloomberg.mapping import check_disjoint, parse

    documents = [parse(GROUPED, "curves/usd.toml"), parse(second, "curves/other.toml")]
    with pytest.raises(MappingError) as caught:
        check_disjoint(documents)
    message = str(caught.value)
    assert "curves/usd.toml" in message and "curves/other.toml" in message and what in message


def test_a_key_in_a_shipped_file_and_an_overlay_is_layering(tmp_path):
    overlay = write(tmp_path, "desk.toml", '[fx]\n"EUR/USD" = "DESK Curncy"\n')
    assert Mapping.load(overlay).fx("EUR/USD").security == "DESK Curncy"


# the shipped starter mapping


def test_every_shipped_file_loads_against_helixio():
    names = [name for name, _ in shipped_files()]
    assert names == [
        "credit/cds.toml",
        "credit/high_yield.toml",
        "credit/investment_grade.toml",
        "credit/sovereigns.toml",
        "curves/basis.toml",
        "curves/deposits.toml",
        "curves/fras.toml",
        "curves/futures.toml",
        "curves/irs.toml",
        "curves/meetings.toml",
        "curves/nds.toml",
        "curves/ois.toml",
        "curves/recipes.toml",
        "fixings/fx-listed.toml",
        "fixings/fx.toml",
        "fixings/inflation.toml",
        "fixings/rates.toml",
        "fx/forwards.toml",
        "fx/ndf.toml",
        "fx/spot.toml",
        "fx/vols.toml",
        "securities.toml",
    ]
    # A file of single names states the names alone: what each reads is the
    # default credit/cds.toml states, so it loads over that file.
    defaults = ("credit/cds.toml", dict(shipped_files())["credit/cds.toml"])
    names = {f"credit/{file}.toml" for file in ("sovereigns", "investment_grade", "high_yield")}
    for name, text in shipped_files():
        if name in names:
            Mapping.from_documents([defaults, (name, text)])
        else:
            Mapping.from_toml(text, name)
    assert len(Mapping.load().rows()) > 150


#: The strips shipped for a recipe of the user's own: no shipped recipe reads them.
UNREAD_BY_RECIPES = {
    "USD-EFFR-OIS",
    "CHF-SARON-3M-FUT",
    "CAD-CORRA-3M-FUT",
    "USD-SOFR-1M-FUT",
    "USD-EFFR-1M-FUT",
    "EUR-EURIBOR-3M-FUT",
    "EUR-EURIBOR-3M-FRA",
    "EUR-EURIBOR-6M-FRA",
    "EUR-ESTR-EURIBOR-BASIS",
    "CAD-USD-CORRA-SOFR-BASIS",
    "AUD-BBSW-6M-IRS",
    "SEK-STIBOR-3M-IRS",
    "GBP-USD-SONIA-SOFR-BASIS",
    "EUR-EURIBOR-3M-6M-BASIS",
    "HKD-HIBOR-3M-IRS",
    "CNH-HIBOR-3M-IRS",
    "INR-MIBOR-NDS",
    "CNY-REPO-NDS",
    "TWD-TAIBOR-NDS",
    "CLP-ICP-NDS",
    "COP-IBR-NDS",
    "MYR-KLIBOR-NDS",
    "THB-THOR-NDS",
    "TRY-USD-CCS",
    "CNY-SHIBOR-3M-IRS",
    "SAR-SAIBOR-3M-IRS",
}


def test_the_shipped_mapping_covers_the_starter_set():
    mapping = Mapping.load()
    assert mapping.templates() == {
        "USD-SOFR-DEPO",
        "USD-SOFR-MeetingOIS",
        "USD-SOFR-3M-FUT",
        "USD-SOFR-OIS",
        *(
            f"{ccy}-{index}-{kind}"
            for ccy, index in (("GBP", "SONIA"), ("EUR", "ESTR"))
            for kind in ("DEPO", "MeetingOIS", "3M-FUT", "OIS")
        ),
        "EUR-EURIBOR-3M-IRS",
        "EUR-EURIBOR-6M-IRS",
        "EUR-USD-ESTR-SOFR-BASIS",
        *(f"{ccy}-USD-FXSWAP" for ccy in ("EUR", "GBP", "JPY", "ZAR", "TRY")),
        *(f"{ccy}-USD-NDF" for ccy in NDF_CURRENCIES),
        *OIS_ONLY.values(),
        *EM_OIS.values(),
        "EUR-USD-FXVOL",
        *UNREAD_BY_RECIPES,
        "KRW-KOFR-OIS",
        "KRW-CD-NDS",
        "ZAR-JIBAR-3M-IRS",
    }
    assert {r.key for r in mapping.answerable_recipes()} == {
        "USD",
        "EUR",
        "GBP",
        "ZAR",
        "EUR-CSA-USD",
        "EGP-CSA-USD",
        "PEN-CSA-USD",
        *(f"{ccy}-CSA-USD" for ccy in ("GBP", "JPY", "ZAR", "TRY")),
        *(f"{ccy}-CSA-USD" for ccy in ("ARS", "KZT", "VND", "NGN", "UAH", "KES")),
    }
    for series in ("USD-SOFR", "EUR-ESTR", "GBP-SONIA"):
        assert mapping.fixing(series) is not None
    g10 = {"USD", "EUR", "JPY", "GBP", "CHF", "AUD", "NZD", "CAD", "SEK", "NOK"}
    pairs = [r.key for r in mapping.rows() if r.kind == "fx"]
    among_g10 = [p for p in pairs if set(p.split("/")) <= g10]
    assert len(among_g10) == 45 and {c for p in among_g10 for c in p.split("/")} == g10
    assert set(pairs) - set(among_g10) == {f"USD/{ccy}" for ccy in (*NDF_CURRENCIES, "ZAR", "TRY")}


def test_every_shipped_recipe_names_only_mapped_templates():
    mapping = Mapping.load()
    for recipe in mapping.recipes():
        assert set(recipe.templates()) <= mapping.templates(), recipe.where()


#: The helper families a shipped strip file may hold. A family not listed here
#: has no file yet: whoever first maps it adds the file to this table.
STRIP_FILES = {
    "curves/ois.toml": {"OIS"},
    "curves/irs.toml": {"IRS"},
    "curves/basis.toml": {"cross-currency swap", "tenor basis swap"},
    "curves/deposits.toml": {"deposit"},
    "curves/meetings.toml": {"meeting-date OIS"},
    "curves/futures.toml": {"rate future"},
    "curves/fras.toml": {"FRA"},
    "fx/forwards.toml": {"FX swap"},
    "fx/ndf.toml": {"NDF"},
    "curves/nds.toml": {"NDS"},
    "fx/vols.toml": {"FX vol"},
}


def layout_faults(name, text):
    """What a shipped file holds that its place in the tree does not allow."""
    import helixio as hlx

    from helixio_connect.bloomberg.mapping import parse

    document = parse(text, name)
    families = {p.family for p in document.pillars}
    families |= {hlx.templates.get(s.template).family().label() for s in document.templates}
    kinds = {r.kind for r in document.rows}
    allowed_families: set[str] = STRIP_FILES.get(name, set())
    if name in STRIP_FILES:
        allowed_kinds: set[str] = set()
    elif name == "fx/spot.toml":
        allowed_kinds = {"fx"}
    elif name.startswith("fixings/"):
        allowed_kinds = {"fixing"}
    elif name == "securities.toml":
        allowed_kinds = {"equity", "future"}
    else:
        allowed_kinds = set()
    faults = [f"{name}: a {family} strip" for family in sorted(families - allowed_families)]
    faults += [f"{name}: a {kind} row" for kind in sorted(kinds - allowed_kinds)]
    if document.recipes and name != "curves/recipes.toml":
        faults.append(f"{name}: a recipe")
    if document.entries and name != "securities.toml":
        faults.append(f"{name}: a table entry")
    if document.credit and not name.startswith("credit/"):
        faults.append(f"{name}: a credit entry")
    return faults


def test_the_shipped_tree_is_laid_out_by_helper_family():
    files = dict(shipped_files())
    faults = [fault for name, text in files.items() for fault in layout_faults(name, text)]
    assert faults == []
    from helixio_connect.bloomberg.mapping import parse

    recipes = parse(files["curves/recipes.toml"], "curves/recipes.toml")
    assert len(recipes.recipes) == len(Mapping.load().recipes()) == 17


DEPOSIT = """
[strip."USD-SOFR-DEPO"]
scale = 0.01

[strip."USD-SOFR-DEPO".pillars]
1W = "DEPO Curncy"
"""


def test_a_deposit_strip_belongs_in_the_deposits_file_and_nowhere_else():
    assert layout_faults("curves/deposits.toml", DEPOSIT) == []
    others = [name for name, _ in shipped_files() if name != "curves/deposits.toml"]
    for name in [*others, "curves/short-end.toml"]:
        assert f"{name}: a deposit strip" in layout_faults(name, DEPOSIT), name


def test_no_shipped_pillar_states_a_setting_of_its_own():
    from helixio_connect.bloomberg.mapping import parse

    own = [
        p.where() for name, text in shipped_files() for p in parse(text, name).pillars if p.settings
    ]
    assert own == [], "an overlay's template setting must reach every shipped pillar"


def test_a_shipped_row_names_its_file_by_its_path():
    mapping = Mapping.load()
    assert mapping.pillar("USD-SOFR-OIS", "5Y").source == "curves/ois.toml"
    assert mapping.pillar("EUR-USD-FXSWAP", "1M").source == "fx/forwards.toml"
    assert mapping.fx("EUR/USD").where() == "fx/spot.toml, fx EUR/USD"
    assert mapping.fixing("USD-SOFR").source == "fixings/rates.toml"
    assert mapping.recipe("EUR-CSA-USD").source == "curves/recipes.toml"


NDF_CURRENCIES = (
    "KRW", "INR", "TWD", "BRL", "CNY", "IDR", "EGP", "CLP", "COP", "MYR", "PHP", "PEN",
    "ARS", "KZT", "VND", "NGN", "UAH", "KES",
)  # fmt: skip
#: The thin NDFs, 1M to 1Y only.
THIN_NDFS = ("ARS", "KZT", "VND", "NGN", "UAH", "KES")
#: The NDF currencies helixio has no recipe for, so the mapping states one.
NDF_STATED_RECIPES = ("EGP", "PEN", *THIN_NDFS)
NDF_TENORS = ["1W", "1M", "2M", "3M", "6M", "9M", "1Y", "2Y"]
#: The tenors Bloomberg carries no outright for, left out of a currency's strip.
NDF_LEFT_OUT = {
    "BRL": {"1W"},
    "CLP": {"1W", "3M", "6M", "9M", "2Y"},
    "PEN": {"2Y"},
    **{ccy: {"1W", "2Y"} for ccy in THIN_NDFS},
}


def test_each_ndf_currency_has_its_outright_strip_and_its_spot():
    mapping = Mapping.load()
    for ccy in NDF_CURRENCIES:
        rows = mapping.pillars(f"{ccy}-USD-NDF")
        expected = [t for t in NDF_TENORS if t not in NDF_LEFT_OUT.get(ccy, set())]
        assert [r.locator for r in rows] == expected, ccy
        assert all("+" in r.security and r.source == "fx/ndf.toml" for r in rows), ccy
        assert {(r.pair, r.quote, r.scale) for r in rows} == {(f"USD/{ccy}", None, 1.0)}
        assert mapping.fx(f"USD/{ccy}").security == f"USD{ccy} Curncy"
    assert mapping.pillar("TWD-USD-NDF", "1Y").security == "NTN+12M Curncy"


def test_the_only_ndf_recipes_stated_are_the_ones_helixio_lacks():
    recipes = {r.key: r for r in Mapping.load().recipes()}
    for ccy in NDF_STATED_RECIPES:
        assert recipes[f"{ccy}-CSA-USD"].discount == (("ndf", f"{ccy}-USD-NDF"),)
        assert recipes[f"{ccy}-CSA-USD"].source == "curves/recipes.toml"
    assert not any(
        f"{ccy}-CSA-USD" in recipes for ccy in NDF_CURRENCIES if ccy not in NDF_STATED_RECIPES
    )


RATE_FIXINGS = {
    "USD-SOFR": "SOFRRATE Index",
    "EUR-ESTR": "ESTRON Index",
    "EUR-EURIBOR-3M": "EUR003M Index",
    "GBP-SONIA": "SONIO/N Index",
    "USD-EFFR": "FEDL01 Index",
    "USD-SOFR-TERM-3M": "TSFR3M Index",
    "EUR-EURIBOR-1M": "EUR001M Index",
    "EUR-EURIBOR-6M": "EUR006M Index",
    "JPY-TONA": "MUTKCALM Index",
    "JPY-TIBOR-6M": "TI0006M Index",
    "CHF-SARON": "SRFXON3 Index",
    "CAD-CORRA": "CAONREPO Index",
    "AUD-AONIA": "RBACOR Index",
    "AUD-BBSW-6M": "BBSW6M Index",
    "SEK-SWESTR": "SWESTR Index",
    "SEK-STIBOR-3M": "STIB3M Index",
    "NOK-NOWA": "NOWA Index",
}
WM_PAIRS = (
    "EURUSD",
    "GBPUSD",
    "AUDUSD",
    "NZDUSD",
    "USDJPY",
    "USDCHF",
    "USDCAD",
    "USDSEK",
    "USDNOK",
    "USDDKK",
    "EURCZK",
)
NDF_FIXINGS = {
    "FX-USDKRW": "KOBRUSD Index",
    "FX-USDINR": "INRRATE Index",
    "FX-USDTWD": "TRY11 Index",
    "FX-USDBRL": "BZLABZLA Index",
    "FX-USDCNY": "CNYMUSD Index",
    "FX-USDIDR": "JISDOR Index",
    "FX-USDEGP": "CBER12PM Index",
}


def shipped_fixings(name):
    return {r.key: r for r in Mapping.load().rows() if r.kind == "fixing" and r.source == name}


#: The overnight fixings the emerging-market swaps-only curves telescope on.
EM_FIXINGS = {
    "DKK-DESTR": "DESTR Index",
    "ZAR-ZARONIA": "ZARONIA Index",
    "ILS-SHIR": "SHIRON Index",
    "SGD-SORA": "SIBCSORA Index",
    "THB-THOR": "TTHORON Index",
    "INR-MIBOR": "IN00O/N Index",
    "TRY-TLREF": "BISTTREF Index",
}
#: The fixings of the KRW, HKD, ZAR and CNH strips: KOFR, 91-day CD, 3M HIBOR,
#: 3M JIBAR and 3M CNH HIBOR.
KRW_HKD_FIXINGS = {
    "KRW-KOFR": "KRFRRATE Index",
    "KRW-CD-3M": "KWCDC Index",
    "HKD-HIBOR-3M": "HIHD03M Index",
    "ZAR-JIBAR-3M": "JIBA3M Index",
    "CNH-HIBOR-3M": "HICNH3M Index",
}
#: The fixings of the NDS strips no shipped recipe reads.
NDS_FIXINGS = {
    "CNY-FR007-1W": "CNRR007 Index",
    "TWD-TAIBOR-3M": "TAIBOR3M Index",
    "BRL-CDI": "BZDIOVRA Index",
    "CLP-ICP": "CLICP Index",
    "COP-IBR": "COOVIBR Index",
    "MYR-KLIBOR-3M": "KLIB3M Index",
    "CNY-SHIBOR-3M": "SHIF3M Index",
    "SAR-SAIBOR-3M": "SAIB3M Index",
}


def test_the_rate_index_fixings_are_in_the_fixings_folder():
    rows = shipped_fixings("fixings/rates.toml")
    assert len(rows) == 17 + 7 + 5 + len(NDS_FIXINGS)
    assert {series: row.security for series, row in rows.items()} == (
        RATE_FIXINGS | EM_FIXINGS | KRW_HKD_FIXINGS | NDS_FIXINGS
    )
    assert {row.scale for row in rows.values()} == {0.01}
    assert Mapping.load().fixing("JPY-TONA").where() == "fixings/rates.toml, fixing JPY-TONA"


def test_the_inflation_prints_are_the_unadjusted_index_levels():
    rows = shipped_fixings("fixings/inflation.toml")
    assert {series: row.security for series, row in rows.items()} == {
        "US-CPI-U": "CPURNSA Index",
        "UK-RPI": "UKRPI Index",
        "EUR-HICPXT": "CPTFEMU Index",
        "FR-CPI": "FRCPXTOB Index",
        "IT-FOI": "ITCPIUNR Index",
        "PL-CPI": "POCPILB Index",
        "ZA-CPI": "SACPI Index",
        "TR-CPI": "TUCPI Index",
    }
    assert {row.scale for row in rows.values()} == {1.0}


def test_the_contract_fx_fixings_are_the_wm_prints_and_the_ndf_sources():
    rows = shipped_fixings("fixings/fx.toml")
    expected = {f"FX-{pair}": f"{pair} WMCO Curncy" for pair in WM_PAIRS} | NDF_FIXINGS
    assert {series: row.security for series, row in rows.items()} == expected
    assert {row.scale for row in rows.values()} == {1.0}
    mapping = Mapping.load()
    assert mapping.fixing("FX-EURUSD").security == "EURUSD WMCO Curncy"
    assert mapping.fixing("FX-USDBRL").security == "BZLABZLA Index", "the PTAX offered rate"


def test_listed_and_contract_fx_fixings_are_separate():
    mapping = Mapping.load()
    listed, contract = shipped_fixings("fixings/fx-listed.toml"), shipped_fixings("fixings/fx.toml")
    assert len(listed) == 44 and not set(listed) & set(contract)
    assert mapping.fixing("FX-USDGHS").source == "fixings/fx-listed.toml"
    assert mapping.fixing("FX-USDKRW").source == "fixings/fx.toml"
    assert {row.scale for row in listed.values()} == {1.0}
    text = dict(shipped_files())["fixings/fx-listed.toml"]
    assert "Confirm the source and quote direction against the trade terms" in text
    assert "GHS" in text.split("[fixing]")[0] and "KES" in text.split("[fixing]")[0]


def test_a_series_bloomberg_carries_only_the_other_way_round_is_not_shipped():
    mapping = Mapping.load()
    assert mapping.fixing("FX-CADUSD") is None and mapping.fixing("NZD-NZIONA") is None


def test_the_csa_recipe_is_answerable_from_the_forwards_in_the_fx_folder():
    recipe = {r.key: r for r in Mapping.load().answerable_recipes()}["EUR-CSA-USD"]
    assert ("fx_swaps", "EUR-USD-FXSWAP") in recipe.discount


def test_one_overlay_table_switches_the_shipped_forwards_to_outrights(tmp_path):
    overlay = write(
        tmp_path,
        "desk.toml",
        """
[strip."EUR-USD-FXSWAP"]
quote = "outright"
overrides = { FWD_CURVE_QUOTE_FORMAT = "OUTRIGHT" }
""",
    )
    shipped, mine = Mapping.load(), Mapping.load(overlay)
    rows = mine.pillars("EUR-USD-FXSWAP")
    assert len(rows) == 8 and {(r.quote, r.divisor) for r in rows} == {("outright", None)}
    assert {r.overrides for r in rows} == {(("FWD_CURVE_QUOTE_FORMAT", "OUTRIGHT"),)}
    assert [r.security for r in rows] == [r.security for r in shipped.pillars("EUR-USD-FXSWAP")]


# --- the shipped FX forwards (fx-forward-points 4.1-4.3) --------------------------

#: Each shipped forward strip: its template, pair, divisor, 3M ticker and pillars.
FORWARD_STRIPS = {
    "EUR-USD-FXSWAP": ("EUR/USD", 10000.0, "EUR3M Curncy", 8),
    "GBP-USD-FXSWAP": ("GBP/USD", 10000.0, "GBP3M Curncy", 12),
    "JPY-USD-FXSWAP": ("USD/JPY", 100.0, "JPY3M Curncy", 12),
    "ZAR-USD-FXSWAP": ("USD/ZAR", 10000.0, "ZAR3M BGN Curncy", 12),
    "TRY-USD-FXSWAP": ("USD/TRY", 10000.0, "TRY3M BGN Curncy", 10),
}


def test_the_five_forward_pairs_read_the_bgn_spot():
    mapping = Mapping.load()
    assert {pair: mapping.fx(pair).security for pair, *_ in FORWARD_STRIPS.values()} == {
        "EUR/USD": "EURUSD BGN Curncy",
        "GBP/USD": "GBPUSD BGN Curncy",
        "USD/JPY": "USDJPY BGN Curncy",
        "USD/ZAR": "USDZAR BGN Curncy",
        "USD/TRY": "USDTRY BGN Curncy",
    }
    assert mapping.fx("USD/CHF").security == "USDCHF Curncy", "the other spots are unchanged"


def test_the_shipped_forwards_are_points_asked_for_explicitly():
    mapping = Mapping.load()
    for template, (pair, divisor, three_month, count) in FORWARD_STRIPS.items():
        rows = mapping.pillars(template)
        assert len(rows) == count, template
        assert mapping.pillar(template, "3M").security == three_month
        assert {(r.quote, r.divisor, r.pair, r.scale) for r in rows} == {
            ("points", divisor, pair, 1.0)
        }, template
        assert {r.overrides for r in rows} == {(("FWD_CURVE_QUOTE_FORMAT", "POINTS"),)}
        assert {r.reciprocal for r in rows} == {pair.startswith("USD/")}, template
        assert {r.source for r in rows} == {"fx/forwards.toml"}
    assert mapping.pillar("TRY-USD-FXSWAP", "4Y") is None, "past helixio's outright guard"
    assert mapping.pillar("JPY-USD-FXSWAP", "1Y").security == "JPY12M Curncy"


def test_the_forward_recipes_are_answerable_and_the_lira_names_no_swap():
    recipes = {r.key: r for r in Mapping.load().answerable_recipes()}
    for ccy in ("GBP", "JPY", "ZAR", "TRY"):
        recipe = recipes[f"{ccy}-CSA-USD"]
        assert recipe.currency == ccy
        assert recipe.discount == (("fx_swaps", f"{ccy}-USD-FXSWAP"),), ccy
    assert not any("CCS" in template for _, template in recipes["TRY-CSA-USD"].discount)


# --- credit curves --------------------------------------------------------------

TURKEY = "TURKEY/SeniorUnSec/CR14/USD"

CREDIT = """
[credit."TURKEY/SeniorUnSec/CR14/USD"]
quote = "upfront"
field = "UPFRONT_LAST"
scale = 0.01
coupon = 0.01
recovery_field = "CDS_RECOVERY_RT"

[credit."TURKEY/SeniorUnSec/CR14/USD".pillars]
5Y = "TURK5 Curncy"
1Y = "TURK1 Curncy"
10Y = "TURK10 Curncy"

[credit_index."CDX.NA.IG"]
quote = "spread"
scale = 0.0001
recovery_field = "CDS_RECOVERY_RT"
security = "CDX IG CDSI S{series} {tenor} Corp"
tenors = ["3Y", "5Y"]
"""


def test_a_name_resolves_to_its_ladder():
    entry = Mapping.from_toml(CREDIT, "desk.toml").credit(TURKEY)
    assert entry.pillars == (
        ("1Y", "TURK1 Curncy"),
        ("5Y", "TURK5 Curncy"),
        ("10Y", "TURK10 Curncy"),
    ), "shortest tenor first, however the file orders them"
    assert (entry.quote, entry.field, entry.scale) == ("upfront", "UPFRONT_LAST", 0.01)
    assert (entry.coupon, entry.recovery_field) == (0.01, "CDS_RECOVERY_RT")
    assert entry.convert(5.9) == pytest.approx(0.059)
    assert entry.where() == f"desk.toml, credit {TURKEY}"


def test_an_index_resolves_for_any_series():
    mapping = Mapping.from_toml(CREDIT, "desk.toml")
    entry = mapping.credit("CDX.NA.IG.45v1")
    assert entry.key == "CDX.NA.IG.45v1"
    assert entry.pillars == (
        ("3Y", "CDX IG CDSI S45 3Y Corp"),
        ("5Y", "CDX IG CDSI S45 5Y Corp"),
    )
    assert (entry.quote, entry.field, entry.coupon) == ("spread", "PX_LAST", None)
    assert mapping.credit("CDX.NA.IG.44v1").pillars[1][1] == "CDX IG CDSI S44 5Y Corp"


def test_an_unmapped_credit_resolves_to_nothing():
    mapping = Mapping.from_toml(CREDIT, "desk.toml")
    assert mapping.credit("ACME/SeniorUnSec/XR14/USD") is None
    assert mapping.credit("TURKEY/SubTier2/CR14/USD") is None, "another tier is another curve"
    assert mapping.credit("ITRAXX.EUROPE.46v1") is None
    assert Mapping.from_toml(BASE, "base.toml").credit(TURKEY) is None


def test_a_version_the_family_entry_does_not_serve_resolves_to_nothing():
    mapping = Mapping.from_toml(CREDIT, "desk.toml")
    assert mapping.credit("CDX.NA.IG.45v2") is None, "no version field: version 1 only"
    assert mapping.credit("CDX.NA.IG.45v1").version == 1


VERSIONED = """
[credit_index."CDX.NA.HY"]
quote = "price"
scale = 0.01
coupon = 0.05
coupon_field = "SW_SPREAD"
recovery_field = "CDS_RECOVERY_RT"
version_field = "VERSION"
security = "CDX HY CDSI S{series} {tenor} Corp"
tenors = ["5Y"]
"""


def test_an_entry_with_a_version_field_resolves_any_version():
    mapping = Mapping.from_toml(VERSIONED, "desk.toml")
    entry = mapping.credit("CDX.NA.HY.46v3")
    assert entry.key == "CDX.NA.HY.46v3"
    assert entry.pillars == (("5Y", "CDX HY CDSI S46 5Y Corp"),), "the ticker names no version"
    assert (entry.version_field, entry.version) == ("VERSION", 3)
    assert mapping.credit("CDX.NA.HY.46v1").version == 1
    assert mapping.credit_entries()[0].version is None, "as written, an entry asks no version"


def test_a_coupon_field_carries_its_stated_fallback():
    entry = Mapping.from_toml(VERSIONED, "desk.toml").credit("CDX.NA.HY.47v1")
    assert (entry.coupon, entry.coupon_field, entry.coupon_scale) == (0.05, "SW_SPREAD", 0.0001)
    assert entry.fallback_coupon() == 0.05
    bare = Mapping.from_toml(VERSIONED.replace("coupon = 0.05\n", ""), "desk.toml")
    entry = bare.credit("CDX.NA.HY.47v1")
    assert entry.coupon is None and entry.fallback_coupon() == 0.01, "100bp where none is stated"
    scaled = Mapping.from_toml(
        VERSIONED.replace(
            'coupon_field = "SW_SPREAD"', 'coupon_field = "CPN"\ncoupon_scale = 0.01'
        ),
        "desk.toml",
    )
    assert scaled.credit("CDX.NA.HY.47v1").coupon_scale == 0.01


@pytest.mark.parametrize(
    ("quote", "scale", "raw", "kind", "value"),
    [
        ("spread", "0.0001", 238.52, "spread", 0.023852),
        ("quoted", "0.0001", 238.52, "quoted", 0.023852),
        ("upfront", "0.01", 5.93, "upfront", 0.0593),
        ("price", "0.01", 105.55, "upfront", -0.0555),
        ("price", "0.01", 97.25, "upfront", 0.0275),
    ],
)
def test_each_quote_kind_converts_and_is_answered_as_helixio_spells_it(
    quote, scale, raw, kind, value
):
    settings = credit_entry(quote=f'"{quote}"', scale=scale)
    text = f'[credit."{TURKEY}"]\n{settings}\n'
    entry = Mapping.from_toml(text, "desk.toml").credit(TURKEY)
    assert entry.quote == quote and entry.helixio_kind == kind
    assert entry.convert(raw) == pytest.approx(value)


def test_an_overlay_credit_entry_outranks_the_shipped_one(tmp_path):
    overlay = write(
        tmp_path,
        "desk.toml",
        """
        [credit."TURKEY/SeniorUnSec/CR14/USD"]
        quote = "spread"
        scale = 0.0001
        recovery_field = "CDS_RECOVERY_RT"
        pillars = { 5Y = "DESK5 Curncy" }

        [credit_index."CDX.NA.IG"]
        quote = "spread"
        scale = 0.0001
        recovery_field = "CDS_RECOVERY_RT"
        security = "DESK CDX S{series} {tenor} Corp"
        tenors = ["5Y"]
        """,
    )
    mapping = Mapping.load(overlay)
    turkey = mapping.credit(TURKEY)
    assert turkey.pillars == (("5Y", "DESK5 Curncy"),) and turkey.quote == "spread"
    assert turkey.source == str(overlay), "the entry names the file its ladder came from"
    # The entry merges: what the overlay does not restate is kept from beneath.
    assert turkey.coupon_field == "SW_SPREAD"
    assert mapping.credit("CDX.NA.IG.47v1").pillars == (("5Y", "DESK CDX S47 5Y Corp"),)
    assert mapping.credit("ITRAXX.EUROPE.46v1").source == "credit/cds.toml"


def test_credit_entries_are_listed_with_the_file_they_came_from():
    listed = Mapping.from_toml(CREDIT, "desk.toml").credit_entries()
    assert [(c.kind, c.key, c.source) for c in listed] == [
        ("credit", TURKEY, "desk.toml"),
        ("credit_index", "CDX.NA.IG", "desk.toml"),
    ]
    assert listed[1].pillars[0] == ("3Y", "CDX IG CDSI S{series} 3Y Corp")


def test_a_mapping_with_credit_survives_a_pickle():
    mapping = Mapping.from_toml(CREDIT, "desk.toml")
    assert pickle.loads(pickle.dumps(mapping)) == mapping
    assert mapping != Mapping.from_toml(CREDIT.replace("TURK5", "OTHER5"), "desk.toml")


def credit_entry(**changes):
    settings = {
        "quote": '"upfront"',
        "scale": "0.01",
        "coupon": "0.01",
        "recovery_field": '"CDS_RECOVERY_RT"',
        "pillars": '{ 5Y = "TURK5 Curncy" }',
        **changes,
    }
    return "\n".join(f"{name} = {value}" for name, value in settings.items() if value is not None)


def test_a_bare_entity_name_is_refused_saying_how_a_name_is_spelled():
    message = refused(f'[credit."TURKEY"]\n{credit_entry()}\n')
    assert "desk.toml" in message and "TURKEY" in message
    assert "entity, seniority, clause and currency" in message


def test_an_identity_helixio_does_not_read_is_refused():
    message = refused(f'[credit."TURKEY/Banana/CR14/USD"]\n{credit_entry()}\n')
    assert "desk.toml" in message and "TURKEY/Banana/CR14/USD" in message and "Banana" in message


INDEX_ENTRY = """
[credit_index."{family}"]
quote = "spread"
scale = 0.0001
recovery_field = "CDS_RECOVERY_RT"
security = "{security}"
tenors = {tenors}
"""


def index_entry(family="CDX.NA.IG", security="CDX S{series} {tenor} Corp", tenors='["5Y"]'):
    return (
        INDEX_ENTRY.replace("{family}", family)
        .replace("{security}", security)
        .replace("{tenors}", tenors)
    )


def test_an_unregistered_index_family_is_refused():
    message = refused(index_entry(family="CDX.EM"))
    assert "desk.toml" in message and "CDX.EM" in message
    assert "not an index family helixio registers" in message


@pytest.mark.parametrize("family", ["CDX.NA.IG", "CDX.NA.HY", "ITRAXX.EUROPE", "ITRAXX.XOVER"])
def test_each_family_helixio_registers_is_accepted(family):
    mapping = Mapping.from_toml(index_entry(family=family), "desk.toml")
    assert mapping.credit(f"{family}.46v1").pillars == (("5Y", "CDX S46 5Y Corp"),)


@pytest.mark.parametrize("security", ["CDX S45 {tenor} Corp", "CDX S{series} 5Y Corp"])
def test_an_index_pattern_must_carry_the_series_and_the_tenor(security):
    message = refused(index_entry(security=security))
    assert "desk.toml" in message and "CDX.NA.IG" in message
    assert "{series}" in message and "{tenor}" in message


@pytest.mark.parametrize(
    ("quote", "said"),
    [
        ("upfront", "an upfront entry"),
        ("quoted", "a quoted-spread entry"),
        ("price", "a price entry"),
    ],
)
def test_an_entry_quoted_against_a_coupon_must_state_one(quote, said):
    message = refused(f'[credit."{TURKEY}"]\n{credit_entry(quote=f'"{quote}"', coupon=None)}\n')
    assert "desk.toml" in message and TURKEY in message
    assert said in message and "coupon_field" in message
    # Either a coupon or a field to read it from is enough.
    for stated in ({"coupon": "0.05"}, {"coupon": None, "coupon_field": '"SW_SPREAD"'}):
        text = f'[credit."{TURKEY}"]\n{credit_entry(quote=f'"{quote}"', **stated)}\n'
        assert Mapping.from_toml(text, "desk.toml").credit(TURKEY).quote == quote


def test_a_par_spread_entry_needs_no_coupon():
    text = f'[credit."{TURKEY}"]\n{credit_entry(quote='"spread"', scale="0.0001", coupon=None)}\n'
    entry = Mapping.from_toml(text, "desk.toml").credit(TURKEY)
    assert entry.coupon is None and entry.coupon_field is None


def test_a_version_field_on_a_name_is_refused():
    message = refused(f'[credit."{TURKEY}"]\n{credit_entry(version_field='"VERSION"')}\n')
    assert "desk.toml" in message and TURKEY in message
    assert "version_field belongs to an index family" in message


@pytest.mark.parametrize(
    ("changes", "said"),
    [
        ({"quote": '"par"'}, '"upfront" or "price", not \'par\''),
        ({"quote": None}, '"spread" (a par spread), "quoted" (a quoted spread)'),
        ({"coupon_scale": "0.01"}, "coupon_scale is stated with no coupon_field"),
        ({"coupon_field": '""'}, "coupon_field"),
        ({"scale": None}, "no scale"),
        ({"scale": "0"}, "scale must be a positive number"),
        ({"recovery_field": None}, "no recovery_field"),
        ({"pillars": '{ banana = "TURK5 Curncy" }'}, "cannot read the tenor 'banana'"),
        ({"pillars": '{ 2W = "TURK5 Curncy" }'}, "whole months or years"),
        ({"pillars": '{ 12M = "A Curncy", 1Y = "B Curncy" }'}, "12M and 1Y are the same"),
        ({"pillars": "{}"}, "pillars must be a table"),
        ({"recovery": "0.4"}, "unknown entry 'recovery'"),
    ],
)
def test_a_credit_entry_that_states_no_ladder_is_refused(changes, said):
    message = refused(f'[credit."{TURKEY}"]\n{credit_entry(**changes)}\n')
    assert "desk.toml" in message and TURKEY in message and said in message


def test_a_credit_entry_in_two_shipped_files_is_refused_naming_both():
    from helixio_connect.bloomberg.mapping import check_disjoint, parse

    documents = [parse(CREDIT, "credit/cds.toml"), parse(index_entry(), "credit/other.toml")]
    with pytest.raises(MappingError) as caught:
        check_disjoint(documents)
    message = str(caught.value)
    assert "credit/cds.toml" in message and "credit/other.toml" in message
    assert "CDX.NA.IG" in message


def test_the_shipped_credit_entries_resolve():
    mapping = Mapping.load()
    turkey = mapping.credit(TURKEY)
    standard = ["6M", "1Y", "2Y", "3Y", "4Y", "5Y", "7Y", "10Y"]
    assert [tenor for tenor, _ in turkey.pillars] == standard
    assert turkey.pillars[5] == ("5Y", "CTURK1U5 Curncy")
    cdx = mapping.credit("CDX.NA.IG.45v1")
    assert cdx.pillars == tuple((t, f"CDX IG CDSI S45 {t} Corp") for t in ("3Y", "5Y", "7Y", "10Y"))
    itraxx = mapping.credit("ITRAXX.EUROPE.44v1")
    assert itraxx.pillars[1] == ("5Y", "ITRX EUR CDSI S44 5Y Corp")
    xover = mapping.credit("ITRAXX.XOVER.46v1")
    assert xover.pillars[1] == ("5Y", "ITRX XOVER CDSI S46 5Y Corp")
    high_yield = mapping.credit("CDX.NA.HY.46v3")
    assert high_yield.pillars == tuple(
        (t, f"CDX HY CDSI S46 {t} Corp") for t in ("3Y", "5Y", "7Y", "10Y")
    )
    # Every entry reads the mid, with its coupon and recovery from Bloomberg.
    for entry in (turkey, cdx, itraxx, xover, high_yield):
        assert (entry.field, entry.coupon_field) == ("PX_LAST", "SW_SPREAD"), entry.key
    # A name's recovery is the one Bloomberg converts its spread with.
    assert turkey.recovery_field == "CDS_RR"
    for entry in (cdx, itraxx, xover, high_yield):
        assert entry.recovery_field == "CDS_RECOVERY_RT", entry.key
    for entry in (turkey, cdx, itraxx, xover):
        assert (entry.quote, entry.scale, entry.helixio_kind) == ("quoted", 0.0001, "quoted")
    assert (high_yield.quote, high_yield.scale, high_yield.helixio_kind) == (
        "price",
        0.01,
        "upfront",
    )
    # A 100-coupon entry states no coupon; a 500-coupon one states its fallback.
    assert [e.coupon for e in (turkey, cdx, itraxx)] == [None, None, None]
    assert [e.fallback_coupon() for e in (turkey, cdx, itraxx)] == [0.01, 0.01, 0.01]
    assert (xover.coupon, high_yield.coupon) == (0.05, 0.05)
    # An index reads its version, so any version resolves for the source to check.
    assert turkey.version_field is None and turkey.version is None
    for entry in (cdx, itraxx, xover):
        assert (entry.version_field, entry.version) == ("VERSION", 1)
    assert (high_yield.version_field, high_yield.version) == ("VERSION", 3)
    assert mapping.credit("CDX.NA.IG.45v2").version == 2


def test_each_shipped_credit_entry_is_listed_from_the_credit_folder():
    listed = Mapping.load().credit_entries()
    families = [c for c in listed if c.kind == "credit_index"]
    assert {c.key for c in families} == {"CDX.NA.IG", "CDX.NA.HY", "ITRAXX.EUROPE", "ITRAXX.XOVER"}
    assert {c.source for c in families} == {"credit/cds.toml"}
    names = {c.key: c for c in listed if c.kind == "credit"}
    assert {c.source for c in names.values()} == {
        "credit/sovereigns.toml",
        "credit/investment_grade.toml",
        "credit/high_yield.toml",
    }
    assert names[TURKEY].where() == f"credit/sovereigns.toml, credit {TURKEY}"


def test_a_credit_entry_belongs_under_the_credit_folder_and_nowhere_else():
    assert layout_faults("credit/names.toml", CREDIT) == []
    others = [name for name, _ in shipped_files() if not name.startswith("credit/")]
    for name in [*others, "curves/credit.toml"]:
        assert f"{name}: a credit entry" in layout_faults(name, CREDIT), name
    for name, text in shipped_files():
        if not name.startswith("credit/"):
            assert f"credit/cds.toml: a {name}" not in layout_faults("credit/cds.toml", text)
    assert "credit/cds.toml: a fx row" in layout_faults("credit/cds.toml", BASE)
    assert "credit/cds.toml: a OIS strip" in layout_faults("credit/cds.toml", BASE)
    assert "credit/cds.toml: a recipe" in layout_faults("credit/cds.toml", BASE)


# --- generic pillars ------------------------------------------------------------

GENERIC = """
[strip."USD-SOFR-MeetingOIS"]
scale = 0.01
bank = "FED"
start_field = "SW_EFF_DT"
end_field = "MATURITY"

[strip."USD-SOFR-MeetingOIS".generics]
1 = "MEET1 Curncy"
2 = "MEET2 Curncy"
3 = "MEET3 Curncy"

[strip."USD-SOFR-3M-FUT"]
scale = 1
contract_field = "FUT_CUR_GEN_TICKER"
start_field = "INT_RATE_FUT_START_DT"
end_field = "INT_RATE_FUT_END_DT"
count = 2
follows = "USD-SOFR-MeetingOIS"
convexity_field = "CONVEXITY_BIAS_BASIS_POINTS"
convexity_model = { sigma = 0.02, mean_reversion = 0.05 }

[strip."USD-SOFR-3M-FUT".generics]
1 = "FUT1 Comdty"
2 = "FUT2 Comdty"
3 = { security = "FUT3 Comdty", field = "PX_MID" }
"""


def test_a_generic_meeting_strip_lists_its_pillars_by_ordinal():
    mapping = Mapping.from_toml(GENERIC, "generic.toml")
    rows = mapping.pillars("USD-SOFR-MeetingOIS")
    assert [(r.key, r.ordinal, r.security, r.field, r.scale) for r in rows] == [
        ("USD-SOFR-MeetingOIS:#1", 1, "MEET1 Curncy", "PX_LAST", 0.01),
        ("USD-SOFR-MeetingOIS:#2", 2, "MEET2 Curncy", "PX_LAST", 0.01),
        ("USD-SOFR-MeetingOIS:#3", 3, "MEET3 Curncy", "PX_LAST", 0.01),
    ]
    # A generic pillar has no locator: the source resolves one when it fetches.
    assert all(r.locator is None for r in rows)
    assert rows[0].where() == "generic.toml, strip USD-SOFR-MeetingOIS, generic 1"
    strip = mapping.generic("USD-SOFR-MeetingOIS")
    assert (strip.start_field, strip.end_field) == ("SW_EFF_DT", "MATURITY")
    assert strip.bank == "FED"
    assert not strip.is_futures and strip.count is None
    # The template counts as mapped, so a recipe naming it is answerable.
    assert "USD-SOFR-MeetingOIS" in mapping.templates()
    assert rows[0] in mapping.rows()


def test_a_generic_futures_strip_states_its_count_what_it_follows_and_its_convexity():
    mapping = Mapping.from_toml(GENERIC, "generic.toml")
    strip = mapping.generic("USD-SOFR-3M-FUT")
    assert strip.is_futures
    assert (strip.count, strip.follows) == (2, "USD-SOFR-MeetingOIS")
    assert strip.contract_field == "FUT_CUR_GEN_TICKER"
    assert (strip.start_field, strip.end_field) == ("INT_RATE_FUT_START_DT", "INT_RATE_FUT_END_DT")
    assert strip.convexity_field == "CONVEXITY_BIAS_BASIS_POINTS"
    assert strip.convexity_scale == 0.0001
    assert strip.convexity_model == (0.02, 0.05)
    # A generic takes each setting it does not state from its template.
    assert [r.field for r in mapping.pillars("USD-SOFR-3M-FUT")] == ["PX_LAST", "PX_LAST", "PX_MID"]
    # A strip of fixed pillars has none of this.
    assert Mapping.from_toml(BASE).generic("USD-SOFR-OIS") is None


def test_an_overlay_replaces_one_generic_and_a_template_setting(tmp_path):
    overlay = """
    [strip."USD-SOFR-MeetingOIS".generics]
    3 = "DESK3 Curncy"

    [strip."USD-SOFR-3M-FUT"]
    count = 3
    """
    mapping = Mapping.load(
        [write(tmp_path, "generic.toml", GENERIC), write(tmp_path, "desk.toml", overlay)],
        shipped=False,
    )
    assert [r.security for r in mapping.pillars("USD-SOFR-MeetingOIS")] == [
        "MEET1 Curncy",
        "MEET2 Curncy",
        "DESK3 Curncy",
    ]
    assert mapping.pillars("USD-SOFR-MeetingOIS")[2].source.endswith("desk.toml")
    strip = mapping.generic("USD-SOFR-3M-FUT")
    assert strip.count == 3 and strip.follows == "USD-SOFR-MeetingOIS"


def test_a_meeting_strip_that_states_no_date_kind_holds_decisions():
    mapping = Mapping.from_toml(GENERIC, "generic.toml")
    assert mapping.generic("USD-SOFR-MeetingOIS").dates == "decision"
    assert mapping.generic("USD-SOFR-MeetingOIS").roll_days == 0
    # A futures strip has no kind of meeting date and no roll lag.
    assert mapping.generic("USD-SOFR-3M-FUT").dates is None
    assert mapping.generic("USD-SOFR-3M-FUT").roll_days is None


def test_an_overlay_states_effective_dates_for_a_shipped_meeting_strip(tmp_path):
    overlay = '[strip."USD-SOFR-MeetingOIS"]\ndates = "effective"\n'
    mapping = Mapping.load([write(tmp_path, "desk.toml", overlay)])
    assert mapping.generic("USD-SOFR-MeetingOIS").dates == "effective"
    assert mapping.generic("USD-SOFR-MeetingOIS").bank == "FED"
    assert Mapping.load().generic("USD-SOFR-MeetingOIS").dates == "decision"


def test_a_mapping_with_generic_strips_survives_pickling():
    mapping = Mapping.from_toml(GENERIC, "generic.toml")
    back = pickle.loads(pickle.dumps(mapping))
    assert back == mapping and back.generic("USD-SOFR-3M-FUT") == mapping.generic("USD-SOFR-3M-FUT")
    assert mapping != Mapping.from_toml(GENERIC.replace("count = 2", "count = 3"), "generic.toml")


_MEETING = (
    '[strip."USD-SOFR-MeetingOIS"]\nscale = 0.01\nbank = "FED"\n'
    'start_field = "A"\nend_field = "B"\n'
)
_FUTURES = '[strip."USD-SOFR-3M-FUT"]\nscale = 1\nstart_field = "A"\nend_field = "B"\n'
_ONE_MEETING = '[strip."USD-SOFR-MeetingOIS".generics]\n1 = "X Curncy"\n'
_ONE_FUTURE = '[strip."USD-SOFR-3M-FUT".generics]\n1 = "X Comdty"\n'


@pytest.mark.parametrize(
    ("text", "template", "says"),
    [
        (
            '[strip."USD-SOFR-OIS"]\nscale = 0.01\n'
            '[strip."USD-SOFR-OIS".generics]\n1 = "X Curncy"\n',
            "USD-SOFR-OIS",
            "meeting-OIS or rate-future",
        ),
        (
            _MEETING + '[strip."USD-SOFR-MeetingOIS".generics]\n0 = "X Curncy"\n',
            "USD-SOFR-MeetingOIS",
            "positive whole number",
        ),
        (
            _MEETING
            + _ONE_MEETING
            + '[strip."USD-SOFR-MeetingOIS".pillars]\n"2026-12-10 - 2027-01-28" = "Y Curncy"\n',
            "USD-SOFR-MeetingOIS",
            "one or the other",
        ),
        (
            '[strip."USD-SOFR-MeetingOIS"]\nscale = 0.01\nbank = "FED"\nstart_field = "A"\n'
            + _ONE_MEETING,
            "USD-SOFR-MeetingOIS",
            "no end_field",
        ),
        (
            '[strip."USD-SOFR-MeetingOIS"]\nscale = 0.01\nstart_field = "A"\nend_field = "B"\n'
            + _ONE_MEETING,
            "USD-SOFR-MeetingOIS",
            "no bank",
        ),
        (
            _MEETING.replace('"FED"', '"MOON"') + _ONE_MEETING,
            "USD-SOFR-MeetingOIS",
            "MOON is not a central bank",
        ),
        (
            _FUTURES + 'count = 1\nbank = "FED"\n' + _ONE_FUTURE,
            "USD-SOFR-3M-FUT",
            "generic meeting strip",
        ),
        (_FUTURES + "count = 0\n" + _ONE_FUTURE, "USD-SOFR-3M-FUT", "positive whole number"),
        (_FUTURES + _ONE_FUTURE, "USD-SOFR-3M-FUT", "no count"),
        (
            _FUTURES + 'count = 1\nfollows = "USD-SOFR-OIS"\n' + _ONE_FUTURE,
            "USD-SOFR-3M-FUT",
            "not a meeting-OIS template",
        ),
        (
            _FUTURES
            + "count = 1\nconvexity_model = { sigma = -1.0, mean_reversion = 0.01 }\n"
            + _ONE_FUTURE,
            "USD-SOFR-3M-FUT",
            "sigma must be a positive number",
        ),
        (
            _FUTURES
            + "count = 1\nconvexity_model = { sigma = 0.01, mean_reversion = 0 }\n"
            + _ONE_FUTURE,
            "USD-SOFR-3M-FUT",
            "mean_reversion must be a positive number",
        ),
        (_MEETING + "count = 3\n" + _ONE_MEETING, "USD-SOFR-MeetingOIS", "generic futures strip"),
        ('[strip."USD-SOFR-3M-FUT"]\ncount = 3\n', "USD-SOFR-3M-FUT", "no generic pillars"),
        (
            _MEETING + 'dates = "announced"\n' + _ONE_MEETING,
            "USD-SOFR-MeetingOIS",
            '"decision" (the day a decision is announced) or "effective"',
        ),
        (
            _FUTURES + 'count = 1\ndates = "effective"\n' + _ONE_FUTURE,
            "USD-SOFR-3M-FUT",
            "generic meeting strip",
        ),
        (
            _MEETING + "roll_days = -1\n" + _ONE_MEETING,
            "USD-SOFR-MeetingOIS",
            "roll_days must be a whole number of business days",
        ),
        (
            _FUTURES + "count = 1\nroll_days = 1\n" + _ONE_FUTURE,
            "USD-SOFR-3M-FUT",
            "generic meeting strip",
        ),
    ],
    ids=[
        "generics on a swap template",
        "an ordinal of zero",
        "fixed and generic pillars in one file",
        "a missing date field",
        "a meeting strip with no bank",
        "an unknown bank",
        "a bank on a futures strip",
        "a count of zero",
        "a futures strip with no count",
        "follows a swap template",
        "a negative volatility",
        "a zero mean reversion",
        "a futures setting on a meeting strip",
        "a generic setting with no generics",
        "an unknown date kind",
        "a date kind on a futures strip",
        "a negative roll lag",
        "a roll lag on a futures strip",
    ],
)
def test_an_invalid_generic_strip_is_refused_naming_the_file_and_template(text, template, says):
    with pytest.raises(MappingError) as caught:
        Mapping.from_toml(text, "bad.toml")
    message = str(caught.value)
    assert "bad.toml" in message and template in message and says in message


def test_a_futures_strip_may_follow_a_meeting_strip_another_file_states():
    # As a recipe may name a strip filed elsewhere, so may `follows`: a file
    # loads on its own, and the source starts the strip at its first generic
    # where the strip it follows answers nothing.
    alone = _FUTURES + 'count = 1\nfollows = "USD-SOFR-MeetingOIS"\n' + _ONE_FUTURE
    strip = Mapping.from_toml(alone, "futures.toml").generic("USD-SOFR-3M-FUT")
    assert strip.follows == "USD-SOFR-MeetingOIS"


def test_fixed_and_generic_pillars_from_two_files_are_refused_naming_both(tmp_path):
    fixed = '[strip."USD-SOFR-MeetingOIS".pillars]\n"2026-12-10 - 2027-01-28" = "Y Curncy"\n'
    with pytest.raises(MappingError) as caught:
        Mapping.load(
            [write(tmp_path, "generic.toml", GENERIC), write(tmp_path, "fixed.toml", fixed)],
            shipped=False,
        )
    message = str(caught.value)
    assert "generic.toml" in message and "fixed.toml" in message
    assert "USD-SOFR-MeetingOIS" in message and "one or the other" in message


# --- the shipped USD curve ------------------------------------------------------

USD_TEMPLATES = ["USD-SOFR-DEPO", "USD-SOFR-MeetingOIS", "USD-SOFR-3M-FUT", "USD-SOFR-OIS"]


def test_the_shipped_usd_recipe_is_deposit_policy_futures_then_swaps():
    recipe = Mapping.load().recipe("USD")
    assert recipe.discount == (
        ("deposit", "USD-SOFR-DEPO"),
        ("policy", "USD-SOFR-MeetingOIS"),
        ("futures", "USD-SOFR-3M-FUT"),
        ("swaps", "USD-SOFR-OIS"),
    )
    assert recipe.projection == (("SOFR", "telescoping"),)
    # Every template has pillars, so the recipe is served whole, and helixio accepts it.
    (served,) = [r for r in Mapping.load().answerable_recipes() if r.key == "USD"]
    assert served.discount == recipe.discount
    from helixio_connect.bloomberg.mapping import recipe_spec

    segments = recipe_spec(served).to_recipe().discount_segments().to_dict()
    assert segments["template"] == USD_TEMPLATES


def test_the_shipped_usd_pillars():
    mapping = Mapping.load()
    assert [len(mapping.pillars(t)) for t in USD_TEMPLATES] == [1, 6, 16, 17]
    (deposit,) = mapping.pillars("USD-SOFR-DEPO")
    assert (deposit.locator, deposit.security, deposit.scale) == ("1D", "SOFRRATE Index", 0.01)
    # The deposit reads the security the USD-SOFR fixing reads: two keys, one security.
    assert mapping.fixing("USD-SOFR").security == deposit.security
    meetings = mapping.pillars("USD-SOFR-MeetingOIS")
    assert [(r.ordinal, r.security) for r in meetings] == [
        (n, f"USSOSR{n} Curncy") for n in range(1, 7)
    ]
    assert mapping.generic("USD-SOFR-MeetingOIS").bank == "FED"
    futures = mapping.generic("USD-SOFR-3M-FUT")
    assert (futures.count, futures.follows) == (9, "USD-SOFR-MeetingOIS")
    assert futures.convexity_field == "CONVEXITY_BIAS_BASIS_POINTS"
    assert futures.convexity_scale == 0.0001 and futures.convexity_model is None
    assert [r.security for r in mapping.pillars("USD-SOFR-3M-FUT")] == [
        f"SFR{n} Comdty" for n in range(1, 17)
    ]


def test_the_shipped_usd_swaps_start_at_four_years():
    swaps = Mapping.load().pillars("USD-SOFR-OIS")
    assert [r.locator for r in swaps] == [
        "4Y", "5Y", "6Y", "7Y", "8Y", "9Y", "10Y", "11Y", "12Y",
        "15Y", "20Y", "25Y", "30Y", "35Y", "40Y", "45Y", "50Y",
    ]  # fmt: skip
    assert all(r.security == f"USOSFR{r.locator[:-1]} Curncy" for r in swaps)


def test_an_overlay_restores_the_swaps_only_usd_curve(tmp_path):
    overlay = write(
        tmp_path,
        "desk.toml",
        """
        [[recipe]]
        key = "USD"
        currency = "USD"
        discount = [["swaps", "USD-SOFR-OIS"]]
        projection = { SOFR = "telescoping" }

        [strip."USD-SOFR-OIS".pillars]
        1Y = "USOSFR1 Curncy"
        2Y = "USOSFR2 Curncy"
        3Y = "USOSFR3 Curncy"
        """,
    )
    mapping = Mapping.load(overlay)
    (served,) = [r for r in mapping.answerable_recipes() if r.key == "USD"]
    assert served.discount == (("swaps", "USD-SOFR-OIS"),)
    assert len(mapping.pillars("USD-SOFR-OIS")) == 20
    assert mapping.pillar("USD-SOFR-OIS", "1Y").security == "USOSFR1 Curncy"


# --- the shipped GBP and EUR curves (gbp-eur-default-curves 3.3, 3.4) ------------------

GBP_TEMPLATES = ["GBP-SONIA-DEPO", "GBP-SONIA-MeetingOIS", "GBP-SONIA-3M-FUT", "GBP-SONIA-OIS"]
EUR_TEMPLATES = ["EUR-ESTR-DEPO", "EUR-ESTR-MeetingOIS", "EUR-ESTR-3M-FUT", "EUR-ESTR-OIS"]
#: The USD swap tenors; GBP lacks 45Y, which Bloomberg does not price.
SWAP_TENORS = [
    "4Y", "5Y", "6Y", "7Y", "8Y", "9Y", "10Y", "11Y", "12Y",
    "15Y", "20Y", "25Y", "30Y", "35Y", "40Y", "45Y", "50Y",
]  # fmt: skip


@pytest.mark.parametrize(
    ("key", "templates", "projection"),
    [
        ("GBP", GBP_TEMPLATES, (("SONIA", "telescoping"),)),
        (
            "EUR",
            EUR_TEMPLATES,
            (
                ("ESTR", "telescoping"),
                ("EURIBOR", "EUR-EURIBOR-3M-IRS"),
                ("EUR-EURIBOR-6M", "EUR-EURIBOR-6M-IRS"),
            ),
        ),
    ],
)
def test_the_shipped_gbp_and_eur_recipes_are_deposit_policy_futures_then_swaps(
    key, templates, projection
):
    from helixio_connect.bloomberg.mapping import recipe_spec

    mapping = Mapping.load()
    recipe = mapping.recipe(key)
    assert recipe.discount == tuple(
        zip(("deposit", "policy", "futures", "swaps"), templates, strict=True)
    )
    assert set(recipe.projection) == set(projection)
    (served,) = [r for r in mapping.answerable_recipes() if r.key == key]
    assert served.discount == recipe.discount
    segments = recipe_spec(served).to_recipe().discount_segments().to_dict()
    assert segments["template"] == templates


@pytest.mark.parametrize(
    ("templates", "counts", "bank", "dates", "securities"),
    [
        (
            GBP_TEMPLATES,
            [1, 6, 16, 16],
            "BOE",
            "decision",
            ("SONIO/N Index", "GPSF{n}A Curncy", "SFI{n} Comdty", "BPSWS{t} Curncy"),
        ),
        (
            EUR_TEMPLATES,
            [1, 6, 16, 17],
            "ECB",
            "effective",
            ("ESTRON Index", "EESF{n}A Curncy", "JDB{n} Comdty", "EESWE{t} Curncy"),
        ),
    ],
    ids=["GBP", "EUR"],
)
def test_the_shipped_gbp_and_eur_pillars(templates, counts, bank, dates, securities):
    deposit_t, meeting_t, futures_t, swaps_t = templates
    deposit_s, meeting_s, futures_s, swaps_s = securities
    mapping = Mapping.load()
    assert [len(mapping.pillars(t)) for t in templates] == counts
    (deposit,) = mapping.pillars(deposit_t)
    assert (deposit.locator, deposit.security, deposit.scale) == ("1D", deposit_s, 0.01)
    meetings = mapping.pillars(meeting_t)
    assert [(r.ordinal, r.security, r.scale) for r in meetings] == [
        (n, meeting_s.format(n=n), 0.01) for n in range(1, 7)
    ]
    strip = mapping.generic(meeting_t)
    assert (strip.bank, strip.dates) == (bank, dates)
    # Bloomberg's ECB generics move on two business days after a decision.
    assert strip.roll_days == (1 if bank == "ECB" else 0)
    assert (strip.start_field, strip.end_field) == ("SW_EFF_DT", "MATURITY")
    futures = mapping.generic(futures_t)
    assert (futures.count, futures.follows) == (9, meeting_t)
    assert futures.convexity_field == "CONVEXITY_BIAS_BASIS_POINTS"
    assert futures.convexity_scale == 0.0001 and futures.convexity_model is None
    assert [r.security for r in mapping.pillars(futures_t)] == [
        futures_s.format(n=n) for n in range(1, 17)
    ]
    swaps = mapping.pillars(swaps_t)
    tenors = [t for t in SWAP_TENORS if not (bank == "BOE" and t == "45Y")]
    assert [r.locator for r in swaps] == tenors
    assert all(r.security == swaps_s.format(t=r.locator[:-1]) for r in swaps)


def test_no_bundled_strip_or_pillar_supplies_model_parameters():
    mapping = Mapping.load()
    assert all(strip.convexity_model is None for strip in mapping.generic_strips())
    assert all(row.convexity_model is None for row in mapping.rows())


def test_an_overlay_restores_the_swaps_only_gbp_and_eur_curves(tmp_path):
    overlay = write(
        tmp_path,
        "desk.toml",
        """
        [[recipe]]
        key = "GBP"
        currency = "GBP"
        discount = [["swaps", "GBP-SONIA-OIS"]]
        projection = { SONIA = "telescoping" }

        [[recipe]]
        key = "EUR"
        currency = "EUR"
        discount = [["swaps", "EUR-ESTR-OIS"]]
        projection = { ESTR = "telescoping", EURIBOR = "EUR-EURIBOR-3M-IRS" }

        [strip."GBP-SONIA-OIS".pillars]
        1Y = "BPSWS1 Curncy"
        2Y = "BPSWS2 Curncy"

        [strip."EUR-ESTR-OIS".pillars]
        1Y = "EESWE1 Curncy"
        2Y = "EESWE2 Curncy"
        """,
    )
    mapping = Mapping.load(overlay)
    served = {r.key: r for r in mapping.answerable_recipes()}
    assert served["GBP"].discount == (("swaps", "GBP-SONIA-OIS"),)
    assert served["EUR"].discount == (("swaps", "EUR-ESTR-OIS"),)
    assert mapping.pillar("GBP-SONIA-OIS", "1Y").security == "BPSWS1 Curncy"
    assert len(mapping.pillars("EUR-ESTR-OIS")) == 19


# --- overrides on a strip (fx-forward-points 2.1) --------------------------------

OVERRIDDEN = """
[strip."EUR-USD-FXSWAP"]
quote = "points"
divisor = 10000.0
pair = "EUR/USD"
scale = 1.0
overrides = { FWD_CURVE_QUOTE_FORMAT = "POINTS" }

[strip."EUR-USD-FXSWAP".pillars]
1M = "EUR1M Curncy"
3M = { security = "EUR3M Curncy", overrides = { PRICING_SOURCE = "BGN", A = "1" } }
"""

POINTS_OVERRIDE = (("FWD_CURVE_QUOTE_FORMAT", "POINTS"),)


def test_a_templates_overrides_reach_its_pillars_and_a_pillar_may_state_its_own():
    mapping = Mapping.from_toml(OVERRIDDEN)
    assert mapping.pillar("EUR-USD-FXSWAP", "1M").overrides == POINTS_OVERRIDE
    own = mapping.pillar("EUR-USD-FXSWAP", "3M").overrides
    assert own == (("A", "1"), ("PRICING_SOURCE", "BGN")), "the pillar's own, sorted"


def test_a_row_states_no_overrides_unless_a_file_does():
    assert Mapping.from_toml(POINTS).pillar("EUR-USD-FXSWAP", "1M").overrides == ()
    assert Mapping.from_toml(BASE).pillar("USD-SOFR-OIS", "5Y").overrides == ()
    assert Mapping.from_toml(BASE).fx("EUR/USD").overrides == ()


def test_overrides_are_read_in_the_row_form_and_on_any_strip_family():
    row = Mapping.from_toml(POINTS + 'overrides = { FWD_CURVE_QUOTE_FORMAT = "POINTS" }\n').pillar(
        "EUR-USD-FXSWAP", "1M"
    )
    assert row.overrides == POINTS_OVERRIDE
    swap = Mapping.from_toml(
        '[strip."USD-SOFR-OIS"]\nscale = 0.01\noverrides = { PRICING_SOURCE = "BGN" }\n'
        '[strip."USD-SOFR-OIS".pillars]\n5Y = "US5 Curncy"\n'
    ).pillar("USD-SOFR-OIS", "5Y")
    assert swap.overrides == (("PRICING_SOURCE", "BGN"),)


def test_an_overlays_empty_table_removes_a_shipped_override(tmp_path):
    mapping = over(tmp_path, OVERRIDDEN, '[strip."EUR-USD-FXSWAP"]\noverrides = {}\n')
    assert mapping.pillar("EUR-USD-FXSWAP", "1M").overrides == ()
    assert mapping.pillar("EUR-USD-FXSWAP", "3M").overrides != (), "its own is kept"


@pytest.mark.parametrize(
    "stated", ["{ FWD_CURVE_QUOTE_FORMAT = 1 }", '"POINTS"', '{ "" = "POINTS" }', "[1]"]
)
def test_malformed_overrides_are_refused_naming_the_file_and_the_entry(stated):
    message = refused(OVERRIDDEN.replace('{ FWD_CURVE_QUOTE_FORMAT = "POINTS" }', stated))
    assert "desk.toml" in message and "EUR-USD-FXSWAP" in message and "overrides" in message


# --- the direction of an FX-swap row (fx-forward-points 3.1, 3.2) -----------------


def forward(template, pair, quote, security="FWD Curncy", divisor=None):
    lines = [f'[strip."{template}"]', f'quote = "{quote}"', "scale = 1.0"]
    if pair is not None:
        lines.append(f'pair = "{pair}"')
    if divisor is not None:
        lines.append(f"divisor = {divisor}")
    lines += [f'[strip."{template}".pillars]', f'3M = "{security}"']
    return "\n".join(lines) + "\n"


def test_a_pair_quoted_foreign_first_is_delivered_as_quoted():
    row = Mapping.from_toml(forward("EUR-USD-FXSWAP", "EUR/USD", "points", divisor=10000.0)).pillar(
        "EUR-USD-FXSWAP", "3M"
    )
    assert not row.reciprocal
    assert row.convert(42.0, spot=1.1000) == pytest.approx(1.1042, abs=1e-12)


def test_points_on_a_usd_base_pair_are_delivered_as_the_reciprocal_outright():
    row = Mapping.from_toml(forward("TRY-USD-FXSWAP", "USD/TRY", "points", divisor=10000.0)).pillar(
        "TRY-USD-FXSWAP", "3M"
    )
    assert row.reciprocal
    # 40.0 + 30000.0 / 10000 is a synthetic TRY-per-USD outright.
    assert row.convert(30000.0, spot=40.0) == pytest.approx(1 / 43.0, rel=1e-12)


def test_an_outright_on_a_usd_base_pair_is_delivered_as_its_reciprocal():
    row = Mapping.from_toml(forward("TRY-USD-FXSWAP", "USD/TRY", "outright")).pillar(
        "TRY-USD-FXSWAP", "3M"
    )
    assert row.reciprocal and row.convert(43.0) == pytest.approx(1 / 43.0, rel=1e-15)
    assert row.convert(43.0, spot=40.0) == row.convert(43.0), "the spot is not used"


def test_a_divisor_that_is_not_ten_thousand_scales_the_points():
    # The arithmetic of a USD/JPY row, on the one USD-base template this
    # helixio registers: -117.91 points over 100 on a spot of 157.94.
    row = Mapping.from_toml(forward("TRY-USD-FXSWAP", "USD/TRY", "points", divisor=100.0)).pillar(
        "TRY-USD-FXSWAP", "3M"
    )
    assert row.convert(-117.91, spot=157.94) == pytest.approx(1 / 156.7609, rel=1e-12)


def test_a_pair_that_is_not_the_templates_is_refused():
    message = refused(forward("TRY-USD-FXSWAP", "EUR/USD", "points", divisor=10000.0))
    assert "TRY-USD-FXSWAP" in message and "EUR/USD" in message
    assert "TRY against USD" in message


def test_an_outright_with_no_pair_must_be_quoted_foreign_first():
    # EUR/USD is quoted USD per EUR, which is the template's unit: no pair needed.
    row = Mapping.from_toml(forward("EUR-USD-FXSWAP", None, "outright")).pillar(
        "EUR-USD-FXSWAP", "3M"
    )
    assert row.pair is None and not row.reciprocal
    # USD/TRY is not: without the pair the outright could not be turned round.
    message = refused(forward("TRY-USD-FXSWAP", None, "outright"))
    assert "TRY-USD-FXSWAP" in message and "USD/TRY" in message and "pair" in message


# --- the shipped swaps-only curves: helixio's own OIS-only recipes ---------------

#: Each currency whose curve helixio's shipped recipe builds from OIS swaps alone,
#: and the template the mapping ships for it.
OIS_ONLY = {
    "JPY": "JPY-TONA-OIS",
    "CHF": "CHF-SARON-OIS",
    "CAD": "CAD-CORRA-OIS",
    "AUD": "AUD-AONIA-OIS",
    "SEK": "SEK-SWESTR-OIS",
    "NOK": "NOK-NOWA-OIS",
    "NZD": "NZD-NZIONA-OIS",
}

#: Expected tenors for each swaps-only strip.
OIS_ONLY_SET = [
    "1W", "2W", "1M", "2M", "3M", "4M", "5M", "6M", "9M", "1Y", "18M",
    "2Y", "3Y", "4Y", "5Y", "6Y", "7Y", "8Y", "9Y", "10Y", "12Y", "15Y",
    "20Y", "25Y", "30Y", "40Y", "50Y",
]  # fmt: skip

#: The tenors left out of each strip: no price, or (SEK 1M and 2M) a short end
#: that put a kink in the forwards. See curves/ois.toml.
OIS_ONLY_LEFT_OUT = {
    "JPY": {"50Y"},
    "CHF": set(),
    "CAD": {"50Y"},
    "AUD": {"50Y"},
    "SEK": {"1M", "2M", "50Y"},
    "NOK": {"40Y", "50Y"},
    "NZD": {"30Y", "40Y", "50Y"},
}


@pytest.mark.parametrize("ccy", OIS_ONLY)
def test_each_swaps_only_strip_starts_at_one_week(ccy):
    rows = Mapping.load().pillars(OIS_ONLY[ccy])
    expected = [t for t in OIS_ONLY_SET if t not in OIS_ONLY_LEFT_OUT[ccy]]
    assert [r.locator for r in rows] == expected
    assert rows[0].locator == "1W" and {"1Y", "5Y", "10Y"} <= {r.locator for r in rows}
    assert {(r.source, r.scale, r.field) for r in rows} == {("curves/ois.toml", 0.01, "PX_LAST")}


def test_the_swaps_only_strips_read_the_overnight_index_roots():
    mapping = Mapping.load()
    assert mapping.pillar("JPY-TONA-OIS", "1W").security == "JYSO1Z Curncy"
    assert mapping.pillar("CHF-SARON-OIS", "6M").security == "SFSNTF Curncy"
    assert mapping.pillar("CAD-CORRA-OIS", "18M").security == "CDSO1F Curncy"
    assert mapping.pillar("AUD-AONIA-OIS", "10Y").security == "ADSO10 Curncy"
    # SWESTR, not the SKSWTN root of Bloomberg's other SEK OIS curve.
    assert all(r.security.startswith("SKSWS") for r in mapping.pillars("SEK-SWESTR-OIS"))
    assert mapping.pillar("NOK-NOWA-OIS", "18M").security == "NKS18M Curncy"


def test_no_recipe_is_stated_for_a_swaps_only_currency():
    # helixio ships each of these recipes itself; stating one would freeze it here.
    keys = {r.key for r in Mapping.load().recipes()}
    assert not keys & set(OIS_ONLY)


def test_each_swaps_only_curve_has_its_overnight_fixing():
    mapping = Mapping.load()
    for series in ("JPY-TONA", "CHF-SARON", "CAD-CORRA", "AUD-AONIA", "SEK-SWESTR", "NOK-NOWA"):
        assert mapping.fixing(series).source == "fixings/rates.toml", series


def test_an_overlay_pillar_replaces_one_shipped_swaps_only_pillar(tmp_path):
    overlay = write(
        tmp_path,
        "desk.toml",
        """
        [strip."JPY-TONA-OIS".pillars]
        10Y = "DESKJPY10 Curncy"
        """,
    )
    shipped, mine = Mapping.load(), Mapping.load(overlay)
    assert mine.pillar("JPY-TONA-OIS", "10Y").security == "DESKJPY10 Curncy"
    assert [r.locator for r in mine.pillars("JPY-TONA-OIS")] == [
        r.locator for r in shipped.pillars("JPY-TONA-OIS")
    ]
    assert mine.pillar("JPY-TONA-OIS", "5Y").security == "JYSO5 Curncy"


# --- the shipped emerging-market swaps-only curves -------------------------------

#: Each emerging-market currency whose curve helixio's own recipe builds from
#: OIS swaps alone, the template the mapping ships, and the root it reads.
EM_OIS = {
    "DKK": "DKK-DESTR-OIS",
    "ZAR": "ZAR-ZARONIA-OIS",
    "ILS": "ILS-SHIR-OIS",
    "SGD": "SGD-SORA-OIS",
    "THB": "THB-THOR-OIS",
    "INR": "INR-MIBOR-OIS",
    "TRY": "TRY-TLREF-OIS",
}
EM_ROOTS = {
    "DKK": "DKSWD", "ZAR": "SAOIAA", "ILS": "ISOIS", "SGD": "SDSOA",
    "THB": "TBSWI", "INR": "IRSWO", "TRY": "TYSO",
}  # fmt: skip

#: Expected tenors for each strip.
EM_TENORS = {
    "DKK": "1M 2M 3M 6M 9M 1Y 2Y 3Y 4Y 5Y 6Y 7Y 8Y 9Y 10Y 12Y 15Y 20Y 25Y 30Y",
    "ZAR": "1M 2M 3M 4M 5M 6M 7M 8M 9M 1Y 2Y 3Y 4Y 5Y 6Y 7Y 8Y 9Y 10Y 12Y 15Y 20Y 25Y 30Y",
    "ILS": "1W 1M 3M 6M 9M 1Y 2Y 3Y 4Y 5Y 6Y 7Y 8Y 9Y 10Y 12Y 15Y 20Y",
    "SGD": "1M 2M 3M 6M 9M 1Y 18M 2Y 3Y 4Y 5Y 7Y 10Y 12Y 15Y 20Y 30Y",
    "THB": "1W 2W 1M 2M 3M 6M 9M 1Y 2Y 3Y 4Y 5Y 7Y 10Y 12Y 15Y 20Y",
    "INR": "1M 2M 3M 6M 9M 1Y 2Y 3Y 4Y 5Y 7Y 10Y",
    "TRY": "1M 2M 3M 6M 9M 1Y 18M 2Y 3Y 4Y 5Y 6Y 7Y 8Y 9Y 10Y",
}


@pytest.mark.parametrize("ccy", EM_OIS)
def test_each_emerging_market_strip_is_its_bloomberg_curve(ccy):
    rows = Mapping.load().pillars(EM_OIS[ccy])
    assert [r.locator for r in rows] == EM_TENORS[ccy].split()
    assert all(r.security.startswith(EM_ROOTS[ccy]) for r in rows), ccy
    assert {(r.source, r.scale, r.field) for r in rows} == {("curves/ois.toml", 0.01, "PX_LAST")}


def test_zar_alone_of_the_emerging_market_currencies_has_a_stated_recipe():
    """helixio's own recipe builds each of these curves. ZAR is stated because
    its swap market floats on JIBAR, which helixio's ZAR recipe does not
    project; the stated discount is the one helixio's recipe builds."""
    mapping = Mapping.load()
    assert {r.key for r in mapping.recipes()} & set(EM_OIS) == {"ZAR"}
    zar = mapping.recipe("ZAR")
    assert zar.discount == (("swaps", "ZAR-ZARONIA-OIS"),)
    assert zar.projection == (("ZARONIA", "telescoping"), ("JIBAR", "ZAR-JIBAR-3M-IRS"))


def test_inr_and_thb_read_the_onshore_swaps():
    mapping = Mapping.load()
    # Onshore roots; the offshore (USD-settled) roots are IRSWNI and TBSWH.
    assert mapping.pillar("INR-MIBOR-OIS", "5Y").security == "IRSWO5 Curncy"
    assert mapping.pillar("THB-THOR-OIS", "5Y").security == "TBSWI5 Curncy"
    for template in ("INR-MIBOR-OIS", "THB-THOR-OIS"):
        assert not any(
            r.security.startswith(("IRSWNI", "TBSWH")) for r in mapping.pillars(template)
        )


def test_the_stale_lira_short_end_and_the_zaronia_index_are_not_pillars():
    mapping = Mapping.load()
    assert mapping.pillar("TRY-TLREF-OIS", "1W") is None
    assert mapping.pillar("TRY-TLREF-OIS", "2W") is None
    assert all(r.security != "ZARONIA Curncy" for r in mapping.pillars("ZAR-ZARONIA-OIS"))


def test_each_emerging_market_curve_has_its_overnight_fixing():
    mapping = Mapping.load()
    for series, security in EM_FIXINGS.items():
        row = mapping.fixing(series)
        assert (row.security, row.scale, row.source) == (security, 0.01, "fixings/rates.toml")


# --- the 6M EURIBOR strip (eur-euribor-6m-curve 2.1, 2.2) ----------------------------


def test_the_6m_euribor_strip_shares_the_3m_strips_tenors():
    mapping = Mapping.load()
    three = mapping.pillars("EUR-EURIBOR-3M-IRS")
    six = mapping.pillars("EUR-EURIBOR-6M-IRS")
    assert len(six) == 17
    assert [r.locator for r in six] == [r.locator for r in three]
    assert {r.scale for r in six} == {0.01}
    assert {r.source for r in six} == {"curves/irs.toml"}
    assert mapping.pillar("EUR-EURIBOR-6M-IRS", "10Y").security == "EUSA10 Curncy"
    assert all(r.security == f"EUSA{r.locator[:-1]} Curncy" for r in six)


def test_the_shipped_eur_recipe_projects_6m_euribor_off_its_own_strip():
    from helixio_connect.bloomberg.mapping import recipe_spec

    (served,) = [r for r in Mapping.load().answerable_recipes() if r.key == "EUR"]
    assert ("EUR-EURIBOR-6M", "EUR-EURIBOR-6M-IRS") in served.projection
    recipe = recipe_spec(served).to_recipe()
    assert set(recipe.projection_indices()) == {"ESTR", "EURIBOR", "EUR-EURIBOR-6M"}
    assert recipe.own_strip("EUR-EURIBOR-6M") == "EUR-EURIBOR-6M-IRS"
    assert recipe.own_strip("EURIBOR") == "EUR-EURIBOR-3M-IRS"
    assert recipe.telescopes("ESTR")


# --- the EUR 3s6s basis strip (tenor-basis-projections 6.2) ---------------------------


def test_the_3s6s_basis_strip_shares_the_euribor_strips_tenors():
    mapping = Mapping.load()
    three = mapping.pillars("EUR-EURIBOR-3M-IRS")
    basis = mapping.pillars("EUR-EURIBOR-3M-6M-BASIS")
    assert len(basis) == 17
    assert [r.locator for r in basis] == [r.locator for r in three]
    assert {r.scale for r in basis} == {0.0001}
    assert {r.source for r in basis} == {"curves/basis.toml"}
    assert mapping.pillar("EUR-EURIBOR-3M-6M-BASIS", "5Y").security == "EUBSV5 Curncy"
    assert all(r.security == f"EUBSV{r.locator[:-1]} Curncy" for r in basis)


def test_the_shipped_eur_recipe_does_not_read_the_3s6s_basis():
    (served,) = [r for r in Mapping.load().answerable_recipes() if r.key == "EUR"]
    assert "EUR-EURIBOR-3M-6M-BASIS" not in {source for _, source in served.projection}


# --- carrying a deposit print to a past date -------------------------------------


def test_the_deposit_carry_window_is_a_rule_and_off_unless_set(tmp_path):
    overlay = write(tmp_path, "desk.toml", "[rules]\ndeposit_carry_days = 3\n")
    assert Mapping.load(overlay).rule("deposit_carry_days") == 3
    assert Mapping.load().rule("deposit_carry_days", 0) == 0, "the shipped mapping sets none"


@pytest.mark.parametrize("value", ["-1", "1.5", '"3"', "true"])
def test_a_deposit_carry_window_that_is_not_a_whole_number_is_refused(tmp_path, value):
    overlay = write(tmp_path, "desk.toml", f"[rules]\ndeposit_carry_days = {value}\n")
    with pytest.raises(MappingError, match=r"desk\.toml.*deposit_carry_days"):
        Mapping.load(overlay)
