"""How the mapping states and resolves its settings: one declaration, one
cascade, `[defaults]`, `unset`, credit merging and `explain`. The
connect-mapping-settings specification."""

import pathlib

import pytest

from helixio_connect import Mapping, MappingError
from helixio_connect.__main__ import main
from helixio_connect.bloomberg import settings
from helixio_connect.bloomberg.mapping import shipped_files

ROOT = pathlib.Path(__file__).resolve().parent.parent

OIS = """
[strip."USD-SOFR-OIS".pillars]
1Y = "US1 Curncy"
5Y = "US5 Curncy"
"""


def load(*texts):
    """A mapping from TOML documents layered in order, nothing shipped beneath."""
    return Mapping.from_documents([(f"file{n}.toml", text) for n, text in enumerate(texts, 1)])


def over_shipped(tmp_path, text, name="desk.toml"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return Mapping.load(path), str(path)


def explained(mapping, key, kind=None):
    return {line.setting: line for line in mapping.explain(key, kind)}


# --- the declaration ----------------------------------------------------------------


def test_every_setting_is_declared_for_the_kinds_that_read_it():
    common = {"field", "date_field", "scale"}
    strip = common | {"quote", "divisor", "pair", "overrides"}
    generic = {
        "start_field",
        "end_field",
        "contract_field",
        "convexity_field",
        "bank",
        "count",
        "follows",
        "convexity_scale",
        "convexity_model",
    }
    credit = common | {"quote", "coupon", "coupon_field", "coupon_scale", "recovery_field"}
    # A meeting strip's kind of date, and the roll.
    added = {"dates", "roll_days"}
    assert set(settings.SCHEMA) == strip | generic | credit | {"version_field"} | added
    assert settings.SCHEMA["dates"].families == ("meeting-date OIS",)
    assert settings.SCHEMA["roll_days"].families == ("meeting-date OIS",)
    for kind in ("fixing", "fx", "equity", "future"):
        assert set(settings.allowed(kind, "pillar")) == common
        assert set(settings.allowed(kind, "default")) == common
    assert set(settings.allowed("credit", "template")) == credit
    assert set(settings.allowed("credit_index", "template")) == credit | {"version_field"}
    assert set(settings.allowed("strip", "pillar", "FX swap")) == strip
    assert set(settings.allowed("strip", "pillar", "NDF")) == common | {"pair", "overrides"}
    assert set(settings.allowed("strip", "pillar", "OIS")) == common | {"overrides"}


def test_the_generic_settings_carry_their_families():
    futures_only = {
        "contract_field",
        "convexity_field",
        "count",
        "follows",
        "convexity_scale",
        "convexity_model",
    }
    for name in futures_only:
        assert settings.SCHEMA[name].families == ("rate future",), name
    assert settings.SCHEMA["bank"].families == ("meeting-date OIS",)
    for name in ("start_field", "end_field"):
        assert set(settings.SCHEMA[name].families) == {"meeting-date OIS", "rate future"}
    # None of them is a pillar's to state.
    assert not futures_only & set(settings.allowed("strip", "pillar", "rate future"))
    assert futures_only <= set(settings.allowed("strip", "template", "rate future"))
    assert futures_only <= set(settings.allowed("strip", "default", "rate future"))


# --- the cascade --------------------------------------------------------------------


def test_each_level_in_turn():
    held = load(
        """
        [defaults."OIS"]
        scale = 0.01

        [strip."USD-SOFR-OIS".pillars]
        1Y = "US1 Curncy"
        5Y = { security = "US5 Curncy", scale = 1.0 }
        """
    )
    assert held.pillar("USD-SOFR-OIS", "1Y").scale == 0.01
    assert held.pillar("USD-SOFR-OIS", "5Y").scale == 1.0


def test_a_resolved_setting_reports_the_level_and_file_that_stated_it():
    held = load('[strip."USD-SOFR-OIS"]\nscale = 0.01\n' + OIS)
    got = explained(held, "USD-SOFR-OIS:5Y")
    assert (got["scale"].level, got["scale"].target, got["scale"].source) == (
        "template",
        "USD-SOFR-OIS",
        "file1.toml",
    )
    assert (got["field"].value, got["field"].level, got["field"].source) == (
        "PX_LAST",
        "built-in",
        None,
    )
    assert (got["security"].level, got["security"].source) == ("pillar", "file1.toml")


def test_a_nearer_level_in_an_earlier_file_outranks_a_farther_one_in_a_later_file():
    shipped = '[strip."USD-SOFR-OIS"]\nscale = 0.01\nfield = "PX_MID"\n' + OIS
    overlay = '[defaults."OIS"]\nfield = "PX_BID"\nscale = 1.0\n'
    row = load(shipped, overlay).pillar("USD-SOFR-OIS", "1Y")
    assert (row.field, row.scale) == ("PX_MID", 0.01)


def test_within_a_level_the_later_file_wins():
    first = '[defaults."OIS"]\nscale = 0.01\nfield = "PX_MID"\n' + OIS
    second = '[defaults."OIS"]\nfield = "PX_BID"\n'
    row = load(first, second).pillar("USD-SOFR-OIS", "1Y")
    assert (row.field, row.scale) == ("PX_BID", 0.01), "each setting on its own"
    templates = (
        '[strip."USD-SOFR-OIS"]\nscale = 0.01\n' + OIS,
        '[strip."USD-SOFR-OIS"]\nscale = 0.02\n',
    )
    assert load(*templates).pillar("USD-SOFR-OIS", "1Y").scale == 0.02


# --- defaults -----------------------------------------------------------------------


def test_a_strip_that_states_only_its_pillars_takes_its_familys_default():
    held = load('[defaults."OIS"]\nscale = 0.01\n' + OIS)
    assert {row.scale for row in held.pillars("USD-SOFR-OIS")} == {0.01}


def test_a_default_reaches_only_its_own_family():
    held = load(
        '[defaults."OIS"]\nscale = 0.01\n[defaults."IRS"]\nscale = 0.5\n'
        + OIS
        + '[strip."EUR-EURIBOR-3M-IRS".pillars]\n5Y = "EU5 Curncy"\n'
    )
    assert held.pillar("USD-SOFR-OIS", "5Y").scale == 0.01
    assert held.pillar("EUR-EURIBOR-3M-IRS", "5Y").scale == 0.5


def test_every_fixing_takes_the_fixing_default():
    held = load('[defaults.fixing]\nscale = 0.01\n[fixing]\n"USD-SOFR" = "SOFRRATE Index"\n')
    assert held.fixing("USD-SOFR").scale == 0.01
    assert explained(held, "USD-SOFR")["scale"].target == "defaults.fixing"


def test_a_spot_or_future_default():
    held = load(
        '[defaults.fx]\nfield = "PX_MID"\n[fx]\n"EUR/USD" = "EURUSD Curncy"\n'
        '"GBP/USD" = { security = "GBPUSD Curncy", field = "PX_BID" }\n'
    )
    assert (held.fx("EUR/USD").field, held.fx("EUR/USD").scale) == ("PX_MID", 1.0)
    assert held.fx("GBP/USD").field == "PX_BID"


def test_a_row_restated_in_a_later_file_is_replaced_whole():
    first = (
        '[fixing]\n"USD-SOFR" = { security = "SOFRRATE Index", scale = 0.01, field = "PX_MID" }\n'
    )
    second = '[fixing]\n"USD-SOFR" = { security = "OTHER Index", scale = 1 }\n'
    row = load(first, second).fixing("USD-SOFR")
    assert (row.security, row.scale, row.field) == ("OTHER Index", 1.0, "PX_LAST")


def test_a_generic_strip_takes_its_fields_from_its_familys_default():
    held = load(
        """
        [defaults."meeting-date OIS"]
        scale = 0.01
        bank = "FED"
        start_field = "SW_EFF_DT"
        end_field = "MATURITY"

        [strip."USD-SOFR-MeetingOIS".generics]
        1 = "USSOSR1 Curncy"
        """
    )
    strip = held.generic("USD-SOFR-MeetingOIS")
    assert (strip.bank, strip.start_field, strip.end_field) == ("FED", "SW_EFF_DT", "MATURITY")
    assert explained(held, "USD-SOFR-MeetingOIS")["bank"].level == "default"


def test_an_unknown_defaults_name_is_refused_with_the_names_that_are_accepted():
    with pytest.raises(MappingError) as refused:
        load('[defaults."OSI"]\nscale = 0.01\n')
    message = str(refused.value)
    assert "file1.toml, defaults OSI" in message and "neither a kind of entry" in message
    assert "credit_index" in message and "OIS" in message and "meeting-date OIS" in message


def test_a_setting_the_family_does_not_take_names_the_families_that_do():
    with pytest.raises(MappingError, match=r"defaults OIS: bank belongs to .*meeting-date OIS"):
        load('[defaults."OIS"]\nbank = "FED"\n')
    with pytest.raises(MappingError, match=r"defaults fixing: unknown entry 'quote'; .*scale"):
        load('[defaults.fixing]\nquote = "points"\n')
    with pytest.raises(MappingError, match=r"defaults credit: unknown entry 'version_field'"):
        load('[defaults.credit]\nversion_field = "VERSION"\n')


def test_a_default_of_the_wrong_type_is_refused():
    with pytest.raises(MappingError, match="defaults OIS: scale must be a positive number"):
        load('[defaults."OIS"]\nscale = "big"\n')
    with pytest.raises(MappingError, match="defaults FX swap: quote must be"):
        load('[defaults."FX swap"]\nquote = "sideways"\n')
    with pytest.raises(MappingError, match="defaults OIS: must be a table"):
        load("[defaults]\nOIS = 0.01\n")


def test_a_key_left_incomplete_names_the_levels_a_scale_may_be_stated_at():
    with pytest.raises(MappingError) as refused:
        load(OIS)
    message = str(refused.value)
    assert "strip USD-SOFR-OIS, pillar 1Y: no scale" in message
    assert 'for the pillar, for USD-SOFR-OIS or under [defaults."OIS"]' in message
    with pytest.raises(MappingError, match=r"no scale.*on the row or under \[defaults.fixing\]"):
        load('[fixing]\n"USD-SOFR" = "SOFRRATE Index"\n')


def test_two_shipped_files_stating_one_default_are_refused_naming_both(monkeypatch):
    import helixio_connect.bloomberg.mapping as mapping_module

    doubled = [*shipped_files(), ("zz/extra.toml", '[defaults."OIS"]\nscale = 0.02\n')]
    monkeypatch.setattr(mapping_module, "shipped_files", lambda: doubled)
    with pytest.raises(MappingError) as refused:
        Mapping.load()
    message = str(refused.value)
    assert "zz/extra.toml: the default scale for OIS is also stated in curves/ois.toml" in message


# --- unset --------------------------------------------------------------------------


def test_a_template_unsets_a_family_default_and_takes_the_built_in():
    held = load(
        '[defaults."OIS"]\nscale = 0.01\nfield = "PX_MID"\n'
        '[strip."USD-SOFR-OIS"]\nunset = ["field"]\n'
        + OIS
        + '[strip."EUR-ESTR-OIS".pillars]\n1Y = "EE1 Curncy"\n'
    )
    assert held.pillar("USD-SOFR-OIS", "1Y").field == "PX_LAST"
    assert held.pillar("EUR-ESTR-OIS", "1Y").field == "PX_MID"
    assert explained(held, "USD-SOFR-OIS:1Y")["field"].level == "built-in"


def test_a_later_default_may_unset_an_earlier_one():
    held = load(
        '[defaults."OIS"]\nscale = 0.01\nfield = "PX_MID"\n' + OIS,
        '[defaults."OIS"]\nunset = ["field"]\n',
    )
    row = held.pillar("USD-SOFR-OIS", "1Y")
    assert (row.field, row.scale) == ("PX_LAST", 0.01)


def test_a_pillar_that_unsets_a_required_setting_is_refused_as_incomplete():
    with pytest.raises(MappingError, match="pillar 1Y: no scale"):
        load(
            '[defaults."OIS"]\nscale = 0.01\n'
            '[strip."USD-SOFR-OIS".pillars]\n1Y = { security = "US1 Curncy", unset = ["scale"] }\n'
        )


def test_a_setting_both_stated_and_unset_is_refused():
    with pytest.raises(MappingError, match="strip USD-SOFR-OIS: scale is both stated and unset"):
        load('[strip."USD-SOFR-OIS"]\nscale = 0.01\nunset = ["scale"]\n' + OIS)


def test_unsetting_a_setting_the_entry_does_not_take_is_refused():
    with pytest.raises(MappingError) as refused:
        load('[strip."USD-SOFR-OIS"]\nscale = 0.01\nunset = ["quote"]\n' + OIS)
    assert "unset names 'quote', which is not a setting stated here" in str(refused.value)
    assert "field, date_field, scale, overrides" in str(refused.value)
    with pytest.raises(MappingError, match="unset must be a list of setting names"):
        load('[strip."USD-SOFR-OIS"]\nscale = 0.01\nunset = "scale"\n' + OIS)


# --- credit entries merge -----------------------------------------------------------


def test_one_setting_of_a_shipped_credit_family_is_changed(tmp_path):
    shipped = Mapping.load().credit("CDX.NA.IG.45v1")
    mine, _ = over_shipped(tmp_path, '[credit_index."CDX.NA.IG"]\nrecovery_field = "MY_RECOVERY"\n')
    merged = mine.credit("CDX.NA.IG.45v1")
    assert merged.recovery_field == "MY_RECOVERY"
    for name in ("quote", "scale", "coupon_field", "version_field", "pillars", "source"):
        assert getattr(merged, name) == getattr(shipped, name), name


def test_a_ladder_restated_replaces_the_ladder_and_keeps_the_settings(tmp_path):
    turkey = "TURKEY/SeniorUnSec/CR14/USD"
    shipped = Mapping.load().credit(turkey)
    assert len(shipped.pillars) == 8
    mine, path = over_shipped(
        tmp_path, f'[credit."{turkey}".pillars]\n5Y = "MINE5 Curncy"\n1Y = "MINE1 Curncy"\n'
    )
    merged = mine.credit(turkey)
    assert merged.pillars == (("1Y", "MINE1 Curncy"), ("5Y", "MINE5 Curncy"))
    assert (merged.quote, merged.scale, merged.recovery_field) == (
        shipped.quote,
        shipped.scale,
        shipped.recovery_field,
    )
    assert merged.source == path, "the entry names the file its ladder came from"


def test_an_entry_restated_in_full_resolves_as_the_overlay_states_it(tmp_path):
    mine, _ = over_shipped(
        tmp_path,
        """
        [credit_index."CDX.NA.IG"]
        quote = "spread"
        scale = 0.01
        field = "PX_MID"
        recovery_field = "MY_RECOVERY"
        security = "MINE S{series} {tenor} Corp"
        tenors = ["5Y"]
        unset = ["coupon_field", "version_field"]
        """,
    )
    entry = mine.credit("CDX.NA.IG.45v1")
    assert (entry.quote, entry.scale, entry.field) == ("spread", 0.01, "PX_MID")
    assert (entry.coupon_field, entry.version_field, entry.coupon) == (None, None, None)
    assert entry.pillars == (("5Y", "MINE S45 5Y Corp"),)


def test_an_inherited_coupon_field_is_dropped_with_unset(tmp_path):
    mine, _ = over_shipped(
        tmp_path, '[credit_index."CDX.NA.IG"]\ncoupon = 0.01\nunset = ["coupon_field"]\n'
    )
    entry = mine.credit("CDX.NA.IG.45v1")
    assert (entry.coupon, entry.coupon_field) == (0.01, None)
    # Without the stated coupon the entry would have nothing to quote against.
    with pytest.raises(MappingError, match="must state the running coupon"):
        over_shipped(tmp_path, '[credit_index."CDX.NA.IG"]\nunset = ["coupon_field"]\n', "b.toml")


def test_a_credit_family_states_only_its_ladder_under_a_default():
    held = load(
        """
        [defaults.credit_index]
        quote = "quoted"
        scale = 0.0001
        coupon_field = "SW_SPREAD"
        recovery_field = "CDS_RECOVERY_RT"

        [credit_index."CDX.NA.IG"]
        version_field = "VERSION"
        security = "CDX IG CDSI S{series} {tenor} Corp"
        tenors = ["5Y", "3Y"]
        """
    )
    entry = held.credit("CDX.NA.IG.45v2")
    assert (entry.quote, entry.scale, entry.coupon_field, entry.recovery_field) == (
        "quoted",
        0.0001,
        "SW_SPREAD",
        "CDS_RECOVERY_RT",
    )
    assert [tenor for tenor, _ in entry.pillars] == ["3Y", "5Y"] and entry.version == 2


def test_a_credit_entry_with_no_ladder_anywhere_is_refused():
    with pytest.raises(MappingError, match="credit_index CDX.NA.IG: no security"):
        load('[credit_index."CDX.NA.IG"]\nquote = "quoted"\nscale = 0.0001\n')
    with pytest.raises(MappingError, match="pillars must be a table of tenor = security"):
        load('[credit."ACME/SeniorUnSec/XR14/USD"]\nquote = "spread"\nscale = 0.0001\n')


# --- explain ------------------------------------------------------------------------


def test_a_shipped_forward_pillar_is_explained_under_an_overlay(tmp_path):
    mine, path = over_shipped(
        tmp_path, '[defaults."FX swap"]\nquote = "outright"\noverrides = {}\n'
    )
    got = explained(mine, "EUR-USD-FXSWAP:1M")
    assert (got["quote"].value, got["quote"].level, got["quote"].source) == (
        "outright",
        "default",
        path,
    )
    assert got["quote"].target == 'defaults."FX swap"'
    assert (got["pair"].level, got["pair"].target, got["pair"].source) == (
        "template",
        "EUR-USD-FXSWAP",
        "fx/forwards.toml",
    )
    assert (got["security"].value, got["security"].level, got["security"].source) == (
        "EUR1M Curncy",
        "pillar",
        "fx/forwards.toml",
    )
    assert (got["field"].value, got["field"].level) == ("PX_LAST", "built-in")
    assert "divisor" not in got, "an outright has no divisor"
    shipped = explained(Mapping.load(), "EUR-USD-FXSWAP:1M")
    assert (shipped["divisor"].value, shipped["divisor"].level) == (10000.0, "template")


def test_a_merged_credit_family_names_the_file_that_last_stated_each_setting(tmp_path):
    mine, path = over_shipped(tmp_path, '[credit_index."CDX.NA.HY"]\nrecovery_field = "MINE"\n')
    got = explained(mine, "CDX.NA.HY")
    assert (got["recovery_field"].level, got["recovery_field"].source) == ("entry", path)
    assert (got["quote"].value, got["quote"].source) == ("price", "credit/cds.toml")
    assert (got["coupon_field"].level, got["coupon_field"].target) == (
        "default",
        "defaults.credit_index",
    )
    assert got["tenors"].source == "credit/cds.toml"


def test_a_key_held_by_two_kinds_needs_its_kind():
    held = load(
        '[fixing]\n"FX-EURUSD" = { security = "EURUSD WMCO Curncy", scale = 1 }\n'
        '[[equity]]\nname = "FX-EURUSD"\nsecurity = "ODD US Equity"\n'
    )
    with pytest.raises(MappingError, match="FX-EURUSD is held as equity, fixing: name the kind"):
        held.explain("FX-EURUSD")
    assert explained(held, "FX-EURUSD", "equity")["security"].value == "ODD US Equity"


def test_an_unknown_key_is_named():
    with pytest.raises(MappingError, match="the mapping holds no USD-NOPE-OIS:5Y to explain"):
        Mapping.load().explain("USD-NOPE-OIS:5Y")
    with pytest.raises(MappingError, match="holds no fx USD-SOFR to explain"):
        Mapping.load().explain("USD-SOFR", kind="fx")


def test_a_mapping_built_in_code_has_no_file_to_name():
    shipped = Mapping.load()
    built = Mapping(shipped.rows(), shipped.recipes())
    with pytest.raises(MappingError, match="built from rows in code"):
        built.explain("USD-SOFR-OIS:5Y")


def test_the_command_explains_a_pillar_with_an_overlay(tmp_path, capsys):
    overlay = tmp_path / "desk.toml"
    overlay.write_text(
        '[strip."USD-SOFR-OIS".pillars]\n5Y = "USOSFR5 BGN Curncy"\n', encoding="utf-8"
    )
    assert main(["explain", "USD-SOFR-OIS:5Y", "--mapping", str(overlay)]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines == [
        f"security = 'USOSFR5 BGN Curncy'  <- pillar USD-SOFR-OIS:5Y ({overlay})",
        "field = 'PX_LAST'  <- built-in",
        "date_field = 'LAST_UPDATE_DT'  <- built-in",
        'scale = 0.01  <- default defaults."OIS" (curves/ois.toml)',
        "overrides = ()  <- built-in",
    ]


def test_the_command_fails_for_a_key_the_mapping_does_not_hold(capsys):
    assert main(["explain", "USD-NOPE-OIS:5Y"]) == 1
    assert "holds no USD-NOPE-OIS:5Y to explain" in capsys.readouterr().err


# --- the shipped files --------------------------------------------------------------


def test_no_shipped_strip_restates_what_its_family_default_states():
    files = dict(shipped_files())
    ois = files["curves/ois.toml"]
    assert ois.count("scale =") == 1 and '[defaults."OIS"]\nscale = 0.01' in ois
    assert {row.scale for row in Mapping.load().rows() if row.template == "USD-SOFR-OIS"} == {0.01}
    forwards = files["fx/forwards.toml"]
    assert forwards.count('quote = "points"') == 1 and forwards.count("overrides =") == 1
    assert forwards.count("divisor =") == 5, "the divisor is each strip's own"
    credit = files["credit/cds.toml"]
    assert credit.count('recovery_field = "CDS_RECOVERY_RT"') == 1, "the index default alone"
    assert credit.count('recovery_field = "CDS_RR"') == 1, "the single-name default alone"
    for name in ("sovereigns", "investment_grade", "high_yield"):
        stated = files[f"credit/{name}.toml"]
        assert "recovery_field" not in stated and "quote =" not in stated, name


def test_one_overlay_table_makes_every_shipped_forward_strip_an_outright(tmp_path):
    mine, _ = over_shipped(tmp_path, '[defaults."FX swap"]\nquote = "outright"\noverrides = {}\n')
    forwards = [row for row in mine.rows() if row.template and row.template.endswith("-FXSWAP")]
    assert {row.template for row in forwards} == {
        "EUR-USD-FXSWAP",
        "GBP-USD-FXSWAP",
        "JPY-USD-FXSWAP",
        "ZAR-USD-FXSWAP",
        "TRY-USD-FXSWAP",
    }
    assert {(row.quote, row.divisor, row.overrides) for row in forwards} == {("outright", None, ())}
    # The pair each strip states for itself still turns a USD-first outright round.
    assert {row.reciprocal for row in forwards if row.template == "JPY-USD-FXSWAP"} == {True}


def test_a_file_that_states_everything_itself_resolves_as_it_did():
    """The row form, and every setting on the strip: no default is consulted."""
    held = load(
        """
        [[strip]]
        template = "USD-SOFR-OIS"
        locator = "5Y"
        security = "US5 Curncy"
        scale = 0.01
        field = "PX_MID"
        """
    )
    row = held.pillar("USD-SOFR-OIS", "5Y")
    assert (row.security, row.scale, row.field, row.row) == ("US5 Curncy", 0.01, "PX_MID", 1)
    assert explained(held, "USD-SOFR-OIS:5Y")["scale"].level == "pillar"


# --- replace = true -----------------------------------------------------------------

SEVENTEEN = (
    '[strip."USD-SOFR-OIS"]\nscale = 0.01\nfield = "PX_MID"\n[strip."USD-SOFR-OIS".pillars]\n'
    + "".join(f'{n}Y = "US{n} Curncy"\n' for n in range(1, 18))
)

THREE = """
[strip."USD-SOFR-OIS"]
replace = true
scale = 0.01

[strip."USD-SOFR-OIS".pillars]
2Y = "MINE2 Curncy"
5Y = "MINE5 Curncy"
10Y = "MINE10 Curncy"
"""


def locators(held, template="USD-SOFR-OIS"):
    return [row.locator for row in held.pillars(template)]


def test_a_replaced_strip_drops_every_pillar_beneath_it():
    held = load(SEVENTEEN, THREE)
    assert locators(held) == ["2Y", "5Y", "10Y"]
    assert {row.security for row in held.pillars("USD-SOFR-OIS")} == {
        "MINE2 Curncy",
        "MINE5 Curncy",
        "MINE10 Curncy",
    }


def test_a_replaced_strip_keeps_none_of_the_template_settings_beneath_it():
    held = load(SEVENTEEN, THREE)
    assert {row.field for row in held.pillars("USD-SOFR-OIS")} == {"PX_LAST"}


def test_the_family_default_still_reaches_a_replaced_strip():
    shipped = '[defaults."OIS"]\nscale = 0.01\nfield = "PX_MID"\n' + OIS
    overlay = (
        '[strip."USD-SOFR-OIS"]\nreplace = true\n[strip."USD-SOFR-OIS".pillars]\n2Y = "M2 Curncy"\n'
    )
    row = load(shipped, overlay).pillar("USD-SOFR-OIS", "2Y")
    assert (row.scale, row.field) == (0.01, "PX_MID")


def test_replace_reaches_its_own_template_alone():
    other = (
        '[strip."EUR-ESTR-OIS"]\nscale = 0.01\n[strip."EUR-ESTR-OIS".pillars]\n1Y = "EE1 Curncy"\n'
    )
    held = load(SEVENTEEN + other, THREE)
    assert locators(held, "EUR-ESTR-OIS") == ["1Y"]
    assert len(locators(held)) == 3


def test_a_later_file_lays_over_a_replaced_strip_as_usual():
    later = '[strip."USD-SOFR-OIS".pillars]\n30Y = "LATER30 Curncy"\n5Y = "LATER5 Curncy"\n'
    held = load(SEVENTEEN, THREE, later)
    assert locators(held) == ["2Y", "5Y", "10Y", "30Y"]
    assert held.pillar("USD-SOFR-OIS", "5Y").security == "LATER5 Curncy"


@pytest.mark.parametrize(
    ("table", "needle"),
    [
        (
            '[strip."USD-SOFR-OIS"]\nreplace = true\nscale = 0.01\n',
            "replace = true states the whole strip",
        ),
        (
            '[strip."USD-SOFR-OIS"]\nreplace = "yes"\nscale = 0.01\n'
            '[strip."USD-SOFR-OIS".pillars]\n1Y = "US1 Curncy"\n',
            "replace must be true or false",
        ),
    ],
)
def test_an_invalid_replace_is_refused_naming_the_strip(table, needle):
    with pytest.raises(MappingError, match=f"file1.toml, strip USD-SOFR-OIS: {needle}"):
        load(table)


def test_replace_false_changes_nothing():
    overlay = THREE.replace("replace = true", "replace = false")
    assert len(locators(load(SEVENTEEN, overlay))) == 17


def test_an_explanation_names_the_file_that_replaced_the_strip():
    held = load(SEVENTEEN, THREE)
    got = explained(held, "USD-SOFR-OIS:5Y")
    assert (got["replaced"].value, got["replaced"].target) == ("file2.toml", "USD-SOFR-OIS")
    assert (got["scale"].source, got["field"].level) == ("file2.toml", "built-in")
    untouched = explained(load(SEVENTEEN), "USD-SOFR-OIS:5Y")
    assert "replaced" not in untouched


def test_two_shipped_files_stating_one_pillar_are_refused_even_with_replace(monkeypatch):
    import helixio_connect.bloomberg.mapping as mapping_module

    extra = (
        "zz/extra.toml",
        '[strip."USD-SOFR-OIS"]\nreplace = true\n[strip."USD-SOFR-OIS".pillars]\n5Y = "X Curncy"\n',
    )
    monkeypatch.setattr(mapping_module, "shipped_files", lambda: [*shipped_files(), extra])
    with pytest.raises(
        MappingError, match="zz/extra.toml: the pillar USD-SOFR-OIS:5Y is also stated"
    ):
        Mapping.load()
