"""The documentation is executed: every Python sample runs, every TOML sample loads."""

import dataclasses
import datetime
import importlib.util
import pathlib
import re

import helixio as hlx
import pytest

import helixio_connect.bloomberg.source as source_module
from helixio_connect import FakeTransport, Mapping, MappingError, synthetic_transport
from helixio_connect.bloomberg.mapping import upcoming_contracts

ROOT = pathlib.Path(__file__).resolve().parents[1]
#: The full guide: the long README moved here, and its code blocks are run as written.
GUIDE = "docs/guide.md"
FENCE = re.compile(r"```(\w+)\n(.*?)```", re.DOTALL)


def blocks(path, language):
    found = [
        body
        for lang, body in FENCE.findall((ROOT / path).read_text(encoding="utf-8"))
        if lang == language
    ]
    assert found, f"no {language} block in {path}"
    return found


@pytest.fixture(autouse=True)
def no_default_source():
    yield
    hlx.set_data_source(None)


@pytest.fixture
def desk_overlay(tmp_path, monkeypatch):
    """The override example of docs/mapping.md, saved as `desk.toml` in the cwd."""
    (overlay,) = [b for b in blocks("docs/mapping.md", "toml") if b.startswith("# desk.toml")]
    (tmp_path / "desk.toml").write_text(overlay, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path / "desk.toml"


@pytest.fixture
def fake_terminal(monkeypatch):
    """`BloombergSource()` as written, with the Terminal replaced by invented data."""
    today = datetime.date.today()
    fake = synthetic_transport(today)
    # The securities the README names, with invented terms and prices.
    fake.quote("AAPL US Equity", 231.5, today).quote("TYH7 Comdty", 111.25, today)
    bond = {
        "ID_ISIN": "US91282CJJ18",
        "ID_BB_GLOBAL": "BBG01JZY4GQ6",
        "SECURITY_DES": "T 4 1/2 11/15/33",
        "CRNCY": "USD",
        "CPN": 4.5,
        "CPN_FREQ": 2,
        "DAY_CNT_DES": "ACT/ACT",
        "INT_ACC_DT": datetime.date(2023, 11, 15),
        "ISSUE_DT": datetime.date(2023, 11, 15),
        "FIRST_CPN_DT": datetime.date(2024, 5, 15),
        "MATURITY": datetime.date(2033, 11, 15),
        "DAYS_TO_SETTLE": 1,
        "CALC_TYP": 1,
        "CALC_TYP_DES": "STREET CONVENTION",
        "REDEMP_VAL": 100.0,
        "CALLABLE": False,
        "FLOATER": False,
        "INFLATION_LINKED_INDICATOR": False,
        "SINKABLE": False,
    }
    for field, value in bond.items():
        fake.set_reference("/isin/US91282CJJ18", field, value)
    fake.quote("/isin/US91282CJJ18", 98.5, today)
    monkeypatch.setattr(source_module, "XbbgTransport", lambda host, port, timeout: fake)


# docs/transport.md


def test_the_transport_samples_run_under_the_fake():
    samples = blocks("docs/transport.md", "python")
    assert len(samples) == 3
    for sample in samples:
        exec(compile(sample, "docs/transport.md", "exec"), {"__name__": "__docs__"})


# --- docs/recording.md -----------------------------------------------------------


def test_the_recording_samples_run_under_the_fake(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(source_module, "_today", lambda: datetime.date(2026, 11, 16))
    samples = blocks("docs/recording.md", "python")
    assert len(samples) == 4
    scope = {"__name__": "__docs__"}
    for sample in samples:
        exec(compile(sample, "docs/recording.md", "exec"), scope)
    out = capsys.readouterr().out
    assert "2026-11-13 2026-11-16 False" in out and "USD-SOFR 2025-11-13 2026-11-13" in out
    assert not list(tmp_path.iterdir())


# --- docs/historical.md ----------------------------------------------------------


def test_the_historical_samples_run_with_no_terminal(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(source_module, "_today", lambda: datetime.date(2026, 11, 16))

    def no_terminal(*args, **kwargs):
        raise AssertionError("a sample built a Bloomberg transport")

    monkeypatch.setattr(source_module, "XbbgTransport", no_terminal)
    samples = blocks("docs/historical.md", "python")
    assert len(samples) == 2
    scope = {"__name__": "__docs__"}
    for sample in samples:
        exec(compile(sample, "docs/historical.md", "exec"), scope)
    out = capsys.readouterr().out
    assert out.startswith("1.1\n") and "EUR/USD" in out
    assert not list(tmp_path.iterdir())


# docs/mapping.md


def test_the_documented_override_example_loads(desk_overlay):
    shipped, mine = Mapping.load(), Mapping.load(desk_overlay)
    assert mine.pillar("USD-SOFR-OIS", "5Y").security == "USOSFR5 BGN Curncy"
    assert mine.pillar("USD-SOFR-OIS", "5Y").source.endswith("desk.toml")
    assert shipped.pillar("USD-SOFR-OIS", "5Y").security == "USOSFR5 Curncy"
    assert [r.locator for r in mine.pillars("CNY-SHIFON-OIS")] == ["1Y", "5Y"]
    assert "CNY" in {r.key for r in mine.answerable_recipes()}
    assert mine.recipe("CNY").source.endswith("desk.toml")
    # The example's point: helixio ships no recipe for CNY on its own collateral.
    import datetime

    import helixio as hlx

    with pytest.raises(hlx.MissingMarketInputError, match="CNY"):
        hlx.MarketContext(datetime.date(2026, 11, 13)).recipe("CNY")
    assert len(mine.rows()) == len(shipped.rows()) + 2


def test_every_documented_row_loads(desk_overlay):
    samples = blocks("docs/mapping.md", "toml")
    assert len(samples) == 42
    for number, sample in enumerate(samples):
        if sample.startswith("# desk.toml"):
            Mapping.load(desk_overlay)  # an overlay: its USD pillar takes the shipped scale
        elif sample.startswith("# over the shipped mapping"):
            overlay = desk_overlay.parent / f"sample-{number}.toml"
            overlay.write_text(sample, encoding="utf-8")
            Mapping.load(overlay)
        else:
            Mapping.from_toml(sample, "docs/mapping.md")


def test_the_documented_overlay_restores_the_swaps_only_gbp_and_eur_curves(tmp_path):
    (sample,) = [
        s for s in blocks("docs/mapping.md", "toml") if s.startswith("# swaps-only-gbp-eur")
    ]
    path = tmp_path / "swaps-only-gbp-eur.toml"
    path.write_text(sample, encoding="utf-8")
    mapping = Mapping.load(path)
    served = {r.key: r.discount for r in mapping.answerable_recipes()}
    assert served["GBP"] == (("swaps", "GBP-SONIA-OIS"),)
    assert served["EUR"] == (("swaps", "EUR-ESTR-OIS"),)
    (eur,) = [r for r in mapping.answerable_recipes() if r.key == "EUR"]
    assert ("EUR-EURIBOR-6M", "EUR-EURIBOR-6M-IRS") in eur.projection, "the 6M curve is kept"
    assert mapping.pillar("GBP-SONIA-OIS", "1W").security == "BPSWS1Z Curncy"
    assert len(mapping.pillars("EUR-ESTR-OIS")) == 17 + 7


# --- docs/mapping.md: levels, defaults, unset, explain ---------------------------


def over_the_shipped_mapping(tmp_path, text, name="sample.toml"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return Mapping.load(path)


def test_the_documented_defaults_resolve_as_the_text_says():
    samples = blocks("docs/mapping.md", "toml")
    (family,) = [s for s in samples if s.startswith('[defaults."OIS"]') and "unset" not in s]
    held = Mapping.from_toml(family, "docs/mapping.md")
    assert {row.scale for row in held.rows()} == {0.01} and len(held.rows()) == 3
    (kind,) = [s for s in samples if s.startswith("[defaults.fixing]")]
    assert Mapping.from_toml(kind, "docs/mapping.md").fixing("EUR-ESTR").scale == 0.01
    (unset,) = [s for s in samples if 'unset = ["field"]' in s]
    assert (
        Mapping.from_toml(unset, "docs/mapping.md").pillar("USD-SOFR-OIS", "1Y").field == "PX_LAST"
    )


def test_the_documented_one_table_switch_reaches_every_shipped_forward_strip(tmp_path):
    samples = blocks("docs/mapping.md", "toml")
    (switch,) = [s for s in samples if s.startswith('[defaults."FX swap"]')]
    mine = over_the_shipped_mapping(tmp_path, switch)
    forwards = [row for row in mine.rows() if row.template and row.template.endswith("-FXSWAP")]
    assert len({row.template for row in forwards}) == 5
    assert {(row.quote, row.divisor, row.overrides) for row in forwards} == {("outright", None, ())}


def test_the_documented_credit_overlays_merge_and_unset(tmp_path):
    samples = [
        s
        for s in blocks("docs/mapping.md", "toml")
        if s.startswith("# over the shipped") and "credit_index" in s
    ]
    assert len(samples) == 2
    shipped = Mapping.load().credit("CDX.NA.IG.45v1")
    merged = over_the_shipped_mapping(tmp_path, samples[0]).credit("CDX.NA.IG.45v1")
    assert merged.recovery_field == "CDS_RECOVERY_RT_OVERRIDE"
    assert (merged.quote, merged.coupon_field, merged.pillars) == (
        shipped.quote,
        shipped.coupon_field,
        shipped.pillars,
    )
    dropped = over_the_shipped_mapping(tmp_path, samples[1]).credit("CDX.NA.IG.45v1")
    assert (dropped.coupon, dropped.coupon_field) == (0.01, None)


def test_the_documented_explanation_is_what_explain_prints():
    (shown,) = [b for b in blocks("docs/mapping.md", "text") if b.startswith("security = 'EUR1M")]
    lines = [str(line) for line in Mapping.load().explain("EUR-USD-FXSWAP:1M")]
    assert lines == shown.strip().splitlines()


def test_the_settings_reference_agrees_with_what_loading_accepts():
    from helixio_connect.bloomberg import settings

    text = (ROOT / "docs" / "mapping.md").read_text(encoding="utf-8")
    start = text.index("| Setting | Taken by | Stated at | Built-in default |")
    documented = {}
    for line in text[start:].splitlines()[2:]:
        if not line.startswith("|"):
            break
        name, taken, stated, default = (cell.strip() for cell in line.strip("|").split("|"))
        documented[name.strip("`")] = (taken, stated, default)
    declared = {name: tuple(rest) for name, *rest in settings.describe()}
    assert set(documented) == set(declared), set(documented) ^ set(declared)
    for name, row in declared.items():
        assert documented[name] == row, name
    assert set(declared) == set(settings.SCHEMA)


def test_the_documented_forward_switches_reach_the_shipped_forwards(tmp_path):
    samples = blocks("docs/mapping.md", "toml")

    def over_shipped(text, name):
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        return Mapping.load(path)

    # The README's strip of one's own: points, with the override that asks for them.
    (readme,) = blocks(GUIDE, "toml")
    rows = over_shipped(readme, "readme.toml").pillars("EUR-USD-FXSWAP")
    assert len(rows) == 8 and {(r.quote, r.divisor, r.overrides) for r in rows} == {
        ("points", 10000.0, (("FWD_CURVE_QUOTE_FORMAT", "POINTS"),))
    }
    # The mapping doc's one table switching a shipped strip to outrights.
    (switch,) = [s for s in samples if 'quote = "outright"' in s and '"OUTRIGHT"' in s]
    rows = over_shipped(switch, "switch.toml").pillars("EUR-USD-FXSWAP")
    assert len(rows) == 8 and {(r.quote, r.divisor, r.overrides) for r in rows} == {
        ("outright", None, (("FWD_CURVE_QUOTE_FORMAT", "OUTRIGHT"),))
    }
    # And its overlay restoring what 0.2.0 shipped: composite spots, the
    # Terminal's own forward form.
    (restore,) = [s for s in samples if '"EURUSD Curncy"' in s and "overrides = {}" in s]
    mine = over_shipped(restore, "restore.toml")
    assert mine.fx("EUR/USD").security == "EURUSD Curncy"
    assert mine.fx("USD/TRY").security == "USDTRY BGN Curncy", "a pair 0.2.0 did not ship"
    rows = mine.pillars("EUR-USD-FXSWAP")
    assert {(r.quote, r.overrides) for r in rows} == {("outright", ())}


def test_the_documented_override_and_usd_first_examples_resolve():
    samples = blocks("docs/mapping.md", "toml")
    (overridden,) = [s for s in samples if s.splitlines()[1].startswith("overrides")]
    row = Mapping.from_toml(
        overridden + 'quote = "outright"\nscale = 1.0\n[strip."EUR-USD-FXSWAP".pillars]\n1M = "X"\n'
    ).pillar("EUR-USD-FXSWAP", "1M")
    assert row.overrides == (("FWD_CURVE_QUOTE_FORMAT", "POINTS"),)
    (lira,) = [s for s in samples if s.startswith('[strip."TRY-USD-FXSWAP"]')]
    row = Mapping.from_toml(lira).pillar("TRY-USD-FXSWAP", "3M")
    assert row.reciprocal and row.security == "TRY3M BGN Curncy"
    # The worked numbers in the text beside it.
    assert row.convert(30000.0, spot=40.0) == pytest.approx(1 / 43.0, rel=1e-12)


def test_the_documented_forms_resolve_alike():
    samples = blocks("docs/mapping.md", "toml")
    (grouped_strip,) = [s for s in samples if s.startswith('[strip."USD-SOFR-OIS"]')]
    (rows,) = [s for s in samples if s.startswith("[[strip]]")]
    by_rows = Mapping.from_toml(rows)
    five = Mapping.from_toml(grouped_strip).pillar("USD-SOFR-OIS", "5Y")
    assert (five.security, five.scale) == (
        by_rows.pillar("USD-SOFR-OIS", "5Y").security,
        by_rows.pillar("USD-SOFR-OIS", "5Y").scale,
    )
    assert Mapping.from_toml(grouped_strip).pillar("USD-SOFR-OIS", "10Y").field == "PX_MID"
    assert by_rows.fixing("USD-SOFR").security == "SOFRRATE Index"
    assert by_rows.fx("EUR/USD").security == "EURUSD Curncy"


def test_the_documented_securities_examples_resolve():
    samples = blocks("docs/mapping.md", "toml")
    (equity,) = [s for s in samples if s.startswith("[[equity]]")]
    assert Mapping.from_toml(equity).equity("ACME").security == "ACME LN Equity"
    (future,) = [s for s in samples if s.startswith("[[future]]")]
    assert Mapping.from_toml(future).future("CBOT-ZN-2027-03").security == "TYH7 Comdty"
    (tables,) = [s for s in samples if s.startswith("[day_count]")]
    mapping = Mapping.from_toml(tables)
    assert (mapping.day_count("ACT/ACT"), mapping.frequency(2), mapping.calc_type(26)) == (
        "ACT/ACT.ICMA",
        "6M",
        26,
    )
    (rules,) = [s for s in samples if s.startswith("[rules]")]
    assert Mapping.from_toml(rules).rule("bond_pricing_source") == "BGN"
    shipped = Mapping.load()
    assert shipped.rule("bond_pricing_source") is None, "the shipped mapping names no source"
    assert shipped.rule("bond_yellow_keys") == ["Govt", "Corp"]


def test_the_documented_credit_examples_resolve():
    samples = blocks("docs/mapping.md", "toml")
    (name,) = [s for s in samples if s.startswith("[credit.")]
    turkey = Mapping.from_toml(name).credit("TURKEY/SeniorUnSec/CR14/USD")
    assert turkey.pillars[1] == ("5Y", "CTURK1U5 Curncy") and turkey.quote == "quoted"
    assert turkey.coupon_field == "SW_SPREAD"
    (family,) = [s for s in samples if s.startswith("[credit_index.")]
    cdx = Mapping.from_toml(family).credit("CDX.NA.IG.45v1")
    assert cdx.pillars[1] == ("5Y", "CDX IG CDSI S45 5Y Corp"), "as the sample's comment says"
    assert Mapping.from_toml(family).credit("CDX.NA.IG.45v2").version == 2
    shipped = dataclasses.replace(Mapping.load().credit("CDX.NA.IG.45v1"), source="docs")
    assert shipped == dataclasses.replace(cdx, source="docs"), "the sample is the shipped entry"
    text = (ROOT / "docs" / "mapping.md").read_text(encoding="utf-8")
    for needle in (
        "The key states the seniority and the clause because the",
        "An index is answered only at Bloomberg's current version.",
        "The version read is today's, for a past date",
        "a credit curve answers a past",
        "they are the ask side, not the",
        '`"quoted"`',
        '`"price"`',
        "`coupon_field`",
        "100 basis points is used",
        "`CDX.NA.IG`, `CDX.NA.HY`, `ITRAXX.EUROPE`",
        "It is not a par spread",
    ):
        assert needle in text, needle


def test_the_mapping_python_samples_run(desk_overlay, capsys):
    for sample in blocks("docs/mapping.md", "python"):
        exec(compile(sample, "docs/mapping.md", "exec"), {"__name__": "__docs__"})
    out = capsys.readouterr().out
    assert "curves/basis.toml" in out, "each row is listed with its file"
    assert "credit_index CDX.NA.IG quoted PX_LAST credit/cds.toml" in out
    assert "credit_index CDX.NA.HY price PX_LAST credit/cds.toml" in out
    assert "('5Y', 'CDX IG CDSI S45 5Y Corp')" in out


def test_the_documented_refusal_is_the_message_raised():
    (shown,) = [b for b in blocks("docs/mapping.md", "text") if "strip row 3" in b]
    rows = """
        [[strip]]
        template = "USD-SOFR-OIS"
        locator = "1Y"
        security = "A Curncy"
        scale = 0.01
    """
    text = (
        rows
        + rows.replace('"1Y"', '"2Y"')
        + rows.replace("USD-SOFR-OIS", "USD-NOPE-OIS").replace('"1Y"', '"5Y"')
    )
    with pytest.raises(MappingError) as caught:
        Mapping.from_toml(text, "desk.toml")
    assert str(caught.value) == shown.strip()
    (grouped,) = [b for b in blocks("docs/mapping.md", "text") if "strip USD-NOPE-OIS:" in b]
    with pytest.raises(MappingError) as caught:
        Mapping.from_toml('[strip."USD-NOPE-OIS"]\nscale = 0.01\n', "desk.toml")
    assert str(caught.value) == grouped.strip()


# README.md


def test_package_readme_quickstart(capsys):
    (example,) = blocks("README.md", "python")
    exec(compile(example, "README.md", "exec"), {"__name__": "__docs__"})
    npv, requests = capsys.readouterr().out.strip().splitlines()
    assert float(npv) == pytest.approx(3_940_322.97, abs=0.01)
    assert requests.count("answered") == 4


def readme_python():
    return blocks(GUIDE, "python")


def test_the_quick_start_is_short_and_uses_the_base_install():
    quick = readme_python()[0]
    code = [line for line in quick.splitlines() if line.strip()]
    assert [line for line in code if line.startswith(("import ", "from "))] == code[:3]
    assert len(code) - 3 <= 6, "the quick start stays a handful of lines"
    assert "BloombergDummySource(seed=42)" in quick
    readme = (ROOT / GUIDE).read_text(encoding="utf-8")
    base, optional = readme.split("## Optional Bloomberg integration", 1)
    assert "Bloomberg is optional" in base and "python -m pip install ." in base
    assert ".[bloomberg]" not in base
    assert 'python -m pip install ".[bloomberg]"' in optional


def test_readme_custom_api_setup_is_offline(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "desk-api.toml").write_text('[fx]\n"EUR/USD" = "eurusd"', encoding="utf-8")
    scope = {}
    exec(compile(readme_python()[1], GUIDE, "exec"), scope)
    assert scope["source"].token_env == "DESK_MD_TOKEN"
    assert not scope["source"].transport_built


def test_the_live_example_runs_under_the_fake_transport(fake_terminal, capsys):
    exec(compile(readme_python()[2], GUIDE, "exec"), {"__name__": "__docs__"})
    assert float(capsys.readouterr().out.strip()) != 0.0


def test_the_offline_sample_runs_as_written(capsys):
    exec(compile(readme_python()[0], GUIDE, "exec"), {"__name__": "__docs__"})
    out = capsys.readouterr().out
    assert "answered" in out and "missing" not in out


def test_the_incomplete_data_sample_names_the_missing_quote(monkeypatch, capsys):
    sample = compile(readme_python()[3], GUIDE, "exec")
    exec(sample, {"__name__": "__docs__"})
    assert capsys.readouterr().out == "", "the synthetic Terminal misses nothing"

    def gapped(day):
        fake = synthetic_transport(day)
        del fake._history[("USOSFR5 Curncy", "PX_LAST")]
        return fake

    monkeypatch.setattr("helixio_connect.synthetic_transport", gapped)
    exec(sample, {"__name__": "__docs__"})
    assert capsys.readouterr().out == (
        "USD-SOFR-OIS:5Y USOSFR5 Curncy has no print on 2026-11-13\n"
    )


def test_the_overlay_sample_runs_as_written(desk_overlay):
    scope = {"__name__": "__docs__"}
    exec(compile(readme_python()[4], GUIDE, "exec"), scope)
    assert scope["source"].mapping.pillar("USD-SOFR-OIS", "5Y").security == "USOSFR5 BGN Curncy"


def test_the_securities_sample_runs_as_written_under_the_fake_transport(fake_terminal, capsys):
    exec(compile(readme_python()[5], GUIDE, "exec"), {"__name__": "__docs__"})
    spot, quote, value = capsys.readouterr().out.strip().splitlines()
    assert float(spot) == 231.5
    assert quote == "(98.5, BondMeasure.CleanPrice)"
    assert 98.5 < float(value) < 99.5, "the clean quote plus accrued"


def test_the_equity_reference_sample_runs_as_written_under_the_fake_transport(
    fake_terminal, capsys
):
    # The fixture hands every source the same fake; give it the two equities.
    fake = source_module.XbbgTransport("localhost", 8194, 30.0)
    for security, currency in (("AAPL US Equity", "USD"), ("VOD LN Equity", "GBp")):
        fake.set_reference(security, "PARSEKYABLE_DES", security)
        fake.set_reference(security, "CRNCY", currency)
    scope = {"__name__": "__docs__"}
    exec(compile(readme_python()[6], GUIDE, "exec"), scope)
    assert scope["table"].to_dict()["currency"] == ["USD", "GBp"]
    assert "VOD LN Equity" in capsys.readouterr().out


def test_the_readme_states_the_securities_rules():
    text = (ROOT / GUIDE).read_text(encoding="utf-8")
    order = [text.index(step) for step in ("1. as an ISIN", "2. as a FIGI", "3. as a ticker")]
    assert order == sorted(order), "the identifier fallback order"
    for needle in (
        "Prefer an ISIN or a FIGI",
        "floating-rate notes",
        "inflation-linked bonds",
        "callable bonds whose calls cannot be stated",
        "callable bonds",
    ):
        assert needle in text, needle


@pytest.mark.live
def test_live_the_securities_sample_runs_as_written(capsys):
    exec(compile(readme_python()[5], GUIDE, "exec"), {"__name__": "__docs__"})
    spot, quote, value = capsys.readouterr().out.strip().splitlines()[-3:]
    assert float(spot) > 0.0 and quote.endswith("'clean')") and float(value) > 0.0


def helixio_floor():
    """The helixio version `pyproject.toml` requires at least."""
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    (floor,) = re.findall(r'"helixio>=([0-9.]+)"', pyproject)
    return floor


def test_guide_covers_installation_terminal_setup_and_data_use():
    text = (ROOT / GUIDE).read_text(encoding="utf-8")
    for needle in (
        "python -m pip install .",
        "pip install --no-index --find-links wheels helixio-connect",
        "bbcomm",
        "localhost:8194",
        "## Data use",
        "## Out of scope",
        "Credit curves, built from CDS quotes",
    ):
        assert needle in text, needle


def test_the_install_instructions_name_the_helixio_pyproject_requires():
    floor = helixio_floor()
    readme = (ROOT / GUIDE).read_text(encoding="utf-8")
    assert f"helixio {floor} or later" in readme
    assert f"Helixio {floor} from PyPI" in readme
    requirements = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    assert f"helixio=={floor}" in requirements.splitlines()


@pytest.mark.live
def test_live_the_bloomberg_example_runs_as_written(capsys):
    exec(compile(readme_python()[2], GUIDE, "exec"), {"__name__": "__docs__"})
    assert float(capsys.readouterr().out.strip().splitlines()[-1]) != 0.0


# scripts/verify_mapping.py, offline


def verify_script():
    spec = importlib.util.spec_from_file_location(
        "verify_mapping", ROOT / "scripts" / "verify_mapping.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_verification_passes_a_clean_market_and_writes_no_values():
    verify = verify_script()
    today = datetime.date(2026, 11, 17)
    mapping = Mapping.load()
    fake = synthetic_transport(today, mapping)
    past = verify.previous_weekday(today)
    for row in mapping.rows():
        if row.kind == "future":  # a family row: the script checks its next contract
            row = mapping.future(upcoming_contracts(row.key, today)[0])
        if row.kind != "fixing":
            value = fake.reference([row.security], [row.field])[0].value
            fake.set_history(row.security, row.field, past, value)
    results, checked = verify.check(mapping, fake, today)
    assert checked == past
    assert [
        (r.key, live, hist) for r, live, hist in results if live not in ("ok", "-") or hist != "ok"
    ] == []
    report = verify.report(results, today, past)
    assert f"Rows checked: {len(mapping.rows())}" in report and "Rows failing: 0" in report
    assert not re.search(r"\d\.\d{3,}", report), "the report holds no values"


def test_the_verification_reports_no_data_and_a_wrong_quote_form():
    verify = verify_script()
    today = datetime.date(2026, 11, 17)
    past = verify.previous_weekday(today)
    mapping = Mapping.from_toml(
        """
        [[strip]]
        template = "USD-SOFR-OIS"
        locator = "5Y"
        security = "GOOD Curncy"
        scale = 0.01

        [[strip]]
        template = "USD-SOFR-OIS"
        locator = "30Y"
        security = "GONE Curncy"
        scale = 0.01

        [[strip]]
        template = "EUR-USD-FXSWAP"
        locator = "1M"
        security = "POINTS Curncy"
        scale = 1.0
        quote = "outright"
        pair = "EUR/USD"

        [[strip]]
        template = "EUR-USD-FXSWAP"
        locator = "1Y"
        security = "OUTRIGHT Curncy"
        scale = 1.0
        quote = "points"
        divisor = 10000.0
        pair = "EUR/USD"

        [[fx]]
        pair = "EUR/USD"
        security = "EURUSD Curncy"

        [[fixing]]
        series = "USD-SOFR"
        security = "FIX Index"
        scale = 0.01
        """
    )
    fake = synthetic_transport(today, mapping)
    for security, value in {
        "GOOD Curncy": 3.95,
        "POINTS Curncy": 15.3,  # points, declared an outright
        "OUTRIGHT Curncy": 1.1167,  # an outright, declared points
        "EURUSD Curncy": 1.10,
    }.items():
        fake.quote(security, value, today).set_history(security, "PX_LAST", past, value)
    for table in (fake._reference, fake._history):
        for key in [k for k in table if k[0] in ("GONE Curncy", "FIX Index")]:
            del table[key]
    results, _ = verify.check(mapping, fake, today)
    status = {row.security: (live, hist) for row, live, hist in results}
    assert status["GOOD Curncy"] == ("ok", "ok")
    assert status["EURUSD Curncy"] == ("ok", "ok")
    assert status["GONE Curncy"] == ("no data", "no data")
    assert status["POINTS Curncy"][0] == "looks like points, not an outright"
    assert status["OUTRIGHT Curncy"][0] == "looks like an outright, not points"
    assert status["FIX Index"] == ("-", "no data")
    assert "## Failing rows" in verify.report(results, today, past)


def test_a_reference_value_with_no_last_update_date_fails_verification():
    verify = verify_script()
    today = datetime.date(2026, 11, 17)
    mapping = Mapping.from_toml(
        """
        [[fx]]
        pair = "EUR/USD"
        security = "EURUSD Curncy"
        """
    )
    fake = synthetic_transport(today, mapping)
    del fake._reference[("EURUSD Curncy", "LAST_UPDATE_DT")]
    results, _ = verify.check(mapping, fake, today)
    assert results[0][1] == "no LAST_UPDATE_DT"


def test_the_verification_compares_an_ndf_pillar_with_its_spot():
    verify = verify_script()
    mapping = Mapping.from_toml(
        """
        [strip."TWD-USD-NDF"]
        pair = "USD/TWD"
        scale = 1.0

        [strip."TWD-USD-NDF".pillars]
        1M = "NTN+1M Curncy"
        """
    )
    row = mapping.pillar("TWD-USD-NDF", "1M")
    assert verify.judge_forward(row, 31.42, 31.50) == "ok"
    assert verify.judge_forward(row, -0.08, 31.50) == "looks like points, not an outright"
    assert verify.judge_forward(row, 3.0, 31.50) == "looks like points, not an outright"
    assert verify.judge_forward(row, 80.0, 31.50) == "not of the spot's size"
    assert verify.judge_forward(row, 31.42, None) == "no USD/TWD spot to compare with"
    assert verify.judge_forward(row, None, 31.50) == "no data"


def test_a_points_pillar_is_judged_in_its_pairs_own_quotation():
    verify = verify_script()
    mapping = Mapping.from_toml(
        """
        [strip."TRY-USD-FXSWAP"]
        quote = "points"
        divisor = 10000.0
        pair = "USD/TRY"
        scale = 1.0

        [strip."TRY-USD-FXSWAP".pillars]
        3M = "TRY3M BGN Curncy"
        """
    )
    row = mapping.pillar("TRY-USD-FXSWAP", "3M")
    assert verify.judge_forward(row, 30000.0, 40.0) == "ok", "TRY per USD, not its reciprocal"
    # Three years at lira rates: 2.4 times spot, inside helixio's bound.
    assert verify.judge_forward(row, 560_000.0, 40.0) == "ok"
    assert verify.judge_forward(row, 1_800_000.0, 40.0) == "points too large for the divisor"
    # A one-week outright is within 5% of spot; the 3M one, at lira rates, is not,
    # which is why a points strip is also checked against Bloomberg's outright.
    assert verify.judge_forward(row, 40.2, 40.0) == "looks like an outright, not points"


def test_a_points_pillar_must_reproduce_bloombergs_outright():
    verify = verify_script()
    mapping = Mapping.from_toml(
        """
        [strip."TRY-USD-FXSWAP"]
        quote = "points"
        divisor = 10000.0
        pair = "USD/TRY"
        scale = 1.0

        [strip."TRY-USD-FXSWAP".pillars]
        3M = "TRY3M BGN Curncy"
        """
    )
    row = mapping.pillar("TRY-USD-FXSWAP", "3M")
    judge = verify.judge_points
    # Synthetic outright = 40 + 25,000 / 10,000.
    assert judge(row, 25_000.0, 40.0, 42.5, 4) == "ok"
    wrong_divisor = judge(row, 25_000.0, 40.0, 42.5, 2)
    assert "divisor 10000" in wrong_divisor and "says 100" in wrong_divisor
    # The composite spot, 76 pips from the one the points are quoted against.
    composite = judge(row, 25_000.0, 39.9924, 42.5, 4)
    assert "another pricing source" in composite
    assert judge(row, None, 40.0, 42.5, 4) == "no points to compare"
    assert judge(row, 25_000.0, 40.0, 42.5, None) == "no FWD_SCALE"
    # Allow a one-tick difference in the synthetic spot, but reject three ticks.
    yen = Mapping.from_toml(
        """
        [strip."TRY-USD-FXSWAP"]
        quote = "points"
        divisor = 100.0
        pair = "USD/TRY"
        scale = 1.0

        [strip."TRY-USD-FXSWAP".pillars]
        3M = "X"
        """
    ).pillar("TRY-USD-FXSWAP", "3M")
    assert judge(yen, -125.0, 150.01, 148.75, 2) == "ok"
    assert "another pricing source" in judge(yen, -125.0, 150.03, 148.75, 2)


def test_an_overlay_saved_with_a_byte_order_mark_loads(tmp_path):
    path = tmp_path / "desk.toml"
    path.write_text('[[fx]]\npair = "EUR/USD"\nsecurity = "MINE Curncy"\n', encoding="utf-8-sig")
    assert Mapping.load(path).fx("EUR/USD").security == "MINE Curncy"


def test_the_credit_verdict_passes_and_fails_each_check():
    verify = verify_script()
    june = datetime.date(2031, 6, 20)
    good = ((0.0590, 0.0593), (0.0587, 0.0587), (june, june))
    assert verify.judge_credit(*good) == "ok"
    assert verify.judge_credit(good[0], good[1], None) == "ok", "a name has no maturity to check"
    # 0.05 percent of notional is the line: about a basis point of spread.
    assert verify.judge_credit((0.0590, 0.05949), good[1], good[2]) == "ok"
    assert verify.judge_credit((0.0590, 0.05951), good[1], good[2]) == (
        "the upfront of Bloomberg's flat spread differs from Bloomberg's by more than 0.05%"
    )
    assert verify.judge_credit((-0.0175, 0.0175), good[1], good[2]).startswith(
        "the upfront of Bloomberg's flat spread differs"
    ), "a wrong sign is caught"
    assert verify.judge_credit(good[0], (0.0587, 0.0588), good[2]) == (
        "the solved curve does not reprice its own five-year quote"
    )
    assert verify.judge_credit(good[0], good[1], (june, datetime.date(2031, 6, 27))) == (
        "the five-year maturity differs from Bloomberg's"
    )
    assert verify.judge_credit(good[0], good[1], (june, None)) == (
        "the five-year maturity differs from Bloomberg's"
    )
    assert verify.judge_credit(None, good[1], good[2]) == (
        "no CDS_FLAT_SPREAD and UPFRONT_LAST pair to compare with"
    )


def bloombergs_pair(verify, mapping, fake, today, identity, off=0.0, days=0):
    """Give `identity`'s five-year security a flat spread, the upfront helixio
    converts it to (moved by `off`), and helixio's maturity (moved by `days`)."""
    source = source_module.BloombergSource(mapping, transport=fake)
    market = hlx.MarketContext(today).with_data_source(source).fetch([("credit", identity)])
    entry = mapping.credit(identity)
    _, recovery = market.credit_curve(identity)
    coupon = entry.fallback_coupon()
    flat = coupon + 0.0042
    upfront = market.quoted_to_upfront(identity, "5Y", flat, coupon=coupon, recovery=recovery)
    five = dict(entry.pillars)["5Y"]
    fake.set_reference(five, "CDS_FLAT_SPREAD", flat * 1e4)
    fake.set_reference(five, "UPFRONT_LAST", (upfront + off) * 100.0)
    if entry.kind == "credit_index":
        family, series, _ = verify.split_index(identity)
        maturity = hlx.credit.series_maturity(family, series, "5Y")
        fake.set_reference(five, "MATURITY", maturity + datetime.timedelta(days=days))


def test_the_verification_checks_each_credit_curve_three_ways(monkeypatch):
    verify = verify_script()
    today = datetime.date(2026, 11, 17)
    monkeypatch.setattr(source_module, "_today", lambda: today)
    mapping = Mapping.load()
    fake = synthetic_transport(today, mapping)
    assert len(verify.credit_identities(mapping, fake, today)) > 400, "every name, unless named"
    only = [
        "TURKEY/SeniorUnSec/CR14/USD",
        "CDX.NA.IG",
        "CDX.NA.HY",
        "ITRAXX.EUROPE",
        "ITRAXX.XOVER",
    ]
    identities = verify.credit_identities(mapping, fake, today, only)
    assert identities == [
        "CDX.NA.IG.47v1",
        "CDX.NA.IG.46v1",
        "ITRAXX.EUROPE.46v1",
        "ITRAXX.EUROPE.45v1",
        "ITRAXX.XOVER.46v1",
        "ITRAXX.XOVER.45v1",
        "CDX.NA.HY.47v1",
        "CDX.NA.HY.46v3",
        "TURKEY/SeniorUnSec/CR14/USD",
    ], "an index is checked at the version Bloomberg reports"

    # Bloomberg reports no flat spread and upfront yet: nothing to hold a curve to.
    first = {i: (s, h) for i, _, s, h in verify.check_credit(mapping, fake, today, only)}
    assert first["TURKEY/SeniorUnSec/CR14/USD"] == (
        "no CDS_FLAT_SPREAD and UPFRONT_LAST pair to compare with",
        "no PX_LAST history",
    )

    for identity in identities:
        bloombergs_pair(verify, mapping, fake, today, identity)
    past = verify.previous_weekday(today)
    fake.set_history("CTURK1U5 Curncy", "PX_LAST", past, 150.0)
    checked = verify.check_credit(mapping, fake, today, only)
    results = {identity: (status, hist) for identity, _, status, hist in checked}
    assert {status for status, _ in results.values()} == {"ok"}, results
    assert results["TURKEY/SeniorUnSec/CR14/USD"] == ("ok", "ok")
    assert results["CDX.NA.HY.46v3"][0] == "ok", "a series past version 1, quoted as a price"

    # Each check fails on its own.
    bloombergs_pair(verify, mapping, fake, today, "ITRAXX.XOVER.46v1", off=0.0008)
    bloombergs_pair(verify, mapping, fake, today, "CDX.NA.HY.47v1", days=7)
    del fake._reference[("ITRX EUR CDSI S46 5Y Corp", "UPFRONT_LAST")]
    results = {i: s for i, _, s, _ in verify.check_credit(mapping, fake, today, only)}
    assert results["ITRAXX.XOVER.46v1"] == (
        "the upfront of Bloomberg's flat spread differs from Bloomberg's by more than 0.05%"
    )
    assert results["CDX.NA.HY.47v1"] == "the five-year maturity differs from Bloomberg's"
    assert results["ITRAXX.EUROPE.46v1"] == (
        "no CDS_FLAT_SPREAD and UPFRONT_LAST pair to compare with"
    )
    assert results["CDX.NA.IG.47v1"] == "ok"

    report = verify.report([], today, past, None, checked)
    assert "## Credit curves" in report
    assert "| credit/cds.toml | CDX.NA.IG.47v1 | quoted | PX_LAST | ok |" in report
    assert "| credit/cds.toml | CDX.NA.HY.46v3 | price | PX_LAST | ok |" in report
    assert not re.search(r"\d\.\d{3,}", report), "the report holds no values"


def test_the_verification_holds_a_coupon_read_wrong_to_bloombergs_upfront(monkeypatch):
    """The conversion check is what catches a wrong coupon: a 500 curve read
    at 100 converts the same flat spread to another upfront."""
    verify = verify_script()
    today = datetime.date(2026, 11, 17)
    monkeypatch.setattr(source_module, "_today", lambda: today)
    mapping = Mapping.load()
    fake = synthetic_transport(today, mapping)
    identity = "ITRAXX.XOVER.46v1"
    bloombergs_pair(verify, mapping, fake, today, identity)
    fake.set_reference("ITRX XOVER CDSI S46 3Y Corp", "SW_SPREAD", 100.0)
    checked = verify.check_credit(mapping, fake, today, ["ITRAXX.XOVER"])
    results = {i: s for i, _, s, _ in checked}
    assert results[identity].startswith("the upfront of Bloomberg's flat spread differs")


def test_the_verification_reports_a_credit_curve_that_is_not_answered(monkeypatch):
    verify = verify_script()
    today = datetime.date(2026, 11, 17)
    monkeypatch.setattr(source_module, "_today", lambda: today)
    mapping = Mapping.load()
    fake = synthetic_transport(today, mapping)
    turkey = mapping.credit("TURKEY/SeniorUnSec/CR14/USD")
    # The recovery is read from the shortest tenor's security.
    del fake._reference[(turkey.pillars[0][1], turkey.recovery_field)]
    results = {
        identity: status
        for identity, _, status, _ in verify.check_credit(mapping, fake, today, [turkey.key])
    }
    assert results["TURKEY/SeniorUnSec/CR14/USD"] == "not answered: see the log"


# --- verification: generic pillars ------------------------------------------------


def test_the_verification_checks_what_dates_each_generic_pillar():
    verify = verify_script()
    today = datetime.date(2026, 11, 17)
    mapping = Mapping.load()
    fake = synthetic_transport(today, mapping)
    generics = verify.check_generics(mapping, fake)
    by_key = {row.key: (status, now, note) for row, status, now, note in generics}
    # Six meeting generics and sixteen futures generics for each of USD, GBP and
    # EUR, and the generics of the futures strips that follow no meeting strip:
    # SARON 15, CORRA 11, 1M SOFR 12, Fed funds 12 and EURIBOR 12.
    assert len(generics) == 3 * (6 + 16) + 15 + 11 + 12 + 12 + 12
    assert {status for status, _, _ in by_key.values()} == {"ok"}
    # A meeting generic shows its two decision dates; a futures generic its contract.
    assert by_key["USD-SOFR-MeetingOIS:#1"] == ("ok", "2026-12-09 to 2027-01-27", "")
    assert by_key["USD-SOFR-3M-FUT:#5"][1] == "SFRU27 Comdty"
    report = verify.report([], today, verify.previous_weekday(today), generics=generics)
    assert (
        "## Generic pillars" in report
        and "| curves/meetings.toml | USD-SOFR-MeetingOIS:#1 |" in report
    )
    assert not re.search(r"\d\.\d{3,}", report), "the report holds no values"


def test_the_verification_fails_a_generic_with_no_dates_contract_or_adjustment():
    verify = verify_script()
    today = datetime.date(2026, 11, 17)
    mapping = Mapping.load()
    fake = synthetic_transport(today, mapping)
    del fake._reference[("USSOSR2 Curncy", "MATURITY")]
    del fake._reference[("SFR3 Comdty", "FUT_CUR_GEN_TICKER")]
    del fake._reference[("SFR4 Comdty", "INT_RATE_FUT_START_DT")]
    del fake._reference[("SFRU27 Comdty", "CONVEXITY_BIAS_BASIS_POINTS")]
    status = {row.key: s for row, s, _, _ in verify.check_generics(mapping, fake)}
    assert status["USD-SOFR-MeetingOIS:#2"] == "no MATURITY"
    assert status["USD-SOFR-3M-FUT:#3"] == "no FUT_CUR_GEN_TICKER"
    assert status["USD-SOFR-3M-FUT:#4"] == "no INT_RATE_FUT_START_DT or INT_RATE_FUT_END_DT"
    assert status["USD-SOFR-3M-FUT:#5"] == "no CONVEXITY_BIAS_BASIS_POINTS on SFRU27 Comdty"
    assert status["USD-SOFR-MeetingOIS:#1"] == status["USD-SOFR-3M-FUT:#6"] == "ok"


def test_the_verification_compares_an_effective_dated_strip_with_the_seeds_effective_dates():
    verify = verify_script()
    today = datetime.date(2026, 11, 17)
    mapping = Mapping.load()
    fake = synthetic_transport(today, mapping)
    # Bloomberg's 1st ECB generic: the 17 December decision takes effect on the
    # 23rd, the 4 February one on the 10th. As effective dates they match.
    fake.set_reference("EESF1A Curncy", "SW_EFF_DT", datetime.date(2026, 12, 23))
    fake.set_reference("EESF1A Curncy", "MATURITY", datetime.date(2027, 2, 10))
    # Bloomberg's 4th starts on Thursday 6 May 2027; helixio's rule puts the
    # 29 April decision into effect on Wednesday the 5th.
    fake.set_reference("EESF4A Curncy", "SW_EFF_DT", datetime.date(2027, 5, 6))
    by_key = {row.key: (s, now, note) for row, s, now, note in verify.check_generics(mapping, fake)}
    assert by_key["EUR-ESTR-MeetingOIS:#1"] == ("ok", "2026-12-23 to 2027-02-10", "")
    status, _, note = by_key["EUR-ESTR-MeetingOIS:#4"]
    assert status == "ok" and note == "ECB seed (effective) has 2027-05-05, not 2027-05-06"


def test_the_verification_reports_a_meeting_date_the_seed_does_not_hold():
    verify = verify_script()
    today = datetime.date(2026, 11, 17)
    mapping = Mapping.load()
    fake = synthetic_transport(today, mapping)
    # Bloomberg dates the meeting after 15 September 2027 on 3 November;
    # helixio's seed has 17 November.
    fake.set_reference("USSOSR6 Curncy", "SW_EFF_DT", datetime.date(2027, 9, 15))
    fake.set_reference("USSOSR6 Curncy", "MATURITY", datetime.date(2027, 11, 3))
    (row, status, now, note) = next(
        g for g in verify.check_generics(mapping, fake) if g[0].key == "USD-SOFR-MeetingOIS:#6"
    )
    # Information, not a failure: the source follows Bloomberg's date.
    assert status == "ok" and now == "2027-09-15 to 2027-11-03"
    assert note == "FED seed has 2027-11-17, not 2027-11-03"


def test_the_documented_replace_sample_keeps_three_pillars_at_the_family_scale(tmp_path):
    (sample,) = [s for s in blocks("docs/mapping.md", "toml") if "only these three USD" in s]
    overlay = tmp_path / "three.toml"
    overlay.write_text(sample, encoding="utf-8")
    rows = Mapping.load(overlay).pillars("USD-SOFR-OIS")
    assert [row.locator for row in rows] == ["2Y", "5Y", "10Y"]
    assert {row.scale for row in rows} == {0.01}


def test_the_verification_checks_each_benchmark_against_its_generic():
    verify = verify_script()
    today = datetime.date(2026, 11, 20)
    fake = FakeTransport()
    fake.set_bulk(
        "YCGT0090 Index",
        "CURVE_TENOR_RATES",
        [
            {"Tenor": "10Y", "Tenor Ticker": "EJ750019 Corp"},
            {"Tenor": "5Y", "Tenor Ticker": "EI258596 Corp"},
        ],
        {"CURVE_DATE": "20261120"},
    )
    fake.set_reference("EJ750019 Corp", "ID_ISIN", "ZAG000107012")
    fake.set_reference("GTZAR10Y Govt", "ID_ISIN", "ZAG000107012")
    fake.set_reference("EI258596 Corp", "ID_ISIN", "ZAG000077470")
    fake.set_reference("GTZAR5Y Govt", "ID_ISIN", "ZAG000106998")
    rows = verify.check_benchmarks(Mapping.load(), fake, today)
    assert rows == [
        ("ZAR", "10Y", "ok"),
        ("ZAR", "5Y", "the member is not the generic's bond"),
    ]
    written = verify.report([], today, today, benchmark_rows=rows)
    assert "## Government benchmarks" in written and "ZAG000" not in written


def test_public_notice_is_visible_before_the_live_example():
    intro = (ROOT / GUIDE).read_text().split("### Live example", 1)[0]
    for phrase in (
        "synthetic data",
        "authorized Bloomberg access",
        "does not sponsor",
        "trademarks",
        "Apache License 2.0",
        "redistribution rights",
        "investment advice",
        "daily, monthly",
        "USD-SOFR",
        "DISCLAIMER.md",
    ):
        assert phrase in " ".join(intro.split())
    notice = (ROOT / "DISCLAIMER.md").read_text()
    assert "no investment advice" in notice and "Bloomberg Support" in notice


def test_recording_guidance():
    pages = [
        GUIDE,
        "docs/recording.md",
        "docs/historical.md",
    ]
    guides = [(ROOT / p).read_text() for p in pages]
    for page in guides:
        body = " ".join(page.split())
        assert "grants no permission to copy it to another machine" in body
        assert "redistribution" in body and "public contributions" in body


def test_readme_file_links_are_absolute_and_name_tracked_files():
    """The README is also the package description, where a relative link is dead."""
    import re

    base = "https://github.com/helixio-xyz/helixio-connect/blob/main/"
    for page in ("README.md", GUIDE):
        text = (ROOT / page).read_text(encoding="utf-8")
        targets = re.findall(r"\]\(([^)]+)\)", text)
        files = [t for t in targets if t.startswith(base)]
        assert files, page
        for target in targets:
            assert target.startswith(("https://", "mailto:", "#")), target
        for target in files:
            assert (ROOT / target[len(base) :].split("#")[0]).is_file(), target
