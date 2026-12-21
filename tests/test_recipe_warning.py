"""The warning that names what a recipe loses for want of mapping rows."""

import logging
import pickle

import pytest

from helixio_connect import BloombergSource, FakeTransport, Mapping

LOGGER = "helixio_connect.bloomberg.mapping"

STRIPS = """
[strip."USD-SOFR-OIS"]
scale = 0.01
[strip."USD-SOFR-OIS".pillars]
5Y = "USOSFR5 Curncy"

[strip."EUR-ESTR-OIS"]
scale = 0.01
[strip."EUR-ESTR-OIS".pillars]
5Y = "EESWE5 Curncy"
"""

USD_WITH_FUTURES = """
[[recipe]]
key = "USD"
currency = "USD"
discount = [["futures", "USD-SOFR-3M-FUT"], ["swaps", "USD-SOFR-OIS"]]
projection = { SOFR = "telescoping" }
"""

EUR_WITH_EURIBOR = """
[[recipe]]
key = "EUR"
currency = "EUR"
discount = [["swaps", "EUR-ESTR-OIS"]]
projection = { ESTR = "telescoping", EURIBOR = "EUR-EURIBOR-3M-IRS" }
"""

GBP_UNMAPPED = """
[[recipe]]
key = "GBP"
currency = "GBP"
discount = [["swaps", "GBP-SONIA-OIS"]]
projection = { SONIA = "telescoping" }
"""


def warnings(caplog):
    return [r.getMessage() for r in caplog.records if r.name == LOGGER and r.levelname == "WARNING"]


@pytest.fixture
def caplog(caplog):
    caplog.set_level(logging.WARNING, logger=LOGGER)
    return caplog


def test_a_dropped_discount_segment_is_named_with_its_template_and_file(caplog):
    mapping = Mapping.from_toml(STRIPS + USD_WITH_FUTURES, "desk.toml")
    (usd,) = mapping.answerable_recipes()
    assert usd.discount == (("swaps", "USD-SOFR-OIS"),)
    (message,) = warnings(caplog)
    assert "recipe USD (desk.toml)" in message
    assert "futures discount segment" in message and "USD-SOFR-3M-FUT" in message


def test_a_dropped_projection_is_named_with_its_index_and_template(caplog):
    mapping = Mapping.from_toml(STRIPS + EUR_WITH_EURIBOR, "desk.toml")
    (eur,) = mapping.answerable_recipes()
    assert eur.projection == (("ESTR", "telescoping"),)
    (message,) = warnings(caplog)
    assert "recipe EUR" in message and "EURIBOR projection" in message
    assert "EUR-EURIBOR-3M-IRS" in message


def test_a_recipe_dropped_whole_names_its_templates_and_helixios_own(caplog):
    mapping = Mapping.from_toml(STRIPS + GBP_UNMAPPED, "desk.toml")
    assert mapping.answerable_recipes() == []
    (message,) = warnings(caplog)
    assert "recipe GBP (desk.toml) is not served" in message
    assert "GBP-SONIA-OIS" in message and "helixio's own recipe is used for GBP" in message


def test_a_recipe_served_as_configured_warns_nothing(caplog):
    text = STRIPS + (
        '[[recipe]]\nkey = "USD"\ncurrency = "USD"\ndiscount = [["swaps", "USD-SOFR-OIS"]]\n'
    )
    Mapping.from_toml(text).answerable_recipes()
    assert warnings(caplog) == []


def test_a_trim_is_warned_once_however_many_fetches_ask(caplog):
    source = BloombergSource(
        Mapping.from_toml(STRIPS + USD_WITH_FUTURES, "desk.toml"), transport=FakeTransport()
    )
    for _ in range(3):
        source.recipes(None)
    assert len(warnings(caplog)) == 1


def test_the_warned_set_is_not_compared_or_pickled(caplog):
    mapping = Mapping.from_toml(STRIPS + USD_WITH_FUTURES, "desk.toml")
    fresh = Mapping.from_toml(STRIPS + USD_WITH_FUTURES, "desk.toml")
    mapping.answerable_recipes()
    assert mapping == fresh
    restored = pickle.loads(pickle.dumps(mapping))
    restored.answerable_recipes()
    assert len(warnings(caplog)) == 2, "a restored mapping warns again"


def test_the_shipped_mapping_alone_trims_nothing(caplog):
    BloombergSource(transport=FakeTransport()).recipes(None)
    assert warnings(caplog) == []
